import unittest
import os
from unittest.mock import patch

from video_scraper import extract_video_id, temporary_youtube_cookiefile


class ExtractVideoIdTests(unittest.TestCase):
    def test_extracts_youtube_watch_id_without_query_string(self):
        self.assertEqual(
            extract_video_id("https://www.youtube.com/watch?v=abc_123"),
            "abc_123",
        )

    def test_extracts_youtube_shorts_id(self):
        self.assertEqual(
            extract_video_id("https://www.youtube.com/shorts/abc_123"),
            "abc_123",
        )

    def test_extracts_short_youtube_url_id(self):
        self.assertEqual(extract_video_id("https://youtu.be/abc_123"), "abc_123")

    def test_extracts_tiktok_video_id(self):
        self.assertEqual(
            extract_video_id("https://www.tiktok.com/@creator/video/123456789"),
            "123456789",
        )

    def test_cookie_file_is_temporary_and_uses_secret_contents(self):
        cookie_data = (
            "# Netscape HTTP Cookie File\n"
            ".youtube.com\tTRUE\t/\tTRUE\t2147483647\tSAPISID\tplaceholder\n"
        )
        with patch.dict(os.environ, {"YOUTUBE_COOKIES": cookie_data}):
            with temporary_youtube_cookiefile() as cookie_path:
                self.assertTrue(os.path.isfile(cookie_path))
                with open(cookie_path, encoding="utf-8") as cookie_file:
                    self.assertEqual(cookie_file.read(), cookie_data)
            self.assertFalse(os.path.exists(cookie_path))

    def test_rejects_non_netscape_cookie_data(self):
        with patch.dict(os.environ, {"YOUTUBE_COOKIES": "not a cookie file"}):
            with self.assertRaisesRegex(RuntimeError, "Netscape-format"):
                with temporary_youtube_cookiefile():
                    pass


if __name__ == "__main__":
    unittest.main()
