import unittest
from unittest.mock import Mock, patch

from cogs.sniffer_cog import post_announcement
from utils.components_v2 import build_top_comments_cards
from utils.scrapers import fetch_top_webtoon_comments


class TopWebtoonCommentsTests(unittest.TestCase):
    @patch("utils.scrapers.requests.get")
    def test_fetches_up_to_30_comments_in_one_request(self, mock_get):
        comments = [
            {
                "user": {"name": f"reader-{index}"},
                "content": f"comment {index}",
                "likeCount": index,
            }
            for index in range(35)
        ]
        mock_response = Mock()
        mock_response.json.return_value = {"result": {"posts": comments}}
        mock_response.raise_for_status.return_value = None
        mock_get.return_value = mock_response

        result = fetch_top_webtoon_comments(episode_no=94)

        self.assertEqual(len(result), 30)
        self.assertEqual(result[0], {
            "author": "reader-34",
            "body": "comment 34",
            "likes": 34,
        })
        self.assertEqual(mock_get.call_count, 1)
        self.assertEqual(mock_get.call_args.kwargs["params"]["pageSize"], 30)
        self.assertEqual(mock_get.call_args.kwargs["params"]["nextSize"], 30)

    @patch("utils.scrapers.requests.get", side_effect=ValueError("bad response"))
    def test_fetch_returns_empty_on_request_or_parse_error(self, _mock_get):
        self.assertEqual(fetch_top_webtoon_comments(), [])


class TopCommentsCardTests(unittest.TestCase):
    def _comments(self):
        return [
            {
                "author": f"reader-{index}",
                "body": ("A useful comment. " * 30),
                "likes": index,
            }
            for index in range(1, 31)
        ]

    @staticmethod
    def _card_text(card):
        return "\n".join(
            component["content"]
            for container in card["components"]
            for component in container["components"]
            if component["type"] == 10
        )

    def test_splits_30_comments_into_two_safe_cards(self):
        cards = build_top_comments_cards(
            self._comments(),
            "https://www.webtoons.com/episode",
        )

        self.assertEqual(len(cards), 2)
        for card in cards:
            self.assertLess(len(self._card_text(card)), 4000)
        self.assertIn("#1–#15", self._card_text(cards[0]))
        self.assertIn("#16–#30", self._card_text(cards[1]))
        self.assertEqual(
            sum(
                component["type"] == 10
                for component in cards[0]["components"][0]["components"]
            ),
            2,
        )
        final_components = cards[1]["components"][0]["components"]
        self.assertEqual(final_components[-1]["type"], 1)
        self.assertEqual(
            final_components[-1]["components"][0]["label"],
            "View All Comments",
        )

    def test_empty_comments_produce_no_cards(self):
        self.assertEqual(
            build_top_comments_cards([], "https://www.webtoons.com/episode"),
            [],
        )

    @patch("cogs.sniffer_cog.discord_request")
    def test_announcement_posts_comment_cards_sequentially_in_thread(
        self, mock_request
    ):
        responses = []
        for payload in (
            {"id": "announcement", "channel_id": "forum"},
            {"id": "thread"},
            {"id": "thread-starter"},
            {"id": "comments-1"},
            {"id": "comments-2"},
        ):
            response = Mock()
            response.json.return_value = payload
            responses.append(response)
        mock_request.side_effect = responses

        result = post_announcement(
            "channel",
            {"flags": 32768, "components": []},
            None,
            "discussion",
            comments=self._comments(),
            source_url="https://www.webtoons.com/episode",
        )

        self.assertEqual(result["id"], "announcement")
        self.assertEqual(mock_request.call_count, 5)
        self.assertTrue(
            mock_request.call_args_list[3].args[0].endswith(
                "/channels/thread/messages"
            )
        )
        first_card = mock_request.call_args_list[3].args[1]
        second_card = mock_request.call_args_list[4].args[1]
        self.assertIn("#1–#15", self._card_text(first_card))
        self.assertIn("#16–#30", self._card_text(second_card))


if __name__ == "__main__":
    unittest.main()
