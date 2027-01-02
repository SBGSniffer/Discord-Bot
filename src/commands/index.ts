import {
  ApplicationCommandType,
  ChannelType,
  ContextMenuCommandBuilder,
  PermissionFlagsBits,
  SlashCommandBuilder,
} from "discord.js";

const admin = new SlashCommandBuilder()
  .setName("admin")
  .setDescription("SBG Sniffer owner and server maintenance commands")
  .setDefaultMemberPermissions(PermissionFlagsBits.Administrator)
  .addSubcommand((command) => command.setName("join").setDescription("Join your current voice channel."))
  .addSubcommand((command) => command.setName("leave").setDescription("Leave the current voice channel."))
  .addSubcommand((command) => command.setName("logs").setDescription("Show recent bot logs.")
    .addIntegerOption((option) => option.setName("lines").setDescription("Number of lines (10–50).").setMinValue(10).setMaxValue(50)))
  .addSubcommand((command) => command.setName("test_alert").setDescription("Send a test admin alert.")
    .addStringOption((option) => option.setName("alert_type").setDescription("Alert format.")
      .addChoices(
        { name: "Downtime Recovery", value: "Downtime Recovery" },
        { name: "Voice Channel Reset / Timeout", value: "Voice Channel Reset / Timeout" },
      )))
  .addSubcommand((command) => command.setName("status").setDescription("Show live bot health and tracking state."))
  .addSubcommand((command) => command.setName("set_ig_session").setDescription("Rotate the Instagram session cookie.")
    .addStringOption((option) => option.setName("session_id").setDescription("Instagram sessionid cookie.").setRequired(true)))
  .addSubcommand((command) => command.setName("pull_update").setDescription("Fast-forward from origin/main and restart if updated."))
  .addSubcommand((command) => command.setName("set_channel").setDescription("Update a bot channel setting.")
    .addStringOption((option) => option.setName("target").setDescription("Channel setting.").setRequired(true).addChoices(
      { name: "WEBTOON Updates", value: "webtoon" }, { name: "Instagram Updates", value: "instagram" },
      { name: "Welcome / Leave", value: "welcome" }, { name: "Lore", value: "lore" },
    ))
    .addChannelOption((option) => option.setName("channel").setDescription("Text channel.").addChannelTypes(ChannelType.GuildText).setRequired(true)))
  .addSubcommand((command) => command.setName("set_ping_role").setDescription("Set or clear an update announcement ping role.")
    .addStringOption((option) => option.setName("target").setDescription("Update feed.").setRequired(true)
      .addChoices({ name: "WEBTOON", value: "webtoon" }, { name: "Instagram", value: "instagram" }))
    .addRoleOption((option) => option.setName("role").setDescription("Leave blank to clear the ping.")))
  .addSubcommand((command) => command.setName("backup").setDescription("Download a private ZIP backup of bot JSON data."))
  .addSubcommand((command) => command.setName("restart").setDescription("Hot-reload the bot (restart the process)."))
  .addSubcommand((command) => command.setName("hard_restart").setDescription("Fully restart the bot process."))
  .addSubcommand((command) => command.setName("edit_template").setDescription("Edit a saved message template.")
    .addStringOption((option) => option.setName("template").setDescription("Template to edit.").setRequired(true)
      .addChoices(...templateChoices())))
  .addSubcommand((command) => command.setName("reset_template").setDescription("Restore a template's original text.")
    .addStringOption((option) => option.setName("template").setDescription("Template to restore.").setRequired(true)
      .addChoices(...templateChoices())))
  .addSubcommand((command) => command.setName("set_banner").setDescription("Set/reset the welcome banner.")
    .addAttachmentOption((option) => option.setName("image").setDescription("Banner image (8 MB, 1080×576 max)."))
    .addBooleanOption((option) => option.setName("reset").setDescription("Clear the saved banner.")))
  .addSubcommand((command) => command.setName("run").setDescription("Run an approved archive or update check.")
    .addStringOption((option) => option.setName("mode").setDescription("Archive operation.").setRequired(true).addChoices(
      { name: "WEBTOON — Latest Episode (Test)", value: "webtoon_latest" },
      { name: "WEBTOON — Sync New Episodes", value: "webtoon_sync" },
      { name: "Instagram — Latest Post (Test)", value: "instagram_latest" },
      { name: "Instagram — Sync New Posts", value: "instagram_sync" },
      { name: "Instagram — Latest Story (Test)", value: "instagram_story_latest" },
      { name: "Instagram — Sync Stories", value: "instagram_story_sync" },
    ))
    .addIntegerOption((option) => option.setName("start_from").setDescription("Inclusive WEBTOON episode number.").setMinValue(1)))
  .addSubcommand((command) => command.setName("activity").setDescription("Turn activity off or change bot status.")
    .addStringOption((option) => option.setName("mode").setDescription("Activity mode.").setRequired(true)
      .addChoices({ name: "Off", value: "off" }, { name: "Default", value: "default" }))
    .addStringOption((option) => option.setName("custom_text").setDescription("Activity text."))
    .addStringOption((option) => option.setName("activity_type").setDescription("Display style.").addChoices(
      { name: "Custom (No Prefix)", value: "custom" }, { name: "Playing", value: "playing" },
      { name: "Watching", value: "watching" }, { name: "Listening", value: "listening" },
      { name: "Streaming", value: "streaming" },
    ))
    .addStringOption((option) => option.setName("image_asset").setDescription("Application asset name.").setAutocomplete(true))
    .addStringOption((option) => option.setName("streaming_url").setDescription("Required for Streaming.")));

