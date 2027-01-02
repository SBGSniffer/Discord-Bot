import { Client, Events, GatewayIntentBits } from "discord.js";
import { once } from "node:events";
import { readConfig } from "../config/env.js";

export async function withDiscordClient<T>(run: (client: Client) => Promise<T>): Promise<T> {
  const client = new Client({ intents: [GatewayIntentBits.Guilds] });
  const ready = once(client, Events.ClientReady);
  try {
    await client.login(readConfig().token);
    await ready;
    return await run(client);
  } finally {
    client.destroy();
  }
}
