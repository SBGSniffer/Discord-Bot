import type { Client } from "discord.js";
import { checkInstagram, checkInstagramStories } from "./instagramService.js";
import { checkWebtoon } from "./webtoonService.js";

let running = false;
let instagramTimer: NodeJS.Timeout | undefined;
let webtoonTimer: NodeJS.Timeout | undefined;

function nextWibCheck(): number {
  const now = new Date();
  const local = new Date(now.toLocaleString("en-US", { timeZone: "Asia/Jakarta" }));
  const candidates = [8 * 60 + 15, 9 * 60 + 15]
    .map((minutes) => {
      const target = new Date(local);
      target.setHours(Math.floor(minutes / 60), minutes % 60, 0, 0);
      if (target <= local) target.setDate(target.getDate() + 1);
      return target.getTime() - local.getTime();
    });
  return Math.min(...candidates);
}

export function startMonitors(client: Client): void {
  if (running) return;
  running = true;
  const runInstagram = async (): Promise<void> => {
    try {
      await checkInstagram(client);
    } catch (error) {
      console.error("Instagram update check failed:", error);
    }
    try {
      await checkInstagramStories(client);
    } catch (error) {
      console.error("Instagram story check failed:", error);
    }
    if (running) instagramTimer = setTimeout(() => void runInstagram(), 60 * 60 * 1000);
  };
  const runWebtoon = async (): Promise<void> => {
    try {
      await checkWebtoon(client);
    } catch (error) {
      console.error("WEBTOON update check failed:", error);
    }
    if (running) webtoonTimer = setTimeout(() => void runWebtoon(), nextWibCheck());
  };
  instagramTimer = setTimeout(() => void runInstagram(), 0);
  webtoonTimer = setTimeout(() => void runWebtoon(), nextWibCheck());
}

export function stopMonitors(): void {
  running = false;
  if (instagramTimer) clearTimeout(instagramTimer);
  if (webtoonTimer) clearTimeout(webtoonTimer);
}
