import {
  AudioPlayerStatus,
  createAudioPlayer,
  createAudioResource,
  entersState,
  joinVoiceChannel,
  NoSubscriberBehavior,
  StreamType,
  VoiceConnectionStatus,
  type VoiceConnection,
} from "@discordjs/voice";
import sodium from "libsodium-wrappers";
import { Readable } from "node:stream";
import type { Client, VoiceBasedChannel } from "discord.js";

await sodium.ready;

const KEEPALIVE_MS = 15_000;
const RECOVERY_TIMEOUT_MS = 5_000;
const SILENCE_PACKET = Buffer.from([0xf8, 0xff, 0xfe]);

let connection: VoiceConnection | undefined;
let targetChannelId: string | undefined;
let connecting: Promise<VoiceConnection> | undefined;
let keepalivePlayer: ReturnType<typeof createAudioPlayer> | undefined;
let keepaliveStream: Readable | undefined;
let keepaliveConnection: VoiceConnection | undefined;
let gatewayClient: Client | undefined;
let reconnectTask: Promise<void> | undefined;

export function getVoiceTarget(): string | undefined {
  return targetChannelId;
}

export function setVoiceTarget(channelId: string | undefined): void {
  targetChannelId = channelId;
}

function beginKeepalive(active: VoiceConnection): void {
  if (keepaliveConnection === active && keepalivePlayer?.state.status !== AudioPlayerStatus.Idle) return;
  keepalivePlayer?.stop(true);
  keepaliveStream?.destroy();
  keepaliveConnection = active;
  keepalivePlayer = createAudioPlayer({ behaviors: { noSubscriber: NoSubscriberBehavior.Play } });
  keepaliveStream = Readable.from((async function* () {
    while (active.state.status !== VoiceConnectionStatus.Destroyed) {
      yield SILENCE_PACKET;
      await new Promise((resolve) => setTimeout(resolve, KEEPALIVE_MS));
    }
  })());
  keepalivePlayer.play(createAudioResource(keepaliveStream, { inputType: StreamType.Opus }));
  active.subscribe(keepalivePlayer);
  keepalivePlayer.on("error", (error) => console.error("Voice keepalive failed:", error));
  keepalivePlayer.on(AudioPlayerStatus.Idle, () => {
    if (active.state.status !== VoiceConnectionStatus.Destroyed) {
      console.error("Voice keepalive player stopped unexpectedly.");
    }
  });
}

export async function joinVoice(channel: VoiceBasedChannel): Promise<VoiceConnection> {
  if (connecting) return connecting;
  gatewayClient = channel.client;
  connecting = (async () => {
    const existing = connection;
    if (existing && existing.state.status !== VoiceConnectionStatus.Destroyed) {
      if (existing.joinConfig.channelId === channel.id) {
        return existing;
      }
      existing.destroy();
    }
    const joined = joinVoiceChannel({
      channelId: channel.id,
      guildId: channel.guild.id,
      adapterCreator: channel.guild.voiceAdapterCreator,
      selfDeaf: true,
      selfMute: false,
    });
    connection = joined;
    targetChannelId = channel.id;
    joined.on("stateChange", (_oldState, newState) => {
      if (newState.status === VoiceConnectionStatus.Ready) beginKeepalive(joined);
      if (newState.status === VoiceConnectionStatus.Disconnected) {
        void recoverConnection(joined);
      }
    });
    return joined;
  })().finally(() => {
    connecting = undefined;
  });
  return connecting;
}

async function recoverConnection(active: VoiceConnection): Promise<void> {
  try {
    await Promise.race([
      entersState(active, VoiceConnectionStatus.Signalling, RECOVERY_TIMEOUT_MS),
      entersState(active, VoiceConnectionStatus.Connecting, RECOVERY_TIMEOUT_MS),
    ]);
  } catch {
    if (active !== connection || active.state.status === VoiceConnectionStatus.Destroyed) return;
    active.destroy();
    connection = undefined;
    console.warn(`Voice connection to ${targetChannelId ?? "unknown"} was lost; waiting for reconnect.`);
    void reconnectSavedTarget();
  }
}

function reconnectSavedTarget(): Promise<void> {
  if (reconnectTask) return reconnectTask;
  reconnectTask = (async () => {
    let delay = 200;
    while (targetChannelId && gatewayClient?.isReady()) {
      try {
        const channel = await gatewayClient.channels.fetch(targetChannelId);
        if (!channel?.isVoiceBased()) throw new TypeError(`Saved voice channel ${targetChannelId} is not a voice channel.`);
        await joinVoice(channel);
        return;
      } catch (error) {
        console.error(`Voice reconnection failed; retrying in ${delay}ms:`, error);
        await new Promise((resolve) => setTimeout(resolve, delay));
        delay = Math.min(delay * 2, 10_000);
      }
    }
  })().finally(() => { reconnectTask = undefined; });
  return reconnectTask;
}

export async function leaveVoice(): Promise<void> {
  targetChannelId = undefined;
  keepalivePlayer?.stop(true);
  keepaliveStream?.destroy();
  keepalivePlayer = undefined;
  keepaliveStream = undefined;
  keepaliveConnection = undefined;
  connection?.destroy();
  connection = undefined;
}

export async function restoreVoice(channel: VoiceBasedChannel): Promise<void> {
  await joinVoice(channel);
}

export function isVoiceConnected(): boolean {
  return connection?.state.status === VoiceConnectionStatus.Ready;
}
