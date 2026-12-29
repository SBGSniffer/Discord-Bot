import asyncio
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from zoneinfo import ZoneInfo

import discord
from discord.ext import commands

from utils.components_v2 import build_admin_alert_card

import cogs.sniffer_cog as runtime


intents = discord.Intents.default()
intents.voice_states = True
intents.members = True
intents.message_content = True

VOICE_RECONNECT_WATCHDOG_INTERVAL_SECONDS = 60
HEARTBEAT_INTERVAL_SECONDS = 60
DOWNTIME_ALERT_THRESHOLD_SECONDS = 90
WIB_TIMEZONE = ZoneInfo("Asia/Jakarta")


class _MaintenanceFileFilter(logging.Filter):
    def filter(self, record):
        return (
            record.levelno >= logging.WARNING
            or record.name.startswith("bot.maintenance")
        )


def configure_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s: %(message)s",
    )
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    if any(
        getattr(handler, "_sbg_bot_file_handler", False)
        for handler in root_logger.handlers
    ):
        return

    runtime.DATA_DIR.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(
        runtime.DATA_DIR / "bot.log",
        maxBytes=1024 * 1024,
        backupCount=0,
        encoding="utf-8",
    )
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s: %(message)s")
    )
    file_handler.addFilter(_MaintenanceFileFilter())
    file_handler._sbg_bot_file_handler = True
    root_logger.addHandler(file_handler)


class SnifferBot(commands.Bot):
    async def setup_hook(self):
        for extension in runtime.COG_EXTENSIONS:
            await self.load_extension(extension)

        admin_cog = self.get_cog("AdminCog")
        if admin_cog is None:
            raise RuntimeError("The AdminCog extension did not load.")
        view = admin_cog_module.WhoIsView()
        self.add_view(view)
        admin_cog.register_persistent_view(view)
        runtime.whois_view_registered = True


bot = SnifferBot(command_prefix="!", intents=intents)
client = bot
runtime.BOT_STARTED_AT = time.monotonic()
runtime.SnifferBot = SnifferBot
runtime.bot = bot
runtime.client = bot
runtime.tree = bot.tree
runtime.intents = intents
admin_cog_module = None


async def restore_voice_connection_if_needed():
    try:
        state = runtime.load_state()
    except (OSError, ValueError, TypeError):
        logging.warning(
            "Could not read saved voice channel for the reconnect watchdog.",
            exc_info=True,
        )
        return

    if (
        not isinstance(state, dict)
        or state.get("target_voice_channel_id") is None
    ):
        return
    if any(voice_client.is_connected() for voice_client in bot.voice_clients):
        return

    admin_cog = bot.get_cog("AdminCog")
    if admin_cog is None:
        admin_cog = runtime._compatibility_admin_cog
    if admin_cog is None:
        return

    restore_task = runtime.voice_restore_task
    if restore_task is not None and not restore_task.done():
        return

    runtime.voice_restore_task = asyncio.create_task(
        admin_cog.restore_saved_voice_connection()
    )
    await runtime.voice_restore_task


async def voice_reconnect_watchdog():
    while not bot.is_closed():
        await asyncio.sleep(VOICE_RECONNECT_WATCHDOG_INTERVAL_SECONDS)
        if bot.is_closed():
            return
        await restore_voice_connection_if_needed()


def _write_heartbeat():
    state = runtime.load_state()
    if not isinstance(state, dict):
        raise ValueError("Saved tracker state must be a JSON object.")
    state["last_heartbeat_ts"] = datetime.now(timezone.utc).isoformat()
    runtime.save_state(state)


async def heartbeat_loop():
    while not bot.is_closed():
        await asyncio.sleep(HEARTBEAT_INTERVAL_SECONDS)
        if bot.is_closed():
            return
        try:
            _write_heartbeat()
        except (OSError, ValueError, TypeError):
            logging.warning(
                "Could not save the bot heartbeat.",
                exc_info=True,
            )


