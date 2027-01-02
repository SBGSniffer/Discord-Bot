import {
  EmbedBuilder,
  type ChatInputCommandInteraction,
  type Client,
  type GuildMember,
  type User,
} from "discord.js";
import { readFile, rename, writeFile, mkdir } from "node:fs/promises";
import { readConfig } from "../config/env.js";
import { formatTemplate } from "../utils/templates.js";
import { statePath } from "../utils/state.js";

interface WarningEntry {
  reason: string;
  moderator: { id: string; name: string };
  timestamp: string;
}
const banCache = new Map<string, { readAt: number; users: User[] }>();
let warningWriteQueue: Promise<void> = Promise.resolve();

async function readWarnings(): Promise<Record<string, WarningEntry[]>> {
  try {
    const parsed: unknown = JSON.parse(await readFile(statePath("warnings.json"), "utf8"));
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new TypeError("warnings.json must contain a JSON object.");
    return parsed as Record<string, WarningEntry[]>;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return {};
    throw error;
  }
}

async function saveWarnings(value: Record<string, WarningEntry[]>): Promise<void> {
  await mkdir(statePath(), { recursive: true });
  const temporary = statePath(`warnings.${process.pid}.tmp`);
  try {
    await writeFile(temporary, `${JSON.stringify(value, null, 2)}\n`, "utf8");
    await rename(temporary, statePath("warnings.json"));
  } catch (error) {
    const { unlink } = await import("node:fs/promises");
    await unlink(temporary).catch(() => undefined);
    throw error;
  }
}

async function addWarning(
  user: GuildMember,
  moderator: User,
  reason: string,
): Promise<number> {
  let count = 0;
  const operation = warningWriteQueue.then(async () => {
    const warnings = await readWarnings();
    const history = warnings[user.id] ?? [];
    history.push({
      reason,
      moderator: { id: moderator.id, name: moderator.tag },
      timestamp: new Date().toISOString().replace("Z", "+00:00"),
    });
    warnings[user.id] = history;
    await saveWarnings(warnings);
    count = history.length;
  });
  warningWriteQueue = operation.catch(() => undefined);
  await operation;
  return count;
}

function isAdministrator(interaction: ChatInputCommandInteraction): boolean {
  return interaction.inGuild() && interaction.memberPermissions?.has("Administrator") === true;
}

function protectedTarget(interaction: ChatInputCommandInteraction, target: GuildMember): boolean {
  const actor = interaction.member as GuildMember;
  return target.id === interaction.user.id
    || target.id === interaction.client.user?.id
    || target.roles.highest.comparePositionTo(actor.roles.highest) >= 0;
}

async function notice(
  user: User | GuildMember,
  guild: NonNullable<ChatInputCommandInteraction["guild"]>,
  type: "warn" | "timeout" | "kick" | "ban",
  values: Record<string, string | number>,
): Promise<boolean> {
  const title = await formatTemplate(type, "title", values);
  const description = await formatTemplate(type, "body", values);
  const iconURL = guild.iconURL();
  const botAvatar = user.client.user?.displayAvatarURL();
  const embed = new EmbedBuilder().setColor(0xd92b2b).setAuthor({
    name: title,
    ...(iconURL ? { iconURL } : {}),
  }).setDescription(description).setFooter({
    text: `Sent from ${guild.name} • Automated Staff Notice`,
    ...(botAvatar ? { iconURL: botAvatar } : {}),
  }).setTimestamp();
  try {
    await user.send({ embeds: [embed] });
    return true;
  } catch (error) {
    if (error && typeof error === "object" && "code" in error && error.code === 50007) return false;
    throw error;
  }
}

