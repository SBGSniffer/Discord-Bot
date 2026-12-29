import asyncio
import datetime
import functools
import io
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

import discord
import requests
from dotenv import load_dotenv
from discord import app_commands
from discord.ext import commands, tasks
from PIL import Image
from utils.banner_maker import (
    MAX_WELCOME_BANNER_BYTES,
    MAX_WELCOME_BANNER_HEIGHT,
    MAX_WELCOME_BANNER_WIDTH,
    WELCOME_BANNER_EXTENSIONS,
    get_member_card_filename,
    render_animated_member_card,
    render_member_card,
)

from discord_utils import (
    DEFAULT_TEMPLATES,
    SERIES_LIST_URL,
    WEBTOON_HEADERS,
    format_template,
    get_template,
    get_welcome_banner_path,
    load_templates,
)
from scripts.monitor import (
    DATA_DIR,
    check_instagram,
    check_webtoon,
    load_state,
    save_state,
)


DISCORD_API_URL = "https://discord.com/api/v10"
REQUEST_TIMEOUT = 30
APPLICATION_ASSET_CACHE_TTL_SECONDS = 300
WELCOME_CHANNEL_ID = ""
WELCOME_BANNER_PATH = ""
WELCOME_BACKGROUND: Optional[Image.Image] = None
WELCOME_BANNER_DATA: Optional[bytes] = None
WELCOME_BACKGROUND_LOCK = threading.Lock()
EMOJI_IDS = (
    1585800456289132564,
    1585800393538019461,
    1585800308125077615,
    1585800480318165032,
    1585800354963136663,
    1585800428539478229,
)
ALLOWED_ROLE_IDS: set[int] = set()
OWNER_ROLE_IDS: set[int] = set()
LOG_CHANNEL_ID: Optional[int] = None
ACTIVE_SCRIPT_RUNS: set[str] = set()
RUN_SCRIPT_FILES = {
    "arsip_webtoon": "scripts/arsip_webtoon.py",
    "arsip_ig": "scripts/arsip_ig.py",
    "monitor": "scripts/monitor.py",
}
PROJECT_ROOT = Path(__file__).resolve().parent.parent
WARNINGS_PATH = DATA_DIR / "warnings.json"
WHOIS_RED_AVATAR_PATH = (
    PROJECT_ROOT / "assets" / "red_instagram_avatar.jpg"
)
WHOIS_SBG_COVER_PATH = (
    PROJECT_ROOT / "assets" / "school_bus_graveyard_cover.jpg"
)
warnings_lock = asyncio.Lock()
run_checks_thread_lock = threading.Lock()
UNBAN_BAN_CACHE_TTL_SECONDS = 15
unban_ban_cache: dict[int, tuple[float, list[discord.User]]] = {}
unban_ban_cache_lock = asyncio.Lock()
target_voice_channel_id: Optional[int] = None
startup_was_instant_restart: Optional[bool] = None
voice_restore_task: Optional[asyncio.Task] = None
voice_watchdog_task: Optional[asyncio.Task] = None
voice_connection_lock = asyncio.Lock()
voice_keepalive_task: Optional[asyncio.Task] = None
voice_keepalive_client = None
voice_reconnect_task: Optional[asyncio.Task] = None
heartbeat_task: Optional[asyncio.Task] = None
voice_channel_was_occupied = False
voice_admin_alert_last_sent_at: Optional[float] = None
voice_admin_alert_task: Optional[asyncio.Task] = None
STARTUP_DEFAULT_ACTIVITY_TYPE = "watching"
STARTUP_DEFAULT_ACTIVITY_TEXT = "Trapped in the Phantom Realm"
RESTART_NOTIFY_PATH = PROJECT_ROOT / ".restart_notify.json"
COG_EXTENSIONS = (
    "cogs.sniffer_cog",
    "cogs.moderation_cog",
    "cogs.admin_cog",
)
bot = None
client = None
tree = None
intents = None
commands_synced = False
whois_view_registered = False
_compatibility_cog = None
_compatibility_admin_cog = None
_compatibility_moderation_cog = None


