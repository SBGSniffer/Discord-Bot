import { readFile, stat } from "node:fs/promises";
import path from "node:path";
import sharp from "sharp";
import type { GuildMember, PartialGuildMember } from "discord.js";
import { readConfig, PROJECT_ROOT } from "../config/env.js";
import { renderAnimatedMemberCard, renderMemberCard } from "./imageService.js";
import { formatTemplate, getTemplates } from "../utils/templates.js";

const EMOJI_IDS = [
  "1585800456289132564",
  "1585800393538019461",
  "1585800308125077615",
  "1585800480318165032",
  "1585800354963136663",
  "1585800428539478229",
];
let cachedBanner: { key: string; data: Buffer; animated: boolean } | undefined;

export function invalidateWelcomeBannerCache(): void {
  cachedBanner = undefined;
}

async function bannerBytes(): Promise<{ data: Buffer; animated: boolean }> {
  const config = readConfig(false);
  const templates = await getTemplates();
  const saved = templates.welcome_banner_path;
  const source = typeof saved === "string" && saved.trim()
    ? saved
    : config.welcomeBannerPath || path.join("assets", "welcome_banner.jpg");
  const url = /^https?:\/\//i.test(source);
  const filePath = path.isAbsolute(source) ? source : path.join(PROJECT_ROOT, source);
  const modified = url ? 0 : (await stat(filePath)).mtimeMs;
  const cacheKey = `${source}:${modified}`;
  if (cachedBanner?.key === cacheKey) return { ...cachedBanner, data: Buffer.from(cachedBanner.data) };
  const response = url ? await fetch(source, { signal: AbortSignal.timeout(30_000) }) : undefined;
  if (response && !response.ok) throw new Error(`Welcome banner request returned ${response.status}.`);
  const data = response ? Buffer.from(await response.arrayBuffer()) : await readFile(filePath);
  const metadata = await sharp(data, { animated: true }).metadata();
  const result = { key: cacheKey, data, animated: metadata.format === "gif" && (metadata.pages ?? 1) > 1 };
  cachedBanner = result;
  return { ...result, data: Buffer.from(result.data) };
}

async function resolveEmoji(id: string, guild: GuildMember["guild"]): Promise<string> {
  const emoji = guild.emojis.cache.get(id);
  return emoji ? emoji.toString() : `<:e:${id}>`;
}

async function memberCard(member: GuildMember | PartialGuildMember, isWelcome: boolean): Promise<Buffer> {
  const avatarResponse = await fetch(member.displayAvatarURL({ extension: "png", size: 256 }));
  if (!avatarResponse.ok) throw new Error(`Member avatar request returned ${avatarResponse.status}.`);
  const avatar = Buffer.from(await avatarResponse.arrayBuffer());
  let banner: { data: Buffer; animated: boolean };
  try {
    banner = await bannerBytes();
  } catch (error) {
    console.warn("Could not load welcome banner; using a solid crimson background:", error);
    banner = {
      data: await sharp({ create: { width: 900, height: 450, channels: 3, background: { r: 43, g: 9, b: 9 } } }).png().toBuffer(),
      animated: false,
    };
  }
  const count = member.guild.memberCount;
  return banner.animated
    ? renderAnimatedMemberCard(banner.data, avatar, member.displayName, count, isWelcome)
    : renderMemberCard(banner.data, avatar, member.displayName, count, isWelcome);
}

export async function welcomeMember(member: GuildMember): Promise<void> {
  if (member.user.bot) return;
  const config = readConfig(false);
  if (config.autoRoleId) {
    const role = member.guild.roles.cache.get(config.autoRoleId);
    if (role) {
      try {
        await member.roles.add(role, "Auto-role on join");
      } catch (error) {
        console.error(`Could not assign auto-role to ${member.id}:`, error);
      }
    } else {
      console.warn(`AUTO_ROLE_ID ${config.autoRoleId} was not found in guild ${member.guild.id}.`);
    }
  }
  if (!config.welcomeChannelId) return;
  const channel = await member.client.channels.fetch(config.welcomeChannelId);
  if (!channel?.isTextBased() || !("send" in channel)) {
    throw new TypeError("WELCOME_CHANNEL_ID does not identify a text channel.");
  }
  if (!("guild" in channel) || channel.guild.id !== member.guild.id) {
    throw new TypeError("WELCOME_CHANNEL_ID must belong to the member's server.");
  }
  const emojiLine = (await Promise.all(EMOJI_IDS.map((id) => resolveEmoji(id, member.guild)))).join(" ");
  const content = await formatTemplate("welcome", "message", {
    member_mention: member.toString(),
    user: member.displayName,
    user_mention: member.toString(),
    display_name: member.displayName,
    guild: member.guild.name,
    emoji_line: emojiLine,
  });
  try {
    const image = await memberCard(member, true);
    const ext = (await sharp(image).metadata()).format === "gif" ? "gif" : "png";
    await channel.send({ content, files: [{ attachment: image, name: `welcome.${ext}` }] });
  } catch (error) {
    console.error(`Could not generate welcome card for ${member.id}; sending text only:`, error);
    await channel.send({ content });
  }
}

export async function farewellMember(member: GuildMember | PartialGuildMember): Promise<void> {
  if (member.user.bot) return;
  const config = readConfig(false);
  if (!config.welcomeChannelId) return;
  const channel = await member.client.channels.fetch(config.welcomeChannelId);
  if (!channel?.isTextBased() || !("send" in channel)) {
    throw new TypeError("WELCOME_CHANNEL_ID does not identify a text channel.");
  }
  if (!("guild" in channel) || channel.guild.id !== member.guild.id) {
    throw new TypeError("WELCOME_CHANNEL_ID must belong to the member's server.");
  }
  const emojiLine = (await Promise.all(EMOJI_IDS.slice(0, 3).map((id) => resolveEmoji(id, member.guild)))).join(" ");
  const content = await formatTemplate("leave", "message", {
    member_mention: member.toString(),
    user: member.displayName,
    user_mention: member.toString(),
    display_name: member.displayName,
    guild: member.guild.name,
    emoji_line: emojiLine,
  });
  try {
    const image = await memberCard(member, false);
    const ext = (await sharp(image).metadata()).format === "gif" ? "gif" : "png";
    await channel.send({ content, files: [{ attachment: image, name: `goodbye.${ext}` }] });
  } catch (error) {
    console.error(`Could not generate leave card for ${member.id}; sending text only:`, error);
    await channel.send({ content });
  }
}
