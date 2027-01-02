import { load } from "cheerio";
import type { Client } from "discord.js";
import { chromium, type Browser, type BrowserContext, type LaunchOptions } from "playwright";
import { readConfig } from "../config/env.js";
import { loadState, saveState } from "../utils/state.js";
import { instagramHeader, sendAnnouncement, type Comment } from "./announcementService.js";

export const INSTAGRAM_USERNAME = "lilredbeany";
const FIREFOX_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0";
const INSTAGRAM_APP_ID = "936619743392459";
const INSTAGRAM_HOME_URL = "https://www.instagram.com/";
const PROFILE_INFO_COOLDOWN_MS = 30 * 60 * 1_000;
const INSTALOADER_USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36";
const PROFILE_URL = `https://www.instagram.com/${INSTAGRAM_USERNAME}/`;
const PROFILE_COOKIES = "sessionid=; mid=; ig_pr=1; ig_vw=1920; csrftoken=; s_network=; ds_user_id=";
const INSTALOADER_PAGE_HEADERS = {
  "User-Agent": INSTALOADER_USER_AGENT,
  "Accept-Language": "en-US,en;q=0.8",
  Referer: "https://www.instagram.com/",
  "x-ig-app-id": "936619743392459",
  Cookie: PROFILE_COOKIES,
  Accept: "text/html",
  "Sec-Fetch-Dest": "document",
  "Sec-Fetch-Mode": "navigate",
  "Sec-Fetch-Site": "none",
};
let profileInfoCooldownUntil = 0;

interface InstagramRequestContext {
  cookieHeader?: string;
  csrfToken?: string;
}

type InstagramBrowserLauncher = (options: LaunchOptions) => Promise<Browser>;

function csrfTokenFromCookie(cookieHeader: string): string | undefined {
  return cookieHeader.match(/(?:^|;\s*)csrftoken=([^;]+)/i)?.[1];
}

function instagramCookieHeader(config: ReturnType<typeof readConfig>): string | undefined {
  if (config.instagramCookie) {
    if (/[\r\n]/.test(config.instagramCookie)) throw new Error("IG_COOKIE must be a single-line Cookie header.");
    return config.instagramCookie;
  }
  const sessionId = config.instagramSessionId;
  if (!sessionId) return undefined;
  if (sessionId.includes(";") || /\s/.test(sessionId)) {
    throw new Error("IG_SESSIONID contains invalid cookie characters.");
  }
  const dsUserId = sessionId.match(/^(\d+)(?:%3a|:)/i)?.[1];
  return `sessionid=${sessionId}${dsUserId ? `; ds_user_id=${dsUserId}` : ""}`;
}

function createInstagramRequestContext(
  config: ReturnType<typeof readConfig> = readConfig(false),
): InstagramRequestContext {
  const cookieHeader = instagramCookieHeader(config);
  const csrfToken = cookieHeader ? csrfTokenFromCookie(cookieHeader) : undefined;
  return {
    ...(cookieHeader ? { cookieHeader } : {}),
    ...(csrfToken ? { csrfToken } : {}),
  };
}

function browserCookiesFromHeader(cookieHeader: string): Array<{
  name: string;
  value: string;
  domain: string;
  path: string;
  secure: boolean;
  httpOnly: boolean;
}> {
  const cookies = cookieHeader.split(";").flatMap((part) => {
    const separator = part.indexOf("=");
    if (separator <= 0) return [];
    const name = part.slice(0, separator).trim();
    const value = part.slice(separator + 1).trim();
    if (!name) return [];
    return [{
      name,
      value,
      domain: ".instagram.com",
      path: "/",
      secure: true,
      httpOnly: name.toLowerCase() === "sessionid",
    }];
  });
  if (!cookies.length) throw new Error("IG_COOKIE did not contain any valid Instagram cookies.");
  return cookies;
}

async function createAuthenticatedInstagramBrowserContext(
  browser: Browser,
  context: InstagramRequestContext,
): Promise<BrowserContext> {
  if (!context.cookieHeader) throw new Error("Configure IG_COOKIE or IG_SESSIONID for Instagram browser access.");
  const browserContext = await browser.newContext({ userAgent: FIREFOX_USER_AGENT });
  await browserContext.addCookies(browserCookiesFromHeader(context.cookieHeader));
  await browserContext.setExtraHTTPHeaders({
    "x-ig-app-id": INSTAGRAM_APP_ID,
    "x-asbd-id": "359341",
    "x-requested-with": "XMLHttpRequest",
    Origin: "https://www.instagram.com",
    ...(context.csrfToken ? { "x-csrftoken": context.csrfToken } : {}),
  });
  return browserContext;
}

function instagramRequestHeaders(context: InstagramRequestContext, referer: string): Record<string, string> {
  if (!context.cookieHeader) return { ...INSTALOADER_PAGE_HEADERS, Referer: referer };
  return {
    "User-Agent": FIREFOX_USER_AGENT,
    "Accept-Language": "en-US,en;q=0.5",
    Accept: "*/*",
    Cookie: context.cookieHeader,
    "x-ig-app-id": INSTAGRAM_APP_ID,
    "x-asbd-id": "359341",
    "x-requested-with": "XMLHttpRequest",
    Origin: "https://www.instagram.com",
    Referer: referer,
    ...(context.csrfToken ? { "x-csrftoken": context.csrfToken } : {}),
  };
}

