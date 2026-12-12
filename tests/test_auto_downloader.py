import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import auto_downloader


class ExtractVideoUrlsTests(unittest.TestCase):
    def test_extracts_unique_youtube_urls_from_labeled_text(self):
        contents = """Candidates:
1. YouTube Shorts: https://www.youtube.com/shorts/123
2. YouTube URL: https://youtu.be/abc123.
3. https://www.youtube.com/shorts/123
4. https://example.com/video/456
"""

        self.assertEqual(
            auto_downloader.extract_video_urls(contents),
            [
                "https://www.youtube.com/shorts/123",
                "https://youtu.be/abc123",
            ],
        )


class ProcessPendingLinksTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.output_dir = root / "output"
        self.input_dir = root / "input_videos"
        self.download_temp_dir = self.input_dir / ".downloading"
        self.output_dir.mkdir()
        self.url_list = self.output_dir / "viral_links_list.txt"
        self.history_file = self.output_dir / "downloaded_history.txt"
        self.completed_url = "https://www.youtube.com/shorts/123"
        self.new_url = "https://www.youtube.com/shorts/456"
        self.url_list.write_text(
            f"{self.completed_url}\n{self.new_url}\n{self.new_url}\n",
            encoding="utf-8",
        )
        self.history_file.write_text(f"{self.completed_url}\n", encoding="utf-8")
        self.path_patches = (
            patch.object(auto_downloader, "OUTPUT_DIR", self.output_dir),
            patch.object(auto_downloader, "INPUT_DIR", self.input_dir),
            patch.object(auto_downloader, "DOWNLOAD_TEMP_DIR", self.download_temp_dir),
            patch.object(auto_downloader, "URL_LIST_FILE", self.url_list),
            patch.object(auto_downloader, "HISTORY_FILE", self.history_file),
        )
        for path_patch in self.path_patches:
            path_patch.start()
            self.addCleanup(path_patch.stop)
        self.license_approval_patch = patch.object(
            auto_downloader,
            "is_download_license_approved",
            return_value=True,
        )
        self.license_approval_patch.start()
        self.addCleanup(self.license_approval_patch.stop)

    def tearDown(self):
        self.temp_dir.cleanup()

    @patch("auto_downloader.download_video")
    def test_skips_recorded_links_and_downloads_each_new_link_once(self, download):
        downloaded_count = auto_downloader.process_pending_links()

        self.assertEqual(downloaded_count, 1)
        download.assert_called_once_with(self.new_url)
        self.assertEqual(
            self.history_file.read_text(encoding="utf-8").splitlines(),
            [self.completed_url, self.new_url],
        )
        self.assertTrue(self.input_dir.is_dir())

    @patch("auto_downloader.download_video", side_effect=RuntimeError("network error"))
    def test_failed_download_is_logged_not_recorded_or_raised(self, download):
        auto_downloader.process_pending_links()

        download.assert_called_once_with(self.new_url)
        self.assertEqual(
            self.history_file.read_text(encoding="utf-8").splitlines(),
            [self.completed_url],
        )

    def test_retries_a_failed_link_on_a_later_scan(self):
        with patch(
            "auto_downloader.download_video",
            side_effect=[RuntimeError("temporary error"), None],
        ) as download:
            auto_downloader.process_pending_links()
            auto_downloader.process_pending_links()

        self.assertEqual(download.call_count, 2)
        self.assertEqual(
            self.history_file.read_text(encoding="utf-8").splitlines(),
            [self.completed_url, self.new_url],
        )

    def test_license_lookup_uses_persisted_record_without_candidate_license_metadata(self):
        self.license_approval_patch.stop()
        report_path = self.output_dir / "youtube_candidates.json"
        report_path.write_text(
            '{"candidates":[{"video_id":"db-licensed-id","video_url":"https://www.youtube.com/shorts/456"}]}',
            encoding="utf-8",
        )
        with patch("auto_downloader.verify_license", return_value={"approved": True}) as verify:
            self.assertTrue(auto_downloader.is_download_license_approved(self.new_url))

        verify.assert_called_once_with(
            {"video_id": "db-licensed-id"},
            require_database_record=True,
        )


