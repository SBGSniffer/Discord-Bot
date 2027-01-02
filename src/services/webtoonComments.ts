import type { Comment } from "./announcementService.js";
import { WEBTOON_HEADERS } from "./webtoonConstants.js";

export async function fetchTopComments(episodeId: number, limit = 30): Promise<Comment[]> {
  if (!Number.isSafeInteger(episodeId) || episodeId <= 0) return [];
  const pageSize = Math.max(0, Math.min(30, Math.trunc(limit)));
  if (!pageSize) return [];
  const response = await fetch(`https://www.webtoons.com/p/api/community/v1/page/w_2705_${episodeId}/posts/search?categoryId=&pinRepresentation=distinct&displayBlindCommentAsService=false&prevSize=0&nextSize=${pageSize}&pageSize=${pageSize}`, {
    headers: {
      ...WEBTOON_HEADERS,
      Accept: "application/json",
      "Content-Type": "application/json",
      language: "ENGLISH",
      "service-ticket-id": "epicom",
      platform: "WEB_PC",
    },
    signal: AbortSignal.timeout(20_000),
  });
  if (!response.ok) throw new Error(`WEBTOON comments endpoint returned ${response.status}.`);
  const payload: unknown = await response.json();
  const root = payload && typeof payload === "object" ? payload as Record<string, unknown> : {};
  const result = root.result && typeof root.result === "object" ? root.result as Record<string, unknown> : {};
  const tops = Array.isArray(result.tops) ? result.tops : [];
  const posts = Array.isArray(result.posts) ? result.posts : [];
  let items: unknown[];
  if (Array.isArray(result.tops) || Array.isArray(result.posts)) {
    items = [...tops, ...posts.sort((a, b) => likes(b) - likes(a))];
  } else {
    let nested: unknown = root;
    for (const key of ["comments", "commentList", "result", "data"]) {
      if (!nested || typeof nested !== "object") break;
      const next = (nested as Record<string, unknown>)[key];
      if (Array.isArray(next)) {
        nested = next;
        break;
      }
      if (next && typeof next === "object") nested = next;
    }
    if (nested && typeof nested === "object" && !Array.isArray(nested)) {
      const record = nested as Record<string, unknown>;
      nested = record.comments ?? record.commentList ?? [];
    }
    items = Array.isArray(nested) ? nested : [];
  }
  const seen = new Set<string>();
  return items.slice(0, pageSize).flatMap((item) => {
    if (!item || typeof item !== "object") return [];
    const comment = item as Record<string, unknown>;
    const user = comment.createdBy ?? comment.user ?? comment.writer;
    const userData = user && typeof user === "object" ? user as Record<string, unknown> : {};
    const author = comment.username ?? comment.nickname ?? comment.userName ?? userData.name ?? userData.username ?? userData.nickname;
    const body = comment.content ?? comment.body ?? comment.text ?? comment.comment;
    if (typeof author !== "string" || typeof body !== "string") return [];
    const id = comment.id === undefined ? undefined : String(comment.id);
    if (id && seen.has(id)) return [];
    if (id) seen.add(id);
    return [{
      author,
      body,
      likes: likes(comment),
    }];
  });
}

function likes(item: unknown): number {
  if (!item || typeof item !== "object") return 0;
  const comment = item as Record<string, unknown>;
  let value = comment.likeCount ?? comment.likes ?? 0;
  if (Array.isArray(comment.reactions)) {
    for (const reaction of comment.reactions) {
      if (!reaction || typeof reaction !== "object") continue;
      const reactionRecord = reaction as Record<string, unknown>;
      if (reactionRecord.reactionId !== "post_like" || !Array.isArray(reactionRecord.emotions)) continue;
      const emotion = reactionRecord.emotions.find((candidate) =>
        Boolean(candidate && typeof candidate === "object" && (candidate as Record<string, unknown>).emotionId === "like"));
      if (emotion && typeof emotion === "object") value = (emotion as Record<string, unknown>).count ?? value;
    }
  }
  const parsed = Number(value);
  return Number.isFinite(parsed) ? Math.max(0, Math.trunc(parsed)) : 0;
}
