import { load } from "cheerio";
import { XMLParser } from "fast-xml-parser";
import sharp from "sharp";
import type { Client } from "discord.js";
import { readConfig } from "../config/env.js";
import { loadState, saveState } from "../utils/state.js";
import { fetchTopComments } from "./webtoonComments.js";
import { sendAnnouncement, SERIES_URL, webtoonHeader } from "./announcementService.js";

const LIST_URL = `${SERIES_URL}&page=`;
const RSS_URL = "https://www.webtoons.com/en/thriller/school-bus-graveyard/rss?title_no=2705";
const HEADERS = {
  "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
  Referer: "https://www.webtoons.com/",
};
const COOKIES = "pagGDPR=true; ageGatePass=true";
const PAGE_TIMEOUT_MS = 30_000;
const PAGE_RETRIES = 2;
const coverCache = new Map<string, string>();

export interface WebtoonEpisode {
  title: string;
  url: string;
  thumbnail?: string;
  releaseDate: string;
  number?: number;
}

function absolute(value: string, base: string): string {
  return new URL(value, base).toString();
}

export function extractEpisodeId(url: string): string {
  return new URL(url).searchParams.get("episode_no") ?? url;
}

async function fetchListPage(page: number): Promise<string> {
  const url = `${LIST_URL}${page}`;
  for (let attempt = 0; attempt <= PAGE_RETRIES; attempt += 1) {
    let response: Response;
    let body: string;
    try {
      response = await fetch(url, {
        headers: { ...HEADERS, Cookie: COOKIES },
        signal: AbortSignal.timeout(PAGE_TIMEOUT_MS),
      });
      body = await response.text();
    } catch (error) {
      if (attempt === PAGE_RETRIES) {
        throw new Error(`WEBTOON list page ${page} failed after ${attempt + 1} attempts.`, { cause: error });
      }
      const delay = (attempt + 1) * 1_000;
      console.warn(`WEBTOON list page ${page} fetch failed; retrying in ${delay}ms:`, error);
      await new Promise((resolve) => setTimeout(resolve, delay));
      continue;
    }
    if (!response.ok) throw new Error(`WEBTOON returned ${response.status} for list page ${page}.`);
    return body;
  }
  throw new Error(`WEBTOON list page ${page} could not be fetched.`);
}