function templateChoices(): Array<{ name: string; value: string }> {
  return [
    ["webtoon", "WEBTOON announcement"], ["instagram", "Instagram announcement"],
    ["welcome", "Welcome message"], ["leave", "Leave message"], ["warn", "Warning DM"],
    ["timeout", "Timeout DM"], ["kick", "Kick DM"], ["ban", "Ban DM"], ["dm", "Official DM"],
    ["whois_panel", "Who Is panel"], ["whois_sbg:1", "Who Is SBG — Page 1"],
    ["whois_sbg:2", "Who Is SBG — Page 2"], ["whois_sbg:3", "Who Is SBG — Page 3"],
    ["whois_sbg:4", "Who Is SBG — Page 4"], ["whois_red:1", "Who Is Red — Page 1"],
    ["whois_red:2", "Who Is Red — Page 2"], ["whois_red:3", "Who Is Red — Page 3"],
    ["whois_red:4", "Who Is Red — Page 4"], ["whois_sniffer:1", "Who Is Sniffer — Page 1"],
    ["whois_sniffer:2", "Who Is Sniffer — Page 2"], ["whois_cmd_sbg", "/whois SBG"],
    ["whois_cmd_red", "/whois Red"], ["whois_cmd_sniffer", "/whois Sniffer"],
  ].map(([value, name]) => ({ value: value!, name: name! }));
}

export const slashCommands = [
  new SlashCommandBuilder().setName("ping").setDescription("Check Discord Gateway and API response latency."),
  new SlashCommandBuilder().setName("whois").setDescription("Learn about SBG Sniffer, Red, and School Bus Graveyard.")
    .addStringOption((option) => option.setName("topic").setDescription("Choose an archive.").setRequired(true)
      .addChoices({ name: "SBG Sniffer (This Bot)", value: "bot" }, { name: "Red (@lilredbeany)", value: "red" }, { name: "School Bus Graveyard (SBG)", value: "sbg" })),
  new SlashCommandBuilder().setName("dm").setDescription("Send a direct message to a server member.")
    .setDefaultMemberPermissions(PermissionFlagsBits.Administrator)
    .addUserOption((option) => option.setName("user").setDescription("Recipient.").setRequired(true))
    .addStringOption((option) => option.setName("message").setDescription("Message to send.").setRequired(true))
    .addBooleanOption((option) => option.setName("use_embed").setDescription("Use the red staff embed.")),
  new SlashCommandBuilder().setName("warn").setDescription("Issue a warning to a server member.")
    .setDefaultMemberPermissions(PermissionFlagsBits.Administrator)
    .addUserOption((option) => option.setName("user").setDescription("Member.").setRequired(true))
    .addStringOption((option) => option.setName("reason").setDescription("Warning reason.").setRequired(true)),
  new SlashCommandBuilder().setName("kick").setDescription("Kick a member and send a removal notice.")
    .setDefaultMemberPermissions(PermissionFlagsBits.Administrator)
    .addUserOption((option) => option.setName("user").setDescription("Member.").setRequired(true))
    .addStringOption((option) => option.setName("reason").setDescription("Kick reason.").setRequired(true))
    .addStringOption((option) => option.setName("duration").setDescription("How long they are removed.")),
  new SlashCommandBuilder().setName("timeout").setDescription("Temporarily restrict a server member.")
    .setDefaultMemberPermissions(PermissionFlagsBits.Administrator)
    .addUserOption((option) => option.setName("user").setDescription("Member.").setRequired(true))
    .addIntegerOption((option) => option.setName("duration_minutes").setDescription("1–40320 minutes.").setMinValue(1).setMaxValue(40320).setRequired(true))
    .addStringOption((option) => option.setName("reason").setDescription("Timeout reason.").setRequired(true)),
  new SlashCommandBuilder().setName("ban").setDescription("Ban a member from the server.")
    .setDefaultMemberPermissions(PermissionFlagsBits.Administrator)
    .addUserOption((option) => option.setName("user").setDescription("Member.").setRequired(true))
    .addStringOption((option) => option.setName("reason").setDescription("Ban reason.").setRequired(true))
    .addIntegerOption((option) => option.setName("delete_message_days").setDescription("Recent message history to delete (0–7 days).").setMinValue(0).setMaxValue(7)),
  new SlashCommandBuilder().setName("unban").setDescription("Remove a server ban by user ID.")
    .setDefaultMemberPermissions(PermissionFlagsBits.Administrator)
    .addStringOption((option) => option.setName("user").setDescription("Banned user's numeric ID.").setRequired(true).setAutocomplete(true))
    .addStringOption((option) => option.setName("reason").setDescription("Reason for unbanning.")),
  admin,
].map((command) => command.toJSON());

export const editMessageContext = new ContextMenuCommandBuilder()
  .setName("Edit Bot Message")
  .setType(ApplicationCommandType.Message)
  .toJSON();
