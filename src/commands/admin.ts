import {
  ActionRowBuilder,
  AttachmentBuilder,
  ButtonBuilder,
  ButtonStyle,
  ChannelType,
  ContainerBuilder,
  EmbedBuilder,
  MessageFlags,
  ModalBuilder,
  TextDisplayBuilder,
  TextInputBuilder,
  TextInputStyle,
  type ChatInputCommandInteraction,
  type Client,
  type GuildMember,
  type Message,
  type ModalSubmitInteraction,
} from "discord.js";
import { execFile, spawn } from "node:child_process";
import { promisify } from "node:util";
import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import path from "node:path";
import { zipSync } from "fflate";
import { readConfig, PROJECT_ROOT } from "../config/env.js";
import { sendAdminAlert, recentLogTail } from "../services/alertService.js";
import { archiveInstagram, archiveInstagramStories } from "../services/instagramService.js";
import { inspectBanner, MAX_BANNER_BYTES, MAX_BANNER_HEIGHT, MAX_BANNER_WIDTH } from "../services/imageService.js";
import { archiveEpisodes } from "../services/webtoonService.js";
import { getVoiceTarget, joinVoice, leaveVoice, setVoiceTarget } from "../services/voiceService.js";
import { getTemplate, resetTemplate, saveTemplate, saveWelcomeBannerPath } from "../utils/templates.js";
import { loadState, saveState, statePath } from "../utils/state.js";
import { hasOwnerRole } from "../utils/permissions.js";

const execFileAsync = promisify(execFile);
function member(interaction: ChatInputCommandInteraction): GuildMember {
  if (!interaction.inGuild()) throw new Error("This command can only be used in a server.");
  return interaction.member as GuildMember;
}

function requireOwner(interaction: ChatInputCommandInteraction): boolean {
  return hasOwnerRole(member(interaction), readConfig(false));
}

function requireAdmin(interaction: ChatInputCommandInteraction): boolean {
  const config = readConfig(false);
  const user = member(interaction);
  return hasOwnerRole(user, config)
    || config.adminRoleIds.some((roleId) => user.roles.cache.has(roleId));
}

async function writeEnv(key: string, value: string): Promise<void> {
  const envPath = path.join(PROJECT_ROOT, ".env");
  let contents = "";
  try {
    contents = await readFile(envPath, "utf8");
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
  }
  const newline = contents.includes("\r\n") ? "\r\n" : "\n";
  const lines = contents.split(/(?<=\n)/);
  let replaced = false;
  const output = lines.flatMap((line) => {
    const body = line.replace(/[\r\n]+$/, "");
    if (!new RegExp(`^\\s*(?:export\\s+)?${key.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*=`).test(body)) return [line];
    if (replaced) return [];
    replaced = true;
    const ending = line.slice(body.length);
    return [`${key}=${value}${ending}`];
  }).join("");
  const updated = replaced ? output : `${output}${output && !output.endsWith("\n") ? newline : ""}${key}=${value}${newline}`;
  await writeFile(envPath, updated, "utf8");
  process.env[key] = value;
}

function activityType(value: string): number {
  return ({ playing: 0, streaming: 1, listening: 2, watching: 3, custom: 4 } as Record<string, number>)[value] ?? 0;
}

function templatesChoice(value: string): { name: string; page: number } {
  const [name, rawPage] = value.split(":");
  const page = rawPage ? Number(rawPage) : 1;
  if (!name || !Number.isSafeInteger(page) || page < 1) throw new Error("Invalid template selection.");
  return { name, page };
}

