import argparse
import json
import os
import sys
from pathlib import Path
import time

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import instaloader
from dotenv import load_dotenv

from bot import post_announcement
from discord_utils import instagram_payload
from scripts.monitor import DATA_DIR

load_dotenv()

CHANNEL_IG_ID = os.getenv("CHANNEL_IG_ID", "").strip()
IG_SESSIONID = os.getenv("IG_SESSIONID", "").strip()
STATE_FILE = DATA_DIR / "state.json"


def load_state():
  if STATE_FILE.exists():
    return json.loads(STATE_FILE.read_text(encoding="utf-8"))
  return {"last_webtoon_id": "", "last_ig_shortcode": ""}


def save_state(state):
  STATE_FILE.write_text(
      json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8"
  )


def positive_limit(value):
  try:
    limit = int(value)
  except ValueError as error:
    raise argparse.ArgumentTypeError("limit must be a positive integer") from error
  if limit < 1:
    raise argparse.ArgumentTypeError("limit must be a positive integer")
  return limit


def parse_args(arguments=None):
  parser = argparse.ArgumentParser()
  parser.add_argument(
      "--latest",
      action="store_true",
      help="Post only the newest Instagram post, even if already archived.",
  )
  parser.add_argument(
      "--limit",
      type=positive_limit,
      default=5,
      help="Number of recent posts to archive (default: 5).",
  )
  return parser.parse_args(arguments)


def main(latest=False, limit=5):
  if not CHANNEL_IG_ID:
    raise RuntimeError("CHANNEL_IG_ID is missing in .env")
  if limit < 1:
    raise ValueError("limit must be a positive integer")
  post_limit = 1 if latest else limit

  loader = instaloader.Instaloader(
      download_pictures=False,
      download_videos=False,
      download_video_thumbnails=False,
      save_metadata=False,
  )
  if IG_SESSIONID:
    loader.context._session.cookies.set(
        "sessionid", IG_SESSIONID, domain=".instagram.com"
    )

  print(
      "Fetching the latest post from @lilredbeany..."
      if latest
      else f"Fetching the last {post_limit} posts from @lilredbeany..."
  )
  profile = instaloader.Profile.from_username(loader.context, "lilredbeany")

  posts = []
  for post in profile.get_posts():
    posts.append(post)
    if len(posts) >= post_limit:
      break

  if not latest:
    # Reverse order to send from oldest to newest.
    posts.reverse()

  for idx, post in enumerate(posts, start=1):
    image_urls = []
    if post.typename == "GraphSidecar":
      for node in post.get_sidecar_nodes():
        image_urls.append(node.display_url)
        if len(image_urls) >= 3:
          break
    else:
      image_urls.append(post.url)

    payload = instagram_payload(
        shortcode=post.shortcode,
        caption=post.caption or "",
        image_urls=image_urls,
        posted_at=post.date_utc,
        role_id=None,  # Disabled during initial archive to prevent role ping spam
    )
    post_announcement(
        CHANNEL_IG_ID,
        payload,
        None,
        post.caption.splitlines()[0].strip() if post.caption else "Instagram update",
    )
    print(f"[{idx}/{len(posts)}] Sent: {post.shortcode}")
    time.sleep(3)

  if posts:
    state = load_state()
    state["last_ig_shortcode"] = posts[-1].shortcode
    save_state(state)
    print(f"Done! Updated last_ig_shortcode to: {posts[-1].shortcode}")


if __name__ == "__main__":
  arguments = parse_args()
  main(latest=arguments.latest, limit=arguments.limit)
