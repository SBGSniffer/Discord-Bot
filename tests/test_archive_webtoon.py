import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

import requests
from PIL import Image

import discord_utils
from scripts import arsip_webtoon, monitor


def make_episode(number):
    return {
        "number": number,
        "title": f"Episode {number}",
        "url": (
            "https://www.webtoons.com/en/thriller/school-bus-graveyard/"
            f"episode/viewer?episode_no={number}"
        ),
        "thumbnail": f"https://example.com/episode-{number}.jpg",
        "release_date": "",
    }


class RuntimeLayoutTests(unittest.TestCase):
    def test_scripts_resolve_project_root_and_create_shared_data_directory(self):
        project_root = Path(arsip_webtoon.__file__).resolve().parent.parent
        self.assertIn(str(project_root), arsip_webtoon.sys.path)
        self.assertEqual(
            arsip_webtoon.STATE_PATH,
            project_root / "data" / "state.json",
        )
        self.assertEqual(
            monitor.STATE_PATH,
            project_root / "data" / "state.json",
        )
        self.assertTrue(monitor.DATA_DIR.is_dir())


class MonitorStateTests(unittest.TestCase):
    def test_load_state_rejects_non_object_json(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "state.json"
            state_path.write_text("[]", encoding="utf-8")

            with patch.object(monitor, "STATE_PATH", state_path):
                with self.assertRaisesRegex(
                    ValueError,
                    "must be a JSON object",
                ):
                    monitor.load_state()


class ArchiveResumeTests(unittest.TestCase):
    def test_default_resume_skips_saved_episode_and_manual_start_is_inclusive(
        self,
    ):
        episodes = [make_episode(number) for number in range(68, 71)]

        resumed = arsip_webtoon.select_episodes_to_archive(
            episodes,
            {"last_webtoon_id": "68"},
        )
        self.assertEqual([episode["number"] for episode in resumed], [69, 70])

        overridden = arsip_webtoon.select_episodes_to_archive(
            episodes,
            {"last_webtoon_id": "70"},
            start_from=69,
        )
        self.assertEqual([episode["number"] for episode in overridden], [69, 70])

    def test_latest_archive_posts_newest_even_when_already_saved(self):
        episodes = [make_episode(69), make_episode(70)]
        state = {"last_webtoon_id": "70", "last_ig_shortcode": ""}
        with patch.object(
            arsip_webtoon,
            "load_dotenv",
        ), patch.object(
            arsip_webtoon,
            "scrape_episodes",
            return_value=episodes,
        ), patch.object(
            arsip_webtoon,
            "load_archive_state",
            return_value=state,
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
            "post_announcement",
        ) as post, patch.object(
            arsip_webtoon,
            "save_archive_state",
        ) as save_state, patch.dict(
            os.environ,
            {"CHANNEL_WEBTOON_ID": "123"},
        ):
            arsip_webtoon.main(latest=True)

        post.assert_called_once()
        self.assertEqual(post.call_args.args[3], "Episode 70")
        save_state.assert_called_once_with(state, "70")

    def test_latest_option_is_available_in_archive_cli(self):
        arguments = arsip_webtoon.parse_args(["--latest"])
        self.assertTrue(arguments.latest)

    def test_main_saves_state_after_each_successfully_sent_episode(self):
        episodes = [make_episode(number) for number in range(68, 71)]
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "last_webtoon_id": "68",
                        "last_ig_shortcode": "keep-this",
                    }
                ),
                encoding="utf-8",
            )
            saved_ids = []
            save_state = arsip_webtoon.save_archive_state

            def save_and_record(state, episode_id):
                save_state(state, episode_id)
                saved_ids.append(
                    json.loads(state_path.read_text(encoding="utf-8"))[
                        "last_webtoon_id"
                    ]
                )

            with patch.object(arsip_webtoon, "STATE_PATH", state_path), patch.object(
                arsip_webtoon,
                "load_dotenv",
            ), patch.object(
                arsip_webtoon,
                "scrape_episodes",
                return_value=episodes,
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
                "post_announcement",
            ) as post, patch.object(
                arsip_webtoon,
                "save_archive_state",
                side_effect=save_and_record,
            ), patch.object(
                arsip_webtoon.time,
                "sleep",
            ) as sleep, patch.dict(
                os.environ,
                {"CHANNEL_WEBTOON_ID": "123"},
            ):
                arsip_webtoon.main()

            self.assertEqual(post.call_count, 2)
            self.assertEqual(saved_ids, ["69", "70"])
            self.assertEqual(sleep.call_args_list, [call(2.0)])
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["last_webtoon_id"], "70")
            self.assertEqual(state["last_ig_shortcode"], "keep-this")


class WebtoonImageResilienceTests(unittest.TestCase):
    @patch("discord_utils.requests.get")
    @patch("discord_utils.time.sleep")
    def test_image_download_retries_transient_request_errors(
        self,
        sleep,
        get,
    ):
        get.side_effect = [
            requests.exceptions.SSLError("temporary TLS error"),
            requests.exceptions.ConnectionError("temporary disconnect"),
            requests.exceptions.SSLError("temporary TLS error"),
        ]

        with self.assertRaises(requests.exceptions.SSLError):
            discord_utils.download_webtoon_image("https://example.com/image.jpg")

        self.assertEqual(get.call_count, 3)
        self.assertEqual(
            sleep.call_args_list,
            [
                call(2),
                call(4),
                call(6),
            ],
        )

    @patch("utils.components_v2.get_chapter_preview", return_value="https://example.com/chapter.jpg")
    @patch("utils.components_v2._cached_cover_jpeg")
    @patch("utils.components_v2.download_webtoon_image")
    def test_chapter_preview_failure_falls_back_to_episode_thumbnail(
        self,
        download,
        cached_cover,
        _chapter_preview,
    ):
        image = io.BytesIO()
        Image.new("RGB", (16, 16), "red").save(image, format="JPEG")
        thumbnail_bytes = image.getvalue()
        image.seek(0)
        download.side_effect = [
            image,
            requests.exceptions.SSLError("chapter preview unavailable"),
        ]
        cached_cover.return_value = thumbnail_bytes

        with self.assertLogs(level="WARNING") as log:
            payload, attachments = discord_utils.build_webtoon_announcement(
                "Episode 69",
                "https://example.com/episode",
                "https://example.com/thumbnail.jpg",
                "https://example.com/cover.jpg",
            )

        try:
            self.assertEqual(len(attachments), 3)
            self.assertEqual(attachments[0][1].getvalue(), thumbnail_bytes)
            self.assertEqual(attachments[1][1].getvalue(), thumbnail_bytes)
            self.assertIn("using the episode thumbnail instead", log.output[0])
        finally:
            for _, attachment, _ in attachments:
                attachment.close()