async def send_admin_alert(bot, container):
    async def send_to_log_channel():
        if LOG_CHANNEL_ID is None:
            return
        try:
            channel = bot.get_channel(LOG_CHANNEL_ID)
            if channel is None:
                channel = await bot.fetch_channel(LOG_CHANNEL_ID)
            await channel.send(view=container)
        except (
            discord.Forbidden,
            discord.HTTPException,
            asyncio.TimeoutError,
            OSError,
        ):
            logging.warning(
                "Could not send an admin alert to log channel %s.",
                LOG_CHANNEL_ID,
                exc_info=True,
            )

    async def send_to_member(member):
        try:
            await member.send(view=container)
        except (
            discord.Forbidden,
            discord.HTTPException,
            asyncio.TimeoutError,
            OSError,
        ):
            logging.warning(
                "Could not send an admin alert to member %s.",
                member.id,
                exc_info=True,
            )

    async def send_to_role_members():
        role_ids = OWNER_ROLE_IDS or ALLOWED_ROLE_IDS
        if not role_ids:
            logging.warning(
                "No owner or admin role IDs are configured for alerts."
            )
            return

        log_channel = (
            bot.get_channel(LOG_CHANNEL_ID)
            if LOG_CHANNEL_ID is not None
            else None
        )
        target_guild = getattr(log_channel, "guild", None)
        guilds = (
            [target_guild]
            if target_guild is not None
            else getattr(bot, "guilds", ())
        )
        recipients = {}
        for guild in guilds:
            for member in getattr(guild, "members", ()):
                if getattr(member, "bot", False):
                    continue
                if any(
                    role.id in role_ids
                    for role in getattr(member, "roles", ())
                ):
                    recipients[member.id] = member
        await asyncio.gather(
            *(send_to_member(member) for member in recipients.values())
        )

    await asyncio.gather(
        send_to_log_channel(),
        send_to_role_members(),
    )


def read_recent_log_tail(max_chars=1400):
    log_path = DATA_DIR / "bot.log"
    try:
        lines = log_path.read_text(
            encoding="utf-8",
            errors="replace",
        ).splitlines()[-15:]
    except OSError:
        logging.warning(
            "Could not read recent bot logs for an admin alert.",
            exc_info=True,
        )
        lines = ["Log file is unavailable."]

    text = "\n".join(lines) or "No log lines are available."
    if len(text) > max_chars:
        marker = "[...truncated...]\n"
        text = text[-(max_chars - len(marker)):]
        if "\n" in text:
            text = text.split("\n", 1)[1]
        text = marker + text
    return f"```text\n{text}\n```"


