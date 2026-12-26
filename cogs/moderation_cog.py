import datetime
import json
import logging
import os
import time
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

import cogs.sniffer_cog as runtime
from discord_utils import format_template

def read_json_file(path: Path, default):
    try:
        contents = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default
    return json.loads(contents)


def write_json_file(path: Path, contents):
    temporary_path = path.with_name(f"{path.name}.tmp")
    temporary_path.write_text(
        json.dumps(contents, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary_path, path)


async def record_warning(user, moderator, reason):
    async with runtime.warnings_lock:
        warnings = read_json_file(runtime.WARNINGS_PATH, {})
        if not isinstance(warnings, dict):
            raise ValueError("warnings.json must contain a JSON object.")
        history = warnings.setdefault(str(user.id), [])
        if not isinstance(history, list):
            raise ValueError(
                f"Warning history for user {user.id} must be a JSON array."
            )
        history.append(
            {
                "reason": reason,
                "moderator": {
                    "id": str(moderator.id),
                    "name": str(moderator),
                },
                "timestamp": discord.utils.utcnow().isoformat(),
            }
        )
        write_json_file(runtime.WARNINGS_PATH, warnings)
        return len(history)


def moderation_embed(
    server,
    title=None,
    description=None,
    *,
    template_name=None,
    **values,
):
    if template_name is not None:
        values.setdefault("guild", server.name)
        title = format_template(
            template_name,
            "title",
            **values,
        )
        description = format_template(
            template_name,
            "body",
            **values,
        )
    embed = discord.Embed(
        description=description,
        color=discord.Color(0xD92B2B),
    )
    embed.set_author(
        name=title,
        icon_url=server.icon.url if server.icon is not None else None,
    )
    embed.set_footer(
        text=f"Sent from {server.name} • Automated Staff Notice",
        icon_url=(
            runtime.client.user.display_avatar.url if runtime.client.user is not None else None
        ),
    )
    return embed


def official_message_embed(guild, recipient, message):
    template_values = {
        "user": recipient,
        "message": message,
        "guild": guild.name,
        "reason": "",
        "duration": "",
        "warning_count": "",
        "expires": "",
    }
    embed = discord.Embed(
        description=format_template(
            "dm",
            "body",
            **template_values,
        ),
        color=discord.Color(0xD92B2B),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_author(
        name=format_template("dm", "title", **template_values),
        icon_url=guild.icon.url if guild.icon is not None else None,
    )
    embed.set_footer(
        text=f"Sent from {guild.name} • Automated Staff Notice",
        icon_url=(
            runtime.client.user.display_avatar.url if runtime.client.user is not None else None
        ),
    )
    return embed


def protected_moderation_target(interaction, user):
    return (
        (runtime.client.user is not None and user.id == runtime.client.user.id)
        or user.id == interaction.user.id
        or user.top_role >= interaction.user.top_role
    )


async def send_moderation_dm(user, guild, template_name, **values):
    template_values = {
        "user": getattr(user, "mention", str(user)),
        "guild": guild.name,
        "reason": "",
        "duration": "",
        "warning_count": "",
        "expires": "",
        **values,
    }
    try:
        await user.send(
            embed=moderation_embed(
                guild,
                template_name=template_name,
                **template_values,
            )
        )
    except discord.Forbidden:
        return False
    return True


async def get_cached_banned_users(guild):
    async with runtime.unban_ban_cache_lock:
        now = time.monotonic()
        cached = runtime.unban_ban_cache.get(guild.id)
        if (
            cached is not None
            and now - cached[0] < runtime.UNBAN_BAN_CACHE_TTL_SECONDS
        ):
            return cached[1]

        banned_users = []
        async for entry in guild.bans(limit=1000):
            banned_users.append(entry.user)
        runtime.unban_ban_cache[guild.id] = (time.monotonic(), banned_users)
        return banned_users


async def invalidate_ban_cache(guild_id):
    async with runtime.unban_ban_cache_lock:
        runtime.unban_ban_cache.pop(guild_id, None)


class ModerationCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="dm", description="Send a direct message to a server member.")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        user="The server member to message.",
        message="The message to send.",
        use_embed="Send the message in a red embed.",
    )
    async def dm(self,
        interaction: discord.Interaction,
        user: discord.Member,
        message: str,
        use_embed: bool = True,
    ):
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message(
                "❌ Only server administrators can use this command.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        if user.bot:
            await interaction.followup.send(
                "⚠️ Cannot send a DM to a bot.",
                ephemeral=True,
            )
            return

        try:
            if use_embed:
                await user.send(
                    embed=official_message_embed(
                        interaction.guild,
                        user.mention,
                        message,
                    )
                )
            else:
                await user.send(
                    f"📨 **Message from Lunar Star:**\n\n{message}"
                )
        except discord.Forbidden:
            await interaction.followup.send(
                "❌ Could not send DM (the user may have server DMs disabled).",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            f"👃 *Sniffed a delivery route!* DM sent to {user.mention}!",
            ephemeral=True,
        )


    @app_commands.command(name="warn", description="Issue a warning to a server member.")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        user="The member to warn.",
        reason="The reason for the warning.",
    )
    async def warn(self,
        interaction: discord.Interaction,
        user: discord.Member,
        reason: str,
    ):
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message(
                "❌ Only server administrators can use this command.",
                ephemeral=True,
            )
            return

        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "⚠️ This command can only be used in a server.",
                ephemeral=True,
            )
            return
        if protected_moderation_target(interaction, user):
            await interaction.response.send_message(
                "❌ You cannot moderate yourself, the bot, or a member with an "
                "equal or higher top role.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            warning_count = await record_warning(user, interaction.user, reason)
        except (OSError, ValueError):
            logging.exception("Failed to record a warning for user %s.", user.id)
            await interaction.followup.send(
                "❌ Could not save this warning.",
                ephemeral=True,
            )
            return

        dm_sent = await send_moderation_dm(
            user,
            guild,
            "warn",
            reason=reason,
            warning_count=warning_count,
        )
        dm_note = (
            ""
            if dm_sent
            else " ⚠️ DMs were closed; the warning was recorded."
        )
        await interaction.followup.send(
            f"👃 *Sniff sniff...* Something smells sus here! "
            f"Warned {user.mention}. Total warnings: **{warning_count}**."
            f"{dm_note}",
            ephemeral=True,
        )


    @app_commands.command(
        name="kick",
        description="Kick a member and send a temporary removal notice.",
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        user="The member to kick.",
        reason="The reason for the kick.",
        duration="How long the member is being removed.",
    )
    async def kick(self,
        interaction: discord.Interaction,
        user: discord.Member,
        reason: str,
        duration: str = "Until further notice",
    ):
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message(
                "❌ Only server administrators can use this command.",
                ephemeral=True,
            )
            return

        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "⚠️ This command can only be used in a server.",
                ephemeral=True,
            )
            return
        if protected_moderation_target(interaction, user):
            await interaction.response.send_message(
                "❌ You cannot moderate yourself, the bot, or a member with an "
                "equal or higher top role.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        dm_sent = await send_moderation_dm(
            user,
            guild,
            "kick",
            reason=reason,
            duration=duration,
        )

        try:
            await user.kick(reason=reason)
        except discord.Forbidden:
            await interaction.followup.send(
                "❌ I could not kick this member. Check the bot's permissions "
                "and role hierarchy.",
                ephemeral=True,
            )
            return

        dm_note = "" if dm_sent else " ⚠️ Their DMs were closed."
        await interaction.followup.send(
            "👃 *Sniff sniff...* Something smells sus here! "
            f"Kicked {user.mention}.{dm_note}",
            ephemeral=True,
        )


    @app_commands.command(
        name="timeout",
        description="Temporarily restrict a member using Discord timeout.",
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        user="The member to timeout.",
        duration_minutes="Timeout duration in minutes (1-40320).",
        reason="The reason for the timeout.",
    )
    async def timeout(self,
        interaction: discord.Interaction,
        user: discord.Member,
        duration_minutes: app_commands.Range[int, 1, 40320],
        reason: str,
    ):
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message(
                "❌ Only server administrators can use this command.",
                ephemeral=True,
            )
            return

        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "⚠️ This command can only be used in a server.",
                ephemeral=True,
            )
            return
        if (
            (runtime.client.user is not None and user.id == runtime.client.user.id)
            or user.id == interaction.user.id
            or not user.top_role < interaction.user.top_role
        ):
            await interaction.response.send_message(
                "❌ You cannot timeout yourself, the bot, or a member with an "
                "equal or higher top role.",
                ephemeral=True,
            )
            return

        bot_member = guild.me
        if bot_member is None:
            await interaction.response.send_message(
                "❌ I could not verify my server permissions.",
                ephemeral=True,
            )
            return
        if not bot_member.guild_permissions.moderate_members:
            await interaction.response.send_message(
                "❌ I need the Moderate Members permission to apply timeouts.",
                ephemeral=True,
            )
            return
        if user.top_role >= bot_member.top_role:
            await interaction.response.send_message(
                "❌ My highest role must be above the target's highest role.",
                ephemeral=True,
            )
            return

        if not 1 <= duration_minutes <= 40320:
            await interaction.response.send_message(
                "❌ Timeout duration must be between 1 and 40320 minutes.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        expires_at = discord.utils.utcnow() + datetime.timedelta(
            minutes=duration_minutes
        )
        expires_unix = int(expires_at.timestamp())
        try:
            await user.timeout(
                datetime.timedelta(minutes=duration_minutes),
                reason=reason,
            )
        except discord.Forbidden:
            await interaction.followup.send(
                "❌ I could not timeout this member. Check the bot's permissions "
                "and role hierarchy.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            logging.exception("Failed to timeout user %s.", user.id)
            await interaction.followup.send(
                "❌ Discord could not apply the timeout.",
                ephemeral=True,
            )
            return

        dm_sent = await send_moderation_dm(
            user,
            guild,
            "timeout",
            reason=reason,
            duration=f"{duration_minutes} minutes",
            expires=f"<t:{expires_unix}:F>",
        )

        dm_note = "" if dm_sent else " ⚠️ Their DMs were closed."
        await interaction.followup.send(
            "👃 *Sniff sniff...* Something smells sus here! "
            f"Timed out {user.mention} for {duration_minutes} minutes.{dm_note}",
            ephemeral=True,
        )


    @app_commands.command(name="ban", description="Ban a member from the server.")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        user="The member to ban.",
        reason="The reason for the ban.",
        delete_message_days="Recent message history to delete (0-7 days).",
    )
    async def ban(self,
        interaction: discord.Interaction,
        user: discord.Member,
        reason: str,
        delete_message_days: app_commands.Range[int, 0, 7] = 0,
    ):
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message(
                "❌ Only server administrators can use this command.",
                ephemeral=True,
            )
            return

        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "⚠️ This command can only be used in a server.",
                ephemeral=True,
            )
            return
        if protected_moderation_target(interaction, user):
            await interaction.response.send_message(
                "❌ You cannot moderate yourself, the bot, or a member with an "
                "equal or higher top role.",
                ephemeral=True,
            )
            return
        if not 0 <= delete_message_days <= 7:
            await interaction.response.send_message(
                "❌ Message deletion must be between 0 and 7 days.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        dm_sent = await send_moderation_dm(
            user,
            guild,
            "ban",
            reason=reason,
            duration="",
        )

        try:
            await user.ban(
                reason=reason,
                delete_message_seconds=delete_message_days * 86400,
            )
        except discord.Forbidden:
            await interaction.followup.send(
                "❌ I could not ban this member. Check the bot's permissions "
                "and role hierarchy.",
                ephemeral=True,
            )
            return

        await invalidate_ban_cache(guild.id)
        dm_note = "" if dm_sent else " ⚠️ Their DMs were closed."
        await interaction.followup.send(
            "👃 *Sniff sniff...* Something smells sus here! "
            f"Banned {user.mention}.{dm_note}",
            ephemeral=True,
        )


    @app_commands.command(name="unban", description="Remove a server ban by user ID.")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        user="Choose a banned user by name or ID.",
        reason="The reason for removing the ban.",
    )
    async def unban(self,
        interaction: discord.Interaction,
        user: str,
        reason: str = "Unbanned by an administrator.",
    ):
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message(
                "❌ Only server administrators can use this command.",
                ephemeral=True,
            )
            return

        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "⚠️ This command can only be used in a server.",
                ephemeral=True,
            )
            return

        normalized_user_id = user.strip()
        if not normalized_user_id.isdigit() or int(normalized_user_id) <= 0:
            await interaction.response.send_message(
                "❌ Enter a valid numeric Discord user ID.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            await guild.unban(
                discord.Object(id=int(normalized_user_id)),
                reason=reason,
            )
        except discord.NotFound:
            await interaction.followup.send(
                "⚠️ That user is not currently banned.",
                ephemeral=True,
            )
            return
        except discord.Forbidden:
            await interaction.followup.send(
                "❌ I could not remove the ban. Check the bot's Ban Members "
                "permission.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            logging.exception("Failed to unban user %s.", normalized_user_id)
            await interaction.followup.send(
                "❌ Discord could not remove this ban.",
                ephemeral=True,
            )
            return

        await invalidate_ban_cache(guild.id)
        await interaction.followup.send(
            f"✅ Unbanned user ID `{normalized_user_id}`.",
            ephemeral=True,
        )


    @unban.autocomplete("user")
    async def unban_user_autocomplete(self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        if not interaction.user.guild_permissions.administrator:
            return []

        guild = interaction.guild
        if guild is None:
            return []

        query = current.strip().casefold()
        choices = []
        try:
            banned_users = await get_cached_banned_users(guild)
        except discord.Forbidden:
            logging.warning(
                "Cannot autocomplete /unban; the bot needs the Ban Members "
                "permission to list bans."
            )
            return []
        except discord.HTTPException:
            logging.exception("Failed to retrieve the server ban list.")
            return []

        for banned_user in banned_users:
            global_name = banned_user.global_name or ""
            searchable = (
                f"{banned_user.name} {global_name} {banned_user.id}"
            ).casefold()
            if query and query not in searchable:
                continue

            if global_name and global_name != banned_user.name:
                label = (
                    f"{global_name} (@{banned_user.name}) · {banned_user.id}"
                )
            else:
                label = f"{banned_user.name} · {banned_user.id}"
            choices.append(
                app_commands.Choice(
                    name=label[:100],
                    value=str(banned_user.id),
                )
            )
            if len(choices) == 25:
                break

        return choices


for _name in (
    "ModerationCog", "read_json_file", "write_json_file", "record_warning",
    "moderation_embed", "official_message_embed", "protected_moderation_target",
    "send_moderation_dm", "get_cached_banned_users", "invalidate_ban_cache",
):
    setattr(runtime, _name, globals()[_name])

async def setup(bot):
    await bot.add_cog(ModerationCog(bot))