export async function executeModeration(
  interaction: ChatInputCommandInteraction,
  client: Client,
): Promise<void> {
  const command = interaction.commandName;
  if (!isAdministrator(interaction)) {
    await interaction.reply({ content: "❌ Only server administrators can use this command.", ephemeral: true });
    return;
  }
  const guild = interaction.guild;
  if (!guild) {
    await interaction.reply({ content: "⚠️ This command can only be used in a server.", ephemeral: true });
    return;
  }
  const user = interaction.options.getUser("user", true);

  if (command === "dm") {
    if (user.bot) return void await interaction.reply({ content: "⚠️ Cannot send a DM to a bot.", ephemeral: true });
    const message = interaction.options.getString("message", true);
    const useEmbed = interaction.options.getBoolean("use_embed") ?? true;
    try {
      if (useEmbed) {
        const variables = { user: `<@${user.id}>`, message, guild: guild.name, reason: "", duration: "", warning_count: "", expires: "" };
        const [title, body] = await Promise.all([formatTemplate("dm", "title", variables), formatTemplate("dm", "body", variables)]);
        const iconURL = guild.iconURL();
        const botAvatar = client.user?.displayAvatarURL();
        const embed = new EmbedBuilder().setColor(0xd92b2b).setDescription(body).setTimestamp()
          .setAuthor({ name: title, ...(iconURL ? { iconURL } : {}) })
          .setFooter({ text: `Sent from ${guild.name} • Automated Staff Notice`, ...(botAvatar ? { iconURL: botAvatar } : {}) });
        await user.send({ embeds: [embed] });
      } else {
        await user.send(`📨 **Message from Lunar Star:**\n\n${message}`);
      }
    } catch (error) {
      if (isDmBlocked(error)) return void await interaction.reply({ content: "❌ Could not send DM (the user may have server DMs disabled).", ephemeral: true });
      throw error;
    }
    await interaction.reply({ content: `👃 *Sniffed a delivery route!* DM sent to <@${user.id}>!`, ephemeral: true });
    return;
  }

  if (command === "unban") {
    const rawId = interaction.options.getString("user", true).trim();
    if (!/^\d+$/.test(rawId) || BigInt(rawId) <= 0n) {
      return void await interaction.reply({ content: "❌ Enter a valid numeric Discord user ID.", ephemeral: true });
    }
    try {
      await guild.members.unban(rawId, interaction.options.getString("reason") ?? "Unbanned by an administrator.");
      banCache.delete(guild.id);
      await interaction.reply({ content: `✅ Unbanned user ID \`${rawId}\`.`, ephemeral: true });
    } catch (error) {
      if (isNotFound(error)) return void await interaction.reply({ content: "⚠️ That user is not currently banned.", ephemeral: true });
      throw error;
    }
    return;
  }

  const target = await guild.members.fetch(user.id).catch(() => null);
  if (!target) return void await interaction.reply({ content: "⚠️ That user is not a current server member.", ephemeral: true });
  if (protectedTarget(interaction, target)) {
    return void await interaction.reply({ content: "❌ You cannot moderate yourself, the bot, or a member with an equal or higher top role.", ephemeral: true });
  }
  const reason = interaction.options.getString("reason", command === "warn" || command === "kick" || command === "timeout" || command === "ban") ?? "";

  if (command === "warn") {
    let warningCount: number;
    try {
      warningCount = await addWarning(target, interaction.user, reason);
    } catch (error) {
      console.error(`Could not record a warning for ${target.id}:`, error);
      return void await interaction.reply({ content: "❌ Could not save this warning.", ephemeral: true });
    }
    const dmSent = await notice(target, guild, "warn", { guild: guild.name, reason, warning_count: warningCount });
    await interaction.reply({ content: `👃 *Sniff sniff...* Something smells sus here! Warned ${target}. Total warnings: **${warningCount}**.${dmSent ? "" : " ⚠️ DMs were closed; the warning was recorded."}`, ephemeral: true });
    return;
  }
  if (command === "kick") {
    const duration = interaction.options.getString("duration") || "Until further notice";
    const dmSent = await notice(target, guild, "kick", { guild: guild.name, reason, duration });
    try {
      await target.kick(reason);
    } catch (error) {
      if (isForbidden(error)) return void await interaction.reply({ content: "❌ I could not kick this member. Check the bot's permissions and role hierarchy.", ephemeral: true });
      throw error;
    }
    await interaction.reply({ content: `👃 *Sniff sniff...* Something smells sus here! Kicked ${target}.${dmSent ? "" : " ⚠️ Their DMs were closed."}`, ephemeral: true });
    return;
  }
  if (command === "timeout") {
    const minutes = interaction.options.getInteger("duration_minutes", true);
    const botMember = guild.members.me;
    if (!botMember) return void await interaction.reply({ content: "❌ I could not verify my server permissions.", ephemeral: true });
    if (!botMember.permissions.has("ModerateMembers")) {
      return void await interaction.reply({ content: "❌ I need the Moderate Members permission to apply timeouts.", ephemeral: true });
    }
    if (target.roles.highest.comparePositionTo(botMember.roles.highest) >= 0) {
      return void await interaction.reply({ content: "❌ My highest role must be above the target's highest role.", ephemeral: true });
    }
    const expireUnix = Math.floor((Date.now() + minutes * 60_000) / 1000);
    try {
      await target.timeout(minutes * 60_000, reason);
    } catch (error) {
      if (isForbidden(error)) return void await interaction.reply({ content: "❌ I could not timeout this member. Check the bot's permissions and role hierarchy.", ephemeral: true });
      throw error;
    }
    const dmSent = await notice(target, guild, "timeout", { guild: guild.name, reason, duration: `${minutes} minutes`, expires: `<t:${expireUnix}:F>` });
    await interaction.reply({ content: `👃 *Sniff sniff...* Something smells sus here! Timed out ${target} for ${minutes} minutes.${dmSent ? "" : " ⚠️ Their DMs were closed."}`, ephemeral: true });
    return;
  }
  if (command === "ban") {
    const days = interaction.options.getInteger("delete_message_days") ?? 0;
    const dmSent = await notice(target, guild, "ban", { guild: guild.name, reason });
    try {
      await target.ban({ reason, deleteMessageSeconds: days * 86_400 });
    } catch (error) {
      if (isForbidden(error)) return void await interaction.reply({ content: "❌ I could not ban this member. Check the bot's permissions and role hierarchy.", ephemeral: true });
      throw error;
    }
    banCache.delete(guild.id);
    await interaction.reply({ content: `👃 *Sniff sniff...* Something smells sus here! Banned ${target}.${dmSent ? "" : " ⚠️ Their DMs were closed."}`, ephemeral: true });
  }
}