def get_welcome_background():
    global WELCOME_BANNER_PATH, WELCOME_BACKGROUND, WELCOME_BANNER_DATA
    templates = load_templates()
    saved_path = templates.get("welcome_banner_path")
    live_path = (
        saved_path.strip()
        if isinstance(saved_path, str) and saved_path.strip()
        else os.getenv("WELCOME_BANNER_PATH", "").strip()
    )
    with WELCOME_BACKGROUND_LOCK:
        if live_path != WELCOME_BANNER_PATH:
            WELCOME_BANNER_PATH = live_path
            WELCOME_BACKGROUND = None
            WELCOME_BANNER_DATA = None
        if WELCOME_BACKGROUND is None:
            source = WELCOME_BANNER_PATH.strip()
            is_gif = source.lower().endswith(".gif")
            WELCOME_BANNER_DATA = None
            if not source:
                logging.warning(
                    "WELCOME_BANNER_PATH is empty; using a solid crimson "
                    "background."
                )
                WELCOME_BACKGROUND = Image.new(
                    "RGB",
                    (900, 450),
                    (43, 9, 9),
                )
            else:
                try:
                    if source.lower().startswith(("http://", "https://")):
                        response = requests.get(
                            source,
                            headers={
                                "User-Agent": WEBTOON_HEADERS["User-Agent"]
                            },
                            timeout=REQUEST_TIMEOUT,
                        )
                        response.raise_for_status()
                        banner_data = response.content
                        if is_gif:
                            WELCOME_BANNER_DATA = banner_data
                        image_source = io.BytesIO(banner_data)
                    else:
                        image_source = Path(source).expanduser()
                        if not image_source.is_absolute():
                            image_source = (
                                PROJECT_ROOT / image_source
                            )
                        if is_gif:
                            WELCOME_BANNER_DATA = image_source.read_bytes()
                            image_source = io.BytesIO(WELCOME_BANNER_DATA)

                    with Image.open(image_source) as background:
                        WELCOME_BACKGROUND = background.convert("RGB")
                except (requests.RequestException, OSError, ValueError) as error:
                    WELCOME_BANNER_DATA = None
                    logging.warning(
                        "Could not load welcome banner from %r (%s); using "
                        "a solid crimson background.",
                        source,
                        error,
                    )
                    WELCOME_BACKGROUND = Image.new(
                        "RGB",
                        (900, 450),
                        (43, 9, 9),
                    )
        return WELCOME_BACKGROUND.copy()


def get_welcome_gif_data():
    get_welcome_background()
    with WELCOME_BACKGROUND_LOCK:
        if WELCOME_BANNER_PATH.strip().lower().endswith(".gif"):
            return WELCOME_BANNER_DATA
        return None


def activate_welcome_banner_path(path):
    global WELCOME_BANNER_PATH, WELCOME_BACKGROUND, WELCOME_BANNER_DATA
    with WELCOME_BACKGROUND_LOCK:
        WELCOME_BANNER_PATH = path
        WELCOME_BACKGROUND = None
        WELCOME_BANNER_DATA = None


def update_welcome_banner_path(path):
    activate_welcome_banner_path(path)
    if client is not None:
        get_cog = getattr(client, "get_cog", None)
        if callable(get_cog):
            sniffer_cog = get_cog("SnifferCog")
            if sniffer_cog is not None:
                sniffer_cog.welcome_banner_path = path


async def generate_member_card(
    member: discord.Member,
    is_welcome: bool,
) -> io.BytesIO:
    avatar_bytes = await member.display_avatar.with_size(256).read()
    gif_data = await asyncio.to_thread(get_welcome_gif_data)
    if gif_data is not None:
        return await asyncio.to_thread(
            render_animated_member_card,
            gif_data,
            avatar_bytes,
            member.display_name,
            member.guild.member_count,
            is_welcome,
        )
    background = await asyncio.to_thread(get_welcome_background)
    return await asyncio.to_thread(
        render_member_card,
        background,
        avatar_bytes,
        member.display_name,
        member.guild.member_count,
        is_welcome,
    )


async def get_welcome_channel(guild):
    channel_id = WELCOME_CHANNEL_ID.strip()
    if not channel_id:
        return None
    if not channel_id.isdigit() or int(channel_id) <= 0:
        logging.warning(
            "WELCOME_CHANNEL_ID is invalid; skipping member event."
        )
        return None

    channel_id = int(channel_id)
    channel = client.get_channel(channel_id)
    if channel is None:
        channel = await client.fetch_channel(channel_id)
    if (
        not isinstance(channel, discord.TextChannel)
        or channel.guild.id != guild.id
    ):
        logging.error(
            "Welcome channel %s is unavailable in guild %s.",
            channel_id,
            guild.id,
        )
        return None
    return channel


def resolve_custom_emoji(emoji_id):
    emoji = client.get_emoji(emoji_id)
    return str(emoji) if emoji is not None else f"<:e:{emoji_id}>"


