import io
import logging
import os
import time
from datetime import date, datetime
from urllib.parse import parse_qs, urlparse
from email.utils import parsedate_to_datetime
from functools import lru_cache
from urllib.parse import urljoin

import feedparser
import instaloader
import requests
from instaloader import Profile
from bs4 import BeautifulSoup
from PIL import Image

SERIES_LIST_URL = (
    "https://www.webtoons.com/en/thriller/school-bus-graveyard/"
    "list?title_no=2705"
)

COVER_BACKGROUND = (217, 43, 43)

WEBTOON_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.webtoons.com/",
}

WEBTOON_COOKIES = {"pagGDPR": "true", "ageGatePass": "true"}

def download_webtoon_image(url, background=(255, 255, 255)):
    for attempt in range(1, 4):
        try:
            response = requests.get(
                url,
                headers=WEBTOON_HEADERS,
                cookies=WEBTOON_COOKIES,
                timeout=30,
            )
            response.raise_for_status()
            break
        except requests.exceptions.RequestException as error:
            delay = attempt * 2
            next_action = "retrying" if attempt < 3 else "giving up"
            logging.warning(
                "Webtoon image download failed (attempt %d/3); %s in "
                "%d seconds: %s",
                attempt,
                next_action,
                delay,
                error,
            )
            time.sleep(delay)
            if attempt == 3:
                raise

    with Image.open(io.BytesIO(response.content)) as source:
        source.seek(0)
        source.load()
        rgba = source.convert("RGBA")
    canvas = Image.new("RGBA", rgba.size, (*background, 255))
    canvas.alpha_composite(rgba)
    output = io.BytesIO()
    canvas.convert("RGB").save(output, format="JPEG", quality=90, optimize=True)
    output.seek(0)
    return output

def crop_thumbnail_variant(image_buffer):
    with Image.open(io.BytesIO(image_buffer.getvalue())) as source:
        width, height = source.size
        crop_width = max(1, int(width * 0.7))
        crop_height = max(1, int(height * 0.7))
        left = (width - crop_width) // 2
        top = (height - crop_height) // 2
        cropped = source.crop(
            (left, top, left + crop_width, top + crop_height)
        )
    output = io.BytesIO()
    cropped.convert("RGB").save(
        output, format="JPEG", quality=90, optimize=True
    )
    output.seek(0)
    return output

@lru_cache(maxsize=4)
def _cached_cover_jpeg(url):
    cover = download_webtoon_image(url, background=COVER_BACKGROUND)
    try:
        return cover.getvalue()
    finally:
        cover.close()

def format_release_date(value):
    if not value:
        return ""

    released = None
    if isinstance(value, datetime):
        released = value.date()
    elif isinstance(value, date):
        released = value
    elif hasattr(value, "tm_year"):
        try:
            released = date(value.tm_year, value.tm_mon, value.tm_mday)
        except (AttributeError, TypeError, ValueError):
            released = None
    elif isinstance(value, str):
        value = value.strip()
        for date_format in ("%b %d, %Y", "%Y-%m-%d", "%m/%d/%Y"):
            try:
                released = datetime.strptime(value, date_format).date()
                break
            except ValueError:
                continue
        if released is None:
            try:
                released = parsedate_to_datetime(value).date()
            except (TypeError, ValueError, OverflowError):
                try:
                    released = datetime.fromisoformat(
                        value.replace("Z", "+00:00")
                    ).date()
                except ValueError:
                    pass

    if released is None:
        return ""
    return f"{released:%b} {released.day}, {released.year}"

def get_chapter_preview(episode_url):
  try:
    response = requests.get(
        episode_url,
        headers=WEBTOON_HEADERS,
        cookies=WEBTOON_COOKIES,
        timeout=20,
    )
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    imgs = soup.select("div#_imageList img")
    if imgs:
      target = imgs[2] if len(imgs) >= 3 else imgs[0]
      raw_url = target.get("data-url") or target.get("src")
      if raw_url:
        return urljoin(episode_url, raw_url)
  except Exception as exc:
    logging.warning("Gagal mengambil preview chapter %s: %s", episode_url, exc)
  return None