export interface InstagramPost {
  shortcode: string;
  caption: string;
  date: Date;
  imageUrls: string[];
  comments?: Comment[];
}

export interface InstagramStory {
  id: string;
  permalinkId: string;
  caption: string;
  date: Date;
  imageUrl?: string | undefined;
  videoUrl?: string;
}

function shortcodeId(shortcode: string): bigint | undefined {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
  let id = 0n;
  if (!shortcode) return undefined;
  for (const character of shortcode) {
    const digit = alphabet.indexOf(character);
    if (digit < 0) return undefined;
    id = id * 64n + BigInt(digit);
  }
  return id;
}

export function filterNewerInstagramPosts(
  posts: InstagramPost[],
  lastShortcode: string,
  lastTimestamp?: number,
): InstagramPost[] {
  if (!lastShortcode) return posts;
  const savedId = shortcodeId(lastShortcode);
  return posts.filter((post) => {
    if (post.shortcode === lastShortcode) return false;
    const postId = shortcodeId(post.shortcode);
    if (postId !== undefined && savedId !== undefined) return postId > savedId;
    const postTimestamp = post.date.getTime();
    if (lastTimestamp === undefined || !Number.isFinite(lastTimestamp) || !Number.isFinite(postTimestamp)) return true;
    return postTimestamp > lastTimestamp;
  });
}

export function selectInstagramArchivePosts(
  posts: InstagramPost[],
  lastShortcode: string,
  lastTimestamp: number | undefined,
  options: { latest?: boolean; limit?: number; ignoreSeen?: boolean } = {},
): InstagramPost[] {
  const sorted = newestFirst(posts);
  const candidates = options.ignoreSeen
    ? sorted
    : filterNewerInstagramPosts(sorted, lastShortcode, lastTimestamp);
  if (options.latest) return candidates.slice(0, 1);
  return candidates.slice(0, Math.max(1, options.limit ?? 5)).reverse();
}

function newestFirst(posts: InstagramPost[]): InstagramPost[] {
  return [...posts].sort((left, right) => {
    const leftId = shortcodeId(left.shortcode);
    const rightId = shortcodeId(right.shortcode);
    if (leftId !== undefined && rightId !== undefined && leftId !== rightId) {
      return leftId > rightId ? -1 : 1;
    }
    return right.date.getTime() - left.date.getTime();
  });
}

function commentsFromConnection(value: unknown): Comment[] {
  if (!value || typeof value !== "object") return [];
  const edges = (value as { edges?: unknown }).edges;
  if (!Array.isArray(edges)) return [];
  return edges.flatMap((edge): Comment[] => {
    if (!edge || typeof edge !== "object") return [];
    const node = (edge as { node?: unknown }).node;
    if (!node || typeof node !== "object") return [];
    const comment = node as Record<string, unknown>;
    const owner = comment.owner && typeof comment.owner === "object"
      ? comment.owner as Record<string, unknown>
      : comment.user && typeof comment.user === "object"
        ? comment.user as Record<string, unknown>
        : undefined;
    const author = owner?.username;
    const body = comment.text;
    if (typeof author !== "string" || typeof body !== "string" || !author.trim() || !body.trim()) return [];
    const likes = Number(comment.like_count ?? comment.comment_like_count ?? 0);
    return [{ author, body, likes: Number.isFinite(likes) ? Math.max(0, likes) : 0 }];
  });
}

function commentsFromPost(post: Record<string, unknown>): Comment[] {
  const comments = [
    ...commentsFromConnection(post.edge_media_to_preview_comment),
    ...commentsFromConnection(post.edge_media_to_parent_comment),
  ];
  return [...new Map(comments.map((comment) => [`${comment.author}\n${comment.body}`, comment] as const)).values()];
}

function mergeInstagramPost(existing: InstagramPost, incoming: InstagramPost): InstagramPost {
  const comments = [...new Map(
    [...(existing.comments ?? []), ...(incoming.comments ?? [])]
      .map((comment) => [`${comment.author}\n${comment.body}`, comment] as const),
  ).values()];
  return {
    ...existing,
    ...incoming,
    caption: incoming.caption || existing.caption,
    imageUrls: incoming.imageUrls.length ? incoming.imageUrls : existing.imageUrls,
    ...(comments.length ? { comments } : {}),
  };
}

function addInstagramPost(posts: Map<string, InstagramPost>, post: InstagramPost): void {
  const existing = posts.get(post.shortcode);
  posts.set(post.shortcode, existing ? mergeInstagramPost(existing, post) : post);
}

