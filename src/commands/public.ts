import {
  ActionRowBuilder,
  AttachmentBuilder,
  ButtonBuilder,
  ButtonStyle,
  ContainerBuilder,
  EmbedBuilder,
  MessageFlags,
  SeparatorBuilder,
  TextDisplayBuilder,
  type ButtonInteraction,
  type ChatInputCommandInteraction,
  type Client,
} from "discord.js";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { PROJECT_ROOT, readConfig } from "../config/env.js";
import { SERIES_URL } from "../services/announcementService.js";
import { loadState, saveState } from "../utils/state.js";
import { getTemplate, getTemplates, type TemplateValue } from "../utils/templates.js";

const COLOR = 0xd92b2b;
const TOPICS = {
  sbg: { key: "whois_sbg", title: "School Bus Graveyard" },
  red: { key: "whois_red", title: "Red (@lilredbeany)" },
  sniffer: { key: "whois_sniffer", title: "SBG Sniffer" },
} as const;

function topicPages(value: TemplateValue | undefined): Array<{ title: string; description: string }> {
  if (!Array.isArray(value)) return [];
  return value.flatMap((page) => {
    if (!page || typeof page !== "object" || Array.isArray(page)) return [];
    const item = page as Record<string, unknown>;
    return typeof item.title === "string" && typeof item.description === "string"
      ? [{ title: item.title, description: item.description }]
      : [];
  });
}

function whoisPanel(): ContainerBuilder {
  const config = readConfig(false);
  const buttons = [
    new ButtonBuilder().setCustomId("whois:sbg:0").setLabel("School Bus Graveyard").setStyle(ButtonStyle.Success),
    new ButtonBuilder().setCustomId("whois:red:0").setLabel("Red (@lilredbeany)").setStyle(ButtonStyle.Danger),
    new ButtonBuilder().setCustomId("whois:sniffer:0").setLabel("SBG Sniffer").setStyle(ButtonStyle.Primary),
  ];
  const emojiIds = [config.emojiSbgId, config.emojiRedId, config.emojiSnifferId];
  buttons.forEach((button, index) => {
    const id = emojiIds[index];
    if (id) button.setEmoji({ id });
  });
  const card = new ContainerBuilder()
    .setAccentColor(COLOR)
    .addTextDisplayComponents(new TextDisplayBuilder().setContent("### 👃 WHO IS...? • Lunar Star Archive"))
    .addSeparatorComponents(new SeparatorBuilder())
    .addTextDisplayComponents(new TextDisplayBuilder().setContent("Pick a trail: *School Bus Graveyard* lore, Red's story, or how this hound ended up on the case."));
  const row = new ActionRowBuilder<ButtonBuilder>().addComponents(...buttons);
  card.addActionRowComponents(row);
  return card;
}

export async function updateWhoisPanel(client: Client): Promise<boolean> {
  const config = (await import("../config/env.js")).readConfig(false);
  if (!config.whoisChannelId) return false;
  const channel = await client.channels.fetch(config.whoisChannelId);
  if (!channel?.isTextBased() || !("send" in channel)) throw new TypeError("WHOIS_CHANNEL_ID must identify a text channel.");
  const state = await loadState();
  const saved = typeof state.whois_message_id === "string" ? state.whois_message_id : null;
  if (saved && "messages" in channel) {
    const existing = await channel.messages.fetch(saved).catch(() => null);
    if (existing) {
      await existing.edit({ components: [whoisPanel()], flags: MessageFlags.IsComponentsV2 });
      return true;
    }
  }
  const message = await channel.send({ components: [whoisPanel()], flags: MessageFlags.IsComponentsV2 });
  state.whois_message_id = message.id;
  await saveState(state);
  return true;
}