class DownloaderRuntimeTests(unittest.TestCase):
    @patch("auto_downloader.yt_dlp.YoutubeDL")
    @patch("auto_downloader._approved_candidate", return_value=None)
    def test_refuses_download_without_database_approved_license(self, license_check, youtube_dl):
        with self.assertRaisesRegex(PermissionError, "persisted, approved commercial license"):
            auto_downloader.download_video("https://www.youtube.com/shorts/unlicensed")

        license_check.assert_called_once_with("https://www.youtube.com/shorts/unlicensed")
        youtube_dl.assert_not_called()

    @patch("auto_downloader.yt_dlp.YoutubeDL")
    def test_uses_id_template_chrome_cookies_and_node_runtime(self, youtube_dl):
        youtube_dl.return_value.__enter__.return_value.download.return_value = 0

        with (
            patch.dict(os.environ, {auto_downloader.COOKIES_FILE_ENV: ""}),
            patch("auto_downloader._approved_candidate", return_value={"video_id": "testvideo123"}),
            patch("auto_downloader._record_downloaded_job"),
        ):
            auto_downloader.download_video("https://www.youtube.com/shorts/123")

        options = youtube_dl.call_args.args[0]
        self.assertTrue(options["outtmpl"].endswith("input_videos\\%(id)s.%(ext)s"))
        self.assertEqual(options["merge_output_format"], "mp4")
        self.assertEqual(
            options["paths"]["temp"],
            str(auto_downloader.DOWNLOAD_TEMP_DIR),
        )
        self.assertTrue(options["noplaylist"])
        self.assertEqual(options["cookiesfrombrowser"], ("chrome",))
        self.assertEqual(options["js_runtimes"], {"node": {}})

    @patch("auto_downloader.yt_dlp.YoutubeDL")
    def test_prefers_configured_cookies_file_over_browser_import(self, youtube_dl):
        youtube_dl.return_value.__enter__.return_value.download.return_value = 0
        with tempfile.NamedTemporaryFile() as cookies_file:
            with (
                patch.dict(os.environ, {auto_downloader.COOKIES_FILE_ENV: cookies_file.name}),
                patch("auto_downloader._approved_candidate", return_value={"video_id": "testvideo123"}),
                patch("auto_downloader._record_downloaded_job"),
            ):
                auto_downloader.download_video("https://www.youtube.com/shorts/123")

        options = youtube_dl.call_args.args[0]
        self.assertEqual(options["cookiefile"], str(Path(cookies_file.name).resolve()))
        self.assertNotIn("cookiesfrombrowser", options)

    @patch("auto_downloader.yt_dlp.YoutubeDL")
    def test_rejects_missing_configured_cookies_file(self, youtube_dl):
        with tempfile.TemporaryDirectory() as temp_dir:
            missing_path = str(Path(temp_dir) / "missing-cookies.txt")
        with (
            patch.dict(os.environ, {auto_downloader.COOKIES_FILE_ENV: missing_path}),
            patch("auto_downloader._approved_candidate", return_value={"video_id": "testvideo123"}),
            patch("auto_downloader._record_downloaded_job"),
        ):
            with self.assertRaisesRegex(
                FileNotFoundError,
                auto_downloader.COOKIES_FILE_ENV,
            ):
                auto_downloader.download_video("https://www.youtube.com/shorts/123")

        youtube_dl.assert_not_called()

    @patch("auto_downloader.threading.Thread")
    def test_starts_the_watcher_as_a_daemon_thread(self, thread_class):
        with patch("auto_downloader.ensure_directories"):
            auto_downloader.start_watcher()

        thread_class.assert_called_once()
        self.assertTrue(thread_class.call_args.kwargs["daemon"])
        thread_class.return_value.start.assert_called_once_with()

    def test_watcher_checks_every_five_seconds_and_stops_cleanly(self):
        class StopAfterOneWait:
            def __init__(self):
                self.waited = []
                self.stopped = False

            def is_set(self):
                return self.stopped

            def wait(self, seconds):
                self.waited.append(seconds)
                self.stopped = True
                return True

        stop_event = StopAfterOneWait()
        with patch("auto_downloader.process_pending_links") as process_links:
            auto_downloader.watch_for_new_links(stop_event=stop_event)

        process_links.assert_called_once()
        self.assertEqual(stop_event.waited, [5])


class DownloadedJobLinkTests(unittest.TestCase):
    def test_downloaded_source_keeps_its_license_video_id_in_processing_pipeline(self):
        import database
        from video_scraper import _file_id

        with tempfile.TemporaryDirectory() as temp_dir:
            original_engine = database.engine
            original_sessions = database.SessionLocal
            database.engine = database.create_engine(
                f"sqlite:///{Path(temp_dir) / 'download-map.db'}",
                future=True,
            )
            database.SessionLocal = database.sessionmaker(
                bind=database.engine,
                expire_on_commit=False,
                autoflush=False,
            )
            media_path = Path(temp_dir) / "abcDEF_1234.mp4"
            media_path.write_bytes(b"downloaded media")
            try:
                from database import init_database
                init_database()
                with patch.object(auto_downloader, "INPUT_DIR", Path(temp_dir)):
                    auto_downloader._record_downloaded_job(
                        {
                            "video_id": "abcDEF_1234",
                            "title": "Licensed source",
                            "channel_title": "Rights holder",
                        },
                        "https://www.youtube.com/shorts/abcDEF_1234",
                    )

                self.assertEqual(_file_id(str(media_path)), "abcDEF_1234")
            finally:
                database.engine.dispose()
                database.engine = original_engine
                database.SessionLocal = original_sessions


if __name__ == "__main__":
    unittest.main()