def discord_request(url, payload, attachments=None):
    headers = {"Authorization": f"Bot {os.environ['DISCORD_BOT_TOKEN']}"}
    for attempt in range(5):
        if attachments:
            files = []
            for index, (filename, attachment, content_type) in enumerate(
                attachments
            ):
                attachment.seek(0)
                files.append(
                    (
                        f"files[{index}]",
                        (filename, attachment, content_type),
                    )
                )
            response = requests.post(
                url,
                headers=headers,
                data={"payload_json": json.dumps(payload, ensure_ascii=False)},
                files=files,
                timeout=REQUEST_TIMEOUT,
            )
        else:
            response = requests.post(
                url,
                headers=headers,
                json=payload,
                timeout=REQUEST_TIMEOUT,
            )
        if response.status_code != 429:
            response.raise_for_status()
            return response

        try:
            retry_after = max(float(response.json().get("retry_after", 1)), 0)
        except (ValueError, TypeError):
            retry_after = 1
        logging.warning(
            "Discord rate limit; retrying in %.2f seconds (attempt %d/5)",
            retry_after,
            attempt + 1,
        )
        time.sleep(retry_after)

    response.raise_for_status()
    return response


def post_announcement(
    channel_id,
    payload,
    attachments,
    thread_title,
    create_thread=True,
    comments=None,
    source_url=None,
    source_label="View Source",
    comments_provider=None,
):
    message_payload = dict(payload)
    message_payload.pop("username", None)
    message = discord_request(
        f"{DISCORD_API_URL}/channels/{channel_id}/messages",
        message_payload,
        attachments,
    ).json()
    message_id = message.get("id")
    if not message_id:
        raise RuntimeError("Discord message response did not include an id.")

    if create_thread:
        thread_prefix = "💬 Discussion: "
        clean_title = " ".join(str(thread_title or "").split()) or "Update"
        thread_name = (
            f"{thread_prefix}"
            f"{clean_title[:90 - len(thread_prefix)].rstrip()}"
        )
        try:
            thread = discord_request(
                f"{DISCORD_API_URL}/channels/{channel_id}/messages/"
                f"{message_id}/threads",
                {"name": thread_name, "auto_archive_duration": 10080},
            ).json()
            thread_id = thread.get("id") if isinstance(thread, dict) else None
            if not thread_id:
                raise ValueError(
                    "Discord thread response did not include an id."
                )
            discord_request(
                f"{DISCORD_API_URL}/channels/{thread_id}/messages",
                {
                    "content": (
                        "👃 *Fresh drop detected!* The trail's warm—bring "
                        "your theories, phantom survival plans, and favorite "
                        "panel reactions below. 🚌"
                    )
                },
            )
            from utils.components_v2 import build_top_comments_cards

            if comments_provider is not None:
                comments = comments_provider()
            comment_cards = build_top_comments_cards(
                comments,
                source_url,
            )
            for comments_payload in comment_cards:
                discord_request(
                    f"{DISCORD_API_URL}/channels/{thread_id}/messages",
                    comments_payload,
                )
        except (requests.RequestException, ValueError) as error:
            logging.warning(
                "Announcement %s was posted, but its discussion thread "
                "could not be fully created: %s",
                message_id,
                error,
            )
    return message


def _run_webtoon_check_locked(state):
    try:
        webtoon_channel_id = os.environ["CHANNEL_WEBTOON_ID"]
        check_webtoon(
            state,
            lambda payload, attachments, title, comments, source_url, source_label: post_announcement(
                webtoon_channel_id,
                payload,
                attachments,
                title,
                comments=comments,
                source_url=source_url,
                source_label=source_label,
            ),
        )
    except Exception:
        logging.exception("Webtoon update check failed.")


def _run_instagram_check_locked(state):
    try:
        instagram_channel_id = os.environ["CHANNEL_IG_ID"]
        check_instagram(
            state,
            lambda payload, attachments, title, comments, source_url, source_label: post_announcement(
                instagram_channel_id,
                payload,
                attachments,
                title,
                create_thread=True,
                comments=comments,
                source_url=source_url,
                source_label=source_label,
            ),
        )
    except Exception:
        logging.exception("Instagram update check failed.")