export async function autocompleteUnban(interaction: import("discord.js").AutocompleteInteraction): Promise<void> {
  if (!interaction.memberPermissions?.has("Administrator") || !interaction.guild) return void await interaction.respond([]);
  const query = interaction.options.getFocused().toLocaleLowerCase();
  try {
    const cached = banCache.get(interaction.guild.id);
    let users: User[];
    if (cached && Date.now() - cached.readAt < 15_000) users = cached.users;
    else {
      users = (await interaction.guild.bans.fetch({ limit: 1000 })).map((entry) => entry.user);
      banCache.set(interaction.guild.id, { readAt: Date.now(), users });
    }
    const choices = users
      .filter((user) => `${user.username} ${user.globalName ?? ""} ${user.id}`.toLocaleLowerCase().includes(query))
      .slice(0, 25)
      .map((banned) => ({
        name: `${banned.globalName && banned.globalName !== banned.username ? `${banned.globalName} (@${banned.username})` : banned.username} · ${banned.id}`.slice(0, 100),
        value: banned.id,
      }));
    await interaction.respond(choices);
  } catch (error) {
    console.warn("Could not retrieve the server ban list for autocomplete:", error);
    await interaction.respond([]);
  }
}

function isDmBlocked(error: unknown): boolean {
  return Boolean(error && typeof error === "object" && "code" in error && error.code === 50007);
}

function isNotFound(error: unknown): boolean {
  return Boolean(error && typeof error === "object" && "code" in error && error.code === 10026);
}

function isForbidden(error: unknown): boolean {
  return Boolean(error && typeof error === "object" && "code" in error && error.code === 50013);
}