def get_og_image(url, headers=None, cookies=None):
    response = requests.get(
        url, headers=headers, cookies=cookies, timeout=30
    )
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    image = soup.find("meta", attrs={"property": "og:image"})
    if image and image.get("content"):
        return urljoin(url, image["content"])
    return None

def get_rss_images(entry, base_url=None):
    images = []

    def add_image(url):
        if not url:
            return
        resolved_url = urljoin(base_url, url) if base_url else url
        if resolved_url not in images:
            images.append(resolved_url)

    for key in ("media_thumbnail", "media_content"):
        for item in entry.get(key, []):
            if item.get("url"):
                add_image(item["url"])
    for item in entry.get("links", []):
        if item.get("rel") == "enclosure" and item.get("href"):
            add_image(item["href"])
    contents = [item.get("value", "") for item in entry.get("content", [])]
    if entry.get("summary"):
        contents.append(entry["summary"])
    for value in contents:
        soup = BeautifulSoup(value, "html.parser")
        for image in soup.find_all("img", src=True):
            add_image(image["src"])
    return images


WEBTOON_RSS_URL = (
    "https://www.webtoons.com/en/thriller/school-bus-graveyard/"
    "rss?title_no=2705"
)
INSTAGRAM_USERNAME = "lilredbeany"


def fetch_top_webtoon_comments(
    title_no: int = 2705,
    episode_no: int = 0,
    limit: int = 30,
):
    try:
        page_size = max(0, min(int(limit), 30))
        if not page_size:
            return []
        headers = dict(WEBTOON_HEADERS)
        headers.update(
            {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "language": "ENGLISH",
                "service-ticket-id": "epicom",
                "platform": "WEB_PC",
            }
        )
        response = requests.get(
            (
                "https://www.webtoons.com/p/api/community/v1/page/"
                f"w_{title_no}_{episode_no}/posts/search"
            ),
            params={
                "categoryId": "",
                "pinRepresentation": "distinct",
                "displayBlindCommentAsService": "false",
                "prevSize": 0,
                "nextSize": page_size,
                "pageSize": page_size,
            },
            headers=headers,
            timeout=20,
        )
        response.raise_for_status()
        payload = response.json()
        top_comments = []
        regular_comments = []
        if isinstance(payload, dict):
            result = payload.get("result")
            if isinstance(result, dict) and (
                "tops" in result or "posts" in result
            ):
                top_comments = result.get("tops", [])
                regular_comments = result.get("posts", [])
                if not isinstance(top_comments, list):
                    top_comments = []
                if not isinstance(regular_comments, list):
                    regular_comments = []
                regular_comments.sort(
                    key=lambda item: _webtoon_comment_likes(item)
                    if isinstance(item, dict)
                    else 0,
                    reverse=True,
                )
                payload = top_comments + regular_comments
            for key in ("comments", "commentList", "result", "data"):
                if isinstance(payload, list):
                    break
                value = payload.get(key)
                if isinstance(value, list):
                    payload = value
                    break
                if isinstance(value, dict):
                    for nested_key in ("comments", "commentList"):
                        nested = value.get(nested_key)
                        if isinstance(nested, list):
                            payload = nested
                            break
                    if isinstance(payload, list):
                        break
        if not isinstance(payload, list):
            return []

        comments = []
        seen = set()
        for item in payload[:page_size]:
            if not isinstance(item, dict):
                continue
            user = (
                item.get("createdBy")
                or item.get("user")
                or item.get("writer")
                or {}
            )
            author = (
                item.get("username")
                or item.get("nickname")
                or item.get("userName")
                or (user.get("name") if isinstance(user, dict) else None)
                or (user.get("username") if isinstance(user, dict) else None)
                or (user.get("nickname") if isinstance(user, dict) else None)
            )
            body = (
                item.get("content")
                or item.get("body")
                or item.get("text")
                or item.get("comment")
            )
            likes = _webtoon_comment_likes(item)
            if not isinstance(author, str) or not isinstance(body, str):
                continue
            comment_id = item.get("id")
            if comment_id is not None and comment_id in seen:
                continue
            if comment_id is not None:
                seen.add(comment_id)
            try:
                likes = int(likes or 0)
            except (TypeError, ValueError, OverflowError):
                likes = 0
            comments.append(
                {"author": author, "body": body, "likes": likes}
            )
        return comments
    except Exception as error:
        logging.warning("Could not fetch WEBTOON comments: %s", error)
        return []