def _load_state_for_tracker():
    try:
        return load_state()
    except (OSError, ValueError, TypeError):
        logging.exception("Could not load tracker state; skipping this check cycle.")
        return None


def _run_checks_sync():
    with run_checks_thread_lock:
        _run_checks_locked()


def _run_checks_locked():
    state = _load_state_for_tracker()
    if state is None:
        return
    _run_webtoon_check_locked(state)
    _run_instagram_check_locked(state)


def _run_webtoon_check_sync():
    with run_checks_thread_lock:
        state = _load_state_for_tracker()
        if state is not None:
            _run_webtoon_check_locked(state)


def _run_instagram_check_sync():
    with run_checks_thread_lock:
        state = _load_state_for_tracker()
        if state is not None:
            _run_instagram_check_locked(state)


async def run_checks():
    await asyncio.to_thread(_run_checks_sync)


async def run_webtoon_check():
    await asyncio.to_thread(_run_webtoon_check_sync)


async def run_instagram_check():
    await asyncio.to_thread(_run_instagram_check_sync)


def load_config_from_environment():
    global ALLOWED_ROLE_IDS, OWNER_ROLE_IDS
    global WELCOME_CHANNEL_ID, WELCOME_BANNER_PATH
    global LOG_CHANNEL_ID
    load_dotenv(override=True)
    owner_role_ids = [
        role_id.strip()
        for role_id in os.getenv("OWNER_ROLE_ID", "").split(",")
        if role_id.strip()
    ]
    invalid_owner_role_ids = [
        role_id for role_id in owner_role_ids if not role_id.isdigit()
    ]
    if invalid_owner_role_ids:
        logging.warning(
            "OWNER_ROLE_ID contains invalid role IDs; ignoring them."
        )
    OWNER_ROLE_IDS = {
        int(role_id)
        for role_id in owner_role_ids
        if role_id.isdigit()
    }
    log_channel_id = os.getenv("LOG_CHANNEL_ID", "").strip()
    if log_channel_id and log_channel_id.isdigit():
        LOG_CHANNEL_ID = int(log_channel_id)
    else:
        LOG_CHANNEL_ID = None
        if log_channel_id:
            logging.warning(
                "LOG_CHANNEL_ID must be a numeric Discord channel ID."
            )

    for key in (
        "DISCORD_BOT_TOKEN",
        "CHANNEL_WEBTOON_ID",
        "CHANNEL_IG_ID",
    ):
        if not os.getenv(key, "").strip():
            raise RuntimeError(f"{key} is not configured in .env.")

    WELCOME_CHANNEL_ID = os.getenv("WELCOME_CHANNEL_ID", "").strip()
    configured_banner_path = os.getenv("WELCOME_BANNER_PATH", "").strip()
    saved_banner_path = get_welcome_banner_path()
    activate_welcome_banner_path(
        saved_banner_path or configured_banner_path
    )
    admin_role_ids = [
        role_id.strip()
        for environment_key in ("ADMIN_ROLE_IDS", "ADMIN_ROLE_ID")
        for role_id in os.getenv(environment_key, "").split(",")
        if role_id.strip()
    ]
    ALLOWED_ROLE_IDS = {
        int(role_id)
        for role_id in admin_role_ids
        if role_id.isdigit()
    }
    if not ALLOWED_ROLE_IDS:
        raise RuntimeError(
            "ADMIN_ROLE_IDS or ADMIN_ROLE_ID must contain a numeric Discord role ID."
        )

    for key in ("CHANNEL_WEBTOON_ID", "CHANNEL_IG_ID"):
        if not os.environ[key].isdigit():
            raise RuntimeError(f"{key} must be a numeric Discord channel ID.")



class SnifferCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.welcome_banner_path = WELCOME_BANNER_PATH

    async def cog_load(self):
        load_templates()
        self.webtoon_updates_loop.start()
        self.instagram_updates_loop.start()

    async def cog_unload(self):
        for loop in (self.webtoon_updates_loop, self.instagram_updates_loop):
            loop_task = loop.get_task()
            loop.cancel()
            if loop_task is not None:
                try:
                    await loop_task
                except asyncio.CancelledError:
                    pass

    @tasks.loop(hours=1)
    async def instagram_updates_loop(self):
        await run_instagram_check()


    @instagram_updates_loop.before_loop
    async def before_instagram_updates(self):
        await self.bot.wait_until_ready()


    @tasks.loop(
        time=[
            datetime.time(
                hour=8,
                minute=15,
                tzinfo=ZoneInfo("Asia/Jakarta"),
            ),
            datetime.time(
                hour=9,
                minute=15,
                tzinfo=ZoneInfo("Asia/Jakarta"),
            ),
        ]
    )
    async def webtoon_updates_loop(self):
        await run_webtoon_check()


    @webtoon_updates_loop.before_loop
    async def before_webtoon_updates(self):
        await self.bot.wait_until_ready()


    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot:
            return False

        auto_role_id = os.getenv("AUTO_ROLE_ID", "").strip()
        if auto_role_id:
            if not auto_role_id.isdigit():
                logging.warning(
                    "AUTO_ROLE_ID must be a numeric Discord role ID; "
                    "auto-role assignment skipped."
                )
            else:
                role = member.guild.get_role(int(auto_role_id))
                if role is None:
                    logging.warning(
                        "AUTO_ROLE_ID %s was not found in server %s; "
                        "auto-role assignment skipped.",
                        auto_role_id,
                        member.guild.id,
                    )
                else:
                    try:
                        await member.add_roles(
                            role,
                            reason="Auto-role on join",
                        )
                    except discord.Forbidden:
                        logging.warning(
                            "Could not assign auto-role %s to %s; check the "
                            "bot's Manage Roles permission and role hierarchy.",
                            role.name,
                            member.display_name,
                        )
                    except discord.HTTPException as error:
                        logging.warning(
                            "Could not assign auto-role %s to %s: %s",
                            role.name,
                            member.display_name,
                            error,
                        )
                    else:
                        logging.info(
                            "👃 *Sniff sniff...* Assigned auto-role %s to %s.",
                            role.name,
                            member.display_name,
                        )

        try:
            channel = await get_welcome_channel(member.guild)
            if channel is None:
                return False
            emoji_line = " ".join(
                resolve_custom_emoji(emoji_id) for emoji_id in EMOJI_IDS
            )
            message = format_template(
                "welcome",
                "message",
                member_mention=member.mention,
                user=member.display_name,
                user_mention=member.mention,
                display_name=member.display_name,
                guild=member.guild.name,
                emoji_line=emoji_line,
            )
            try:
                card = await generate_member_card(member, is_welcome=True)
            except (
                discord.HTTPException,
                requests.RequestException,
                OSError,
                ValueError,
                RuntimeError,
            ):
                logging.exception(
                    "Could not create a welcome card for member %s; "
                    "sending the text without an image.",
                    member.id,
                )
                await channel.send(content=message)
                return True

            attachment = discord.File(
                card,
                filename=get_member_card_filename(card, is_welcome=True),
            )
            try:
                await channel.send(content=message, file=attachment)
            finally:
                attachment.close()
            logging.info(
                "👃 *Sniff sniff...* Sent welcome message for member %s to channel %s.",
                member.id,
                channel.id,
            )
            return True
        except (
            discord.HTTPException,
            requests.RequestException,
            OSError,
            ValueError,
            RuntimeError,
        ):
            logging.exception(
                "Failed to send a welcome message for member %s.",
                member.id,
            )
            return False


    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        if member.bot:
            return

        try:
            channel = await get_welcome_channel(member.guild)
            if channel is None:
                return
            emoji_line = " ".join(
                resolve_custom_emoji(emoji_id) for emoji_id in EMOJI_IDS[:3]
            )
            message = format_template(
                "leave",
                "message",
                member_mention=member.mention,
                user=member.display_name,
                user_mention=member.mention,
                display_name=member.display_name,
                guild=member.guild.name,
                emoji_line=emoji_line,
            )
            try:
                card = await generate_member_card(member, is_welcome=False)
            except (
                discord.HTTPException,
                requests.RequestException,
                OSError,
                ValueError,
                RuntimeError,
            ):
                logging.exception(
                    "Could not create a leave card for member %s; "
                    "sending the text without an image.",
                    member.id,
                )
                await channel.send(content=message)
                return

            attachment = discord.File(
                card,
                filename=get_member_card_filename(card, is_welcome=False),
            )
            try:
                await channel.send(content=message, file=attachment)
            finally:
                attachment.close()
            logging.info(
                "👃 *Sniff sniff...* Sent leave message for member %s to channel %s.",
                member.id,
                channel.id,
            )
        except (
            discord.HTTPException,
            requests.RequestException,
            OSError,
            ValueError,
            RuntimeError,
        ):
            logging.exception(
                "Failed to send a leave message for member %s.",
                member.id,
            )


    @commands.Cog.listener()
    async def on_raw_message_delete(
        self,
        payload: discord.RawMessageDeleteEvent,
    ):
        if payload.guild_id is None:
            return

        guild = client.get_guild(payload.guild_id)
        if guild is None:
            return

        thread = guild.get_thread(payload.message_id)
        if thread is None:
            try:
                thread = await guild.fetch_channel(payload.message_id)
            except discord.NotFound:
                return
            except discord.HTTPException:
                logging.warning(
                    "Could not check for a thread attached to deleted "
                    "message %s.",
                    payload.message_id,
                    exc_info=True,
                )
                return

        if not isinstance(thread, discord.Thread):
            return

        try:
            await thread.delete(reason="Parent message deleted")
        except discord.NotFound:
            return
        except discord.HTTPException:
            logging.warning(
                "Could not delete thread %s after its parent message "
                "was deleted.",
                thread.id,
                exc_info=True,
            )


