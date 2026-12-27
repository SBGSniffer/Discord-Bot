import argparse
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

from bot import post_announcement
from scripts.monitor import DATA_DIR
from discord_utils import (
    SERIES_LIST_URL,
    WEBTOON_COOKIES,
    WEBTOON_HEADERS,
    build_webtoon_announcement,
    get_og_image,
)
from utils.scrapers import fetch_top_webtoon_comments


BASE_URL = (
    "https://www.webtoons.com/en/thriller/school-bus-graveyard/list"
    "?title_no=2705&page={page}"
)
STATE_PATH = DATA_DIR / "state.json"


def extract_episode_id(url):
    return parse_qs(urlparse(url).query).get("episode_no", [url])[0]


def load_archive_state():
    if STATE_PATH.exists():
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise RuntimeError("state.json must contain a JSON object.")
    else:
        state = {}
    state.setdefault("last_webtoon_id", "")
    state.setdefault("last_ig_shortcode", "")
    return state


def save_archive_state(state, episode_id):
    state["last_webtoon_id"] = str(episode_id)
    temporary_path = STATE_PATH.with_suffix(".tmp")
    temporary_path.write_text(
        json.dumps(state, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary_path.replace(STATE_PATH)


def select_episodes_to_archive(episodes, state, start_from=None):
    if start_from is not None:
        if start_from < 1:
            raise ValueError("--start-from must be a positive episode number.")
        for index, episode in enumerate(episodes):
            if episode["number"] == start_from:
                return episodes[index:]
        raise ValueError(
            f"Episode {start_from} was not found in the fetched episode list."
        )

    last_episode_id = str(state.get("last_webtoon_id", "")).strip()
    if not last_episode_id:
        return episodes

    for index, episode in enumerate(episodes):
        if extract_episode_id(episode["url"]) == last_episode_id:
            return episodes[index + 1:]

    for index, episode in enumerate(episodes):
        if str(episode["number"]) == last_episode_id:
            return episodes[index + 1:]

    raise RuntimeError(
        f"Saved Webtoon episode id {last_episode_id!r} was not found in the "
        "fetched list; use --start-from to choose a resume point."
    )


def episode_number(title):
    match = re.search(r"\b(?:episode|ep\.?)\s*#?(\d+)\b", title, re.IGNORECASE)
    return int(match.group(1)) if match else None


def scrape_episodes():
    episodes = []
    sequence = 0
    for page in range(11, 0, -1):
        response = requests.get(
            BASE_URL.format(page=page),
            headers=WEBTOON_HEADERS,
            cookies=WEBTOON_COOKIES,
            timeout=30,
        )
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        page_episodes = []
        for item in soup.select("ul#_listUl li._episodeItem"):
            link = item.select_one("a[href*='episode_no=']")
            if not link:
                continue
            title_node = item.select_one(".subj")
            title = (
                title_node.get_text(" ", strip=True)
                if title_node
                else link.get_text(" ", strip=True)
            )
            image = item.select_one("span.thmb img")
            thumbnail = None
            if image:
                thumbnail = image.get("data-lazy-src") or image.get("src")
            date_node = item.select_one("span.date")
            page_episodes.append(
                {
                    "title": title,
                    "url": urljoin("https://www.webtoons.com", link["href"]),
                    "thumbnail": (
                        urljoin("https://www.webtoons.com", thumbnail)
                        if thumbnail
                        else None
                    ),
                    "release_date": (
                        date_node.get_text(" ", strip=True) if date_node else ""
                    ),
                    "number": episode_number(title),
                }
            )

        # List pages are newest-first; the requested page order is oldest-first.
        for episode in reversed(page_episodes):
            episode["sequence"] = sequence
            sequence += 1
            episodes.append(episode)

    numbered = [episode for episode in episodes if episode["number"] is not None]
    if not numbered:
        raise RuntimeError("Could not parse episode numbers from the Webtoon list.")
    episodes = [
        episode
        for episode in numbered
        if 1 <= episode["number"] <= 96
    ]
    episodes.sort(key=lambda item: item["number"])
    found_numbers = {episode["number"] for episode in episodes}
    missing_numbers = sorted(set(range(1, 97)) - found_numbers)
    if missing_numbers:
        raise RuntimeError(
            "Could not identify all requested episode numbers; missing: "
            + ", ".join(str(number) for number in missing_numbers)
        )
    missing_thumbnails = [
        episode["number"]
        for episode in episodes
        if not episode["thumbnail"] or episode["thumbnail"].startswith("data:")
    ]
    if missing_thumbnails:
        raise RuntimeError(
            "Episode-specific list thumbnails are missing for episodes: "
            + ", ".join(str(number) for number in missing_thumbnails)
        )
    thumbnail_urls = [episode["thumbnail"] for episode in episodes]
    if len(thumbnail_urls) != len(set(thumbnail_urls)):
        duplicates = sorted(
            {
                url
                for url in thumbnail_urls
                if thumbnail_urls.count(url) > 1
            }
        )
        raise RuntimeError(
            "Duplicate episode thumbnail URLs found; refusing to archive: "
            + ", ".join(duplicates)
        )
    return episodes


def print_preview(episodes):
    print("First 5 episode thumbnail URLs:")
    for episode in episodes[:5]:
        print(
            f"Episode {episode['number']}: {episode['thumbnail']}"
        )

    print("\nFirst 3 episode records:")
    for episode in episodes[:3]:
        print(
            f"Episode {episode['number']} | {episode['title']} | "
            f"{episode['release_date'] or 'Release date unavailable'} | "
            f"{episode['thumbnail']}"
        )


def main(preview=False, start_from=None, latest=False):
    load_dotenv()
    episodes = scrape_episodes()
    if latest:
        if not episodes:
            raise RuntimeError("No episodes were found on Webtoon pages 1 through 11.")
        episodes = episodes[-1:]
    if preview:
        print_preview(episodes)
        return

    channel_id = os.getenv("CHANNEL_WEBTOON_ID", "").strip()
    if not channel_id:
        raise RuntimeError("CHANNEL_WEBTOON_ID is empty; set it in .env first.")

    if not episodes:
        raise RuntimeError("No episodes were found on Webtoon pages 1 through 11.")
    state = load_archive_state()
    if not latest:
        episodes = select_episodes_to_archive(episodes, state, start_from)
        if not episodes:
            logging.info(
                "👃 *Sniff sniff...* No new episodes to archive; "
                "saved state is current."
            )
            return

    logging.info(
        "👃 *Sniff sniff...* Found %d episodes to archive.",
        len(episodes),
    )
    cover_url = get_og_image(
        SERIES_LIST_URL,
        headers=WEBTOON_HEADERS,
        cookies=WEBTOON_COOKIES,
    )
    if not cover_url:
        raise RuntimeError("Could not find the official series cover og:image.")

    for index, episode in enumerate(episodes, start=1):
        thumbnail_url = episode["thumbnail"]
        if not thumbnail_url or thumbnail_url.startswith("data:"):
            thumbnail_url = get_og_image(
                episode["url"],
                headers=WEBTOON_HEADERS,
                cookies=WEBTOON_COOKIES,
            )
        if not thumbnail_url:
            raise RuntimeError(
                f"Could not find an official thumbnail for {episode['title']}."
            )

        payload, attachments = build_webtoon_announcement(
            episode["title"],
            episode["url"],
            thumbnail_url,
            cover_url,
            release_date=episode["release_date"],
        )
        episode_id = extract_episode_id(episode["url"])
        try:
            post_announcement(
                channel_id,
                payload,
                attachments,
                episode["title"],
                comments_provider=(
                    lambda: fetch_top_webtoon_comments(
                        title_no=2705,
                        episode_no=int(episode_id),
                        limit=30,
                    )
                    if episode_id.isdigit()
                    else []
                ),
                source_url=episode["url"],
                source_label="📖 Read Episode",
            )
        finally:
            for _, attachment, _ in attachments:
                attachment.close()
        last_episode_id = episode_id
        save_archive_state(state, last_episode_id)
        logging.info(
            "👃 *Sniff sniff...* Sent %d/%d: %s",
            index,
            len(episodes),
            episode["title"],
        )
        if index < len(episodes):
            time.sleep(2.0)

    logging.info(
        "👃 *Sniff sniff...* Archive complete; state saved at episode id %s.",
        last_episode_id,
    )


def parse_args(arguments=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--preview", action="store_true")
    parser.add_argument(
        "--latest",
        action="store_true",
        help="Post only the newest episode, even if already archived.",
    )
    parser.add_argument(
        "--start-from",
        type=int,
        help="Manually resume from this episode number (inclusive).",
    )
    return parser.parse_args(arguments)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    arguments = parse_args()
    main(
        preview=arguments.preview,
        start_from=arguments.start_from,
        latest=arguments.latest,
    )
