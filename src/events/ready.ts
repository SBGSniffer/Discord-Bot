import {
  ActivityType,
  Events,
  ActionRowBuilder,
  ButtonBuilder,
  ButtonStyle,
  ContainerBuilder,
  MessageFlags,
  SeparatorBuilder,
  TextDisplayBuilder,
  type Client,
  type VoiceBasedChannel,
} from "discord.js";
import { readConfig } from "../config/env.js";
import { sendAdminAlert, recentLogTail } from "../services/alertService.js";
import { startMonitors } from "../services/monitorService.js";
import { getVoiceTarget, restoreVoice, setVoiceTarget } from "../services/voiceService.js";
import { loadState, saveState } from "../utils/state.js";
import { updateWhoisPanel } from "../commands/public.js";

const WIB = "Asia/Jakarta";

function startupActivity(client: Client, config: ReturnType<typeof readConfig>): void {
  const type = config.botActivityType || "watching";
  const text = config.botActivityText || "Trapped in the Phantom Realm";
  const activityType: Record<string, ActivityType> = {
    playing: ActivityType.Playing,
    watching: ActivityType.Watching,
    listening: ActivityType.Listening,
    streaming: ActivityType.Streaming,
  };
  const activity: {
    name: string;
    type: ActivityType;
    url?: string;
    assets?: { large_image: string };
  } = { name: text, type: activityType[type] ?? ActivityType.Watching };
  if (type === "streaming" && config.botActivityStreamUrl) activity.url = config.botActivityStreamUrl;
  if (config.botActivityImage) activity.assets = { large_image: config.botActivityImage };
  client.user?.setActivity(activity);
}

function elapsed(seconds: number): string {
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const remainder = Math.floor(seconds % 60);
  return [days ? `${days}d` : "", hours || days ? `${hours}h` : "", minutes || hours || days ? `${minutes}m` : "", `${remainder}s`].filter(Boolean).join(" ");
}

async function onReady(client: Client): Promise<void> {
  const config = readConfig();
  console.info(`Logged in as ${client.user?.tag ?? "unknown user"}`);
  const state = await loadState();
  const previousHeartbeat = typeof state.last_heartbeat_ts === "string"
    ? new Date(state.last_heartbeat_ts).getTime()
    : Number.NaN;
  const activity = state.activity_config;
  if (activity && typeof activity === "object" && !Array.isArray(activity)) {
    const saved = activity as Record<string, unknown>;
    if (saved.enabled === false) {
      client.user?.setActivity();
    } else if (saved.enabled === true && typeof saved.text === "string" && typeof saved.type === "string") {
      const type = saved.type === "streaming" ? ActivityType.Streaming
        : saved.type === "watching" ? ActivityType.Watching
          : saved.type === "listening" ? ActivityType.Listening
            : saved.type === "custom" ? ActivityType.Custom : ActivityType.Playing;
      const savedActivity: {
        name: string;
        type: ActivityType;
        url?: string;
        assets?: { large_image: string };
        timestamps?: { start: number };
      } = { name: saved.text, type };
      if (type === ActivityType.Streaming && typeof saved.streaming_url === "string") savedActivity.url = saved.streaming_url;
      if (typeof saved.image_asset === "string") savedActivity.assets = { large_image: saved.image_asset };
      if (typeof state.activity_started_at === "number") savedActivity.timestamps = { start: state.activity_started_at };
      client.user?.setActivity(savedActivity);
    } else startupActivity(client, config);
  } else startupActivity(client, config);
  state.last_heartbeat_ts = new Date().toISOString();
  await saveState(state);

  const heartbeat = setInterval(() => {
    void loadState()
      .then((saved) => {
        saved.last_heartbeat_ts = new Date().toISOString();
        return saveState(saved);
      })
      .catch((error) => console.error("Could not save bot heartbeat:", error));
  }, 60_000);
  heartbeat.unref();

  if (state.target_voice_channel_id !== undefined) {
    const channelId = String(state.target_voice_channel_id);
    setVoiceTarget(channelId);
    const channel = await client.channels.fetch(channelId);
    if (channel?.isVoiceBased()) {
      await restoreVoice(channel as VoiceBasedChannel).catch((error) => {
        console.error(`Could not restore voice channel ${channelId}:`, error);
      });
    }
  }

  if (Number.isFinite(previousHeartbeat)) {
    const downtime = (Date.now() - previousHeartbeat) / 1000;
    if (Number.isFinite(downtime) && downtime > 90) {
      const timestamp = new Date(previousHeartbeat).toLocaleString("sv-SE", { timeZone: WIB });
      await sendAdminAlert(
        client,
        config,
        "Bot recovered after downtime",
        `**Last Seen Alive (WIB):** ${timestamp} WIB\n**Estimated Downtime Duration:** ${elapsed(downtime)}\n\n**Recent bot logs:**\n${await recentLogTail()}`,
      );
    }
  }
  if (config.whoisChannelId) {
    await updateWhoisPanel(client).catch((error) => console.error("Could not refresh the Who Is panel:", error));
  }
  startMonitors(client);
}

export function registerReadyEvent(client: Client): void {
  client.once(Events.ClientReady, (readyClient) => {
    void onReady(readyClient).catch((error) => {
      console.error("Bot ready initialization failed:", error);
    });
  });
}

export { onReady };