class _CommandCompatibilityProxy:
    def __init__(self, command, cog):
        self._command = command
        self.callback = functools.partial(command.callback, cog)

    def __getattr__(self, name):
        return getattr(self._command, name)


class _AdminGroupCompatibilityProxy:
    def __init__(self, group, cog):
        self._group = group
        self._cog = cog

    def get_command(self, name):
        command = self._group.get_command(name)
        if command is not None:
            return _CommandCompatibilityProxy(command, self._cog)
        return None

    def __getattr__(self, name):
        command = self.get_command(name)
        if command is not None:
            return command
        return getattr(self._group, name)


def bind_compatibility_api(bot):
    global _compatibility_cog, _compatibility_admin_cog
    global _compatibility_moderation_cog, client, tree, intents
    from cogs import admin_cog as admin_module
    from cogs.admin_cog import (
        AdminCog,
        BotMessageEditModal,
        PaginatedLoreView,
        TemplateEditModal,
        WhoIsView,
    )
    from cogs.moderation_cog import (
        ModerationCog,
        get_cached_banned_users,
        invalidate_ban_cache,
        moderation_embed,
        official_message_embed,
        protected_moderation_target,
        read_json_file,
        record_warning,
        send_moderation_dm,
        write_json_file,
    )
    from utils.components_v2 import lore_embed, whois_pages, whois_panel_embed

    client = bot
    tree = bot.tree
    intents = bot.intents
    _compatibility_cog = SnifferCog(bot)
    _compatibility_admin_cog = AdminCog(bot)
    _compatibility_moderation_cog = ModerationCog(bot)
    _compatibility_admin_cog.register_context_menu()

    for cog in (_compatibility_admin_cog, _compatibility_moderation_cog):
        for command in cog.get_app_commands():
            if isinstance(command, app_commands.Group):
                if command.name == "admin":
                    for subcommand in command.commands:
                        globals()[subcommand.name] = _CommandCompatibilityProxy(
                            subcommand,
                            cog,
                        )
                        if subcommand.name == "activity":
                            autocomplete = subcommand._params[
                                "image_asset"
                            ].autocomplete
                            globals()[
                                "activity_image_asset_autocomplete"
                            ] = functools.partial(autocomplete, cog)
                    globals()["admin"] = _AdminGroupCompatibilityProxy(
                        command,
                        cog,
                    )
                continue

            globals()[command.name] = _CommandCompatibilityProxy(
                command,
                cog,
            )
            if command.name == "unban":
                autocomplete = command._params["user"].autocomplete
                globals()["unban_user_autocomplete"] = functools.partial(
                    autocomplete,
                    cog,
                )

    globals().update(
        {
            "AdminCog": AdminCog,
            "TEMPLATE_CHOICE_NAMES": admin_module.TEMPLATE_CHOICE_NAMES,
            "TEMPLATE_MODAL_NAMES": admin_module.TEMPLATE_MODAL_NAMES,
            "TEMPLATE_CHOICES": admin_module.TEMPLATE_CHOICES,
            "ModerationCog": ModerationCog,
            "TemplateEditModal": TemplateEditModal,
            "BotMessageEditModal": BotMessageEditModal,
            "PaginatedLoreView": PaginatedLoreView,
            "WhoIsView": WhoIsView,
            "get_cached_banned_users": get_cached_banned_users,
            "invalidate_ban_cache": invalidate_ban_cache,
            "moderation_embed": moderation_embed,
            "official_message_embed": official_message_embed,
            "protected_moderation_target": protected_moderation_target,
            "read_json_file": read_json_file,
            "record_warning": record_warning,
            "send_moderation_dm": send_moderation_dm,
            "write_json_file": write_json_file,
            "lore_embed": lore_embed,
            "whois_pages": whois_pages,
            "whois_panel_embed": whois_panel_embed,
            "update_voice_target_state": admin_module.update_voice_target_state,
            "update_saved_activity": admin_module.update_saved_activity,
            "build_presence_activity": admin_module.build_presence_activity,
            "user_has_allowed_role": admin_module.user_has_allowed_role,
            "send_lore_pages": admin_module.send_lore_pages,
            "configured_whois_emoji": admin_module.configured_whois_emoji,
            "update_whois_panel": _compatibility_admin_cog.update_whois_panel,
            "split_template_choice": admin_module.split_template_choice,
            "user_has_owner_role": admin_module.user_has_owner_role,
            "_component_text_display": admin_module._component_text_display,
            "get_message_edit_target": admin_module.get_message_edit_target,
            "edit_bot_message_text": admin_module.edit_bot_message_text,
            "restore_saved_voice_connection": _compatibility_admin_cog.restore_saved_voice_connection,
            "restore_saved_activity": _compatibility_admin_cog.restore_saved_activity,
            "on_voice_state_update": _compatibility_admin_cog.on_voice_state_update,
            "on_member_join": _compatibility_cog.on_member_join,
            "on_member_remove": _compatibility_cog.on_member_remove,
        }
    )
    globals()["check_updates"] = _compatibility_cog.instagram_updates_loop
    globals()["check_instagram_updates"] = _compatibility_cog.instagram_updates_loop
    globals()["check_webtoon_updates"] = _compatibility_cog.webtoon_updates_loop


async def setup(bot):
    global client, tree, intents
    client = bot
    tree = bot.tree
    intents = bot.intents
    load_config_from_environment()
    await bot.add_cog(SnifferCog(bot))
