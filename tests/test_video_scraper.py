import unittest

from video_scraper import extract_video_id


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


if __name__ == "__main__":
    unittest.main()
