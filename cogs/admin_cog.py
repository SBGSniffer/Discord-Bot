import asyncio
import ctypes
import importlib
import io
import json
import logging
import math
import os
import re
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import unquote, urlparse
from zoneinfo import ZoneInfo

import aiohttp
import discord
from discord import app_commands
from discord.http import Route
from discord.ext import commands

import cogs.sniffer_cog as runtime
from cogs.moderation_cog import moderation_embed
from discord_utils import (
    get_template,
    reset_template as reset_saved_template,
    SERIES_LIST_URL,
    save_template,
    save_welcome_banner_path,
    whois_pages,
    whois_panel_embed,
)
from utils.banner_maker import (
    inspect_uploaded_welcome_banner,
    welcome_banner_guardrail_message,
)
from utils.components_v2 import (
    build_admin_alert_card,
    build_ping_card,
    format_mom_reference,
)

VOICE_KEEPALIVE_INTERVAL_SECONDS = 15
VOICE_RECONNECT_INITIAL_DELAY_SECONDS = 0.2
VOICE_RECONNECT_MAX_DELAY_SECONDS = 10
VOICE_REGION_ROTATION = ("japan", "hongkong", "india", None)
VOICE_ADMIN_ALERT_RATE_LIMIT_SECONDS = 600
VOICE_OPUS_SILENCE_PACKET = b"\xf8\xff\xfe"


async def _voice_keepalive_loop(voice_client):
    while voice_client.is_connected():
        await asyncio.sleep(VOICE_KEEPALIVE_INTERVAL_SECONDS)
        if voice_client.is_connected():
            try:
                voice_client.send_audio_packet(
                    VOICE_OPUS_SILENCE_PACKET,
                    encode=False,
                )
            except (
                discord.DiscordException,
                asyncio.TimeoutError,
                OSError,
                RuntimeError,
            ):
                logging.exception("Voice Opus silence keepalive failed.")


def _start_voice_keepalive(voice_client):
    if (
        runtime.voice_keepalive_client is voice_client
        and runtime.voice_keepalive_task is not None
        and not runtime.voice_keepalive_task.done()
    ):
        return

    previous_task = runtime.voice_keepalive_task
    if previous_task is not None and not previous_task.done():
        previous_task.cancel()
    runtime.voice_keepalive_client = voice_client
    runtime.voice_keepalive_task = asyncio.create_task(
        _voice_keepalive_loop(voice_client)
    )


def update_voice_target_state(channel_id):
    state = runtime.load_state()
    if channel_id is None:
        state.pop("target_voice_channel_id", None)
    else:
        state["target_voice_channel_id"] = int(channel_id)
    runtime.save_state(state)


def update_saved_activity(
    enabled,
    activity_type,
    activity_text,
    activity_started_at=None,
    image_asset=None,
    streaming_url=None,
):
    state = runtime.load_state()
    state["activity_config"] = {
        "enabled": enabled,
        "type": activity_type,
        "text": activity_text,
    }
    if enabled and image_asset:
        state["activity_config"]["image_asset"] = image_asset
    if enabled and streaming_url:
        state["activity_config"]["streaming_url"] = streaming_url
    if enabled and activity_started_at is not None:
        state["activity_started_at"] = int(activity_started_at)
    else:
        state.pop("activity_started_at", None)
    state.pop("bot_activity", None)
    runtime.save_state(state)


def build_presence_activity(
    activity_type,
    activity_text,
    start_timestamp=None,
    image_asset=None,
    streaming_url=None,
):
    if activity_type == "custom":
        return discord.CustomActivity(name=activity_text)

    activity_types = {
        "playing": discord.ActivityType.playing,
        "watching": discord.ActivityType.watching,
        "listening": discord.ActivityType.listening,
        "streaming": discord.ActivityType.streaming,
    }
    try:
        discord_activity_type = activity_types[activity_type]
    except KeyError as error:
        raise ValueError(
            f"Unsupported saved activity type: {activity_type!r}"
        ) from error
    timestamps = (
        {"start": start_timestamp}
        if start_timestamp is not None
        else {}
    )
    assets = {"large_image": image_asset} if image_asset else {}
    activity_options = {
        "type": discord_activity_type,
        "name": activity_text,
        "timestamps": timestamps,
        "assets": assets,
    }
    if activity_type == "streaming":
        parsed_url = urlparse(streaming_url or "")
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise ValueError(
                "Streaming activity requires a valid HTTP or HTTPS URL."
            )
        activity_options["url"] = streaming_url
    return discord.Activity(
        **activity_options,
    )


def user_has_allowed_role(user):
    user_role_ids = {role.id for role in getattr(user, "roles", ())}
    return bool(user_role_ids.intersection(runtime.ALLOWED_ROLE_IDS))


class PaginatedLoreView(discord.ui.View):
    def __init__(self, pages: list[discord.Embed], author_id: int):
        if not pages:
            raise ValueError("Paginated lore must contain at least one page.")
        super().__init__(timeout=180)
        self.pages = pages
        self.author_id = author_id
        self.current_page = 0
        self.update_buttons()

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "❌ Only the person who opened this archive can turn its pages.",
                ephemeral=True,
            )
            return False
        return True

    def update_buttons(self):
        self.prev_button.disabled = self.current_page == 0
        self.page_button.label = (
            f"Page {self.current_page + 1}/{len(self.pages)}"
        )
        self.page_button.disabled = True
        self.next_button.disabled = self.current_page == len(self.pages) - 1

    @discord.ui.button(
        label="◀ Prev",
        style=discord.ButtonStyle.secondary,
        custom_id="lore_prev",
    )
    async def prev_button(self, interaction, button):
        self.current_page = max(0, self.current_page - 1)
        self.update_buttons()
        await interaction.response.edit_message(
            embed=self.pages[self.current_page],
            view=self,
        )

    @discord.ui.button(
        label="Page 1/1",
        style=discord.ButtonStyle.secondary,
        custom_id="lore_page",
        disabled=True,
    )
    async def page_button(self, interaction, button):
        return

    @discord.ui.button(
        label="Next ▶",
        style=discord.ButtonStyle.secondary,
        custom_id="lore_next",
    )
    async def next_button(self, interaction, button):
        self.current_page = min(
            len(self.pages) - 1,
            self.current_page + 1,
        )
        self.update_buttons()
        await interaction.response.edit_message(
            embed=self.pages[self.current_page],
            view=self,
        )


async def send_lore_pages(interaction, pages):
    if len(pages) == 1:
        await interaction.response.send_message(
            embed=pages[0],
            ephemeral=True,
        )
        return

    view = PaginatedLoreView(pages, interaction.user.id)
    await interaction.response.send_message(
        embed=pages[0],
        view=view,
        ephemeral=True,
    )


def configured_whois_emoji(environment_key):
    raw_emoji_id = os.getenv(environment_key, "").strip()
    if not raw_emoji_id:
        return None
    if not raw_emoji_id.isdigit():
        logging.warning("%s must be a numeric custom emoji ID.", environment_key)
        return None
    emoji_id = int(raw_emoji_id)
    return runtime.client.get_emoji(emoji_id) or discord.PartialEmoji(
        name="icon",
        id=emoji_id,
    )


class WhoIsView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        emoji_keys = {
            "whois_sbg": "EMOJI_SBG_ID",
            "whois_red": "EMOJI_RED_ID",
            "whois_sniffer": "EMOJI_SNIFFER_ID",
        }
        for button in self.children:
            environment_key = emoji_keys.get(button.custom_id)
            if environment_key is not None:
                button.emoji = configured_whois_emoji(environment_key)

    @discord.ui.button(
        label="School Bus Graveyard",
        style=discord.ButtonStyle.success,
        custom_id="whois_sbg",
    )
    async def show_sbg(self, interaction, button):
        await send_lore_pages(interaction, whois_pages("sbg"))

    @discord.ui.button(
        label="Red (@lilredbeany)",
        style=discord.ButtonStyle.danger,
        custom_id="whois_red",
    )
    async def show_red(self, interaction, button):
        await send_lore_pages(interaction, whois_pages("red"))

    @discord.ui.button(
        label="SBG Sniffer",
        style=discord.ButtonStyle.primary,
        custom_id="whois_sniffer",
    )
    async def show_sniffer(self, interaction, button):
        await send_lore_pages(interaction, whois_pages("sniffer"))


async def update_whois_panel(cog=None):
    if cog is None and runtime.client is not None:
        cog = (
            runtime.client.get_cog("AdminCog")
            or runtime._compatibility_admin_cog
        )

    raw_channel_id = os.getenv("WHOIS_CHANNEL_ID", "").strip()
    if not raw_channel_id:
        return False
    if not raw_channel_id.isdigit():
        logging.warning("WHOIS_CHANNEL_ID must be a numeric Discord channel ID.")
        return False

    try:
        channel_id = int(raw_channel_id)
        channel = runtime.client.get_channel(channel_id)
        if channel is None:
            channel = await runtime.client.fetch_channel(channel_id)

        if not hasattr(channel, "fetch_message") or not hasattr(channel, "send"):
            raise TypeError(
                "WHOIS_CHANNEL_ID must identify a messageable text channel."
            )

        state = runtime.load_state()
        saved_message_id = state.get("whois_message_id")
        if saved_message_id is not None:
            try:
                message_id = int(saved_message_id)
            except (TypeError, ValueError):
                logging.warning(
                    "Saved whois_message_id is invalid; creating a new panel."
                )
                state.pop("whois_message_id", None)
            else:
                try:
                    message = await channel.fetch_message(message_id)
                except discord.NotFound:
                    state.pop("whois_message_id", None)
                else:
                    view = WhoIsView()
                    if cog is not None:
                        cog.whois_views.append(view)
                    await message.edit(embed=whois_panel_embed(), view=view)
                    return True

        view = WhoIsView()
        if cog is not None:
            cog.whois_views.append(view)
        message = await channel.send(
            embed=whois_panel_embed(),
            view=view,
        )
        state["whois_message_id"] = message.id
        runtime.save_state(state)
        return True
    except (
        discord.DiscordException,
        OSError,
        TypeError,
        ValueError,
    ):
        logging.warning(
            "Could not create or update the whois panel.",
            exc_info=True,
        )
        return False


