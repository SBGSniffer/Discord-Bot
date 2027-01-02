import { Client, Events, GatewayIntentBits } from "discord.js";
import { readConfig } from "../config/env.js";
import { startMonitors, stopMonitors } from "../services/monitorService.js";

const client = new Client({ intents: [GatewayIntentBits.Guilds] });
client.once(Events.ClientReady, () => {
  console.info(`Update monitor online as ${client.user?.tag ?? "unknown user"}.`);
  startMonitors(client);
});
process.once("SIGINT", () => {
  stopMonitors();
  client.destroy();
});
process.once("SIGTERM", () => {
  stopMonitors();
  client.destroy();
});
client.login(readConfig().token).catch((error) => {
  console.error("Update monitor failed to log in:", error);
  process.exitCode = 1;
});