export async function scrapeEpisodes(): Promise<WebtoonEpisode[]> {
  const episodes: WebtoonEpisode[] = [];
  const seenEpisodes = new Set<number>();
  for (let page = 1; page <= 15; page += 1) {
    const $ = load(await fetchListPage(page));
    const pageEpisodes: WebtoonEpisode[] = [];
    $("ul#_listUl li._episodeItem").each((_index, item) => {
      const link = $(item).find("a[href*='episode_no=']").first();
      const href = link.attr("href");
      if (!href) return;
      const title = $(item).find(".subj").first().text().trim() || link.text().trim();
      const image = $(item).find("span.thmb img").first();
      const thumb = image.attr("data-lazy-src") || image.attr("src");
      const number = title.match(/\b(?:episode|ep\.?)\s*#?(\d+)\b/i)?.[1];
      pageEpisodes.push({
        title,
        url: absolute(href, "https://www.webtoons.com"),
        ...(thumb ? { thumbnail: absolute(thumb, "https://www.webtoons.com") } : {}),
        releaseDate: $(item).find("span.date").first().text().trim(),
        ...(number ? { number: Number(number) } : {}),
      });
    });
    if (pageEpisodes.length === 0) {
      if (page === 1) throw new Error("WEBTOON episode list page 1 contained no episodes.");
      break;
    }
    const newEpisodes = pageEpisodes.filter((episode) => {
      if (episode.number === undefined || seenEpisodes.has(episode.number)) return false;
      seenEpisodes.add(episode.number);
      return true;
    });
    episodes.push(...newEpisodes);
    if (newEpisodes.length === 0 || page >= 15) break;
  }
  if (episodes.length === 0) throw new Error("WEBTOON episode list contained no numbered episodes.");
  return episodes.sort((a, b) => a.number! - b.number!);
}

async function getOgImage(url: string): Promise<string | undefined> {
  const response = await fetch(url, { headers: { ...HEADERS, Cookie: COOKIES }, signal: AbortSignal.timeout(30_000) });
  if (!response.ok) throw new Error(`WEBTOON returned ${response.status} for ${url}.`);
  const $ = load(await response.text());
  const content = $("meta[property='og:image']").attr("content");
  return content ? absolute(content, url) : undefined;
}

async function downloadImage(url: string, background: string): Promise<Buffer> {
  let lastError: unknown;
  for (let attempt = 1; attempt <= 3; attempt += 1) {
    try {
      const response = await fetch(url, { headers: { ...HEADERS, Cookie: COOKIES }, signal: AbortSignal.timeout(30_000) });
      if (!response.ok) throw new Error(`Image download returned ${response.status}: ${url}`);
      return await sharp(Buffer.from(await response.arrayBuffer()))
        .flatten({ background })
        .jpeg({ quality: 90, mozjpeg: true })
        .toBuffer();
    } catch (error) {
      lastError = error;
      if (attempt === 3) break;
      console.warn(`WEBTOON image download failed (attempt ${attempt}/3); retrying:`, error);
      await new Promise((resolve) => setTimeout(resolve, attempt * 2000));
    }
  }
  throw lastError;
}

async function previewImage(url: string): Promise<string | undefined> {
  const response = await fetch(url, { headers: { ...HEADERS, Cookie: COOKIES }, signal: AbortSignal.timeout(20_000) });
  if (!response.ok) throw new Error(`WEBTOON episode page returned ${response.status}.`);
  const $ = load(await response.text());
  const images = $("div#_imageList img").toArray();
  const target = images.length >= 3 ? images[2] : images[0];
  const src = target ? $(target).attr("data-url") || $(target).attr("src") : undefined;
  return src ? absolute(src, url) : undefined;
}

async function seriesCover(): Promise<string | undefined> {
  const cached = coverCache.get(SERIES_URL);
  if (cached) return cached;
  const cover = await getOgImage(SERIES_URL);
  if (cover) {
    coverCache.set(SERIES_URL, cover);
    if (coverCache.size > 4) coverCache.delete(coverCache.keys().next().value!);
  }
  return cover;
}

async function cropThumbnailVariant(image: Buffer): Promise<Buffer> {
  const metadata = await sharp(image).metadata();
  const width = metadata.width ?? 1;
  const height = metadata.height ?? 1;
  const cropWidth = Math.max(1, Math.floor(width * 0.7));
  const cropHeight = Math.max(1, Math.floor(height * 0.7));
  return sharp(image)
    .extract({ left: Math.floor((width - cropWidth) / 2), top: Math.floor((height - cropHeight) / 2), width: cropWidth, height: cropHeight })
    .jpeg({ quality: 90, mozjpeg: true })
    .toBuffer();
}

function collectRssImages(value: unknown, key = ""): string[] {
  if (Array.isArray(value)) return value.flatMap((item) => collectRssImages(item, key));
  if (!value || typeof value !== "object") {
    if (typeof value === "string" && (key === "description" || key === "content:encoded" || key === "content")) {
      const $ = load(value);
      return $("img").toArray().flatMap((image) => {
        const url = $(image).attr("src");
        return url ? [url] : [];
      });
    }
    return [];
  }
  const record = value as Record<string, unknown>;
  if (["media:thumbnail", "media:content", "enclosure"].includes(key)) {
    const url = record.url ?? record.href;
    if (typeof url === "string") return [url];
  }
  return Object.entries(record).flatMap(([childKey, child]) => collectRssImages(child, childKey));
}

async function rssEpisodes(): Promise<Array<{ id: string; title: string; url: string; date?: string; images: string[] }>> {
  const response = await fetch(RSS_URL, { headers: { ...HEADERS, Cookie: COOKIES }, signal: AbortSignal.timeout(30_000) });
  if (!response.ok) throw new Error(`WEBTOON RSS returned ${response.status}.`);
  const parser = new XMLParser({ ignoreAttributes: false, attributeNamePrefix: "", isArray: (name) => ["item", "media:thumbnail", "media:content", "enclosure"].includes(name) });
  const document = parser.parse(await response.text()) as { rss?: { channel?: { item?: Array<Record<string, unknown>> } } };
  const items = document.rss?.channel?.item ?? [];
  return items.map((item) => {
    const url = String(item.link ?? "");
    const images = [...new Set(collectRssImages(item))];
    return {
      id: new URL(url).searchParams.get("episode_no") ?? String(item.guid ?? url),
      title: String(item.title ?? "New School Bus Graveyard episode"),
      url,
      date: String(item.pubDate ?? ""),
      images,
    };
  });
}

export async function checkWebtoon(client: Client): Promise<boolean> {
  const state = await loadState();
  const entries = await rssEpisodes();
  if (!entries.length) throw new Error("WEBTOON RSS returned no episode entries.");
  const lastId = String(state.last_webtoon_id ?? "");
  const currentIndex = entries.findIndex((entry) => entry.id === lastId);
  if (lastId && currentIndex < 0) {
    state.last_webtoon_id = entries[0]!.id;
    await saveState(state);
    console.warn(`Saved WEBTOON episode ${lastId} is no longer in RSS; advanced baseline.`);
    return false;
  }
  const fresh = lastId ? entries.slice(0, currentIndex).reverse() : entries.slice(0, 1).reverse();
  const config = readConfig();
  const cover = fresh.length ? await seriesCover() : undefined;
  if (fresh.length && !cover) throw new Error("Could not find the official WEBTOON series cover.");
  for (const entry of fresh) {
    let thumb = entry.images.find((image) => image !== cover);
    if (!thumb) thumb = await getOgImage(entry.url);
    if (!thumb) throw new Error(`No official episode thumbnail for ${entry.title}.`);
    const preview = await previewImage(entry.url).catch(() => undefined);
    const rssPreview = entry.images.find((image) => image !== thumb);
    const image1 = await downloadImage(thumb, "#ffffff");
    let image2: Buffer;
    const alternate = preview ?? rssPreview;
    if (alternate && alternate !== thumb) {
      try {
        image2 = await downloadImage(alternate, "#ffffff");
      } catch (error) {
        console.warn(`Could not download chapter preview ${alternate}; using a cropped episode thumbnail instead:`, error);
        image2 = await cropThumbnailVariant(image1);
      }
    } else image2 = await cropThumbnailVariant(image1);
    const coverBytes = await downloadImage(cover!, "#d92b2b");
    const releaseDate = entry.date ? new Date(entry.date).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" }) : "";
    const roleId = config.webtoonRoleId;
    await sendAnnouncement(client, {
      channelId: config.webtoonChannelId,
      title: entry.title,
      header: await webtoonHeader(entry.title, roleId),
      body: `> Ashlyn is a loner in high school with no friends....\n\n${releaseDate ? `-# Released on ${releaseDate} • ` : "-# "}School Bus Graveyard • WEBTOON Official`,
      imageUrls: ["attachment://thumb_1.jpg", "attachment://thumb_2.jpg", "attachment://cover.jpg"],
      imageFiles: [
        { name: "thumb_1.jpg", data: image1, contentType: "image/jpeg" },
        { name: "thumb_2.jpg", data: image2, contentType: "image/jpeg" },
        { name: "cover.jpg", data: coverBytes, contentType: "image/jpeg" },
      ],
      sourceUrl: entry.url,
      sourceLabel: "📖 Read Episode",
      secondaryUrl: SERIES_URL,
      secondaryLabel: "📚 Series Page",
      allowedRoleIds: roleId ? [roleId] : [],
      comments: await fetchTopComments(Number(entry.id)).catch((error) => {
        console.warn("Could not retrieve WEBTOON comments:", error);
        return [];
      }),
      thread: true,
    });
    state.last_webtoon_id = entry.id;
    await saveState(state);
  }
  return fresh.length > 0;
}

export async function archiveEpisodes(
  client: Client,
  options: { latest?: boolean; startFrom?: number } = {},
): Promise<number> {
  let episodes = await scrapeEpisodes();
  if (options.latest) episodes = episodes.slice(-1);
  else if (options.startFrom !== undefined) {
    if (options.startFrom < 1) throw new RangeError("start_from must be a positive episode number.");
    const index = episodes.findIndex((episode) => episode.number === options.startFrom);
    if (index < 0) throw new Error(`Episode ${options.startFrom} was not found.`);
    episodes = episodes.slice(index);
  } else {
    const state = await loadState();
    const saved = String(state.last_webtoon_id ?? "");
    if (saved) {
      const index = episodes.findIndex((episode) => extractEpisodeId(episode.url) === saved || String(episode.number) === saved);
      if (index < 0) throw new Error(`Saved WEBTOON episode ${saved} was not found; choose a resume point.`);
      episodes = episodes.slice(index + 1);
    }
  }
  if (!episodes.length) return 0;
  const config = readConfig();
  for (const episode of episodes) {
    const cover = await seriesCover();
    if (!cover || !episode.thumbnail) throw new Error(`Missing official images for ${episode.title}.`);
    const preview = await previewImage(episode.url).catch(() => undefined);
    const thumb1 = await downloadImage(episode.thumbnail, "#ffffff");
    let thumb2: Buffer;
    if (preview && preview !== episode.thumbnail) {
      try {
        thumb2 = await downloadImage(preview, "#ffffff");
      } catch (error) {
        console.warn(`Could not download chapter preview ${preview}; using a cropped episode thumbnail instead:`, error);
        thumb2 = await cropThumbnailVariant(thumb1);
      }
    } else thumb2 = await cropThumbnailVariant(thumb1);
    const coverData = await downloadImage(cover, "#d92b2b");
    await sendAnnouncement(client, {
      channelId: config.webtoonChannelId,
      title: episode.title,
      header: await webtoonHeader(episode.title),
      body: `> Ashlyn is a loner in high school with no friends....\n\n-# School Bus Graveyard • WEBTOON Official`,
      imageUrls: ["attachment://thumb_1.jpg", "attachment://thumb_2.jpg", "attachment://cover.jpg"],
      imageFiles: [
        { name: "thumb_1.jpg", data: thumb1, contentType: "image/jpeg" },
        { name: "thumb_2.jpg", data: thumb2, contentType: "image/jpeg" },
        { name: "cover.jpg", data: coverData, contentType: "image/jpeg" },
      ],
      sourceUrl: episode.url,
      sourceLabel: "📖 Read Episode",
      secondaryUrl: SERIES_URL,
      secondaryLabel: "📚 Series Page",
      comments: await fetchTopComments(Number(extractEpisodeId(episode.url))).catch(() => []),
      thread: true,
    });
    const state = await loadState();
    state.last_webtoon_id = extractEpisodeId(episode.url);
    await saveState(state);
  }
  return episodes.length;
}