def _webtoon_comment_likes(comment):
    likes = comment.get("likeCount", comment.get("likes", 0))
    reactions = comment.get("reactions")
    if isinstance(reactions, list):
        for reaction in reactions:
            if not isinstance(reaction, dict):
                continue
            if reaction.get("reactionId") != "post_like":
                continue
            emotions = reaction.get("emotions")
            if isinstance(emotions, list):
                for emotion in emotions:
                    if (
                        isinstance(emotion, dict)
                        and emotion.get("emotionId") == "like"
                    ):
                        likes = emotion.get("count", likes)
                        break
    try:
        return int(likes or 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def _save_monitor_state(state):
    from scripts.monitor import save_state

    save_state(state)


def webtoon_entry_id(entry):
    link = entry.get("link", "")
    fallback_id = entry.get("id", link)
    return parse_qs(urlparse(link).query).get("episode_no", [fallback_id])[0]

def check_webtoon(state, send_announcement, persist_state=True):
    response = requests.get(
        WEBTOON_RSS_URL,
        headers=WEBTOON_HEADERS,
        cookies=WEBTOON_COOKIES,
        timeout=30,
    )
    response.raise_for_status()
    feed = feedparser.parse(response.content)
    entries = feed.entries
    if not entries:
        raise RuntimeError("Webtoon RSS returned no episode entries.")

    last_id = state.get("last_webtoon_id", "")
    entry_ids = [webtoon_entry_id(entry) for entry in entries]
    if last_id in entry_ids:
        new_entries = entries[: entry_ids.index(last_id)]
    elif last_id:
        logging.warning(
            "Saved Webtoon episode id %s is no longer in the RSS feed; "
            "advancing the baseline to the latest item without reposting.",
            last_id,
        )
        latest_id = entry_ids[0]
        if not latest_id:
            raise RuntimeError("Latest Webtoon RSS entry has no stable id.")
        state["last_webtoon_id"] = latest_id
        if persist_state:
            _save_monitor_state(state)
        return False
    else:
        new_entries = entries[:1]

    cover_url = None
    if new_entries:
        cover_url = get_og_image(
            SERIES_LIST_URL,
            headers=WEBTOON_HEADERS,
            cookies=WEBTOON_COOKIES,
        )
        if not cover_url:
            raise RuntimeError("Could not find the official series cover og:image.")

    for entry in reversed(new_entries):
        episode_id = webtoon_entry_id(entry)
        episode_url = entry.get("link")
        title = entry.get("title", "New School Bus Graveyard episode")
        if not episode_url:
            raise RuntimeError(f"Webtoon RSS entry has no link: {title}")

        rss_images = get_rss_images(entry, episode_url)
        thumbnail_url = next(
            (url for url in rss_images if url != cover_url),
            None,
        )
        if not thumbnail_url:
            episode_image = get_og_image(
                episode_url,
                headers=WEBTOON_HEADERS,
                cookies=WEBTOON_COOKIES,
            )
            if episode_image != cover_url:
                thumbnail_url = episode_image
        if not thumbnail_url:
            raise RuntimeError(
                f"Could not find an official thumbnail for {title}."
            )

        release_date = format_release_date(
            entry.get("published_parsed") or entry.get("published")
        )
        from utils.components_v2 import build_webtoon_announcement

        payload, attachments = build_webtoon_announcement(
            title,
            episode_url,
            thumbnail_url,
            cover_url,
            next(
                (url for url in rss_images if url != thumbnail_url),
                None,
            ),
            release_date=release_date,
            role_id=os.getenv("ROLE_WEBTOON_ID", "").strip(),
        )
        comments = (
            fetch_top_webtoon_comments(
                title_no=2705,
                episode_no=int(episode_id),
                limit=30,
            )
            if str(episode_id).isdigit()
            else []
        )
        try:
            send_announcement(
                payload,
                attachments,
                title,
                comments,
                episode_url,
                "📖 Read Episode",
            )
        finally:
            for _, attachment, _ in attachments:
                attachment.close()
        state["last_webtoon_id"] = episode_id
        if persist_state:
            _save_monitor_state(state)
        logging.info("👃 *Sniff sniff...* Sent Webtoon update: %s", title)

    if not new_entries:
        logging.info("👃 *Sniff sniff...* No new Webtoon episodes.")
    return bool(new_entries)

def check_instagram(
    state,
    send_announcement,
    persist_state=True,
    mention_role=True,
):
    session_id = os.getenv("IG_SESSIONID")
    if not session_id:
        raise RuntimeError("IG_SESSIONID is not configured.")

    loader = instaloader.Instaloader(
        download_pictures=False,
        download_videos=False,
        download_video_thumbnails=False,
        save_metadata=False,
        quiet=True,
    )
    loader.context._session.cookies.set(
        "sessionid", session_id, domain=".instagram.com", path="/"
    )
    profile = Profile.from_username(loader.context, INSTAGRAM_USERNAME)
    post = next(profile.get_posts(), None)
    if post is None:
        logging.info("👃 *Sniff sniff...* Instagram profile has no posts.")
        return False
    if post.shortcode == state.get("last_ig_shortcode", ""):
        logging.info("👃 *Sniff sniff...* No new Instagram posts.")
        return False

    post_url = f"https://www.instagram.com/p/{post.shortcode}/"
    thumbnail_url = get_og_image(
        post_url,
        headers={"User-Agent": WEBTOON_HEADERS["User-Agent"]},
        cookies={"sessionid": session_id},
    )
    if not thumbnail_url:
        response = requests.get(
            "https://www.instagram.com/api/v1/oembed/",
            params={"url": post_url},
            headers={"User-Agent": WEBTOON_HEADERS["User-Agent"]},
            cookies={"sessionid": session_id},
            timeout=30,
        )
        response.raise_for_status()
        thumbnail_url = response.json().get("thumbnail_url")
    if not thumbnail_url:
        raise RuntimeError(f"No official preview thumbnail for {post.shortcode}.")
    role_id = os.getenv("ROLE_IG_ID")
    if role_id is None:
        role_id = os.getenv("DISCORD_ROLE_ID", "")
    role_id = role_id.strip() if mention_role else ""
    if role_id and not role_id.isdigit():
        logging.warning("ROLE_IG_ID is not numeric; omitting role mention.")
        role_id = ""
    caption = post.caption or ""
    from utils.components_v2 import instagram_payload

    send_announcement(
        instagram_payload(
            post.shortcode,
            caption,
            [thumbnail_url],
            post.date,
            role_id,
        ),
        None,
        caption.splitlines()[0].strip() if caption.strip() else "Instagram update",
        [],
        post_url,
        "📸 View Post",
    )
    state["last_ig_shortcode"] = post.shortcode
    if persist_state:
        _save_monitor_state(state)
    logging.info(
        "👃 *Sniff sniff...* Sent Instagram update: %s",
        post.shortcode,
    )
    return True

