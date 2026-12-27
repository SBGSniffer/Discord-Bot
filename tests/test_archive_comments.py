import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import arsip_webtoon


def discord_responses():
    message = Mock()
    message.json.return_value = {"id": "parent-message"}
    thread = Mock()
    thread.json.return_value = {"id": "discussion-thread"}
    return [message, thread, Mock(), Mock()]


class ManualWebtoonArchiveCommentsTests(unittest.TestCase):
    @patch("cogs.sniffer_cog.discord_request")
    def test_archive_posts_top_comments_card_into_episode_thread(self, request):
        request.side_effect = discord_responses()
        comments = [{"author": "reader", "body": "Found the trail!", "likes": 8}]

        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "state.json"
            episode = {
                "number": 96,
                "title": "Episode 96",
                "url": (
                    "https://www.webtoons.com/en/thriller/"
                    "school-bus-graveyard/viewer?episode_no=123456"
                ),
                "thumbnail": "https://example.com/episode.jpg",
                "release_date": "",
            }
            with patch.object(arsip_webtoon, "STATE_PATH", state_path), patch.object(
                arsip_webtoon, "load_dotenv"
            ), patch.object(
                arsip_webtoon, "scrape_episodes", return_value=[episode]
            ), patch.object(
                arsip_webtoon,
                "get_og_image",
                return_value="https://example.com/cover.jpg",
            ), patch.object(
                arsip_webtoon,
                "build_webtoon_announcement",
                return_value=({}, []),
            ), patch.object(
                arsip_webtoon,
                "fetch_top_webtoon_comments",
            ) as fetch_comments, patch.object(
                arsip_webtoon.time, "sleep"
            ), patch.dict(
                "os.environ", {"CHANNEL_WEBTOON_ID": "channel-id"}
            ):
                def fetch_after_thread(**kwargs):
                    self.assertEqual(request.call_count, 3)
                    self.assertEqual(
                        kwargs,
                        {"title_no": 2705, "episode_no": 123456, "limit": 30},
                    )
                    return comments

                fetch_comments.side_effect = fetch_after_thread
                arsip_webtoon.main()

        fetch_comments.assert_called_once()
        self.assertEqual(request.call_count, 4)
        card_request = request.call_args_list[3]
        self.assertEqual(
            card_request.args[0],
            "https://discord.com/api/v10/channels/"
            "discussion-thread/messages",
        )
        card = card_request.args[1]
        self.assertIn(
            "**1. @reader**",
            card["components"][0]["components"][2]["content"],
        )
        button = card["components"][0]["components"][-1]["components"][0]
        self.assertEqual(button["url"], episode["url"])


if __name__ == "__main__":
    unittest.main()
