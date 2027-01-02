import { archiveInstagram } from "../services/instagramService.js";
import { withDiscordClient } from "./client.js";

function parseArgs(args: string[]): { latest: boolean; limit: number } {
  let latest = false;
  let limit = 5;
  for (let index = 0; index < args.length; index += 1) {
    const argument = args[index];
    if (argument === "--latest") latest = true;
    else if (argument === "--limit") {
      const value = Number(args[index + 1]);
      if (!Number.isSafeInteger(value) || value < 1) throw new Error("--limit must be a positive integer.");
      limit = value;
      index += 1;
    } else throw new Error(`Unknown option: ${argument}`);
  }
  return { latest, limit };
}

async function main(): Promise<void> {
  const count = await withDiscordClient((client) => archiveInstagram(client, parseArgs(process.argv.slice(2))));
  console.info(`Instagram archive complete: posted ${count} post(s).`);
}

main().catch((error) => {
  console.error("Instagram archive failed:", error);
  process.exitCode = 1;
});
