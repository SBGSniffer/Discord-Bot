import { REST, Routes } from "discord.js";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { readConfig } from "./config/env.js";
import { editMessageContext, slashCommands } from "./commands/index.js";

export async function deployCommands(): Promise<void> {
  const config = readConfig();
  const rest = new REST({ version: "10" }).setToken(config.token);
  const applicationId = (await rest.get(Routes.oauth2CurrentApplication()) as { id: string }).id;
  await rest.put(Routes.applicationCommands(applicationId), {
    body: [...slashCommands, editMessageContext],
  });
  console.info(`Registered ${slashCommands.length + 1} application commands.`);
}

if (process.argv[1] && fileURLToPath(import.meta.url) === resolve(process.argv[1])) {
  deployCommands().catch((error) => {
    console.error("Slash command deployment failed:", error);
    process.exitCode = 1;
  });
}
