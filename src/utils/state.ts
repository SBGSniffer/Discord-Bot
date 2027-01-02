import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import path from "node:path";
import { randomUUID } from "node:crypto";
import { PROJECT_ROOT } from "../config/env.js";

export type BotState = Record<string, unknown> & {
  last_webtoon_id?: string;
  last_ig_shortcode?: string;
  last_ig_timestamp?: number;
  message_threads: Record<string, string>;
  seen_story_ids: string[];
  activity_config: Record<string, unknown> | null;
};

export const DATA_DIR = path.join(PROJECT_ROOT, "data");
export const STATE_FILE = path.join(DATA_DIR, "state.json");

export async function loadState(): Promise<BotState> {
  let serialized: string;
  try {
    serialized = await readFile(STATE_FILE, "utf8");
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") {
      return {
        last_webtoon_id: "",
        last_ig_shortcode: "",
        message_threads: {},
        seen_story_ids: [],
        activity_config: null,
      };
    }
    throw error;
  }
  const state: unknown = JSON.parse(serialized);
  if (!state || typeof state !== "object" || Array.isArray(state)) {
    throw new TypeError("state.json must contain a JSON object.");
  }
  const result = state as BotState;
  result.last_webtoon_id ??= "";
  result.last_ig_shortcode ??= "";
  if (!result.message_threads || typeof result.message_threads !== "object" || Array.isArray(result.message_threads)) {
    result.message_threads = {};
  } else {
    for (const [messageId, threadId] of Object.entries(result.message_threads)) {
      if (typeof threadId !== "string") delete result.message_threads[messageId];
    }
  }
  if (!Array.isArray(result.seen_story_ids)) {
    result.seen_story_ids = [];
  } else {
    result.seen_story_ids = [...new Set(result.seen_story_ids.filter((storyId) => typeof storyId === "string"))];
  }
  if (result.activity_config === undefined || (result.activity_config !== null
    && (typeof result.activity_config !== "object" || Array.isArray(result.activity_config)))) {
    result.activity_config = null;
  }
  return result;
}

export async function saveState(state: BotState): Promise<void> {
  await mkdir(DATA_DIR, { recursive: true });
  const temporaryPath = `${STATE_FILE}.${process.pid}.${randomUUID()}.tmp`;
  try {
    await writeFile(temporaryPath, `${JSON.stringify(state, null, 2)}\n`, "utf8");
    await rename(temporaryPath, STATE_FILE);
  } catch (error) {
    const { unlink } = await import("node:fs/promises");
    await unlink(temporaryPath).catch(() => undefined);
    throw error;
  }
}

export function statePath(...segments: string[]): string {
  return path.join(DATA_DIR, ...segments);
}
