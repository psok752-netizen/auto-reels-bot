import os
import tempfile
import unittest
from unittest.mock import patch

from video_scraper import _file_id, fetch_authorized_video, load_config


class FetchAuthorizedVideoTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.input_dir = os.path.join(self.temp_dir.name, "input_videos")
        self.temp_output_dir = os.path.join(self.temp_dir.name, "temp")
        os.makedirs(self.input_dir)
        os.makedirs(self.temp_output_dir)
        self.source_path = os.path.join(self.input_dir, "licensed_clip.mp4")
        with open(self.source_path, "wb") as source_file:
            source_file.write(b"test video bytes")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_uses_chinese_ai_story_keywords_when_config_is_missing(self):
        with patch(
            "video_scraper.CONFIG_FILE",
            os.path.join(self.temp_dir.name, "missing_keywords_config.json"),
        ):
            config = load_config()

        self.assertEqual(
            config["keywords"],
            [
                {"term": "AI故事", "weight": 1.0},
                {"term": "AI短剧", "weight": 1.0},
                {"term": "AI恐怖故事", "weight": 1.0},
                {"term": "AI动画故事", "weight": 1.0},
                {"term": "AI悬疑故事", "weight": 1.0},
                {"term": "末日生存 AI", "weight": 1.0},
            ],
        )

    def test_selects_and_copies_an_eligible_video_without_removing_source(self):
        with (
            patch("video_scraper.INPUT_DIR", self.input_dir),
            patch("video_scraper.TEMP_DIR", self.temp_output_dir),
            patch("video_scraper.load_config", return_value={"downloaded_ids": []}),
            patch("video_scraper.shutil.which", return_value="ffprobe"),
            patch("video_scraper._get_video_duration", return_value=30),
        ):
            video_data, source_label = fetch_authorized_video()

        self.assertEqual(source_label, "authorized input")
        self.assertEqual(video_data["title"], "licensed_clip")
        self.assertEqual(video_data["video_id"], _file_id(self.source_path))
        self.assertTrue(os.path.isfile(video_data["file_path"]))
        self.assertTrue(os.path.isfile(self.source_path))
        with open(video_data["file_path"], "rb") as copied_file:
            self.assertEqual(copied_file.read(), b"test video bytes")

    def test_skips_videos_that_were_already_published(self):
        video_id = _file_id(self.source_path)
        with (
            patch("video_scraper.INPUT_DIR", self.input_dir),
            patch("video_scraper.TEMP_DIR", self.temp_output_dir),
            patch(
                "video_scraper.load_config",
                return_value={"downloaded_ids": [video_id]},
            ),
            patch("video_scraper.shutil.which", return_value="ffprobe"),
            patch("video_scraper._get_video_duration", return_value=30),
        ):
            video_data, message = fetch_authorized_video()

        self.assertIsNone(video_data)
        self.assertIn("No unprocessed MP4", message)

    def test_skips_videos_outside_the_reel_duration_range(self):
        with (
            patch("video_scraper.INPUT_DIR", self.input_dir),
            patch("video_scraper.TEMP_DIR", self.temp_output_dir),
            patch("video_scraper.load_config", return_value={"downloaded_ids": []}),
            patch("video_scraper.shutil.which", return_value="ffprobe"),
            patch("video_scraper._get_video_duration", return_value=80),
        ):
            video_data, message = fetch_authorized_video()

        self.assertIsNone(video_data)
        self.assertIn("No unprocessed MP4", message)

    def test_reports_missing_ffprobe(self):
        with (
            patch("video_scraper.INPUT_DIR", self.input_dir),
            patch("video_scraper.TEMP_DIR", self.temp_output_dir),
            patch("video_scraper.shutil.which", return_value=None),
        ):
            with self.assertRaisesRegex(RuntimeError, "ffprobe is required"):
                fetch_authorized_video()


if __name__ == "__main__":
    unittest.main()