def _format_downtime(seconds):
    total_seconds = max(0, int(seconds))
    days, remainder = divmod(total_seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, seconds = divmod(remainder, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours or days:
        parts.append(f"{hours}h")
    if minutes or hours or days:
        parts.append(f"{minutes}m")
    parts.append(f"{seconds}s")
    return " ".join(parts)


async def send_downtime_recovery_alert():
    try:
        state = runtime.load_state()
    except (OSError, ValueError, TypeError):
        logging.warning(
            "Could not read the last heartbeat for downtime recovery alert.",
            exc_info=True,
        )
        return

    last_heartbeat = state.get("last_heartbeat_ts")
    if not isinstance(last_heartbeat, str) or not last_heartbeat.strip():
        return
    try:
        last_seen = datetime.fromisoformat(
            last_heartbeat.strip().replace("Z", "+00:00")
        )
    except ValueError:
        logging.warning("Saved heartbeat timestamp is invalid.")
        return
    if last_seen.tzinfo is None:
        last_seen = last_seen.replace(tzinfo=timezone.utc)

    now = datetime.now(timezone.utc)
    downtime_seconds = (
        now - last_seen.astimezone(timezone.utc)
    ).total_seconds()
    if downtime_seconds <= DOWNTIME_ALERT_THRESHOLD_SECONDS:
        return

    last_seen_wib = last_seen.astimezone(WIB_TIMEZONE).strftime(
        "%Y-%m-%d %H:%M:%S WIB"
    )
    description = (
        f"**Last Seen Alive (WIB):** {last_seen_wib}\n"
        f"**Estimated Downtime Duration:** "
        f"{_format_downtime(downtime_seconds)}\n\n"
        f"**Recent bot logs:**\n{runtime.read_recent_log_tail()}"
    )
    await runtime.send_admin_alert(
        bot,
        build_admin_alert_card("Bot recovered after downtime", description),
    )


@bot.event
async def on_ready():
    is_first_ready = runtime.startup_was_instant_restart is None
    if is_first_ready:
        runtime.startup_was_instant_restart = (
            runtime.RESTART_NOTIFY_PATH.exists()
        )
        logging.getLogger("bot.maintenance").info(
            "Bot startup completed; logged in as %s.",
            bot.user,
        )
        await send_downtime_recovery_alert()

    logging.info("👃 *Sniff sniff...* Logged in as %s", bot.user)
    logging.info(
        "👃 *Sniff sniff...* Member events enabled=%s; welcome channel=%s.",
        bot.intents.members,
        runtime.WELCOME_CHANNEL_ID,
    )

    if runtime.heartbeat_task is None or runtime.heartbeat_task.done():
        try:
            _write_heartbeat()
        except (OSError, ValueError, TypeError):
            logging.warning(
                "Could not save the initial bot heartbeat.",
                exc_info=True,
            )
        runtime.heartbeat_task = asyncio.create_task(heartbeat_loop())

    target_channel_id = runtime.target_voice_channel_id
    if target_channel_id is not None:
        target_channel = bot.get_channel(target_channel_id)
        if target_channel is not None and hasattr(target_channel, "members"):
            runtime.voice_channel_was_occupied = bool(target_channel.members)

    admin_cog = bot.get_cog("AdminCog")
    if admin_cog is None:
        admin_cog = runtime._compatibility_admin_cog

    if is_first_ready:
        if admin_cog is not None:
            await admin_cog.restore_saved_activity()
    if runtime.WELCOME_BACKGROUND is None:
        await asyncio.to_thread(runtime.get_welcome_background)

    if runtime.voice_restore_task is None or runtime.voice_restore_task.done():
        if admin_cog is not None:
            runtime.voice_restore_task = asyncio.create_task(
                admin_cog.restore_saved_voice_connection()
            )
    if (
        runtime.voice_watchdog_task is None
        or runtime.voice_watchdog_task.done()
    ):
        runtime.voice_watchdog_task = asyncio.create_task(
            voice_reconnect_watchdog()
        )

    if not runtime.whois_view_registered and admin_cog is not None:
        view = admin_cog_module.WhoIsView()
        bot.add_view(view)
        admin_cog.register_persistent_view(view)
        runtime.whois_view_registered = True
    update_panel = getattr(
        runtime,
        "update_whois_panel",
        admin_cog.update_whois_panel if admin_cog is not None else None,
    )
    if update_panel is not None:
        await update_panel()

    if not runtime.commands_synced:
        await bot.tree.sync()
        runtime.commands_synced = True

    if runtime.RESTART_NOTIFY_PATH.exists():
        try:
            restart_context = json.loads(
                runtime.RESTART_NOTIFY_PATH.read_text(encoding="utf-8")
            )
            runtime.RESTART_NOTIFY_PATH.unlink()
            user_id = int(restart_context["user_id"])
            wake_up_message = (
                f"👃 *Sniff sniff...* <@{user_id}>, I'm back on the trail! "
                "Made it through the midnight Phantom Realm shift; the nose "
                "is calibrated and sniffing fresh drops again. 🚌🟢"
            )
            application_id = restart_context.get("application_id")
            interaction_token = restart_context.get("interaction_token")
            if application_id and interaction_token:
                webhook = discord.Webhook.partial(
                    id=int(application_id),
                    token=interaction_token,
                    client=bot,
                )
                await webhook.edit_message(
                    "@original",
                    content=wake_up_message,
                )
            else:
                logging.warning(
                    "Restart notification has no interaction token; "
                    "sending the wake-up message by private DM."
                )
                user = bot.get_user(user_id)
                if user is None:
                    user = await bot.fetch_user(user_id)
                await user.send(wake_up_message)
        except (
            discord.DiscordException,
            OSError,
            ValueError,
            TypeError,
            KeyError,
            json.JSONDecodeError,
        ):
            logging.warning(
                "Could not send the restart wake-up message.",
                exc_info=True,
            )


def main():
    configure_logging()
    runtime.load_config_from_environment()
    bot.run(os.environ["DISCORD_BOT_TOKEN"])


if __name__ != "__main__":
    import cogs.admin_cog as admin_cog_module

    runtime.admin_cog_module = admin_cog_module
    runtime.main = main
    runtime.on_ready = on_ready
    runtime.restore_voice_connection_if_needed = (
        restore_voice_connection_if_needed
    )
    runtime.voice_reconnect_watchdog = voice_reconnect_watchdog
    runtime.heartbeat_loop = heartbeat_loop
    runtime.send_downtime_recovery_alert = send_downtime_recovery_alert
    runtime.bind_compatibility_api(bot)
    sys.modules[__name__] = runtime
else:
    import cogs.admin_cog as admin_cog_module

    runtime.admin_cog_module = admin_cog_module
    runtime.main = main
    runtime.on_ready = on_ready
    runtime.restore_voice_connection_if_needed = (
        restore_voice_connection_if_needed
    )
    runtime.voice_reconnect_watchdog = voice_reconnect_watchdog
    runtime.heartbeat_loop = heartbeat_loop
    runtime.send_downtime_recovery_alert = send_downtime_recovery_alert
    main()