TEMPLATE_CHOICE_NAMES = {
    "webtoon": "Webtoon announcement",
    "instagram": "Instagram announcement",
    "welcome": "Welcome message",
    "leave": "Leave message",
    "warn": "Warning DM",
    "timeout": "Timeout DM",
    "kick": "Kick DM",
    "ban": "Ban DM",
    "dm": "Official DM",
    "whois_panel": "Who Is panel",
    "whois_sbg": "Who Is SBG",
    "whois_red": "Who Is Red",
    "whois_sniffer": "Who Is SBG Sniffer",
    "whois_cmd_sbg": "/whois Command: School Bus Graveyard",
    "whois_cmd_red": "/whois Command: Red (@lilredbeany)",
    "whois_cmd_sniffer": "/whois Command: SBG Sniffer",
}

TEMPLATE_MODAL_NAMES = {
    "webtoon": "Webtoon",
    "instagram": "Instagram",
    "welcome": "Welcome",
    "leave": "Leave",
    "warn": "Warning DM",
    "timeout": "Timeout DM",
    "kick": "Kick DM",
    "ban": "Ban DM",
    "dm": "Official DM",
    "whois_panel": "Who Is panel",
    "whois_sbg": "SBG lore",
    "whois_red": "Red lore",
    "whois_sniffer": "Sniffer lore",
    "whois_cmd_sbg": "/whois SBG",
    "whois_cmd_red": "/whois Red",
    "whois_cmd_sniffer": "/whois Sniffer",
}

TEMPLATE_CHOICES = [
    app_commands.Choice(name="Webtoon announcement", value="webtoon"),
    app_commands.Choice(name="Instagram announcement", value="instagram"),
    app_commands.Choice(name="Welcome message", value="welcome"),
    app_commands.Choice(name="Leave message", value="leave"),
    app_commands.Choice(name="Warning DM", value="warn"),
    app_commands.Choice(name="Timeout DM", value="timeout"),
    app_commands.Choice(name="Kick DM", value="kick"),
    app_commands.Choice(name="Ban DM", value="ban"),
    app_commands.Choice(name="Official DM", value="dm"),
    app_commands.Choice(name="Who Is panel", value="whois_panel"),
    app_commands.Choice(
        name="Who Is SBG — Page 1: Canvas to Originals",
        value="whois_sbg:1",
    ),
    app_commands.Choice(
        name="Who Is SBG — Page 2: The Main Cast",
        value="whois_sbg:2",
    ),
    app_commands.Choice(
        name="Who Is SBG — Page 3: Merchandise & Print Editions",
        value="whois_sbg:3",
    ),
    app_commands.Choice(
        name="Who Is SBG — Page 4: Adaptations & Official Links",
        value="whois_sbg:4",
    ),
    app_commands.Choice(
        name="Who Is Red — Page 1: Creator Biography",
        value="whois_red:1",
    ),
    app_commands.Choice(
        name="Who Is Red — Page 2: Verified Creator Q&A",
        value="whois_red:2",
    ),
    app_commands.Choice(
        name="Who Is Red — Page 3: 5 Fun Facts",
        value="whois_red:3",
    ),
    app_commands.Choice(
        name="Who Is Red — Page 4: Iconic Quotes & Creator Notes",
        value="whois_red:4",
    ),
    app_commands.Choice(
        name="Who Is SBG Sniffer — Page 1: Origin & Purpose",
        value="whois_sniffer:1",
    ),
    app_commands.Choice(
        name="Who Is SBG Sniffer — Page 2: Capabilities",
        value="whois_sniffer:2",
    ),
    app_commands.Choice(
        name="/whois Command: School Bus Graveyard",
        value="whois_cmd_sbg",
    ),
    app_commands.Choice(
        name="/whois Command: Red (@lilredbeany)",
        value="whois_cmd_red",
    ),
    app_commands.Choice(
        name="/whois Command: SBG Sniffer",
        value="whois_cmd_sniffer",
    ),
]

def split_template_choice(value):
    template_name, separator, raw_page = value.partition(":")
    if not separator:
        return template_name, 1
    if not raw_page.isdigit():
        raise ValueError(f"Invalid template page value: {value}")
    return template_name, int(raw_page)


def user_has_owner_role(user):
    return any(
        role.id in runtime.OWNER_ROLE_IDS
        for role in getattr(user, "roles", ())
    )


def user_has_admin_or_owner_role(user):
    permissions = getattr(user, "guild_permissions", None)
    return user_has_owner_role(user) or bool(
        getattr(permissions, "administrator", False)
    )