export async function executeAdmin(
  interaction: ChatInputCommandInteraction,
  client: Client,
  command: string,
): Promise<void> {
  const config = readConfig(false);
  if (command === "ping") {
    const started = performance.now();
    const gateway = client.ws.ping;
    let api = "Unavailable";
    try {
      await client.rest.get("/gateway");
      api = `${Math.round(performance.now() - started)} ms`;
    } catch (error) {
      console.warn("Discord API latency check failed:", error);
    }
    const card = new ContainerBuilder()
      .setAccentColor(0xd92b2b)
      .addTextDisplayComponents(new TextDisplayBuilder().setContent("### 👃 SBG Sniffer Ping"))
      .addTextDisplayComponents(new TextDisplayBuilder().setContent(`\`\`\`text\nGateway         Discord API\n${Math.round(gateway)} ms          ${api}\n\`\`\``))
      .addTextDisplayComponents(new TextDisplayBuilder().setContent("👃 Wide awake on the midnight Phantom Realm shift and sniffing for fresh drops."));
    await interaction.reply({ components: [card], flags: MessageFlags.IsComponentsV2 | MessageFlags.Ephemeral });
    return;
  }
  if (!interaction.isChatInputCommand() || interaction.commandName !== "admin") return;
  const subcommand = interaction.options.getSubcommand();
  if (subcommand === "join") {
    if (!requireAdmin(interaction)) return void await interaction.reply({ content: "❌ You don't have permission to use this command.", ephemeral: true });
    const voice = member(interaction).voice.channel;
    if (!voice) return void await interaction.reply({ content: "⚠️ Join a voice channel first!", ephemeral: true });
    await interaction.deferReply({ ephemeral: true });
    try {
      await joinVoice(voice);
      const state = await loadState();
      state.target_voice_channel_id = voice.id;
      setVoiceTarget(voice.id);
      await saveState(state);
      await interaction.editReply(`👃 *Sniffed!* Joining ${voice.toString()} and keeping the connection alive.`);
    } catch (error) {
      setVoiceTarget(undefined);
      await leaveVoice();
      console.error("Could not join voice:", error);
      await interaction.editReply("⚠️ I couldn't join that voice channel. Please try again.");
    }
    return;
  }
  if (subcommand === "leave") {
    if (!requireAdmin(interaction)) return void await interaction.reply({ content: "❌ You don't have permission to use this command.", ephemeral: true });
    setVoiceTarget(undefined);
    await leaveVoice();
    const state = await loadState();
    delete state.target_voice_channel_id;
    await saveState(state);
    await interaction.reply({ content: "👃 *Sniffed out!* Catch ya later, dipping from the VC.", ephemeral: true });
    return;
  }
  if (subcommand === "test_alert") {
    if (!requireAdmin(interaction)) return void await interaction.reply({ content: "❌ You don't have permission to use this command.", ephemeral: true });
    const alertType = interaction.options.getString("alert_type") ?? "Voice Channel Reset / Timeout";
    const timestamp = new Date().toLocaleString("sv-SE", { timeZone: "Asia/Jakarta" });
    await sendAdminAlert(client, config, `Test alert: ${alertType}`, `**Timestamp:** ${timestamp} WIB\n**Alert type:** ${alertType}\n\n**Recent bot logs:**\n${await recentLogTail()}`);
    await interaction.reply({ content: "✅ Test alert sent to the log channel and owner DMs.", ephemeral: true });
    return;
  }
  if (subcommand === "status") {
    if (!hasOwnerRole(member(interaction), config) && interaction.memberPermissions?.has("Administrator") !== true) {
      return void await interaction.reply({ content: "❌ Only server administrators and bot owners can view status.", ephemeral: true });
    }
    const state = await loadState();
    const guildVoice = interaction.guild?.members.me?.voice.channelId;
    const target = getVoiceTarget() ?? String(state.target_voice_channel_id ?? "");
    const status = new EmbedBuilder()
      .setTitle("🩺 SBG Sniffer Status")
      .setColor(0xd92b2b)
      .addFields(
        { name: "Uptime", value: formatUptime(process.uptime()), inline: true },
        { name: "Process memory", value: `${(process.memoryUsage().rss / 1024 / 1024).toFixed(1)} MB`, inline: true },
        { name: "Gateway latency", value: `${Math.round(client.ws.ping)} ms`, inline: true },
        { name: "Voice", value: `Target: ${target ? `<#${target}>` : "Not set"}\nConnected: ${guildVoice ? `<#${guildVoice}>` : "Disconnected"}\nStatus: ${target === guildVoice ? "Match" : "Mismatch"}` },
        { name: "Last WEBTOON episode", value: String(state.last_webtoon_id || "Unknown"), inline: true },
        { name: "Last Instagram shortcode", value: String(state.last_ig_shortcode || "Unknown"), inline: true },
        { name: "Instagram session", value: config.instagramSessionId ? "Configured" : "Not configured", inline: true },
      );
    await interaction.reply({ embeds: [status], ephemeral: true });
    return;
  }
  if (subcommand === "logs") {
    if (!requireOwner(interaction)) return void await interaction.reply({ content: "❌ Only bot owners can view the bot logs.", ephemeral: true });
    const requested = interaction.options.getInteger("lines") ?? 25;
    const count = Math.max(10, Math.min(50, requested));
    let lines: string[];
    try {
      lines = (await readFile(statePath("bot.log"), "utf8")).split(/\r?\n/).slice(-count);
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
      lines = ["No bot.log file exists yet."];
    }
    const text = lines.join("\n").replaceAll("```", "'''").slice(-1890) || "(no log entries)";
    await interaction.reply({ content: `\`\`\`text\n${text}\n\`\`\``, ephemeral: true });
    return;
  }
  if (subcommand === "backup") {
    if (!requireOwner(interaction)) return void await interaction.reply({ content: "❌ Only bot owners can create data backups.", ephemeral: true });
    const { readdir } = await import("node:fs/promises");
    const names = (await readdir(statePath())).filter((name) => name.endsWith(".json"));
    if (!names.length) return void await interaction.reply({ content: "⚠️ There are no JSON data files to back up.", ephemeral: true });
    const files: Record<string, Uint8Array> = {};
    for (const name of names) files[name] = new Uint8Array(await readFile(statePath(name)));
    const archive = zipSync(files);
    await interaction.reply({
      content: "📦 Your private SBG Sniffer JSON data backup is ready.",
      files: [new AttachmentBuilder(Buffer.from(archive), { name: `sbg-sniffer-backup-${new Date().toISOString().replace(/[-:TZ.]/g, "").slice(0, 14)}.zip` })],
      ephemeral: true,
    });
    return;
  }
  if (subcommand === "set_ig_session") {
    if (!requireOwner(interaction)) return void await interaction.reply({ content: "❌ Only bot owners can rotate the Instagram session.", ephemeral: true });
    const value = decodeURIComponent(interaction.options.getString("session_id", true)).trim();
    if (!value || /[\s;]/.test(value) || [...value].some((char) => !char.charCodeAt(0) || char.charCodeAt(0) < 32)) {
      return void await interaction.reply({ content: "❌ Provide a valid Instagram session cookie value.", ephemeral: true });
    }
    await writeEnv("IG_SESSIONID", value);
    await interaction.reply({ content: "✅ Instagram session updated. The new session is active immediately.", ephemeral: true });
    return;
  }
  if (subcommand === "set_channel") {
    if (!requireOwner(interaction)) return void await interaction.reply({ content: "❌ Only bot owners can change bot channels.", ephemeral: true });
    const target = interaction.options.getString("target", true);
    const channel = interaction.options.getChannel("channel", true);
    const key = ({ webtoon: "CHANNEL_WEBTOON_ID", instagram: "CHANNEL_IG_ID", welcome: "WELCOME_CHANNEL_ID", lore: "WHOIS_CHANNEL_ID" } as Record<string, string>)[target];
    if (!key || channel.type !== ChannelType.GuildText) return void await interaction.reply({ content: "❌ That channel setting is not supported.", ephemeral: true });
    await writeEnv(key, channel.id);
    if (target === "lore") {
      const { updateWhoisPanel } = await import("./public.js");
      await updateWhoisPanel(client);
    }
    await interaction.reply({ content: `✅ ${target} channel updated to <#${channel.id}>.`, ephemeral: true });
    return;
  }
  if (subcommand === "set_ping_role") {
    if (!requireOwner(interaction)) return void await interaction.reply({ content: "❌ Only bot owners can change update ping roles.", ephemeral: true });
    const target = interaction.options.getString("target", true);
    const role = interaction.options.getRole("role");
    const key = target === "webtoon" ? "ROLE_WEBTOON_ID" : target === "instagram" ? "ROLE_IG_ID" : undefined;
    if (!key) return void await interaction.reply({ content: "❌ That ping role setting is not supported.", ephemeral: true });
    await writeEnv(key, role?.id ?? "");
    await interaction.reply({ content: role ? `✅ ${target} ping role set to **${role.name}**.` : `✅ ${target} ping role cleared.`, ephemeral: true });
    return;
  }
  if (subcommand === "run") {
    if (!requireOwner(interaction)) return void await interaction.reply({ content: "❌ Only owner roles can run archive tasks.", ephemeral: true });
    const mode = interaction.options.getString("mode", true);
    const startFrom = interaction.options.getInteger("start_from") ?? undefined;
    if (startFrom !== undefined && !mode.startsWith("webtoon_")) {
      return void await interaction.reply({ content: "❌ start_from is only available for WEBTOON modes.", ephemeral: true });
    }
    await interaction.deferReply({ ephemeral: true });
    try {
      const isStoryMode = mode === "instagram_story_latest" || mode === "instagram_story_sync";
      const count = mode.startsWith("webtoon_")
        ? await archiveEpisodes(client, {
          latest: mode.endsWith("_latest"),
          ...(startFrom === undefined ? {} : { startFrom }),
        })
        : isStoryMode
          ? await archiveInstagramStories(client, {
            latest: mode === "instagram_story_latest",
            ignoreSeen: true,
          })
          : await archiveInstagram(client, {
            latest: mode.endsWith("_latest"),
            ...(["instagram_sync", "instagram_latest"].includes(mode) ? { ignoreSeen: true } : {}),
            ...(mode === "instagram_sync" ? { limit: 10 } : {}),
          });
      await interaction.editReply(isStoryMode && count === 0
        ? "No active stories right now."
        : `👃 *Sniffed!* Archive run complete; posted ${count} update${count === 1 ? "" : "s"}.`);
    } catch (error) {
      console.error(`Archive task ${mode} failed:`, error);
      await interaction.editReply(`❌ Archive task failed: ${error instanceof Error ? error.message : String(error)}`);
    }
    return;
  }
  if (subcommand === "activity") {
    if (!requireAdmin(interaction)) return void await interaction.reply({ content: "❌ You don't have permission to use this command.", ephemeral: true });
    const mode = interaction.options.getString("mode", true);
    const state = await loadState();
    if (mode === "off") {
      client.user?.setActivity();
      state.activity_config = { enabled: false };
      delete state.activity_started_at;
      await saveState(state);
      await interaction.reply({ content: "👃 *Sniffing new vibes...* Activity updated!", ephemeral: true });
      return;
    }
    const type = interaction.options.getString("activity_type") ?? config.botActivityType ?? "playing";
    const text = interaction.options.getString("custom_text")?.trim() || config.botActivityText || "School Bus Graveyard";
    const stream = interaction.options.getString("streaming_url")?.trim() || config.botActivityStreamUrl;
    if (type === "streaming" && !stream) return void await interaction.reply({ content: "❌ Streaming activity requires a valid HTTP or HTTPS URL.", ephemeral: true });
    if (stream && type === "streaming" && !/^https?:\/\//.test(stream)) return void await interaction.reply({ content: "❌ Streaming activity requires a valid HTTP or HTTPS URL.", ephemeral: true });
    const imageAsset = interaction.options.getString("image_asset")?.trim() || config.botActivityImage;
    const activityOptions: {
      name: string;
      type: number;
      url?: string;
      assets?: { large_image: string };
      timestamps?: { start: number };
    } = {
      name: text,
      type: activityType(type),
      timestamps: { start: Date.now() },
    };
    if (type === "streaming" && stream) activityOptions.url = stream;
    if (imageAsset) activityOptions.assets = { large_image: imageAsset };
    client.user?.setActivity(activityOptions);
    const startedAt = Date.now();
    state.activity_config = { enabled: true, type, text, ...(imageAsset ? { image_asset: imageAsset } : {}), ...(stream && type === "streaming" ? { streaming_url: stream } : {}) };
    state.activity_started_at = startedAt;
    await saveState(state);
    await interaction.reply({ content: "👃 *Sniffing new vibes...* Activity updated!", ephemeral: true });
    return;
  }
  if (subcommand === "edit_template" || subcommand === "reset_template") {
    if (!requireOwner(interaction)) return void await interaction.reply({ content: "❌ Only bot owners can manage templates.", ephemeral: true });
    const choice = templatesChoice(interaction.options.getString("template", true));
    if (subcommand === "reset_template") {
      await resetTemplate(choice.name, choice.page);
      await interaction.reply({ content: `✅ Restored ${choice.name} template page ${choice.page}.`, ephemeral: true });
      return;
    }
    const current = await getTemplate(choice.name, choice.page);
    const fields = Object.entries(current).filter(([, value]) => typeof value === "string").slice(0, 4);
    const modal = new ModalBuilder().setCustomId(`template:${choice.name}:${choice.page}`).setTitle(`Edit ${choice.name} • Page ${choice.page}`);
    for (const [key, value] of fields) {
      modal.addComponents(new ActionRowBuilder<TextInputBuilder>().addComponents(
        new TextInputBuilder().setCustomId(key).setLabel(key.slice(0, 45)).setStyle(key === "footer" || key === "message" || key === "description" || key === "body" ? TextInputStyle.Paragraph : TextInputStyle.Short).setRequired(true).setMaxLength(4000).setValue(value),
      ));
    }
    await interaction.showModal(modal);
    return;
  }
  if (subcommand === "set_banner") {
    if (!requireOwner(interaction)) return void await interaction.reply({ content: "❌ Only bot owners can change the welcome banner.", ephemeral: true });
    const reset = interaction.options.getBoolean("reset") ?? false;
    const image = interaction.options.getAttachment("image");
    if (reset === Boolean(image)) return void await interaction.reply({ content: "❌ Choose either an image upload or reset=True.", ephemeral: true });
    if (reset) {
      await saveWelcomeBannerPath(null);
      const { invalidateWelcomeBannerCache } = await import("../services/memberService.js");
      invalidateWelcomeBannerCache();
      await interaction.reply({ content: "✅ Custom welcome banner cleared; the configured WELCOME_BANNER_PATH will be used.", ephemeral: true });
      return;
    }
    if (!image) return void await interaction.reply({ content: "❌ Attach a banner image or set reset=True.", ephemeral: true });
    if (image.size > MAX_BANNER_BYTES) return void await interaction.reply({ content: "❌ The image exceeds the 8 MB file-size limit.", ephemeral: true });
    const response = await fetch(image.url);
    if (!response.ok) throw new Error(`Could not download uploaded banner (${response.status}).`);
    const data = Buffer.from(await response.arrayBuffer());
    const dimensions = await inspectBanner(image.name, data);
    if (dimensions.width > MAX_BANNER_WIDTH || dimensions.height > MAX_BANNER_HEIGHT) {
      return void await interaction.reply({ content: `❌ Maximum banner resolution is ${MAX_BANNER_WIDTH}×${MAX_BANNER_HEIGHT}px.`, ephemeral: true });
    }
    const relative = path.join("assets", `custom_welcome_banner${path.extname(image.name).toLowerCase()}`);
    const full = path.join(PROJECT_ROOT, relative);
    await mkdir(path.dirname(full), { recursive: true });
    const tmp = `${full}.${process.pid}.tmp`;
    try {
      await writeFile(tmp, data);
      await rename(tmp, full);
      await saveWelcomeBannerPath(relative);
      const { invalidateWelcomeBannerCache } = await import("../services/memberService.js");
      invalidateWelcomeBannerCache();
    } catch (error) {
      const { unlink } = await import("node:fs/promises");
      await unlink(tmp).catch(() => undefined);
      throw error;
    }
    const ratioOff = Math.abs((dimensions.width / dimensions.height) / (8 / 3) - 1) > 0.05;
    const recommendation = dimensions.width < 600 || dimensions.height < 225 || ratioOff
      ? "\n⚠️ For crisp avatar alignment, we recommend 800×300–960×360 px (8:3)."
      : "";
    await interaction.reply({ content: `✅ Welcome banner updated (${dimensions.width}×${dimensions.height}px, ${(data.length / 1024 / 1024).toFixed(2)} MB).${recommendation}`, ephemeral: true });
    return;
  }
  if (subcommand === "pull_update") {
    if (!requireOwner(interaction)) return void await interaction.reply({ content: "❌ Only bot owners can pull code updates.", ephemeral: true });
    await interaction.deferReply({ ephemeral: true });
    try {
      const before = (await execFileAsync("git", ["rev-parse", "HEAD"], { cwd: PROJECT_ROOT })).stdout.trim();
      const result = await execFileAsync("git", ["pull", "--ff-only", "origin", "main"], { cwd: PROJECT_ROOT });
      const after = (await execFileAsync("git", ["rev-parse", "HEAD"], { cwd: PROJECT_ROOT })).stdout.trim();
      await interaction.editReply(`✅ ${before === after ? "Already up to date." : "Updates pulled; restarting the bot now."}\n\`\`\`text\n${result.stdout.slice(-1600)}\n\`\`\``);
      if (before !== after) restartProcess();
    } catch (error) {
      await interaction.editReply(`❌ Git update failed: ${error instanceof Error ? error.message : String(error)}`);
    }
    return;
  }
  if (subcommand === "restart" || subcommand === "hard_restart") {
    if (!requireOwner(interaction)) return void await interaction.reply({ content: "❌ Only bot owners can restart the bot.", ephemeral: true });
    await interaction.reply({ content: "🔄 Restarting bot...", ephemeral: true });
    restartProcess();
  }
}

function formatUptime(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  return [days ? `${days}d` : "", `${hours}h`, `${minutes}m`, `${secs}s`].filter(Boolean).join(" ");
}

function restartProcess(): void {
  const childProcess = spawn(process.execPath, ["--import", "tsx", path.join(PROJECT_ROOT, "src", "index.ts")], {
    cwd: PROJECT_ROOT,
    detached: true,
    stdio: "ignore",
    env: process.env,
  });
  childProcess.unref();
  setTimeout(() => process.exit(0), 1500).unref();
}

let applicationAssets: string[] = [];
let applicationAssetsAt = 0;

export async function autocompleteActivityAsset(
  interaction: import("discord.js").AutocompleteInteraction,
): Promise<void> {
  const config = readConfig(false);
  if (Date.now() - applicationAssetsAt >= 300_000) {
    const applicationId = interaction.client.application?.id;
    if (applicationId && config.token) {
      const response = await fetch(`https://discord.com/api/v10/oauth2/applications/${applicationId}/assets`, {
        headers: { Authorization: `Bot ${config.token}` },
        signal: AbortSignal.timeout(10_000),
      });
      if (!response.ok) throw new Error(`Application asset request returned ${response.status}.`);
      const payload: unknown = await response.json();
      applicationAssets = Array.isArray(payload)
        ? payload.flatMap((item) => item && typeof item === "object" && "name" in item && typeof item.name === "string" ? [item.name] : [])
        : [];
      applicationAssetsAt = Date.now();
    }
  }
  const query = interaction.options.getFocused().toLocaleLowerCase();
  await interaction.respond(applicationAssets
    .filter((asset) => asset.toLocaleLowerCase().includes(query))
    .slice(0, 25)
    .map((asset) => ({ name: asset, value: asset })));
}

export async function handleAdminModal(interaction: ModalSubmitInteraction): Promise<boolean> {
  if (interaction.customId.startsWith("template:")) {
    const [, name, rawPage] = interaction.customId.split(":");
    if (!name || !rawPage || !hasOwnerRole(interaction.member as GuildMember, readConfig(false))) {
      await interaction.reply({ content: "❌ Only bot owners can edit templates.", ephemeral: true });
      return true;
    }

    const current = await getTemplate(name, Number(rawPage));
    const fields = Object.keys(current).filter((key) => interaction.fields.fields.has(key));
    const updates = Object.fromEntries(fields.map((key) => [key, interaction.fields.getTextInputValue(key)]));
    await saveTemplate(name, Number(rawPage), updates);
    await interaction.reply({ content: `✅ Updated the ${name} template (page ${rawPage}).`, ephemeral: true });
    return true;
  }
  if (interaction.customId.startsWith("edit-message:")) {
    if (!hasOwnerRole(interaction.member as GuildMember, readConfig(false))) {
      await interaction.reply({ content: "❌ Only bot owners can edit bot messages.", ephemeral: true });
      return true;
    }
    const messageId = interaction.customId.slice("edit-message:".length);
    const channel = interaction.channel;
    if (!channel?.isTextBased() || !("messages" in channel)) throw new TypeError("Message channel is unavailable.");
    const message = await channel.messages.fetch(messageId);
    if (message.author.id !== interaction.client.user?.id) {
      await interaction.reply({ content: "❌ You can only edit messages sent by this bot.", ephemeral: true });
      return true;
    }
    const updatedText = interaction.fields.getTextInputValue("message_text");
    await editBotMessage(message, updatedText);
    await interaction.reply({ content: "✅ Edited the bot message.", ephemeral: true });
    return true;
  }
  return false;
}

export async function openMessageEditor(interaction: import("discord.js").MessageContextMenuCommandInteraction): Promise<void> {
  if (!hasOwnerRole(interaction.member as GuildMember, readConfig(false))) {
    await interaction.reply({ content: "❌ Only bot owners can edit bot messages.", ephemeral: true });
    return;
  }
  if (interaction.targetMessage.author.id !== interaction.client.user?.id) {
    await interaction.reply({ content: "❌ You can only edit messages sent by this bot.", ephemeral: true });
    return;
  }
  const text = editableMessageText(interaction.targetMessage);
  if (text === undefined) {
    await interaction.reply({ content: "⚠️ This bot message has no editable text.", ephemeral: true });
    return;
  }
  const modal = new ModalBuilder().setCustomId(`edit-message:${interaction.targetMessage.id}`).setTitle("Edit Bot Message")
    .addComponents(new ActionRowBuilder<TextInputBuilder>().addComponents(
      new TextInputBuilder().setCustomId("message_text").setLabel("Message text").setStyle(TextInputStyle.Paragraph).setRequired(true).setMaxLength(4000).setValue(text.slice(0, 4000)),
    ));
  await interaction.showModal(modal);
}

export async function editBotMessage(message: Message, content: string): Promise<void> {
  if (message.content) {
    await message.edit({ content });
  } else if (message.embeds.length) {
    const embeds = message.embeds.map((embed) => EmbedBuilder.from(embed));
    embeds[0]!.setDescription(content);
    await message.edit({ embeds });
  } else {
    interface MutableComponent { type: number; content?: string; components?: MutableComponent[]; [key: string]: unknown }
    const components = JSON.parse(JSON.stringify(message.components.map((component) => component.toJSON()))) as MutableComponent[];
    const update = (items: Array<Record<string, unknown>>): boolean => {
      for (const item of items) {
        if (item.type === 10 && typeof item.content === "string") {
          item.content = content;
          return true;
        }
        if (Array.isArray(item.components) && update(item.components as Array<Record<string, unknown>>)) return true;
      }
      return false;
    };
    if (!update(components)) throw new Error("This message has no editable text block.");
    await message.edit({
      components: components as unknown as import("discord.js").APIMessageTopLevelComponent[],
      attachments: [...message.attachments.values()],
    });
  }
  await renameDiscussionThread(message, content);
}

function editableMessageText(message: Message): string | undefined {
  if (message.content) return message.content;
  if (message.embeds.length) return message.embeds[0]?.description ?? "";
  const components = message.components.map((component) => component.toJSON());
  const findText = (items: Array<{ type: number; content?: string; components?: Array<{ type: number; content?: string; components?: never[] }> }>): string | undefined => {
    for (const item of items) {
      if (item.type === 10 && typeof item.content === "string") return item.content;
      if (Array.isArray(item.components)) {
        const nested = findText(item.components as Array<{ type: number; content?: string; components?: never[] }>);
        if (nested !== undefined) return nested;
      }
    }
    return undefined;
  };
  return findText(components as Array<{ type: number; content?: string; components?: never[] }>);
}

function discussionTitle(text: string): string | undefined {
  let firstLine: string | undefined;
  for (const rawLine of text.split(/\r?\n/)) {
    let line = rawLine.trim();
    while (line.startsWith(">")) line = line.slice(1).trimStart();
    if (!line) continue;
    firstLine ??= line;
    const heading = line.match(/^#{1,6}\s+(.+?)\s*#*$/);
    if (heading?.[1]) return heading[1].replace(/[*_`~]/g, "").trim();
  }
  return firstLine?.replace(/^#{1,6}\s+/, "").replace(/[*_`~]/g, "").trim();
}

async function renameDiscussionThread(message: Message, text: string): Promise<void> {
  const title = discussionTitle(text);
  if (!title || !message.guild) return;
  try {
    const thread = message.thread ?? await message.guild.channels.fetch(message.id).catch(() => null);
    if (!thread?.isThread()) return;
    const prefix = thread.name.startsWith("💬 Discussion: ")
      ? "💬 Discussion: "
      : thread.name.startsWith("Discussion: ") ? "Discussion: " : "";
    await thread.setName(`${prefix}${title.slice(0, 100 - prefix.length).trimEnd()}`);
  } catch (error) {
    console.warn(`Could not rename the discussion thread for message ${message.id}:`, error);
  }
}
