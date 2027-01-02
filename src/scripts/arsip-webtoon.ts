import { archiveEpisodes, scrapeEpisodes } from "../services/webtoonService.js";
import { withDiscordClient } from "./client.js";

function parseArgs(args: string[]): { preview: boolean; latest: boolean; startFrom?: number } {
  let preview = false;
  let latest = false;
  let startFrom: number | undefined;
  for (let index = 0; index < args.length; index += 1) {
    const argument = args[index];
    if (argument === "--preview") preview = true;
    else if (argument === "--latest") latest = true;
    else if (argument === "--start-from") {
      const raw = args[index + 1];
      const parsed = Number(raw);
      if (!raw || !Number.isSafeInteger(parsed) || parsed < 1) throw new Error("--start-from must be a positive episode number.");
      startFrom = parsed;
      index += 1;
    } else throw new Error(`Unknown option: ${argument}`);
  }
  if (preview && (latest || startFrom !== undefined)) throw new Error("--preview cannot be combined with --latest or --start-from.");
  return { preview, latest, ...(startFrom === undefined ? {} : { startFrom }) };
}

async function main(): Promise<void> {
  const options = parseArgs(process.argv.slice(2));
  if (options.preview) {
    const episodes = await scrapeEpisodes();
    console.info("First 5 episode thumbnail URLs:");
    for (const episode of episodes.slice(0, 5)) console.info(`Episode ${episode.number}: ${episode.thumbnail}`);
    console.info("\nFirst 3 episode records:");
    for (const episode of episodes.slice(0, 3)) {
      console.info(`Episode ${episode.number} | ${episode.title} | ${episode.releaseDate || "Release date unavailable"} | ${episode.thumbnail}`);
    }
    return;
  }
  const count = await withDiscordClient((client) => archiveEpisodes(client, options));
  console.info(`Archive complete: posted ${count} episode(s).`);
}

main().catch((error) => {
  console.error("WEBTOON archive failed:", error);
  process.exitCode = 1;
});