def _get_process_memory_mb():
    if os.name == "nt":
        from ctypes import wintypes

        class ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        get_memory_info = psapi.GetProcessMemoryInfo
        get_memory_info.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(ProcessMemoryCounters),
            wintypes.DWORD,
        ]
        get_memory_info.restype = wintypes.BOOL
        if not get_memory_info(
            kernel32.GetCurrentProcess(),
            ctypes.byref(counters),
            counters.cb,
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        return counters.WorkingSetSize / (1024 * 1024)

    try:
        with open("/proc/self/statm", encoding="ascii") as statm:
            resident_pages = int(statm.read().split()[1])
        page_size = os.sysconf("SC_PAGE_SIZE")
        return resident_pages * page_size / (1024 * 1024)
    except (OSError, IndexError, ValueError, AttributeError):
        import resource

        peak_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak_rss / (1024 * 1024 if sys.platform == "darwin" else 1024)


def _format_uptime(seconds):
    total_seconds = max(0, int(seconds))
    days, remainder = divmod(total_seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, seconds = divmod(remainder, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    parts.extend((f"{hours}h", f"{minutes}m", f"{seconds}s"))
    return " ".join(parts)


def _bounded_output(value, limit=1400):
    value = value.replace("```", "'''").strip()
    if len(value) > limit:
        return "…\n" + value[-(limit - 2):]
    return value or "(no output)"


def _update_env_file(path, key, value):
    try:
        with path.open("r", encoding="utf-8", newline="") as env_file:
            contents = env_file.read()
    except FileNotFoundError:
        contents = ""

    newline = "\r\n" if "\r\n" in contents else "\n"
    output_lines = []
    replaced = False
    for line in contents.splitlines(keepends=True):
        line_body = line.rstrip("\r\n")
        if re.match(rf"^\s*(?:export\s+)?{re.escape(key)}\s*=", line_body):
            if not replaced:
                ending = line[len(line_body):]
                output_lines.append(f"{key}={value}{ending}")
                replaced = True
            continue
        output_lines.append(line)

    updated = "".join(output_lines)
    if not replaced:
        if updated and not updated.endswith(("\n", "\r")):
            updated += newline
        updated += f"{key}={value}{newline}"
    with path.open("w", encoding="utf-8", newline="") as env_file:
        env_file.write(updated)


def _component_text_display(message):
    flags = getattr(message, "flags", None)
    if not (getattr(flags, "value", 0) & (1 << 15)):
        return None, None
    layout = discord.ui.LayoutView.from_message(message, timeout=None)
    text_displays = [
        child
        for child in layout.walk_children()
        if isinstance(child, discord.ui.TextDisplay)
    ]
    if not text_displays:
        raise ValueError("This Components V2 message has no editable text block.")
    return layout, text_displays[0]


def get_message_edit_target(message):
    layout, text_display = _component_text_display(message)
    if text_display is not None:
        return "components_v2", text_display.content
    if message.embeds:
        return "embed", message.embeds[0].description or ""
    if message.content is not None:
        return "content", message.content
    raise ValueError("This bot message has no editable text.")


def _announcement_title(text):
    first_line = None
    for line in text.splitlines():
        line = line.strip()
        while line.startswith(">"):
            line = line[1:].lstrip()
        if not line:
            continue

        if first_line is None:
            first_line = line
        heading = re.match(r"^#{1,6}\s+(.+?)\s*#*$", line)
        if heading:
            return heading.group(1).strip("*_`~ ")

    if first_line is None:
        return None
    return re.sub(r"^#{1,6}\s+", "", first_line).strip("*_`~ ")


async def _attached_thread(message):
    thread = getattr(message, "thread", None)
    if thread is not None:
        return thread

    guild = getattr(message, "guild", None)
    if guild is None:
        guild = getattr(getattr(message, "channel", None), "guild", None)
    if guild is None:
        return None
    get_thread = getattr(guild, "get_thread", None)
    if callable(get_thread):
        thread = get_thread(message.id)
        if thread is not None:
            return thread
    fetch_channel = getattr(guild, "fetch_channel", None)
    if callable(fetch_channel):
        return await fetch_channel(message.id)
    return None


async def _rename_attached_thread(message, updated_text):
    title = _announcement_title(updated_text)
    if not title:
        return

    try:
        thread = await _attached_thread(message)
    except discord.HTTPException as error:
        logging.warning(
            "Could not find the discussion thread for message %s: %s",
            message.id,
            error,
        )
        return
    if thread is None or not callable(getattr(thread, "edit", None)):
        return

    prefix = ""
    for candidate in ("💬 Discussion: ", "Discussion: "):
        if getattr(thread, "name", "").startswith(candidate):
            prefix = candidate
            break
    max_title_length = 100 - len(prefix)
    new_name = f"{prefix}{title[:max_title_length].rstrip()}"
    if new_name == getattr(thread, "name", None):
        return

    try:
        await thread.edit(name=new_name)
    except discord.HTTPException as error:
        logging.warning(
            "Could not rename discussion thread %s after editing message %s: %s",
            getattr(thread, "id", "unknown"),
            message.id,
            error,
        )


async def edit_bot_message_text(message, content):
    target_type, _ = get_message_edit_target(message)
    if target_type == "components_v2":
        layout, text_display = _component_text_display(message)
        text_display.content = content

        def gallery_attachment_filenames(components):
            filenames = set()
            for component in components:
                if component.get("type") == 12:
                    for item in component.get("items", ()):
                        media_url = item.get("media", {}).get("url", "")
                        if media_url.startswith("attachment://"):
                            filenames.add(
                                media_url.removeprefix("attachment://")
                            )
                filenames.update(
                    gallery_attachment_filenames(
                        component.get("components", ())
                    )
                )
            return filenames

        attachment_filenames = {
            attachment.filename for attachment in message.attachments
        }
        required_filenames = gallery_attachment_filenames(
            layout.to_components()
        )
        missing_filenames = required_filenames - attachment_filenames
        if missing_filenames:
            raise ValueError(
                "Cannot restore gallery images because these message "
                "attachments are missing: "
                + ", ".join(sorted(missing_filenames))
            )

        rebuilt_files = []
        file_buffers = []
        try:
            for attachment in message.attachments:
                file_buffer = io.BytesIO(await attachment.read())
                file_buffers.append(file_buffer)
                rebuilt_files.append(
                    discord.File(
                        file_buffer,
                        filename=attachment.filename,
                        description=attachment.description,
                        spoiler=attachment.is_spoiler(),
                    )
                )
            edit_options = {"view": layout}
            if rebuilt_files:
                edit_options["attachments"] = rebuilt_files
            await message.edit(**edit_options)
        finally:
            for file in rebuilt_files:
                file.close()
            for file_buffer in file_buffers:
                file_buffer.close()
    elif target_type == "embed":
        embeds = [embed.copy() for embed in message.embeds]
        embeds[0].description = content
        await message.edit(embeds=embeds)
    else:
        await message.edit(content=content)
    await _rename_attached_thread(message, content)


class TemplateEditModal(discord.ui.Modal):
    def __init__(self, cog, template_name, page, current):
        self.cog = cog
        self.template_name = template_name
        self.page = page
        self.fields = {}
        page_suffix = (
            f" • Page {page}"
            if template_name in {"whois_sbg", "whois_red", "whois_sniffer"}
            else ""
        )
        super().__init__(
            title=f"Edit {TEMPLATE_MODAL_NAMES[template_name]}{page_suffix}",
        )

        if template_name in {"webtoon", "instagram"}:
            self._add_input("header", "Header", current["header"], 4000)
            self._add_input(
                "footer",
                "Footer",
                current["footer"],
                4000,
                style=discord.TextStyle.paragraph,
            )
        elif template_name in {"welcome", "leave"}:
            self._add_input(
                "message",
                "Message",
                current["message"],
                2000,
                style=discord.TextStyle.paragraph,
            )
        else:
            description_key = (
                "body" if "body" in current else "description"
            )
            self._add_input("title", "Title", current["title"], 256)
            self._add_input(
                description_key,
                "Body / Description",
                current[description_key],
                4000,
                style=discord.TextStyle.paragraph,
            )
            if template_name in {
                "whois_cmd_sbg",
                "whois_cmd_red",
                "whois_cmd_sniffer",
            }:
                self._add_input(
                    "callout",
                    "Archive callout",
                    current["callout"],
                    1024,
                    style=discord.TextStyle.paragraph,
                )

    def _add_input(
        self,
        key,
        label,
        value,
        max_length,
        style=discord.TextStyle.short,
    ):
        text_input = discord.ui.TextInput(
            label=label,
            default=value,
            required=True,
            max_length=max_length,
            style=style,
            custom_id=key,
        )
        self.fields[key] = text_input
        self.add_item(text_input)

    async def on_submit(self, interaction):
        if not user_has_owner_role(interaction.user):
            await interaction.response.send_message(
                "❌ Only bot owners can edit templates.",
                ephemeral=True,
            )
            return
        try:
            save_template(
                self.template_name,
                self.page,
                **{
                    key: text_input.value
                    for key, text_input in self.fields.items()
                },
            )
            if self.template_name == "whois_panel":
                panel_updated = await self.cog.update_whois_panel()
            else:
                panel_updated = True
        except (OSError, ValueError, KeyError):
            logging.exception(
                "Could not save the %s template.",
                self.template_name,
            )
            await interaction.response.send_message(
                "❌ Could not save that template. Check the bot logs.",
                ephemeral=True,
            )
            return
        status = (
            ""
            if panel_updated
            else " The live panel could not be refreshed; check "
            "WHOIS_CHANNEL_ID and the bot logs."
        )
        await interaction.response.send_message(
            f"✅ Updated the {TEMPLATE_CHOICE_NAMES[self.template_name]} "
            f"template (page {self.page}).{status}",
            ephemeral=True,
        )


class BotMessageEditModal(discord.ui.Modal):
    def __init__(self, message, current_text):
        self.message = message
        super().__init__(title="Edit Bot Message")
        self.new_text = discord.ui.TextInput(
            label="Message text",
            default=current_text,
            required=True,
            max_length=4000,
            style=discord.TextStyle.paragraph,
            custom_id="message_text",
        )
        self.add_item(self.new_text)

    async def on_submit(self, interaction):
        if not user_has_owner_role(interaction.user):
            await interaction.response.send_message(
                "❌ Only bot owners can edit bot messages.",
                ephemeral=True,
            )
            return
        try:
            await edit_bot_message_text(
                self.message,
                self.new_text.value,
            )
        except ValueError as error:
            logging.warning(
                "Could not edit bot message %s: %s",
                self.message.id,
                error,
            )
            await interaction.response.send_message(
                f"⚠️ {error}",
                ephemeral=True,
            )
            return
        except (
            discord.Forbidden,
            discord.HTTPException,
            discord.NotFound,
        ):
            logging.exception(
                "Could not edit bot message %s.",
                self.message.id,
            )
            await interaction.response.send_message(
                "❌ Could not edit that message. Check its type and bot permissions.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            "✅ Edited the bot message.",
            ephemeral=True,
        )


class AdminCog(commands.Cog):
    admin = app_commands.Group(
        name="admin",
        description="SBG Sniffer owner & server maintenance commands",
        default_permissions=discord.Permissions(administrator=True),
    )

    def __init__(self, bot):
        self.bot = bot
        self.persistent_views = []
        self.whois_views = []
        self._application_assets_cache = None
        self._application_assets_cache_at = 0.0
        self._application_assets_lock = asyncio.Lock()
        self.edit_message_context_menu = None

    async def cog_load(self):
        self.register_context_menu()

    def register_context_menu(self):
        if self.edit_message_context_menu is not None:
            return
        self.edit_message_context_menu = app_commands.ContextMenu(
            name="Edit Bot Message",
            callback=self.edit_bot_message_context,
        )
        self.bot.tree.add_command(self.edit_message_context_menu)

    async def _connect_voice_channel(self, channel, guild=None):
        guild = guild or channel.guild
        async with runtime.voice_connection_lock:
            voice_client = guild.voice_client
            if voice_client and voice_client.is_connected():
                if voice_client.channel.id != channel.id:
                    await voice_client.move_to(channel)
            else:
                if voice_client:
                    await voice_client.disconnect(force=True)
                voice_client = await channel.connect(
                    self_deaf=True,
                    reconnect=False,
                )

            _start_voice_keepalive(voice_client)
            return voice_client

    async def _reconnect_voice_channel(self, channel_id):
        delay = VOICE_RECONNECT_INITIAL_DELAY_SECONDS
        consecutive_failures = 0
        current_region = None
        region_initialized = False
        await asyncio.sleep(delay)

        while runtime.target_voice_channel_id == channel_id:
            channel = None
            attempted_connect = False
            try:
                channel = self.bot.get_channel(channel_id)
                if channel is None:
                    channel = await self.bot.fetch_channel(channel_id)
                if not region_initialized:
                    current_region = getattr(
                        getattr(channel, "rtc_region", None),
                        "value",
                        getattr(channel, "rtc_region", None),
                    )
                    region_initialized = True
                attempted_connect = True
                await self._connect_voice_channel(channel)
                logging.info(
                    "👃 *Sniff sniff...* Rejoined voice channel %s.",
                    channel_id,
                )
                return
            except (
                discord.DiscordException,
                asyncio.TimeoutError,
                OSError,
                RuntimeError,
            ):
                logging.exception(
                    "Failed to auto-rejoin voice channel %s; "
                    "retrying in %.1f seconds.",
                    channel_id,
                    delay,
                )
                if attempted_connect:
                    consecutive_failures += 1
                    if consecutive_failures % 3 == 0:
                        self._schedule_voice_admin_alert(
                            "Voice reconnection outage"
                        )
                        try:
                            region_index = VOICE_REGION_ROTATION.index(
                                current_region
                            )
                        except ValueError:
                            region_index = -1
                        next_region = VOICE_REGION_ROTATION[
                            (region_index + 1) % len(VOICE_REGION_ROTATION)
                        ]
                        try:
                            await channel.edit(rtc_region=next_region)
                        except (discord.Forbidden, discord.HTTPException):
                            logging.exception(
                                "Could not rotate the voice region for "
                                "channel %s.",
                                channel_id,
                            )
                        else:
                            current_region = next_region
                        continue
                await asyncio.sleep(delay)
                delay = min(delay * 2, VOICE_RECONNECT_MAX_DELAY_SECONDS)

    def _schedule_voice_admin_alert(self, title):
        now = time.monotonic()
        last_alert = runtime.voice_admin_alert_last_sent_at
        if (
            last_alert is not None
            and now - last_alert < VOICE_ADMIN_ALERT_RATE_LIMIT_SECONDS
        ):
            return

        runtime.voice_admin_alert_last_sent_at = now
        timestamp = datetime.now(ZoneInfo("Asia/Jakarta")).strftime(
            "%Y-%m-%d %H:%M:%S WIB"
        )
        description = (
            f"**Timestamp:** {timestamp}\n\n"
            f"**Recent bot logs:**\n{runtime.read_recent_log_tail()}"
        )
        runtime.voice_admin_alert_task = asyncio.create_task(
            runtime.send_admin_alert(
                self.bot,
                build_admin_alert_card(title, description),
            )
        )

    def _track_voice_channel_occupancy(self, member, before, after):
        target_channel_id = runtime.target_voice_channel_id
        if target_channel_id is None:
            return

        before_channel = before.channel
        after_channel = after.channel
        if (
            after_channel is not None
            and after_channel.id == target_channel_id
        ):
            runtime.voice_channel_was_occupied = True

        if (
            before_channel is None
            or before_channel.id != target_channel_id
            or (
                after_channel is not None
                and after_channel.id == target_channel_id
            )
            or not runtime.voice_channel_was_occupied
        ):
            return

        members = getattr(before_channel, "members", None)
        if members is None:
            return
        if any(
            getattr(channel_member, "id", None) != member.id
            for channel_member in members
        ):
            return

        runtime.voice_channel_was_occupied = False
        self._schedule_voice_admin_alert("Voice channel reset")

    async def cog_unload(self):
        for view in (*self.persistent_views, *self.whois_views):
            view.stop()
        self.persistent_views.clear()
        self.whois_views.clear()
        if self.edit_message_context_menu is not None:
            self.bot.tree.remove_command(
                self.edit_message_context_menu.name,
                type=discord.AppCommandType.message,
            )

    @app_commands.command(
        name="ping",
        description="Check Discord Gateway and API response latency.",
    )
    async def ping(self, interaction: discord.Interaction):
        bot_user = self.bot.user
        if bot_user is None:
            await interaction.response.send_message(
                "⚠️ The bot profile is not available right now.",
                ephemeral=True,
            )
            return

        gateway_latency = getattr(self.bot, "latency", float("nan"))
        gateway_value = (
            f"{round(gateway_latency * 1000)} ms"
            if math.isfinite(gateway_latency)
            else "Unavailable"
        )
        api_value = "Unavailable"
        try:
            started_at = time.perf_counter()
            await self.bot.http.request(Route("GET", "/gateway"))
            api_value = f"{round((time.perf_counter() - started_at) * 1000)} ms"
        except (
            aiohttp.ClientError,
            asyncio.TimeoutError,
            discord.HTTPException,
            OSError,
        ):
            logging.warning("Discord API latency check failed.", exc_info=True)

        await interaction.response.send_message(
            view=build_ping_card(
                gateway_value,
                api_value,
                bot_user.display_avatar.url,
            ),
            ephemeral=True,
        )

    @admin.command(
        name="status",
        description="Show live bot health and saved tracking state.",
    )
    async def status(self, interaction: discord.Interaction):
        if not user_has_admin_or_owner_role(interaction.user):
            await interaction.response.send_message(
                "❌ Only server administrators and bot owners can view status.",
                ephemeral=True,
            )
            return

        uptime = _format_uptime(
            time.monotonic() - getattr(runtime, "BOT_STARTED_AT", time.monotonic())
        )
        try:
            memory_mb = _get_process_memory_mb()
            memory_value = f"{memory_mb:.1f} MB"
        except (OSError, ValueError) as error:
            logging.warning("Could not read process memory usage: %s", error)
            memory_value = "Unavailable"

        gateway_latency = getattr(self.bot, "latency", float("nan"))
        gateway_value = (
            f"{round(gateway_latency * 1000)} ms"
            if math.isfinite(gateway_latency)
            else "Unavailable"
        )

        voice_clients = getattr(self.bot, "voice_clients", ())
        connected_client = next(
            (
                voice_client
                for voice_client in voice_clients
                if voice_client.is_connected()
            ),
            None,
        )
        connected_channel = (
            getattr(connected_client, "channel", None)
            if connected_client is not None
            else None
        )
        connected_channel_id = getattr(connected_channel, "id", None)
        target_channel_id = runtime.target_voice_channel_id
        target_label = (
            f"<#{target_channel_id}>" if target_channel_id else "Not set"
        )
        connected_label = (
            f"<#{connected_channel_id}>"
            if connected_channel_id
            else "Disconnected"
        )
        if target_channel_id is None and connected_channel_id is None:
            voice_match = "No voice connection configured"
        else:
            voice_match = (
                "Match"
                if target_channel_id == connected_channel_id
                else "Mismatch"
            )

        try:
            state = runtime.load_state()
            if not isinstance(state, dict):
                raise ValueError("state.json is not a JSON object")
            last_episode = (
                state.get("last_episode")
                or state.get("last_webtoon_id")
                or "Unknown"
            )
            last_shortcode = state.get("last_ig_shortcode") or "Unknown"
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            logging.warning("Could not read the saved tracking state.", exc_info=True)
            last_episode = "Unavailable"
            last_shortcode = "Unavailable"

        embed = discord.Embed(
            title="🩺 SBG Sniffer Status",
            color=discord.Color(0xD92B2B),
        )
        embed.add_field(name="Uptime", value=uptime, inline=True)
        embed.add_field(name="Process memory", value=memory_value, inline=True)
        embed.add_field(name="Gateway latency", value=gateway_value, inline=True)
        embed.add_field(
            name="Voice",
            value=(
                f"Target: {target_label}\n"
                f"Connected: {connected_label}\n"
                f"Status: {voice_match}"
            ),
            inline=False,
        )
        embed.add_field(
            name="Last WEBTOON episode",
            value=str(last_episode)[:100],
            inline=True,
        )
        embed.add_field(
            name="Last Instagram shortcode",
            value=str(last_shortcode)[:100],
            inline=True,
        )
        embed.add_field(
            name="Instagram session",
            value=(
                "Configured"
                if os.getenv("IG_SESSIONID", "").strip()
                else "Not configured"
            ),
            inline=True,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @admin.command(
        name="set_ig_session",
        description="Rotate the Instagram session cookie used by the tracker.",
    )
    @app_commands.describe(
        session_id="Instagram sessionid cookie value (URL-encoded values are accepted).",
    )
    async def set_ig_session(
        self,
        interaction: discord.Interaction,
        session_id: str,
    ):
        if not user_has_owner_role(interaction.user):
            await interaction.response.send_message(
                "❌ Only bot owners can rotate the Instagram session.",
                ephemeral=True,
            )
            return

        normalized_session_id = unquote(session_id).strip()
        if not normalized_session_id or any(
            not character.isprintable()
            or character.isspace()
            or character == ";"
            for character in normalized_session_id
        ):
            await interaction.response.send_message(
                "❌ Provide a valid Instagram session cookie value.",
                ephemeral=True,
            )
            return

        env_path = runtime.PROJECT_ROOT / ".env"
        try:
            _update_env_file(
                env_path,
                "IG_SESSIONID",
                normalized_session_id,
            )
        except (OSError, UnicodeError):
            logging.exception("Could not update IG_SESSIONID in the .env file.")
            await interaction.response.send_message(
                "❌ Could not save the Instagram session. Check the bot logs.",
                ephemeral=True,
            )
            return

        os.environ["IG_SESSIONID"] = normalized_session_id
        await interaction.response.send_message(
            "✅ Instagram session updated. The new session is active immediately.",
            ephemeral=True,
        )

    @admin.command(
        name="pull_update",
        description="Fast-forward from origin/main and restart if updated.",
    )
    async def pull_update(self, interaction: discord.Interaction):
        if not user_has_owner_role(interaction.user):
            await interaction.response.send_message(
                "❌ Only bot owners can pull code updates.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        async def run_git(*arguments):
            process = await asyncio.create_subprocess_exec(
                "git",
                *arguments,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=runtime.PROJECT_ROOT,
            )
            stdout, stderr = await process.communicate()
            output = (
                stdout.decode("utf-8", errors="replace")
                + stderr.decode("utf-8", errors="replace")
            ).strip()
            return process.returncode, output

        try:
            before_code, before_output = await run_git("rev-parse", "HEAD")
            if before_code != 0:
                await interaction.edit_original_response(
                    content=(
                        "❌ Could not determine the current Git revision:\n"
                        f"```text\n{_bounded_output(before_output)}\n```"
                    )
                )
                return

            pull_code, pull_output = await run_git(
                "pull",
                "--ff-only",
                "origin",
                "main",
            )
            if pull_code != 0:
                await interaction.edit_original_response(
                    content=(
                        f"❌ `git pull --ff-only origin main` failed "
                        f"(exit code {pull_code}):\n"
                        f"```text\n{_bounded_output(pull_output)}\n```"
                    )
                )
                return

            after_code, after_output = await run_git("rev-parse", "HEAD")
            if after_code != 0:
                await interaction.edit_original_response(
                    content=(
                        "⚠️ Git pull completed, but the updated revision "
                        "could not be verified; the bot was not restarted.\n"
                        f"```text\n{_bounded_output(pull_output)}\n"
                        f"{_bounded_output(after_output, 400)}\n```"
                    )
                )
                return
        except OSError as error:
            logging.exception("Could not run the Git update command.")
            await interaction.edit_original_response(
                content=f"❌ Could not run Git: {error}"
            )
            return

        updated = before_output.strip() != after_output.strip()
        logging.getLogger("bot.maintenance").info(
            "Git update check completed; updated=%s.",
            updated,
        )
        result = (
            "✅ Updates pulled; restarting the bot now."
            if updated
            else "✅ Already up to date; no restart is needed."
        )
        await interaction.edit_original_response(
            content=(
                f"{result}\n"
                "```text\n"
                f"{_bounded_output(pull_output)}\n"
                "```"
            )
        )
        if updated:
            await self._restart_process(interaction)

    @admin.command(
        name="set_channel",
        description="Update a bot channel setting without restarting.",
    )
    @app_commands.choices(
        target=[
            app_commands.Choice(name="WEBTOON Updates", value="webtoon"),
            app_commands.Choice(name="Instagram Updates", value="instagram"),
            app_commands.Choice(name="Welcome / Leave", value="welcome"),
            app_commands.Choice(
                name="Lore (#about-sbg)",
                value="lore",
            ),
        ]
    )
    @app_commands.describe(
        target="Which bot channel to update.",
        channel="The text channel to use.",
    )
    async def set_channel(
        self,
        interaction: discord.Interaction,
        target: app_commands.Choice[str],
        channel: discord.TextChannel,
    ):
        if not user_has_owner_role(interaction.user):
            await interaction.response.send_message(
                "❌ Only bot owners can change bot channels.",
                ephemeral=True,
            )
            return

        channel_settings = {
            "webtoon": ("CHANNEL_WEBTOON_ID", "WEBTOON Updates"),
            "instagram": ("CHANNEL_IG_ID", "Instagram Updates"),
            "welcome": ("WELCOME_CHANNEL_ID", "Welcome / Leave"),
            "lore": ("WHOIS_CHANNEL_ID", "Lore"),
        }
        setting = channel_settings.get(target.value)
        if setting is None:
            await interaction.response.send_message(
                "❌ That channel setting is not supported.",
                ephemeral=True,
            )
            return

        key, label = setting
        channel_id = str(channel.id)
        await interaction.response.defer(ephemeral=True)
        try:
            _update_env_file(runtime.PROJECT_ROOT / ".env", key, channel_id)
        except (OSError, UnicodeError):
            logging.exception("Could not update %s in the .env file.", key)
            await interaction.followup.send(
                "❌ Could not save the channel setting. Check the bot logs.",
                ephemeral=True,
            )
            return

        os.environ[key] = channel_id
        if target.value == "welcome":
            runtime.WELCOME_CHANNEL_ID = channel_id
        if target.value == "lore":
            if await self.update_whois_panel():
                await interaction.followup.send(
                    f"✅ {label} channel updated to {channel.mention}.",
                    ephemeral=True,
                )
            else:
                await interaction.followup.send(
                    f"⚠️ {label} channel saved as {channel.mention}, but the "
                    "lore panel could not be refreshed. Check the bot logs.",
                    ephemeral=True,
                )
            return

        await interaction.followup.send(
            f"✅ {label} channel updated to {channel.mention}.",
            ephemeral=True,
        )

    @admin.command(
        name="set_ping_role",
        description="Set or clear an update announcement ping role.",
    )
    @app_commands.choices(
        target=[
            app_commands.Choice(
                name="WEBTOON Ping Role",
                value="webtoon",
            ),
            app_commands.Choice(
                name="Instagram Ping Role",
                value="instagram",
            ),
        ]
    )
    @app_commands.describe(
        target="Which update feed should mention the role.",
        role="Choose a role or leave blank to clear the ping.",
    )
    async def set_ping_role(
        self,
        interaction: discord.Interaction,
        target: app_commands.Choice[str],
        role: Optional[discord.Role] = None,
    ):
        if not user_has_owner_role(interaction.user):
            await interaction.response.send_message(
                "❌ Only bot owners can change update ping roles.",
                ephemeral=True,
            )
            return

        role_settings = {
            "webtoon": ("ROLE_WEBTOON_ID", "WEBTOON"),
            "instagram": ("ROLE_IG_ID", "Instagram"),
        }
        setting = role_settings.get(target.value)
        if setting is None:
            await interaction.response.send_message(
                "❌ That ping role setting is not supported.",
                ephemeral=True,
            )
            return

        key, label = setting
        role_id = str(role.id) if role is not None else ""
        await interaction.response.defer(ephemeral=True)
        try:
            _update_env_file(runtime.PROJECT_ROOT / ".env", key, role_id)
        except (OSError, UnicodeError):
            logging.exception("Could not update %s in the .env file.", key)
            await interaction.followup.send(
                "❌ Could not save the ping role setting. Check the bot logs.",
                ephemeral=True,
            )
            return

        os.environ[key] = role_id
        response = (
            f"✅ {label} ping role set to **{role.name}**."
            if role is not None
            else f"✅ {label} ping role cleared."
        )
        await interaction.followup.send(response, ephemeral=True)

    @admin.command(
        name="logs",
        description="Show recent bot warnings, errors, and maintenance events.",
    )
    @app_commands.describe(
        lines="Number of recent log lines to display (10–50).",
    )
    async def logs(
        self,
        interaction: discord.Interaction,
        lines: int = 25,
    ):
        if not user_has_owner_role(interaction.user):
            await interaction.response.send_message(
                "❌ Only bot owners can view the bot logs.",
                ephemeral=True,
            )
            return

        line_count = max(10, min(50, lines))
        log_path = runtime.DATA_DIR / "bot.log"
        try:
            log_lines = log_path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            log_lines = ["No bot.log file exists yet."]
        except (OSError, UnicodeError):
            logging.exception("Could not read the bot log file.")
            await interaction.response.send_message(
                "❌ Could not read the bot log file. Check the server filesystem.",
                ephemeral=True,
            )
            return

        content = "\n".join(log_lines[-line_count:]).replace("```", "'''")
        if len(content) > 1900:
            content = "…\n" + content[-1898:]
        await interaction.response.send_message(
            f"```text\n{content or '(no log entries)'}\n```",
            ephemeral=True,
        )

    @admin.command(
        name="backup",
        description="Download a private ZIP backup of the bot's JSON data.",
    )
    async def backup(self, interaction: discord.Interaction):
        if not user_has_owner_role(interaction.user):
            await interaction.response.send_message(
                "❌ Only bot owners can create data backups.",
                ephemeral=True,
            )
            return

        json_files = sorted(
            path
            for path in runtime.DATA_DIR.glob("*.json")
            if path.is_file()
        )
        if not json_files:
            await interaction.response.send_message(
                "⚠️ There are no JSON data files to back up.",
                ephemeral=True,
            )
            return

        archive_buffer = io.BytesIO()
        try:
            with zipfile.ZipFile(
                archive_buffer,
                mode="w",
                compression=zipfile.ZIP_DEFLATED,
            ) as archive:
                for path in json_files:
                    archive.write(path, arcname=path.name)
        except OSError:
            logging.exception("Could not create the JSON data backup.")
            await interaction.response.send_message(
                "❌ Could not create the data backup. Check the bot logs.",
                ephemeral=True,
            )
            return

        archive_buffer.seek(0)
        filename = (
            f"sbg-sniffer-backup-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}"
            ".zip"
        )
        await interaction.response.send_message(
            content="📦 Your private SBG Sniffer JSON data backup is ready.",
            file=discord.File(archive_buffer, filename=filename),
            ephemeral=True,
        )

    async def _restart_process(self, interaction):
        runtime.RESTART_NOTIFY_PATH.write_text(
            json.dumps(
                {
                    "user_id": interaction.user.id,
                    "application_id": interaction.application_id,
                    "interaction_token": interaction.token,
                }
            ),
            encoding="utf-8",
        )
        await self.bot.close()
        os.execv(sys.executable, [sys.executable] + sys.argv)

    @admin.command(name="restart", description="Hot-reload the bot modules.")
    @app_commands.default_permissions(administrator=True)
    async def restart(self, interaction: discord.Interaction):
        if not user_has_owner_role(interaction.user):
            await interaction.response.send_message(
                "\u274c You don't have permission to run this command.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        state_names = (
            "startup_was_instant_restart", "voice_restore_task",
            "voice_watchdog_task",
            "voice_connection_lock", "voice_keepalive_task",
            "voice_keepalive_client", "voice_reconnect_task",
            "heartbeat_task", "voice_channel_was_occupied",
            "voice_admin_alert_last_sent_at", "voice_admin_alert_task",
            "LOG_CHANNEL_ID",
            "target_voice_channel_id", "ACTIVE_SCRIPT_RUNS",
            "WELCOME_BACKGROUND", "WELCOME_BANNER_DATA", "WELCOME_BANNER_PATH",
            "WELCOME_CHANNEL_ID", "OWNER_ROLE_IDS", "ALLOWED_ROLE_IDS",
            "commands_synced", "whois_view_registered", "run_checks_thread_lock",
            "warnings_lock", "unban_ban_cache", "unban_ban_cache_lock",
            "WELCOME_BACKGROUND_LOCK",
        )
        preserved_state = {name: getattr(runtime, name) for name in state_names}
        try:
            runtime.load_dotenv(override=True)
            for extension in runtime.COG_EXTENSIONS:
                await self.bot.reload_extension(extension)

            refreshed_runtime = importlib.import_module("cogs.sniffer_cog")
            for name, value in preserved_state.items():
                setattr(refreshed_runtime, name, value)
            refreshed_runtime.bot = self.bot
            refreshed_runtime.client = self.bot
            refreshed_runtime.tree = self.bot.tree
            refreshed_runtime.intents = self.bot.intents

            admin_cog = self.bot.get_cog("AdminCog")
            if admin_cog is None:
                raise RuntimeError("The AdminCog extension did not reload.")
            admin_module = importlib.import_module("cogs.admin_cog")
            view = admin_module.WhoIsView()
            self.bot.add_view(view)
            admin_cog.register_persistent_view(view)
            refreshed_runtime.whois_view_registered = True
            await admin_cog.update_whois_panel()
            await self.bot.tree.sync()
            refreshed_runtime.commands_synced = True
        except (commands.ExtensionError, discord.HTTPException, RuntimeError):
            logging.exception("Could not hot-reload the bot extensions.")
            await interaction.edit_original_response(
                content="\u274c Hot reload failed. Check the bot logs."
            )
            return

        await interaction.edit_original_response(
            content=(
                "\U0001f443 *Sniffed!* Hot reload complete\u2014same connection, "
                "same nose, no missed trail. The activity shift stayed "
                "covered! \U0001f7e2"
            )
        )

    @admin.command(name="hard_restart", description="Fully restart the bot process.")
    @app_commands.default_permissions(administrator=True)
    async def hard_restart(self, interaction: discord.Interaction):
        if not user_has_owner_role(interaction.user):
            await interaction.response.send_message(
                "\u274c You don't have permission to run this command.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            "\U0001f504 Restarting bot...",
            ephemeral=True,
        )
        await self._restart_process(interaction)

    async def edit_bot_message_context(
        self,
        interaction: discord.Interaction,
        message: discord.Message,
    ):
        if not user_has_owner_role(interaction.user):
            await interaction.response.send_message(
                "\u274c Only bot owners can edit bot messages.",
                ephemeral=True,
            )
            return
        if self.bot.user is None or message.author.id != self.bot.user.id:
            await interaction.response.send_message(
                "\u274c You can only edit messages sent by this bot.",
                ephemeral=True,
            )
            return
        try:
            _, current_text = get_message_edit_target(message)
            if len(current_text) > 4000:
                raise ValueError(
                    "The current text is too long to pre-fill a modal."
                )
        except ValueError as error:
            await interaction.response.send_message(
                f"\u26a0\ufe0f {error}",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            BotMessageEditModal(message, current_text)
        )

    async def get_application_assets(self):
        now = time.monotonic()
        if (
            self._application_assets_cache is not None
            and now - self._application_assets_cache_at
            < runtime.APPLICATION_ASSET_CACHE_TTL_SECONDS
        ):
            return list(self._application_assets_cache)

        async with self._application_assets_lock:
            now = time.monotonic()
            if (
                self._application_assets_cache is not None
                and now - self._application_assets_cache_at
                < runtime.APPLICATION_ASSET_CACHE_TTL_SECONDS
            ):
                return list(self._application_assets_cache)

            http = self.bot.http
            application_id = getattr(self.bot, "application_id", None)
            token = getattr(http, "token", None) or os.getenv(
                "DISCORD_BOT_TOKEN",
                "",
            )
            session = getattr(http, "_HTTPClient__session", None)
            asset_names = []
            if application_id and token and session is not None:
                token = token.removeprefix("Bot ")
                url = (
                    f"https://discord.com/api/v10/oauth2/applications/"
                    f"{application_id}/assets"
                )
                try:
                    async with session.get(
                        url,
                        headers={"Authorization": f"Bot {token}"},
                    ) as response:
                        response.raise_for_status()
                        payload = await response.json()
                    if isinstance(payload, list):
                        asset_names = [
                            item["name"]
                            for item in payload
                            if isinstance(item, dict)
                            and isinstance(item.get("name"), str)
                            and item["name"]
                        ]
                except (
                    aiohttp.ClientError,
                    asyncio.TimeoutError,
                    OSError,
                    RuntimeError,
                    ValueError,
                    TypeError,
                ):
                    logging.warning(
                        "Could not fetch Discord application assets for "
                        "activity autocomplete.",
                        exc_info=True,
                    )

            self._application_assets_cache = asset_names
            self._application_assets_cache_at = time.monotonic()
            return list(asset_names)

    def register_persistent_view(self, view):
        self.persistent_views.append(view)

    async def update_whois_panel(self):
        return await update_whois_panel(self)

    @admin.command(
        name="edit_template",
        description="Edit a saved announcement, event, DM, or Who Is template.",
    )
    @app_commands.choices(template=TEMPLATE_CHOICES)
    @app_commands.describe(
        template="The template to edit.",
    )
    async def edit_template(
        self,
        interaction: discord.Interaction,
        template: app_commands.Choice[str],
    ):
        if not user_has_owner_role(interaction.user):
            await interaction.response.send_message(
                "❌ Only bot owners can edit templates.",
                ephemeral=True,
            )
            return
        try:
            template_name, page = split_template_choice(template.value)
            current = get_template(template_name, page)
            modal = TemplateEditModal(
                self,
                template_name,
                page,
                current,
            )
        except (KeyError, ValueError):
            await interaction.response.send_message(
                f"⚠️ The selected template option is invalid: {template.name}.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(modal)

    @admin.command(
        name="reset_template",
        description="Restore a saved template to its original text.",
    )
    @app_commands.choices(template=TEMPLATE_CHOICES)
    @app_commands.describe(
        template="The template to restore.",
    )
    async def reset_template(
        self,
        interaction: discord.Interaction,
        template: app_commands.Choice[str],
    ):
        if not user_has_owner_role(interaction.user):
            await interaction.response.send_message(
                "❌ Only bot owners can reset templates.",
                ephemeral=True,
            )
            return
        try:
            template_name, page = split_template_choice(template.value)
            reset_saved_template(template_name, page)
            if template_name == "whois_panel":
                panel_updated = await self.update_whois_panel()
            else:
                panel_updated = True
        except (OSError, ValueError, KeyError):
            logging.exception(
                "Could not reset the %s template.",
                template.value,
            )
            await interaction.response.send_message(
                "❌ Could not reset that template. Check the bot logs.",
                ephemeral=True,
            )
            return
        status = (
            ""
            if panel_updated
            else " The live panel could not be refreshed; check "
            "WHOIS_CHANNEL_ID and the bot logs."
        )
        await interaction.response.send_message(
            f"✅ Restored the {TEMPLATE_CHOICE_NAMES[template_name]} "
            f"template (page {page}) to its default.{status}",
            ephemeral=True,
        )

    @admin.command(
        name="set_banner",
        description=(
            "Set/reset welcome banner; max 8 MB and 1080×576 px "
            "(.gif, .png, .jpg, .jpeg)."
        ),
    )
    @app_commands.describe(
        image=(
            "Recommended 800×300–960×360 px (8:3); max 1080×576 px / "
            "8 MB; .gif, .png, .jpg, .jpeg."
        ),
        reset="Clear the saved banner and restore the WELCOME_BANNER_PATH setting.",
    )
    async def set_banner(
        self,
        interaction: discord.Interaction,
        image: Optional[discord.Attachment] = None,
        reset: bool = False,
    ):
        if not user_has_owner_role(interaction.user):
            await interaction.response.send_message(
                "❌ Only bot owners can change the welcome banner.",
                ephemeral=True,
            )
            return
        if reset and image is not None:
            await interaction.response.send_message(
                "❌ Choose either an image upload or reset=True, not both.",
                ephemeral=True,
            )
            return
        if not reset and image is None:
            await interaction.response.send_message(
                "❌ Attach a banner image or set reset=True.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        if reset:
            try:
                save_welcome_banner_path(None)
            except (OSError, ValueError):
                logging.exception("Could not reset the custom welcome banner.")
                await interaction.followup.send(
                    "❌ Could not reset the welcome banner. Check the bot logs.",
                    ephemeral=True,
                )
                return

            runtime.update_welcome_banner_path(
                os.getenv("WELCOME_BANNER_PATH", "").strip()
            )
            await interaction.followup.send(
                "✅ Custom welcome banner cleared; the configured "
                "WELCOME_BANNER_PATH will be used.",
                ephemeral=True,
            )
            return

        filename = image.filename
        extension = Path(filename).suffix.lower()
        attachment_size = image.size
        width = getattr(image, "width", None)
        height = getattr(image, "height", None)
        if extension not in runtime.WELCOME_BANNER_EXTENSIONS:
            await interaction.followup.send(
                welcome_banner_guardrail_message(
                    f"Unsupported image extension {extension or '(none)'}.",
                    attachment_size,
                    width,
                    height,
                ),
                ephemeral=True,
            )
            return
        if attachment_size > runtime.MAX_WELCOME_BANNER_BYTES:
            await interaction.followup.send(
                welcome_banner_guardrail_message(
                    "The image exceeds the 8 MB file-size limit.",
                    attachment_size,
                    width,
                    height,
                ),
                ephemeral=True,
            )
            return
        if (
            isinstance(width, int)
            and isinstance(height, int)
            and (
                width > runtime.MAX_WELCOME_BANNER_WIDTH
                or height > runtime.MAX_WELCOME_BANNER_HEIGHT
            )
        ):
            await interaction.followup.send(
                welcome_banner_guardrail_message(
                    "The image exceeds the maximum resolution.",
                    attachment_size,
                    width,
                    height,
                ),
                ephemeral=True,
            )
            return

        try:
            image_data = await image.read()
        except (discord.HTTPException, OSError):
            logging.exception("Could not read the uploaded welcome banner.")
            await interaction.followup.send(
                "❌ Could not read that image attachment.",
                ephemeral=True,
            )
            return

        actual_size = len(image_data)
        try:
            actual_width, actual_height = inspect_uploaded_welcome_banner(
                filename,
                image_data,
            )
        except ValueError as error:
            await interaction.followup.send(
                welcome_banner_guardrail_message(
                    str(error),
                    actual_size,
                    width,
                    height,
                ),
                ephemeral=True,
            )
            return

        if actual_size > runtime.MAX_WELCOME_BANNER_BYTES:
            await interaction.followup.send(
                welcome_banner_guardrail_message(
                    "The image exceeds the 8 MB file-size limit.",
                    actual_size,
                    actual_width,
                    actual_height,
                ),
                ephemeral=True,
            )
            return
        if (
            actual_width > runtime.MAX_WELCOME_BANNER_WIDTH
            or actual_height > runtime.MAX_WELCOME_BANNER_HEIGHT
        ):
            await interaction.followup.send(
                welcome_banner_guardrail_message(
                    "The image exceeds the maximum resolution.",
                    actual_size,
                    actual_width,
                    actual_height,
                ),
                ephemeral=True,
            )
            return

        ratio_deviation = abs(
            (actual_width / actual_height) / (8 / 3) - 1
        )
        has_recommendation_warning = (
            actual_width < 600
            or actual_height < 225
            or ratio_deviation > 0.05
        )
        relative_path = (
            Path("assets")
            / f"custom_welcome_banner{extension}"
        ).as_posix()
        banner_path = runtime.PROJECT_ROOT / relative_path
        temporary_path = banner_path.with_suffix(
            banner_path.suffix + ".tmp"
        )
        try:
            banner_path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path.write_bytes(image_data)
            os.replace(temporary_path, banner_path)
            save_welcome_banner_path(relative_path)
        except (OSError, ValueError):
            logging.exception("Could not save the custom welcome banner.")
            await interaction.followup.send(
                "❌ Could not save that banner. Check the bot logs.",
                ephemeral=True,
            )
            return
        finally:
            if temporary_path.exists():
                try:
                    temporary_path.unlink()
                except OSError:
                    logging.warning(
                        "Could not remove temporary banner file %s.",
                        temporary_path,
                        exc_info=True,
                    )

        runtime.update_welcome_banner_path(relative_path)
        warning = (
            "\n⚠️ For crisp avatar alignment, we recommend "
            "800×300–960×360 px (8:3)."
            if has_recommendation_warning
            else ""
        )
        await interaction.followup.send(
            f"✅ Welcome banner updated ({actual_width}×{actual_height} px, "
            f"{actual_size / (1024 * 1024):.2f} MB).{warning}",
            ephemeral=True,
        )

    @commands.command(name="edit")
    async def edit_replied_bot_message(self, ctx, *, new_text: str):
        if not user_has_owner_role(ctx.author):
            await ctx.reply(
                "❌ Only bot owners can edit bot messages.",
                delete_after=10,
            )
            return
        try:
            reference = ctx.message.reference
            target = getattr(reference, "resolved", None)
            if target is None and reference is not None:
                target_id = getattr(reference, "message_id", None)
                if target_id is not None:
                    target = await ctx.channel.fetch_message(target_id)
            if target is None:
                await ctx.reply(
                    "⚠️ Reply to a bot message with `!edit <new text>`.",
                    delete_after=10,
                )
                return
            bot_user = self.bot.user
            if (
                bot_user is None
                or getattr(getattr(target, "author", None), "id", None)
                != bot_user.id
            ):
                await ctx.reply(
                    "❌ You can only edit messages sent by this bot.",
                    delete_after=10,
                )
                return
            await edit_bot_message_text(target, new_text)
        except ValueError as error:
            logging.warning(
                "Could not edit owner message in channel %s: %s",
                getattr(ctx.channel, "id", "unknown"),
                error,
            )
            await ctx.reply(
                f"⚠️ {error}",
                delete_after=10,
            )
        except (
            discord.Forbidden,
            discord.HTTPException,
            discord.NotFound,
        ):
            logging.exception(
                "Could not process owner message edit in channel %s.",
                getattr(ctx.channel, "id", "unknown"),
            )
            await ctx.reply(
                "❌ Could not edit that message. Check its type and bot permissions.",
                delete_after=10,
            )
        finally:
            try:
                await ctx.message.delete()
            except discord.NotFound:
                pass
            except discord.Forbidden:
                logging.warning(
                    "Could not delete the owner's !edit command message."
                )

    @admin.command(
        name="run",
        description="Run an owner-approved script or update check.",
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.choices(
        mode=[
            app_commands.Choice(
                name="WEBTOON — Latest Episode (Test)",
                value="webtoon_latest",
            ),
            app_commands.Choice(
                name="WEBTOON — Sync New Episodes",
                value="webtoon_sync",
            ),
            app_commands.Choice(
                name="Instagram — Latest Post (Test)",
                value="instagram_latest",
            ),
            app_commands.Choice(
                name="Instagram — Sync New Posts",
                value="instagram_sync",
            ),
        ]
    )
    @app_commands.describe(
        start_from="Optional inclusive WEBTOON episode number for syncing.",
    )
    async def run(self,
        interaction: discord.Interaction,
        mode: app_commands.Choice[str],
        start_from: Optional[int] = None,
    ):
        if not any(
            role.id in runtime.OWNER_ROLE_IDS
            for role in getattr(interaction.user, "roles", [])
        ):
            await interaction.response.send_message(
                "❌ *Sniff sniff...* Only owner roles can run scripts!",
                ephemeral=True,
            )
            return

        modes = {
            "webtoon_latest": ("arsip_webtoon", ["--latest"]),
            "webtoon_sync": ("arsip_webtoon", []),
            "instagram_latest": ("arsip_ig", ["--latest"]),
            "instagram_sync": ("arsip_ig", []),
        }
        mode_config = modes.get(mode.value)
        if mode_config is None:
            await interaction.response.send_message(
                "❌ That run mode is not approved.",
                ephemeral=True,
            )
            return

        script_key, script_args = mode_config
        if start_from is not None and script_key != "arsip_webtoon":
            await interaction.response.send_message(
                "❌ start_from is only available for WEBTOON modes.",
                ephemeral=True,
            )
            return

        if start_from is not None and start_from < 1:
            await interaction.response.send_message(
                "❌ start_from must be a positive episode number.",
                ephemeral=True,
            )
            return

        if start_from is not None:
            script_args.extend(["--start-from", str(start_from)])

        await interaction.response.defer(ephemeral=True)
        if script_key in runtime.ACTIVE_SCRIPT_RUNS:
            await interaction.followup.send(
                "⚠️ *Sniff sniff...* That script is already running!",
                ephemeral=True,
            )
            return

        runtime.ACTIVE_SCRIPT_RUNS.add(script_key)
        try:
            script_filename = runtime.RUN_SCRIPT_FILES[script_key]
            try:
                process = await asyncio.create_subprocess_exec(
                    sys.executable,
                    script_filename,
                    *script_args,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=runtime.PROJECT_ROOT,
                )
                stdout, stderr = await process.communicate()
            except OSError as error:
                logging.exception("Could not start %s.", script_filename)
                await interaction.edit_original_response(
                    content=f"❌ Could not start **{script_filename}**: {error}"
                )
                return

            output_lines = (
                stdout.decode("utf-8", errors="replace")
                + "\n"
                + stderr.decode("utf-8", errors="replace")
            ).splitlines()
            tail_output = "\n".join(output_lines[-15:]) or "(no output)"
            tail_output = tail_output.replace("```", "'''")
            if len(tail_output) > 1700:
                tail_output = "…\n" + tail_output[-1698:]

            await interaction.edit_original_response(
                content=(
                    f"👃 *Sniffed!* **{script_filename}** finished "
                    f"(exit code {process.returncode}):\n"
                    f"```text\n{tail_output}\n```"
                )
            )
        finally:
            runtime.ACTIVE_SCRIPT_RUNS.discard(script_key)

    @admin.command(
        name="activity",
        description="Turn the bot activity off or set its game status.",
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        mode="Turn the activity off or set a game status.",
        custom_text="Optional custom activity text.",
        activity_type="How the activity should be displayed.",
        image_asset="Optional large image asset key.",
        streaming_url="Required URL when the activity type is Streaming.",
    )
    @app_commands.choices(
        mode=[
            app_commands.Choice(name="Off", value="off"),
            app_commands.Choice(name="Default", value="default"),
        ],
        activity_type=[
            app_commands.Choice(
                name="Custom (No Prefix)",
                value="custom",
            ),
            app_commands.Choice(name="Playing", value="playing"),
            app_commands.Choice(name="Watching", value="watching"),
            app_commands.Choice(name="Listening", value="listening"),
            app_commands.Choice(name="Streaming", value="streaming"),
        ],
    )
    async def activity(self,
        interaction: discord.Interaction,
        mode: app_commands.Choice[str],
        custom_text: Optional[str] = None,
        activity_type: Optional[app_commands.Choice[str]] = None,
        image_asset: Optional[str] = None,
        streaming_url: Optional[str] = None,
    ):
        if not user_has_allowed_role(interaction.user):
            await interaction.response.send_message(
                "❌ You don't have permission to use this command.",
                ephemeral=True,
            )
            return

        if mode.value == "off":
            await runtime.client.change_presence(activity=None)
            try:
                update_saved_activity(False, None, None)
            except (OSError, ValueError, TypeError):
                logging.exception("Could not clear the saved bot activity.")
                await interaction.response.send_message(
                    "⚠️ Activity was turned off, but I couldn't save that change.",
                    ephemeral=True,
                )
                return
            await interaction.response.send_message(
                "👃 *Sniffing new vibes...* Activity updated!",
                ephemeral=True,
            )
            return

        activity_text = (custom_text or "").strip() or "School Bus Graveyard"
        selected_type = activity_type.value if activity_type else "playing"
        selected_image_asset = (
            image_asset.strip()
            if image_asset is not None
            else os.getenv("BOT_ACTIVITY_IMAGE", "").strip()
        ) or None
        selected_streaming_url = (
            streaming_url.strip()
            if streaming_url is not None
            else os.getenv("BOT_ACTIVITY_STREAM_URL", "").strip()
        ) or None
        activity_started_at = int(time.time() * 1000)
        try:
            activity = build_presence_activity(
                selected_type,
                activity_text,
                activity_started_at,
                image_asset=selected_image_asset,
                streaming_url=(
                    selected_streaming_url
                    if selected_type == "streaming"
                    else None
                ),
            )
        except ValueError as error:
            await interaction.response.send_message(
                f"❌ {error}",
                ephemeral=True,
            )
            return
        await runtime.client.change_presence(activity=activity)
        try:
            update_saved_activity(
                True,
                selected_type,
                activity_text,
                activity_started_at,
                image_asset=selected_image_asset,
                streaming_url=(
                    selected_streaming_url
                    if selected_type == "streaming"
                    else None
                ),
            )
        except (OSError, ValueError, TypeError):
            logging.exception("Activity updated, but could not save it for restart.")
            await interaction.response.send_message(
                "⚠️ Activity was updated, but I couldn't save it for restart.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            "👃 *Sniffing new vibes...* Activity updated!",
            ephemeral=True,
        )

    @activity.autocomplete("image_asset")
    async def activity_image_asset_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        asset_names = await self.get_application_assets()
        query = current.lower()
        return [
            app_commands.Choice(name=name, value=name)
            for name in asset_names
            if query in name.lower()
        ][:25]

    @admin.command(name="join", description="Join your current voice channel.")
    @app_commands.default_permissions(administrator=True)
    async def join(self, interaction: discord.Interaction):
        if not user_has_allowed_role(interaction.user):
            await interaction.response.send_message(
                "❌ You don't have permission to use this command.",
                ephemeral=True,
            )
            return

        if interaction.guild is None:
            await interaction.response.send_message(
                "⚠️ This command can only be used in a server.",
                ephemeral=True,
            )
            return

        voice_state = getattr(interaction.user, "voice", None)
        channel = voice_state.channel if voice_state else None
        if channel is None:
            await interaction.response.send_message(
                "⚠️ Join a voice channel first!",
                ephemeral=True,
            )
            return

        runtime.target_voice_channel_id = channel.id
        runtime.voice_channel_was_occupied = True
        await interaction.response.send_message(
            "👃 *Sniff sniff...* sniffing yo aroma first...",
            ephemeral=True,
        )
        await asyncio.sleep(0.8)
        await interaction.edit_original_response(
            content=(
                f"👃 *Sniffed!* Smells valid—alright bet, joining "
                f"{channel.mention}!"
            )
        )
        try:
            await self._connect_voice_channel(channel, interaction.guild)
        except (
            discord.DiscordException,
            asyncio.TimeoutError,
            OSError,
            RuntimeError,
        ):
            logging.exception("Failed to join voice channel %s.", channel.id)
            if runtime.target_voice_channel_id == channel.id:
                runtime.target_voice_channel_id = None
                runtime.voice_channel_was_occupied = False
                try:
                    update_voice_target_state(None)
                except (OSError, ValueError, TypeError):
                    logging.exception(
                        "Could not clear saved voice channel after failed join."
                    )
            await interaction.followup.send(
                "⚠️ I couldn't join that voice channel. Please try again.",
                ephemeral=True,
            )
            return

        try:
            update_voice_target_state(channel.id)
        except (OSError, ValueError, TypeError):
            logging.exception(
                "Joined voice channel %s, but could not save it for restart.",
                channel.id,
            )
            await interaction.followup.send(
                "⚠️ I joined the voice channel, but couldn't save it for restart.",
                ephemeral=True,
            )

    @admin.command(name="leave", description="Leave the current voice channel.")
    @app_commands.default_permissions(administrator=True)
    async def leave(self, interaction: discord.Interaction):
        if not user_has_allowed_role(interaction.user):
            await interaction.response.send_message(
                "❌ You don't have permission to use this command.",
                ephemeral=True,
            )
            return

        runtime.target_voice_channel_id = None
        runtime.voice_channel_was_occupied = False
        state_saved = True
        try:
            update_voice_target_state(None)
        except (OSError, ValueError, TypeError):
            state_saved = False
            logging.exception("Could not clear the saved voice channel.")

        if interaction.guild is None:
            await interaction.response.send_message(
                "⚠️ This command can only be used in a server.",
                ephemeral=True,
            )
            return

        voice_client = interaction.guild.voice_client
        if not voice_client:
            await interaction.response.send_message(
                "ℹ️ The bot is not in a voice channel.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            async with runtime.voice_connection_lock:
                await voice_client.disconnect(force=True)
        except (
            discord.DiscordException,
            asyncio.TimeoutError,
            OSError,
            RuntimeError,
        ):
            logging.exception("Failed to leave the voice channel.")
            await interaction.followup.send(
                "⚠️ I couldn't leave the voice channel cleanly.",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            (
                "👃 *Sniffed out!* Catch ya later, dipping from the VC."
                if state_saved
                else "👃 *Sniffed out!* Catch ya later, dipping from the VC. "
                "⚠️ I couldn't clear the saved voice channel, so I may rejoin "
                "after restart."
            ),
            ephemeral=True,
        )

    async def restore_saved_voice_connection(self):
        try:
            state = runtime.load_state()
            saved_channel_id = state.get("target_voice_channel_id")
            if saved_channel_id is None:
                runtime.target_voice_channel_id = None
                runtime.voice_channel_was_occupied = False
                return

            channel_id = int(saved_channel_id)
            if channel_id <= 0:
                raise ValueError("Saved voice channel ID must be positive.")
            channel = runtime.client.get_channel(channel_id)
            if channel is None:
                channel = await runtime.client.fetch_channel(channel_id)
            if not callable(getattr(channel, "connect", None)):
                logging.warning(
                    "Saved channel %s is not a voice channel; cannot reconnect.",
                    channel_id,
                )
                return

            runtime.target_voice_channel_id = channel_id
            runtime.voice_channel_was_occupied = bool(
                getattr(channel, "members", ())
            )
            await self._connect_voice_channel(channel)
            logging.info(
                "👃 *Sniff sniff...* Reconnected to saved voice channel %s.",
                channel_id,
            )
            return True
        except (
            discord.DiscordException,
            asyncio.TimeoutError,
            OSError,
            RuntimeError,
            ValueError,
            TypeError,
            KeyError,
        ):
            logging.warning(
                "Could not restore the saved voice connection.",
                exc_info=True,
            )
            return False

    async def restore_saved_activity(
        self,
        preserve_active=False,
        image_asset: Optional[str] = None,
    ):
        activity_type = (
            os.getenv("BOT_ACTIVITY_TYPE", "").strip()
            or runtime.STARTUP_DEFAULT_ACTIVITY_TYPE
        )
        activity_text = (
            os.getenv("BOT_ACTIVITY_TEXT", "").strip()
            or runtime.STARTUP_DEFAULT_ACTIVITY_TEXT
        )
        image_asset = (
            image_asset
            if image_asset is not None
            else os.getenv("BOT_ACTIVITY_IMAGE", "")
        )
        image_asset = image_asset.strip() or None
        streaming_url = (
            os.getenv("BOT_ACTIVITY_STREAM_URL", "").strip() or None
        )
        activity_started_at = int(time.time() * 1000)
        state = None
        try:
            state = runtime.load_state()
            if not isinstance(state, dict):
                raise ValueError("Saved bot state must be a JSON object.")
        except (OSError, ValueError, TypeError):
            state = None
            logging.warning(
                "Could not read saved activity; using the startup default.",
                exc_info=True,
            )
        else:
            activity_config = state.get("activity_config")
            if preserve_active:
                if (
                    isinstance(activity_config, dict)
                    and activity_config.get("enabled") is True
                ):
                    return
                if activity_config is None:
                    legacy_activity = state.get("bot_activity")
                    if (
                        isinstance(legacy_activity, dict)
                        and isinstance(legacy_activity.get("type"), str)
                        and isinstance(legacy_activity.get("text"), str)
                        and legacy_activity["text"].strip()
                    ):
                        return
            if (
                isinstance(activity_config, dict)
                and activity_config.get("enabled") is False
            ):
                return

            saved_config = activity_config
            if saved_config is None:
                saved_config = state.get("bot_activity")
            if saved_config is not None:
                if not isinstance(saved_config, dict):
                    logging.warning(
                        "Saved activity config is invalid; using the startup "
                        "default."
                    )
                else:
                    saved_type = saved_config.get("type")
                    saved_text = saved_config.get("text")
                    saved_image_asset = saved_config.get(
                        "image_asset",
                        image_asset,
                    )
                    saved_streaming_url = saved_config.get(
                        "streaming_url",
                        streaming_url,
                    )
                    if (
                        not isinstance(saved_type, str)
                        or not isinstance(saved_text, str)
                        or not saved_text.strip()
                        or (
                            saved_image_asset is not None
                            and not isinstance(saved_image_asset, str)
                        )
                        or (
                            saved_streaming_url is not None
                            and not isinstance(saved_streaming_url, str)
                        )
                    ):
                        logging.warning(
                            "Saved activity config is incomplete; using the "
                            "startup default."
                        )
                    else:
                        try:
                            build_presence_activity(
                                saved_type,
                                saved_text.strip(),
                                image_asset=saved_image_asset,
                                streaming_url=saved_streaming_url,
                            )
                        except (ValueError, TypeError):
                            logging.warning(
                                "Saved activity type is invalid; using the "
                                "startup default.",
                                exc_info=True,
                            )
                        else:
                            activity_type = saved_type
                            activity_text = saved_text.strip()
                            image_asset = (
                                saved_image_asset.strip()
                                if saved_image_asset
                                else None
                            )
                            streaming_url = (
                                saved_streaming_url.strip()
                                if saved_streaming_url
                                else None
                            )
            saved_start_time = state.get("activity_started_at")
            if (
                isinstance(saved_start_time, int)
                and not isinstance(saved_start_time, bool)
                and saved_start_time > 0
            ):
                activity_started_at = saved_start_time
            elif saved_start_time is not None:
                logging.warning(
                    "Saved activity start time is invalid; starting its timer now."
                )

        try:
            activity = build_presence_activity(
                activity_type,
                activity_text,
                activity_started_at,
                image_asset=image_asset,
                streaming_url=streaming_url,
            )
            await runtime.client.change_presence(activity=activity)
        except (discord.DiscordException, ValueError, TypeError):
            logging.warning(
                "Could not set the startup bot activity.",
                exc_info=True,
            )
            return

        if state is not None:
            state["activity_config"] = {
                "enabled": True,
                "type": activity_type,
                "text": activity_text,
            }
            if image_asset:
                state["activity_config"]["image_asset"] = image_asset
            if activity_type == "streaming" and streaming_url:
                state["activity_config"]["streaming_url"] = streaming_url
            state["activity_started_at"] = activity_started_at
            state.pop("bot_activity", None)
            try:
                runtime.save_state(state)
            except (OSError, ValueError, TypeError):
                logging.warning(
                    "Set startup activity, but could not persist its config.",
                    exc_info=True,
                )
        logging.info(
            "👃 *Sniff sniff...* Set startup activity (%s).",
            activity_type,
        )

    @app_commands.command(
        name="whois",
        description="Learn about SBG Sniffer, Red, and School Bus Graveyard.",
    )
    @app_commands.choices(
        topic=[
            app_commands.Choice(
                name="SBG Sniffer (This Bot)",
                value="bot",
            ),
            app_commands.Choice(
                name="Red (@lilredbeany)",
                value="red",
            ),
            app_commands.Choice(
                name="School Bus Graveyard (SBG)",
                value="sbg",
            ),
        ]
    )
    async def whois(self,
        interaction: discord.Interaction,
        topic: app_commands.Choice[str],
    ):
        image_path = None
        image_filename = None

        if topic.value == "bot":
            template = get_template("whois_cmd_sniffer")
            embed = discord.Embed(
                title=template["title"],
                description=format_mom_reference(template["description"]),
                color=discord.Color(0xD92B2B),
            )
            if runtime.client.user is None:
                await interaction.response.send_message(
                    "⚠️ The bot profile is not available right now.",
                    ephemeral=True,
                )
                return
            embed.set_thumbnail(url=runtime.client.user.display_avatar.url)
            embed.add_field(
                name="Public commands",
                value="`/whois`",
                inline=False,
            )
        elif topic.value == "red":
            template = get_template("whois_cmd_red")
            embed = discord.Embed(
                title=template["title"],
                description=template["description"],
                color=discord.Color(0xD92B2B),
            )
            image_path = runtime.WHOIS_RED_AVATAR_PATH
            image_filename = "red_instagram_avatar.jpg"
            embed.set_thumbnail(url=f"attachment://{image_filename}")
        elif topic.value == "sbg":
            template = get_template("whois_cmd_sbg")
            embed = discord.Embed(
                title=template["title"],
                description=template["description"],
                color=discord.Color(0xD92B2B),
            )
            image_path = runtime.WHOIS_SBG_COVER_PATH
            image_filename = "school_bus_graveyard_cover.jpg"
            embed.set_thumbnail(url=f"attachment://{image_filename}")
            embed.add_field(
                name="Genre",
                value="Thriller / Supernatural",
                inline=True,
            )
            embed.add_field(
                name="Platform",
                value="WEBTOON Originals",
                inline=True,
            )
            embed.add_field(
                name="Read",
                value=f"[School Bus Graveyard on WEBTOON]({SERIES_LIST_URL})",
                inline=False,
            )
        else:
            await interaction.response.send_message(
                "⚠️ Please choose one of the available whois topics.",
                ephemeral=True,
            )
            return

        embed.add_field(
            name="📚 Full interactive archive",
            value=template["callout"],
            inline=False,
        )

        if image_path is None or image_filename is None:
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        try:
            image_file = discord.File(image_path, filename=image_filename)
        except OSError:
            logging.exception("Could not load /whois image from %s", image_path)
            await interaction.response.send_message(
                "⚠️ The image for this topic is unavailable right now.",
                ephemeral=True,
            )
            return

        try:
            await interaction.response.send_message(
                embed=embed,
                file=image_file,
                ephemeral=True,
            )
        finally:
            image_file.close()

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        self._track_voice_channel_occupancy(member, before, after)
        expected_channel_id = runtime.target_voice_channel_id
        if (
            runtime.client.user is None
            or member.id != runtime.client.user.id
            or expected_channel_id is None
            or before.channel is None
            or before.channel.id != expected_channel_id
            or (
                after.channel is not None
                and after.channel.id == expected_channel_id
            )
        ):
            return

        reconnect_task = runtime.voice_reconnect_task
        if reconnect_task is None or reconnect_task.done():
            reconnect_task = asyncio.create_task(
                self._reconnect_voice_channel(expected_channel_id)
            )
            runtime.voice_reconnect_task = reconnect_task
        try:
            await reconnect_task
        finally:
            if runtime.voice_reconnect_task is reconnect_task:
                runtime.voice_reconnect_task = None

async def setup(bot):
    await bot.add_cog(AdminCog(bot))
