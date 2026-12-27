import json
import logging
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv

DATA_DIR = PROJECT_ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
STATE_PATH = DATA_DIR / "state.json"
PENDING_KICKS_PATH = DATA_DIR / "pending_kicks.json"

from utils.scrapers import (
    check_instagram,
    check_webtoon,
    webtoon_entry_id,
)


def load_state():
    if not STATE_PATH.exists():
        return {"last_webtoon_id": "", "last_ig_shortcode": ""}
    state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    if not isinstance(state, dict):
        raise ValueError("Saved tracker state must be a JSON object.")
    state.setdefault("last_webtoon_id", "")
    state.setdefault("last_ig_shortcode", "")
    return state


def save_state(state):
    temporary_path = STATE_PATH.with_suffix(".tmp")
    temporary_path.write_text(
        json.dumps(state, indent=2) + "\n", encoding="utf-8"
    )
    temporary_path.replace(STATE_PATH)


def main():
    load_dotenv(override=True)
    webtoon_channel_id = os.getenv("CHANNEL_WEBTOON_ID", "").strip()
    instagram_channel_id = os.getenv("CHANNEL_IG_ID", "").strip()
    if not webtoon_channel_id or not instagram_channel_id:
        raise RuntimeError(
            "CHANNEL_WEBTOON_ID and CHANNEL_IG_ID must be configured."
        )

    from bot import post_announcement

    state = load_state()
    try:
        check_webtoon(
            state,
            lambda payload, attachments, title, comments, source_url, source_label: post_announcement(
                webtoon_channel_id,
                payload,
                attachments,
                title,
                comments=comments,
                source_url=source_url,
                source_label=source_label,
            ),
        )
    except Exception:
        logging.exception("Webtoon update check failed.")

    try:
        check_instagram(
            state,
            lambda payload, attachments, title, comments, source_url, source_label: post_announcement(
                instagram_channel_id,
                payload,
                attachments,
                title,
                comments=comments,
                source_url=source_url,
                source_label=source_label,
            ),
        )
    except Exception:
        logging.exception("Instagram update check failed.")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    main()
