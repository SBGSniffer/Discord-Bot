import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import dotenv from "dotenv";

export const PROJECT_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
dotenv.config({ path: path.join(PROJECT_ROOT, ".env") });

function text(key: string): string {
  return process.env[key]?.trim() ?? "";
}

function idList(...keys: string[]): string[] {
  return [...new Set(keys.flatMap((key) => text(key).split(","))
    .map((value) => value.trim())
    .filter(Boolean))];
}

function optionalId(key: string): string | undefined {
  const value = text(key);
  if (!value) return undefined;
  if (!/^\d+$/.test(value)) throw new Error(`${key} must be a numeric Discord ID.`);
  return value;
}

function optionalHttpUrl(key: string): string | undefined {
  const value = text(key);
  if (!value) return undefined;
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    throw new Error(`${key} must be a valid HTTP(S) URL.`);
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") {
    throw new Error(`${key} must be a valid HTTP(S) URL.`);
  }
  return value;
}

function numericIds(key: string, values: string[], required = false): string[] {
  const invalid = values.filter((value) => !/^\d+$/.test(value));
  if (invalid.length) throw new Error(`${key} contains non-numeric role IDs.`);
  if (required && values.length === 0) throw new Error(`${key} must contain at least one role ID.`);
  return values;
}

export interface BotConfig {
  token: string;
  webtoonChannelId: string;
  instagramChannelId: string;
  welcomeChannelId?: string | undefined;
  welcomeBannerPath?: string | undefined;
  autoRoleId?: string | undefined;
  whoisChannelId?: string | undefined;
  emojiSbgId?: string | undefined;
  emojiRedId?: string | undefined;
  emojiSnifferId?: string | undefined;
  ownerRoleIds: string[];
  adminRoleIds: string[];
  logChannelId?: string | undefined;
  discordRoleId?: string | undefined;
  webtoonRoleId?: string | undefined;
  instagramRoleId?: string | undefined;
  momRoleId?: string | undefined;
  instagramCookie?: string | undefined;
  instagramSessionId?: string | undefined;
  instagramTargetUserId: string;
  botActivityType?: string | undefined;
  botActivityText?: string | undefined;
  botActivityImage?: string | undefined;
  botActivityStreamUrl?: string | undefined;
}

export function readConfig(validateRequired = true): BotConfig {
  const token = text("DISCORD_BOT_TOKEN");
  const webtoonChannelId = text("CHANNEL_WEBTOON_ID");
  const instagramChannelId = text("CHANNEL_IG_ID");
  const owners = idList("OWNER_ROLE_IDS", "OWNER_ROLE_ID");
  const admins = idList("ADMIN_ROLE_IDS", "ADMIN_ROLE_ID");
  const instagramTargetUserId = text("IG_TARGET_USER_ID") || "3136841621";
  if (!/^\d+$/.test(instagramTargetUserId)) throw new Error("IG_TARGET_USER_ID must be a numeric Instagram user ID.");
  const activityType = text("BOT_ACTIVITY_TYPE");
  if (activityType && !["custom", "playing", "watching", "listening", "streaming"].includes(activityType)) {
    throw new Error("BOT_ACTIVITY_TYPE must be custom, playing, watching, listening, or streaming.");
  }
  if (validateRequired) {
    if (!token) throw new Error("DISCORD_BOT_TOKEN is not configured in .env.");
    if (!webtoonChannelId || !instagramChannelId) {
      throw new Error("CHANNEL_WEBTOON_ID and CHANNEL_IG_ID must be configured.");
    }
    if (!owners.length && !admins.length) {
      throw new Error("Configure OWNER_ROLE_ID(S) or ADMIN_ROLE_ID(S).");
    }
  }
  for (const [key, value] of [
    ["CHANNEL_WEBTOON_ID", webtoonChannelId],
    ["CHANNEL_IG_ID", instagramChannelId],
  ]) {
    if (value && !/^\d+$/.test(value)) throw new Error(`${key} must be a numeric Discord channel ID.`);
  }
  return {
    token,
    webtoonChannelId,
    instagramChannelId,
    welcomeChannelId: text("WELCOME_CHANNEL_ID") || undefined,
    welcomeBannerPath: text("WELCOME_BANNER_PATH") || undefined,
    autoRoleId: optionalId("AUTO_ROLE_ID"),
    whoisChannelId: optionalId("WHOIS_CHANNEL_ID"),
    emojiSbgId: optionalId("EMOJI_SBG_ID"),
    emojiRedId: optionalId("EMOJI_RED_ID"),
    emojiSnifferId: optionalId("EMOJI_SNIFFER_ID"),
    ownerRoleIds: numericIds("OWNER_ROLE_IDS/OWNER_ROLE_ID", owners),
    adminRoleIds: numericIds("ADMIN_ROLE_IDS/ADMIN_ROLE_ID", admins),
    logChannelId: optionalId("LOG_CHANNEL_ID"),
    discordRoleId: optionalId("DISCORD_ROLE_ID"),
    webtoonRoleId: optionalId("ROLE_WEBTOON_ID"),
    instagramRoleId: optionalId("ROLE_IG_ID"),
    momRoleId: optionalId("MOM_ROLE_ID"),
    instagramCookie: text("IG_COOKIE") || undefined,
    instagramSessionId: text("IG_SESSIONID") || undefined,
    instagramTargetUserId,
    botActivityType: activityType || undefined,
    botActivityText: text("BOT_ACTIVITY_TEXT") || undefined,
    botActivityImage: text("BOT_ACTIVITY_IMAGE") || undefined,
    botActivityStreamUrl: optionalHttpUrl("BOT_ACTIVITY_STREAM_URL"),
  };
}

export function configFileExists(): boolean {
  return existsSync(path.join(PROJECT_ROOT, ".env"));
}
