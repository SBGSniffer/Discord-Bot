import {
  ContainerBuilder,
  MessageFlags,
  SeparatorBuilder,
  TextDisplayBuilder,
  type Client,
  type GuildMember,
} from "discord.js";
import type { BotConfig } from "../config/env.js";
import { DATA_DIR } from "../utils/state.js";
import { readFile } from "node:fs/promises";
import path from "node:path";

export function recentLogTail(maxChars = 1400): Promise<string> {
  return readFile(path.join(DATA_DIR, "bot.log"), "utf8")
    .then((contents) => {
      const text = contents.split(/\r?\n/).filter(Boolean).slice(-15).join("\n")
        || "No log lines are available.";
      if (text.length <= maxChars) return `\`\`\`text\n${text}\n\`\`\``;
      return `\`\`\`text\n[...truncated...]\n${text.slice(-(maxChars - 20))}\n\`\`\``;
    })
    .catch((error: NodeJS.ErrnoException) => {
      if (error.code !== "ENOENT") throw error;
      return "```text\nLog file is unavailable.\n```";
    });
}

export function adminAlertContainer(title: string, description: string): ContainerBuilder {
  return new ContainerBuilder()
    .setAccentColor(0xd92b2b)
    .addTextDisplayComponents(new TextDisplayBuilder().setContent(`### ⚠️ ${title}`))
    .addSeparatorComponents(new SeparatorBuilder())
    .addTextDisplayComponents(new TextDisplayBuilder().setContent(description));
}

export async function sendAdminAlert(
  client: Client,
  config: BotConfig,
  title: string,
  description: string,
): Promise<void> {
  const alert = adminAlertContainer(title, description);
  const logTask = (async () => {
    if (config.logChannelId) {
      const channel = await client.channels.fetch(config.logChannelId!);
      if (!channel?.isTextBased() || !("send" in channel)) {
        throw new TypeError(`LOG_CHANNEL_ID ${config.logChannelId} is not a message channel.`);
      }
      await channel.send({ components: [alert], flags: MessageFlags.IsComponentsV2 });
    }
  })();
  const ownerTask = (async () => {
    const recipients = new Map<string, GuildMember>();
    const eligibleRoles = new Set(config.ownerRoleIds.length ? config.ownerRoleIds : config.adminRoleIds);
    if (!eligibleRoles.size) console.warn("No owner or admin role IDs are configured for alerts.");
    for (const guild of client.guilds.cache.values()) {
      const members = await guild.members.fetch();
      for (const member of members.values()) {
        if (!member.user.bot && member.roles.cache.some((role) => eligibleRoles.has(role.id))) {
          recipients.set(member.id, member);
        }
      }
    }
    const results = await Promise.allSettled([...recipients.values()].map((member) =>
      member.send({ components: [adminAlertContainer(title, description)], flags: MessageFlags.IsComponentsV2 })));
    for (const result of results) {
      if (result.status === "rejected") console.error("Owner DM alert delivery failed:", result.reason);
    }
    if (!recipients.size) console.warn("Admin alert did not find any owner-role recipients.");
  })();
  const results = await Promise.allSettled([logTask, ownerTask]);
  for (const result of results) {
    if (result.status === "rejected") console.error("Admin alert delivery failed:", result.reason);
  }
}