function unwrapPost(value: unknown): InstagramPost | undefined {
  if (!value || typeof value !== "object") return undefined;
  const post = value as Record<string, unknown>;
  const shortcode = post.shortcode ?? post.code;
  if (typeof shortcode !== "string") return undefined;
  const captionNode = post.edge_media_to_caption && typeof post.edge_media_to_caption === "object"
    ? (post.edge_media_to_caption as { edges?: Array<{ node?: { text?: string } }> }).edges?.[0]?.node?.text
    : undefined;
  const captionValue = post.caption && typeof post.caption === "object"
    ? (post.caption as Record<string, unknown>).text
    : post.caption;
  const caption = typeof captionValue === "string" ? captionValue : captionNode ?? "";
  const timestamp = Number(post.taken_at ?? post.taken_at_timestamp ?? post.date ?? 0);
  const date = new Date(timestamp > 10_000_000_000 ? timestamp : timestamp * 1000);
  const sidecarEdges = post.edge_sidecar_to_children && typeof post.edge_sidecar_to_children === "object"
    ? (post.edge_sidecar_to_children as { edges?: Array<{ node?: Record<string, unknown> }> }).edges ?? []
    : [];
  const carouselMedia = Array.isArray(post.carousel_media)
    ? post.carousel_media.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object")
    : [];
  const imageFromMedia = (media: Record<string, unknown>): string | undefined => {
    if (typeof media.display_url === "string") return media.display_url;
    const imageVersions = media.image_versions2;
    if (!imageVersions || typeof imageVersions !== "object") return undefined;
    const candidates = (imageVersions as { candidates?: Array<{ url?: unknown }> }).candidates;
    const url = candidates?.[0]?.url;
    return typeof url === "string" ? url : undefined;
  };
  const imageUrls = sidecarEdges.length
    ? sidecarEdges.flatMap((edge) => edge.node ? [imageFromMedia(edge.node)].filter((url): url is string => Boolean(url)) : []).slice(0, 3)
    : carouselMedia.length
      ? carouselMedia.flatMap((media) => [imageFromMedia(media)].filter((url): url is string => Boolean(url))).slice(0, 3)
      : [imageFromMedia(post) ?? (typeof post.thumbnail_src === "string" ? post.thumbnail_src : "")].filter(Boolean);
  const comments = commentsFromPost(post);
  return {
    shortcode,
    caption,
    date: Number.isNaN(date.getTime()) ? new Date(0) : date,
    imageUrls,
    ...(comments.length ? { comments } : {}),
  };
}

function collectEmbeddedQueryData(value: unknown, data: unknown[]): void {
  if (Array.isArray(value)) {
    for (const item of value) collectEmbeddedQueryData(item, data);
    return;
  }
  if (!value || typeof value !== "object") return;
  const object = value as Record<string, unknown>;
  const bbox = object.__bbox;
  if (bbox && typeof bbox === "object") {
    const result = (bbox as Record<string, unknown>).result;
    if (result && typeof result === "object") {
      const resultData = (result as Record<string, unknown>).data;
      if (resultData && typeof resultData === "object") data.push(resultData);
    }
  }
  for (const child of Object.values(object)) collectEmbeddedQueryData(child, data);
}

function jsonScriptsFromHtml(html: string): unknown[] {
  const $ = load(html);
  const values: unknown[] = [];
  $("script[type='application/json']").each((_index, element) => {
    const script = $(element).text();
    if (!script) return;
    try {
      values.push(JSON.parse(script) as unknown);
    } catch (error) {
      if (!(error instanceof SyntaxError)) throw error;
    }
  });
  return values;
}

function embeddedQueryDataFromHtml(html: string): unknown[] {
  const data: unknown[] = [];
  for (const value of jsonScriptsFromHtml(html)) collectEmbeddedQueryData(value, data);
  return data;
}

function postsFromEmbeddedScripts(html: string): Map<string, InstagramPost> {
  const posts = new Map<string, InstagramPost>();
  for (const queryData of embeddedQueryDataFromHtml(html)) {
    const user = (queryData as Record<string, unknown>).xig_user_by_username;
    if (!user || typeof user !== "object") continue;
    const timeline = (user as Record<string, unknown>).polaris_ordered_timeline_connection;
    if (!timeline || typeof timeline !== "object") continue;
    const edges = (timeline as { edges?: Array<{ node?: unknown }> }).edges ?? [];
    for (const edge of edges) {
      const post = unwrapPost(edge.node);
      if (post) addInstagramPost(posts, post);
    }
  }
  return posts;
}

function collectPostsFromPayload(value: unknown, posts: Map<string, InstagramPost>): void {
  if (Array.isArray(value)) {
    for (const item of value) collectPostsFromPayload(item, posts);
    return;
  }
  if (!value || typeof value !== "object") return;
  const post = unwrapPost(value);
  if (post && post.shortcode.length >= 8 && !post.shortcode.includes("_")
    && (post.imageUrls.length > 0 || posts.has(post.shortcode))) {
    addInstagramPost(posts, post);
  }
  for (const child of Object.values(value)) collectPostsFromPayload(child, posts);
}