export async function executeWhois(interaction: ChatInputCommandInteraction, client: Client): Promise<void> {
  const topic = interaction.options.getString("topic", true);
  const selected = topic === "bot" ? "sniffer" : topic;
  if (selected !== "sbg" && selected !== "red" && selected !== "sniffer") {
    return void await interaction.reply({ content: "⚠️ Please choose one of the available whois topics.", ephemeral: true });
  }
  const key = selected === "sniffer" ? "whois_cmd_sniffer" : selected === "red" ? "whois_cmd_red" : "whois_cmd_sbg";
  const template = await getTemplate(key);
  if (!template.title || !template.description) throw new Error(`Template ${key} must include a title and description.`);
  const description = await formatMomReference(template.description);
  const embed = new EmbedBuilder().setTitle(template.title).setDescription(description).setColor(COLOR);
  let imageName: string | undefined;
  if (selected === "sniffer") {
    if (!client.user) return void await interaction.reply({ content: "⚠️ The bot profile is not available right now.", ephemeral: true });
    embed.setThumbnail(client.user.displayAvatarURL());
    embed.addFields({ name: "Public commands", value: "`/whois`", inline: false });
  } else if (selected === "red") {
    imageName = "red_instagram_avatar.jpg";
    embed.setThumbnail(`attachment://${imageName}`);
  } else {
    imageName = "school_bus_graveyard_cover.jpg";
    embed.setThumbnail(`attachment://${imageName}`);
    embed.addFields(
      { name: "Genre", value: "Thriller / Supernatural", inline: true },
      { name: "Platform", value: "WEBTOON Originals", inline: true },
      { name: "Read", value: `[School Bus Graveyard on WEBTOON](${SERIES_URL})`, inline: false },
    );
  }
  if (template.callout) embed.addFields({ name: "📚 Full interactive archive", value: template.callout, inline: false });
  if (!imageName) return void await interaction.reply({ embeds: [embed], ephemeral: true });
  const image = await readFile(path.join(PROJECT_ROOT, "assets", imageName));
  await interaction.reply({ embeds: [embed], files: [new AttachmentBuilder(image, { name: imageName })], ephemeral: true });
}

export async function handleWhoisButton(interaction: ButtonInteraction): Promise<void> {
  const [, topic, rawPage] = interaction.customId.split(":");
  if (topic !== "sbg" && topic !== "red" && topic !== "sniffer") return;
  const pages = topicPages((await getTemplates())[TOPICS[topic as keyof typeof TOPICS].key]);
  const requestedPage = Number(rawPage);
  if (!Number.isSafeInteger(requestedPage) || requestedPage < 0 || requestedPage >= pages.length) return;
  const page = pages[requestedPage]!;
  const embed = new EmbedBuilder().setTitle(page.title).setDescription(await formatMomReference(page.description)).setColor(COLOR);
  const buttons = [
    new ButtonBuilder().setCustomId(`whois:${topic}:${Math.max(0, requestedPage - 1)}:${interaction.user.id}`).setLabel("◀ Prev").setStyle(ButtonStyle.Secondary).setDisabled(requestedPage === 0),
    new ButtonBuilder().setCustomId("whois:page").setLabel(`Page ${requestedPage + 1}/${pages.length}`).setStyle(ButtonStyle.Secondary).setDisabled(true),
    new ButtonBuilder().setCustomId(`whois:${topic}:${Math.min(pages.length - 1, requestedPage + 1)}:${interaction.user.id}`).setLabel("Next ▶").setStyle(ButtonStyle.Secondary).setDisabled(requestedPage === pages.length - 1),
  ];
  if (topic === "red") {
    buttons.push(new ButtonBuilder()
      .setStyle(ButtonStyle.Link)
      .setLabel("Red's Corner")
      .setURL("https://redscorner.art"));
  }
  const row = new ActionRowBuilder<ButtonBuilder>().addComponents(...buttons);
  if (!interaction.customId.split(":")[3]) {
    await interaction.reply({ embeds: [embed], components: [row], ephemeral: true });
  } else {
    const owner = interaction.customId.split(":")[3];
    if (owner !== interaction.user.id) {
      await interaction.reply({ content: "❌ Only the person who opened this archive can turn its pages.", ephemeral: true });
      return;
    }
    await interaction.update({ embeds: [embed], components: [row] });
  }
}

export { whoisPanel };

async function formatMomReference(text: string): Promise<string> {
  const configured = readConfig(false).momRoleId;
  const roleId = configured || "1585770686763503748";
  return text.replaceAll("[Mom](https://discord.com/users/1015860335971938344)", `Mom (<@&${roleId}>)`);
}