function containsTimelineConnection(value: unknown): boolean {
  if (Array.isArray(value)) return value.some(containsTimelineConnection);
  if (!value || typeof value !== "object") return false;
  const record = value as Record<string, unknown>;
  if (
    "xdt_api__v1__feed__user_timeline_graphql_connection" in record
    || "edge_owner_to_timeline_media" in record
    || "polaris_ordered_timeline_connection" in record
  ) return true;
  return Object.values(record).some(containsTimelineConnection);
}

function extractProfileShortcodes(html: string): string[] {
  const shortcodes = new Set<string>();
  const addMatches = (text: string): void => {
    const links = /\/(?:p|reel)\/([A-Za-z0-9_-]+)(?:\/|[?#"'\\]|$)/g;
    for (const match of text.matchAll(links)) {
      const shortcode = match[1];
      if (shortcode && shortcode.length >= 8 && !shortcode.includes("_")) shortcodes.add(shortcode);
    }
  };
  const $ = load(html);
  $("a[href]").each((_index, element) => addMatches($(element).attr("href") ?? ""));
  addMatches(html.replace(/\\\//g, "/"));
  return [...shortcodes];
}

async function fetchInstagramPostMetadata(
  shortcode: string,
  context: InstagramRequestContext,
): Promise<InstagramPost> {
  const postUrl = `https://www.instagram.com/p/${shortcode}/`;
  const response = await fetch(postUrl, {
    headers: instagramRequestHeaders(context, postUrl),
    signal: AbortSignal.timeout(300_000),
  });
  if (!response.ok) throw new Error(`Instagram post metadata request returned ${response.status} for ${shortcode}.`);
  const queryData = embeddedQueryDataFromHtml(await response.text());
  for (const data of queryData) {
    const mediaContainer = (data as Record<string, unknown>).xig_polaris_media;
    if (!mediaContainer || typeof mediaContainer !== "object") continue;
    const media = (mediaContainer as Record<string, unknown>).if_not_gated_logged_out;
    const post = unwrapPost(media);
    if (!post) continue;
    if (post.shortcode !== shortcode) {
      throw new Error(`Instagram returned metadata for ${post.shortcode} while fetching ${shortcode}.`);
    }
    return post;
  }
  throw new Error(`Instagram post metadata was missing for ${shortcode}.`);
}

export async function fetchInstagramPostPreview(
  shortcode: string,
  sessionId?: string,
): Promise<string> {
  const config = readConfig(false);
  const context = createInstagramRequestContext({
    ...config,
    instagramSessionId: config.instagramCookie ? config.instagramSessionId : sessionId ?? config.instagramSessionId,
  });
  if (!context.cookieHeader) throw new Error("Configure IG_COOKIE or IG_SESSIONID for Instagram post previews.");
  const postUrl = `https://www.instagram.com/p/${shortcode}/`;
  const headers = instagramRequestHeaders(context, postUrl);
  const response = await fetch(postUrl, { headers, signal: AbortSignal.timeout(30_000) });
  if (!response.ok) throw new Error(`Instagram post ${shortcode} page returned ${response.status}.`);
  const html = await response.text();
  const $ = load(html);
  const imageUrl = $("meta[property='og:image']").attr("content");
  if (imageUrl) return new URL(imageUrl, postUrl).toString();

  const oembedUrl = new URL("https://www.instagram.com/api/v1/oembed/");
  oembedUrl.searchParams.set("url", postUrl);
  const oembedResponse = await fetch(oembedUrl, {
    headers,
    signal: AbortSignal.timeout(30_000),
  });
  if (!oembedResponse.ok) throw new Error(`Instagram oEmbed request returned ${oembedResponse.status}.`);
  const payload: unknown = await oembedResponse.json();
  const thumbnailUrl = payload && typeof payload === "object"
    ? (payload as Record<string, unknown>).thumbnail_url
    : undefined;
  if (typeof thumbnailUrl !== "string" || !thumbnailUrl) {
    throw new Error(`No official preview thumbnail for ${shortcode}.`);
  }
  return new URL(thumbnailUrl, oembedUrl).toString();
}

async function postsFromProfileHtml(
  html: string,
  context: InstagramRequestContext,
): Promise<InstagramPost[]> {
  const posts = postsFromEmbeddedScripts(html);
  const shortcodes = new Set(
    [...posts.keys(), ...extractProfileShortcodes(html)]
      .filter((shortcode) => shortcode.length >= 8 && !shortcode.includes("_")),
  );
  const enriched: InstagramPost[] = [];
  for (const shortcode of shortcodes) {
    const existing = posts.get(shortcode);
    if (!existing) continue;
    const metadata = await fetchInstagramPostMetadata(shortcode, context);
    enriched.push(mergeInstagramPost(existing, metadata));
  }
  return newestFirst(enriched);
}

async function fetchProfilePage(context: InstagramRequestContext): Promise<string> {
  const response = await fetch(PROFILE_URL, {
    headers: instagramRequestHeaders(context, PROFILE_URL),
    signal: AbortSignal.timeout(300_000),
  });
  if (!response.ok) throw new Error(`Instagram profile page request returned ${response.status}.`);
  const html = await response.text();
  if (context.cookieHeader && !context.csrfToken) {
    const csrfToken = extractCsrfToken(response, html);
    if (csrfToken) {
      context.csrfToken = csrfToken;
      const cookies = context.cookieHeader.split(";").map((cookie) => cookie.trim())
        .filter((cookie) => cookie && !/^csrftoken=/i.test(cookie));
      context.cookieHeader = [...cookies, `csrftoken=${csrfToken}`].join("; ");
    }
  }
  return html;
}

async function fetchPostsFromAuthenticatedBrowser(
  limit: number,
  context: InstagramRequestContext,
  launchBrowser: InstagramBrowserLauncher,
): Promise<InstagramPost[]> {
  if (!context.cookieHeader) return [];
  const browser = await launchBrowser({
    headless: true,
    args: ["--no-sandbox", "--disable-setuid-sandbox"],
  });
  try {
    const browserContext = await createAuthenticatedInstagramBrowserContext(browser, context);
    const page = await browserContext.newPage();
    const posts = new Map<string, InstagramPost>();
    const responseErrors: unknown[] = [];
    const responseTasks: Promise<void>[] = [];

    const collectRenderedPosts = async (): Promise<void> => {
      const html = await page.content();
      for (const value of embeddedQueryDataFromHtml(html)) {
        if (containsTimelineConnection(value)) collectPostsFromPayload(value, posts);
      }
      for (const post of postsFromEmbeddedScripts(html).values()) {
        addInstagramPost(posts, post);
      }
    };
    const waitForResponses = async (): Promise<void> => {
      let processed = 0;
      while (processed < responseTasks.length) {
        const batch = responseTasks.slice(processed);
        processed = responseTasks.length;
        await Promise.all(batch);
      }
      if (responseErrors.length) throw responseErrors[0];
    };

    page.on("response", (response) => {
      if (!response.url().includes("/graphql/query")) return;
      const task = (async (): Promise<void> => {
        if (!(response.headers()["content-type"] ?? "").toLowerCase().includes("json")) return;
        const payload: unknown = await response.json();
        if (containsTimelineConnection(payload)) collectPostsFromPayload(payload, posts);
      })();
      responseTasks.push(task.catch((error: unknown) => {
        responseErrors.push(error);
      }));
    });

    await page.goto(PROFILE_URL, { waitUntil: "domcontentloaded", timeout: 60_000 });
    await page.waitForTimeout(1_000);
    await collectRenderedPosts();
    await waitForResponses();

    let noGrowth = 0;
    while (posts.size < Math.max(1, limit) && noGrowth < 2) {
      const previousCount = posts.size;
      await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
      await page.waitForTimeout(700);
      await waitForResponses();
      await collectRenderedPosts();
      noGrowth = posts.size === previousCount ? noGrowth + 1 : 0;
    }
    await waitForResponses();
    return newestFirst([...posts.values()].filter((post) => post.imageUrls.length > 0))
      .slice(0, Math.max(1, limit));
  } finally {
    await browser.close();
  }
}

async function fetchInstagramPostsWithContext(
  limit: number,
  context: InstagramRequestContext,
  launchBrowser: InstagramBrowserLauncher = (options) => chromium.launch(options),
): Promise<InstagramPost[]> {
  let profileHtml: string | undefined;
  if (context.cookieHeader && !context.csrfToken) profileHtml = await fetchProfilePage(context);

  if (Date.now() >= profileInfoCooldownUntil) {
    const webProfileUrl = new URL("https://www.instagram.com/api/v1/users/web_profile_info/");
    webProfileUrl.searchParams.set("username", INSTAGRAM_USERNAME);
    const response = await fetch(webProfileUrl, {
      headers: instagramRequestHeaders(context, PROFILE_URL),
      signal: AbortSignal.timeout(30_000),
    });
    if (response.status === 429) {
      profileInfoCooldownUntil = Date.now() + PROFILE_INFO_COOLDOWN_MS;
      console.warn("Instagram web_profile_info was rate-limited; using the authenticated browser fallback.");
      if (context.cookieHeader) return fetchPostsFromAuthenticatedBrowser(limit, context, launchBrowser);
    } else if (!response.ok) {
      throw new Error(`Instagram web_profile_info request returned ${response.status}.`);
    } else {
      const payload = await responseJson(response);
      if (payload !== undefined) {
        const apiPosts = new Map<string, InstagramPost>();
        collectPostsFromPayload(payload, apiPosts);
        if (apiPosts.size) return newestFirst([...apiPosts.values()]).slice(0, Math.max(1, limit));
      }
    }
  }

  if (!profileHtml) profileHtml = await fetchProfilePage(context);
  const posts = await postsFromProfileHtml(profileHtml, context);
  if (posts.length) return newestFirst(posts).slice(0, Math.max(1, limit));
  return fetchPostsFromAuthenticatedBrowser(limit, context, launchBrowser);
}

export async function fetchInstagramPosts(
  limit = 5,
  launchBrowser: InstagramBrowserLauncher = (options) => chromium.launch(options),
): Promise<InstagramPost[]> {
  return fetchInstagramPostsWithContext(limit, createInstagramRequestContext(), launchBrowser);
}

function extractCsrfToken(response: Response, html: string): string | undefined {
  const cookies = (response.headers as Headers & { getSetCookie?: () => string[] }).getSetCookie?.()
    ?? [response.headers.get("set-cookie") ?? ""];
  for (const cookie of cookies) {
    const match = cookie.match(/(?:^|[,;]\s*)csrftoken=([^;,\s]+)/i);
    if (match?.[1]) return match[1];
  }
  return load(html)("meta[name='csrf-token']").attr("content")
    ?? html.match(/["']csrf_token["']\s*:\s*["']([^"']+)["']/i)?.[1]
    ?? html.match(/csrftoken=([^;,\s"'\\]+)/i)?.[1];
}

async function responseJson(response: Response): Promise<unknown | undefined> {
  const body = await response.text();
  if (/^\s*(?:<!doctype\s+html\b|<html\b)/i.test(body)) return undefined;
  try {
    return JSON.parse(body) as unknown;
  } catch (error) {
    if (error instanceof SyntaxError) return undefined;
    throw error;
  }
}

function parseInstagramStory(value: unknown): InstagramStory {
  if (!value || typeof value !== "object") throw new TypeError("Instagram story item must be an object.");
  const story = value as Record<string, unknown>;
  const rawId = story.id ?? story.pk;
  if ((typeof rawId !== "string" && typeof rawId !== "number") || !String(rawId)) {
    throw new TypeError("Instagram story item did not include a stable ID.");
  }
  const id = String(rawId);
  const permalinkId = String(story.pk ?? id.split("_")[0]);
  const captionValue = story.caption && typeof story.caption === "object"
    ? (story.caption as Record<string, unknown>).text
    : story.caption;
  const caption = typeof captionValue === "string"
    ? captionValue.trim()
    : typeof story.accessibility_caption === "string" ? story.accessibility_caption.trim() : "";
  const timestamp = Number(story.taken_at ?? 0);
  const date = new Date(timestamp > 10_000_000_000 ? timestamp : timestamp * 1_000);
  const imageVersions = story.image_versions2;
  const candidates = imageVersions && typeof imageVersions === "object"
    ? (imageVersions as { candidates?: Array<{ url?: unknown; width?: unknown; height?: unknown }> }).candidates ?? []
    : [];
  const highestResolutionFirst = <T extends { width?: unknown; height?: unknown }>(versions: T[]): T[] =>
    [...versions].sort((left, right) =>
      Number(right.width ?? 0) * Number(right.height ?? 0)
      - Number(left.width ?? 0) * Number(left.height ?? 0));
  const orderedCandidates = highestResolutionFirst(candidates);
  const imageUrl = orderedCandidates
    .map((candidate) => candidate.url)
    .find((url): url is string => typeof url === "string")
    ?? (typeof story.thumbnail_url === "string" ? story.thumbnail_url : undefined);
  const videoVersions = Array.isArray(story.video_versions)
    ? story.video_versions as Array<{
      url?: unknown;
      thumbnail_url?: unknown;
      width?: unknown;
      height?: unknown;
      bitrate?: unknown;
    }>
    : [];
  const orderedVideos = [...videoVersions].sort((left, right) => {
    const resolution = Number(right.width ?? 0) * Number(right.height ?? 0)
      - Number(left.width ?? 0) * Number(left.height ?? 0);
    return resolution || Number(right.bitrate ?? 0) - Number(left.bitrate ?? 0);
  });
  const videoUrl = typeof orderedVideos[0]?.url === "string" ? orderedVideos[0].url : undefined;
  const videoThumbnailUrl = typeof orderedVideos[0]?.thumbnail_url === "string"
    ? orderedVideos[0].thumbnail_url
    : undefined;
  return {
    id,
    permalinkId,
    caption,
    date: Number.isNaN(date.getTime()) ? new Date(0) : date,
    ...(imageUrl ?? videoThumbnailUrl ? { imageUrl: imageUrl ?? videoThumbnailUrl } : {}),
    ...(videoUrl ? { videoUrl } : {}),
  };
}

function collectStoryItems(value: unknown, items: unknown[]): void {
  if (Array.isArray(value)) {
    for (const item of value) collectStoryItems(item, items);
    return;
  }
  if (!value || typeof value !== "object") return;
  const story = value as Record<string, unknown>;
  const rawId = story.pk ?? story.id;
  const hasStoryId = (typeof rawId === "string" || typeof rawId === "number") && Boolean(String(rawId));
  const hasTimestamp = Number.isFinite(Number(story.taken_at));
  const hasStoryMedia = story.image_versions2 !== undefined
    || story.video_versions !== undefined
    || story.expiring_at !== undefined;
  if (hasStoryId && hasTimestamp && hasStoryMedia) items.push(story);
  for (const child of Object.values(story)) collectStoryItems(child, items);
}

function storiesFromHtml(html: string): InstagramStory[] {
  const items: unknown[] = [];
  for (const value of jsonScriptsFromHtml(html)) collectStoryItems(value, items);
  if (!items.length) {
    try {
      collectStoryItems(JSON.parse(html) as unknown, items);
    } catch (error) {
      if (!(error instanceof SyntaxError)) throw error;
    }
  }
  return parseInstagramStories(items);
}

function parseInstagramStories(items: unknown[]): InstagramStory[] {
  const now = Date.now();
  const stories = items.map(parseInstagramStory).filter((story, index) => {
    const rawStory = items[index] as Record<string, unknown>;
    const expiresAt = Number(rawStory.expiring_at);
    return !Number.isFinite(expiresAt) || expiresAt <= 0 || expiresAt * 1_000 > now;
  });
  return [...new Map(stories.map((story) => [story.id, story])).values()];
}

export async function fetchInstagramStories(
  launchBrowser: InstagramBrowserLauncher = (options) => chromium.launch(options),
): Promise<InstagramStory[]> {
  const context = createInstagramRequestContext(readConfig(false));
  if (!context.cookieHeader) throw new Error("Configure IG_COOKIE or IG_SESSIONID for Instagram Stories.");
  const storiesUrl = `https://www.instagram.com/stories/${INSTAGRAM_USERNAME}/`;
  const browser = await launchBrowser({
    headless: true,
    args: ["--no-sandbox", "--disable-setuid-sandbox"],
  });
  try {
    const browserContext = await createAuthenticatedInstagramBrowserContext(browser, context);
    const page = await browserContext.newPage();
    const stories = new Map<string, InstagramStory>();
    const responseErrors: unknown[] = [];
    const responseTasks: Promise<void>[] = [];

    const addStories = (found: InstagramStory[]): void => {
      for (const story of found) stories.set(story.id, story);
    };
    const collectPageStories = async (): Promise<void> => {
      addStories(storiesFromHtml(await page.content()));
    };

    page.on("response", (response) => {
      if (!response.url().includes("/graphql/query")) return;
      const task = (async (): Promise<void> => {
        const contentType = response.headers()["content-type"]?.toLowerCase() ?? "";
        if (!contentType.includes("json")) return;
        const payload: unknown = await response.json();
        const items: unknown[] = [];
        collectStoryItems(payload, items);
        addStories(parseInstagramStories(items));
      })();
      responseTasks.push(task.catch((error: unknown) => {
        responseErrors.push(error);
      }));
    });

    const waitForResponses = async (): Promise<void> => {
      let processed = 0;
      while (processed < responseTasks.length) {
        const batch = responseTasks.slice(processed);
        processed = responseTasks.length;
        await Promise.all(batch);
      }
      if (responseErrors.length) throw responseErrors[0];
    };

    await page.goto(storiesUrl, { waitUntil: "domcontentloaded", timeout: 60_000 });
    await page.waitForTimeout(1_000);
    await collectPageStories();

    const viewStoryPrompt = page.getByText(/view story/i).first();
    if (await viewStoryPrompt.isVisible()) {
      await viewStoryPrompt.click({ timeout: 5_000 });
      await page.waitForTimeout(500);
      await collectPageStories();
    }

    for (let slide = 0; slide < 100; slide += 1) {
      const nextButton = page.getByRole("button", { name: /next/i }).first();
      const ariaNextButton = page.locator('[aria-label*="next" i]').first();
      const button = await nextButton.isVisible() ? nextButton : ariaNextButton;
      if (!(await button.isVisible())) break;
      await button.click({ timeout: 5_000 });
      await page.waitForTimeout(500);
      await collectPageStories();
    }

    await page.waitForTimeout(1_000);
    await collectPageStories();
    await waitForResponses();
    return [...stories.values()];
  } finally {
    await browser.close();
  }
}

export function selectInstagramStories(
  stories: InstagramStory[],
  seenStoryIds: string[],
  options: { latest?: boolean; ignoreSeen?: boolean } = {},
): InstagramStory[] {
  const ordered = [...stories].sort((left, right) => right.date.getTime() - left.date.getTime());
  const candidates = options.ignoreSeen
    ? ordered
    : ordered.filter((story) => !seenStoryIds.includes(story.id));
  return options.latest ? candidates.slice(0, 1) : candidates.reverse();
}

async function publishInstagramStories(
  client: Client,
  options: { latest?: boolean; ignoreSeen?: boolean } = {},
): Promise<number> {
  const config = readConfig();
  const state = await loadState();
  const stories = await fetchInstagramStories();
  if (!stories.length) {
    console.info("No active stories right now.");
    return 0;
  }
  const selected = selectInstagramStories(stories, state.seen_story_ids, options);
  const seenStoryIds = new Set(state.seen_story_ids);
  for (const story of selected) {
    const caption = story.caption || "Instagram Story";
    const { header, body } = await instagramHeader(
      caption,
      story.date.getTime() ? story.date.toISOString().slice(0, 10) : "Unknown date",
      config.instagramRoleId ?? config.discordRoleId,
    );
    await sendAnnouncement(client, {
      channelId: config.instagramChannelId,
      title: caption.split(/\r?\n/)[0]?.trim() || "Instagram Story",
      header,
      body,
      imageUrls: story.imageUrl ? [story.imageUrl] : [],
      sourceUrl: `https://www.instagram.com/stories/${INSTAGRAM_USERNAME}/${story.permalinkId}/`,
      sourceLabel: "📸 View Story",
      secondaryUrl: PROFILE_URL,
      secondaryLabel: "👤 Red's Profile",
      allowedRoleIds: config.instagramRoleId || config.discordRoleId
        ? [config.instagramRoleId ?? config.discordRoleId!]
        : [],
      thread: true,
    });
    seenStoryIds.add(story.id);
    const latestState = await loadState();
    latestState.seen_story_ids = [...new Set([...latestState.seen_story_ids, ...seenStoryIds])];
    await saveState(latestState);
  }
  return selected.length;
}

export async function checkInstagramStories(client: Client): Promise<number> {
  return publishInstagramStories(client);
}

export async function archiveInstagramStories(
  client: Client,
  options: { latest?: boolean; ignoreSeen?: boolean } = {},
): Promise<number> {
  return publishInstagramStories(client, options);
}

export async function checkInstagram(client: Client): Promise<boolean> {
  const config = readConfig();
  const context = createInstagramRequestContext(config);
  if (!context.cookieHeader) throw new Error("Configure IG_COOKIE or IG_SESSIONID for Instagram monitoring.");
  const state = await loadState();
  const posts = newestFirst(filterNewerInstagramPosts(
    await fetchInstagramPostsWithContext(50, context),
    state.last_ig_shortcode ?? "",
    state.last_ig_timestamp,
  ));
  const post = posts[0];
  if (!post) return false;
  if (!post.caption.trim()) throw new Error(`Instagram post ${post.shortcode} has no caption.`);
  const previewUrl = await fetchInstagramPostPreview(post.shortcode);
  const { header, body } = await instagramHeader(
    post.caption,
    post.date.toISOString().slice(0, 10),
    config.instagramRoleId ?? config.discordRoleId,
  );
  await sendAnnouncement(client, {
    channelId: config.instagramChannelId,
    title: post.caption.split(/\r?\n/)[0]?.trim() || "Instagram update",
    header,
    body,
    imageUrls: [previewUrl],
    sourceUrl: `https://www.instagram.com/p/${post.shortcode}/`,
    sourceLabel: "📸 View Post",
    ...(post.comments ? { comments: post.comments } : {}),
    secondaryUrl: "https://www.instagram.com/lilredbeany/",
    secondaryLabel: "👤 Red's Profile",
    allowedRoleIds: config.instagramRoleId || config.discordRoleId
      ? [config.instagramRoleId ?? config.discordRoleId!]
      : [],
    thread: true,
  });
  const latestState = await loadState();
  latestState.last_ig_shortcode = post.shortcode;
  latestState.last_ig_timestamp = post.date.getTime();
  await saveState(latestState);
  return true;
}

export async function archiveInstagram(
  client: Client,
  options: { latest?: boolean; limit?: number; ignoreSeen?: boolean } = {},
): Promise<number> {
  const config = readConfig();
  const limit = options.latest ? 1 : Math.max(1, options.limit ?? 5);
  const state = await loadState();
  const posts = newestFirst(await fetchInstagramPosts(Math.max(50, limit)));
  const selected = selectInstagramArchivePosts(
    posts,
    state.last_ig_shortcode ?? "",
    state.last_ig_timestamp,
    { ...options, limit },
  );
  for (const post of selected) {
    if (!post.caption.trim()) throw new Error(`Instagram post ${post.shortcode} has no caption.`);
    if (!post.imageUrls.length) throw new Error(`Instagram post ${post.shortcode} has no image preview.`);
    const { header, body } = await instagramHeader(
      post.caption,
      post.date.toISOString().slice(0, 10),
    );
    await sendAnnouncement(client, {
      channelId: config.instagramChannelId,
      title: post.caption.split(/\r?\n/)[0]?.trim() || "Instagram update",
      header,
      body,
      imageUrls: post.imageUrls,
      sourceUrl: `https://www.instagram.com/p/${post.shortcode}/`,
      sourceLabel: "📸 View Post",
      ...(post.comments ? { comments: post.comments } : {}),
      secondaryUrl: "https://www.instagram.com/lilredbeany/",
      secondaryLabel: "👤 Red's Profile",
      thread: true,
    });
    if (filterNewerInstagramPosts([post], state.last_ig_shortcode ?? "", state.last_ig_timestamp).length) {
      const latestState = await loadState();
      if (filterNewerInstagramPosts(
        [post],
        latestState.last_ig_shortcode ?? "",
        latestState.last_ig_timestamp,
      ).length) {
        latestState.last_ig_shortcode = post.shortcode;
        latestState.last_ig_timestamp = post.date.getTime();
        await saveState(latestState);
      }
    }
    await new Promise((resolve) => setTimeout(resolve, 3000));
  }
  return selected.length;
}
