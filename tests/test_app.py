import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import (
    execute_discovery,
    execute_pipeline,
    main,
    run_automation_cycle,
    run_continuous_automation,
    translate_via_hf_space,
)


class TranslateViaHfSpaceTests(unittest.TestCase):
    def test_passes_hugging_face_token_using_gradio_client_parameter(self):
        with (
            patch("app.Client") as client_class,
            patch("app.handle_file", return_value="input-file"),
            patch.dict(os.environ, {
                "HF_TOKEN": "test-token",
                "TRANSLATE_SPACE_ID": "owner/space",
            }),
        ):
            client_class.return_value.predict.return_value = (
                "edited script",
                "translated.mp4",
                "subtitles.srt",
                "completed",
            )

            result = translate_via_hf_space("source.mp4")

        client_class.assert_called_once_with("owner/space", token="test-token")
        self.assertEqual(result, "translated.mp4")

    def test_extracts_path_from_gradio_video_output(self):
        with (
            patch("app.Client") as client_class,
            patch("app.handle_file", return_value="input-file"),
            patch.dict(os.environ, {"HF_TOKEN": "test-token"}),
        ):
            client_class.return_value.predict.return_value = (
                "edited script",
                {"path": "translated.mp4", "url": "https://example.test/video"},
                "subtitles.srt",
                "completed",
            )

            result = translate_via_hf_space("source.mp4")

        self.assertEqual(result, "translated.mp4")


class ExecuteDiscoveryTests(unittest.TestCase):
    def test_writes_youtube_shorts_dashboard_and_processed_history(self):
        candidate = {
            "item_id": "youtube-video-1",
            "video_id": "youtube-video-1",
            "title": "AI mystery animation",
            "link": "https://www.youtube.com/shorts/youtube-video-1",
            "video_url": "https://www.youtube.com/shorts/youtube-video-1",
            "view_count": 12000,
            "duration_seconds": 47,
            "shorts_hint": True,
            "viral_score": 90,
            "ai_score": 90,
            "ai_reason": "Strong story relevance",
            "suggested_khmer_title": "រឿងអាថ៌កំបាំង",
            "suggested_khmer_caption": "តើមានអ្វីកើតឡើង?",
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            app_path = os.path.join(temp_dir, "app.py")
            with (
                patch("app.__file__", app_path),
                patch("app.load_config", return_value={
                    "keywords": [{"term": "AI mystery", "weight": 1.0}]
                }),
                patch("app.fetch_youtube_candidates", return_value=[
                    {"video_id": "youtube-video-1"}
                ]) as fetch_candidates,
                patch(
                    "app.rank_candidates_with_ai",
                    return_value=[candidate],
                ),
                patch("app.save_processed_video_ids") as save_processed_ids,
                patch.dict(os.environ, {
                    "GROQ_API_KEY": "test-groq-key",
                }, clear=True),
            ):
                execute_discovery()

            report_path = os.path.join(temp_dir, "output", "youtube_candidates.json")
            with open(report_path, encoding="utf-8") as report_file:
                report = json.load(report_file)
            links_path = os.path.join(temp_dir, "output", "viral_links_list.txt")
            with open(links_path, encoding="utf-8") as links_file:
                links = links_file.read()

        self.assertEqual(report["candidates"], [candidate])
        self.assertEqual(report["source"], "YouTube Data API v3")
        self.assertIn("does not expose public video aspect ratio", report["notice"])
        self.assertIn("AI mystery animation", links)
        self.assertIn("https://www.youtube.com/shorts/youtube-video-1", links)
        self.assertIn("Viral score: 90/100", links)
        self.assertIn("តើមានអ្វីកើតឡើង?", links)
        self.assertIn("Strong story relevance", links)
        fetch_candidates.assert_called_once_with([
            "Chinese AI animation story",
            "AI 故事 动画",
            "Chinese creepy rules animation",
            "AI 恐怖 规则怪谈",
            "Chinese fantasy AI short",
            "AI mystery",
        ])
        save_processed_ids.assert_called_once_with(["youtube-video-1"])


class ExecutePipelineDiscoveryMetadataTests(unittest.TestCase):
    def test_uses_discovered_title_and_caption_for_downloaded_youtube_video(self):
        candidate = {
            "video_id": "youtube-video-1",
            "title": "Chinese AI mystery animation",
            "suggested_khmer_caption": "រឿងអាថ៌កំបាំង #AIStory",
            "license": {
                "source_name": "Test Licensed Source",
                "creator": "Test Creator",
                "license_type": "Explicit commercial permission",
                "license_url": "https://example.test/license",
                "attribution_requirements": "Credit Test Creator",
                "commercial_use": True,
                "modification_allowed": True,
                "proof_url": "https://example.test/proof",
                "approved": True,
            },
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            pipeline_id = f"pipeline-test-{root.name}"
            raw_path = root / "raw.mp4"
            dubbed_path = root / "dubbed.mp4"
            raw_path.write_bytes(b"raw")
            dubbed_path.write_bytes(b"dubbed")
            output_dir = root / "output"
            output_dir.mkdir()
            (output_dir / "youtube_candidates.json").write_text(
                json.dumps({"candidates": [candidate]}, ensure_ascii=False),
                encoding="utf-8",
            )
            with (
                patch("app.__file__", str(root / "app.py")),
                patch.dict(os.environ, {
                    "GROQ_API_KEY": "test-groq-key",
                }, clear=True),
                patch("app.fetch_authorized_video", return_value=({
                    "file_path": str(raw_path),
                    "title": "youtube-video-1",
                    "video_id": pipeline_id,
                }, "authorized input")),
                patch("app.translate_via_hf_space", return_value=str(dubbed_path)),
                patch("app.process_vertical_video", return_value=str(dubbed_path)),
                patch("app.verify_license", return_value=candidate["license"]) as verify,
                patch("app.generate_khmer_caption") as generate_caption,
                patch("app.publish_to_facebook_reels", return_value="facebook-id") as publish,
            ):
                execute_pipeline()

        generate_caption.assert_not_called()
        publish.assert_not_called()
        verify.assert_called_once()
        self.assertTrue(verify.call_args.kwargs["require_database_record"])
        from database import VideoJob, get_session
        with get_session() as session:
            job = session.query(VideoJob).filter_by(external_id=pipeline_id).one()
            self.assertEqual(job.status, "READY_FOR_REVIEW")
            self.assertEqual(job.caption, "រឿងអាថ៌កំបាំង #AIStory")


class PipelineLicenseGateTests(unittest.TestCase):
    def test_pipeline_stops_at_license_pending_without_persisted_license(self):
        import database
        from database import VideoJob, get_session

        with tempfile.TemporaryDirectory() as temp_dir:
            original_engine = database.engine
            original_sessions = database.SessionLocal
            database.engine = database.create_engine(
                f"sqlite:///{Path(temp_dir) / 'license-gate.db'}",
                future=True,
            )
            database.SessionLocal = database.sessionmaker(
                bind=database.engine,
                expire_on_commit=False,
                autoflush=False,
            )
            source_path = Path(temp_dir) / "source.mp4"
            source_path.write_bytes(b"local source video")
            try:
                with (
                    patch("app.__file__", str(Path(temp_dir) / "app.py")),
                    patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}, clear=True),
                    patch("app.fetch_authorized_video", return_value=({
                        "file_path": str(source_path),
                        "title": "Needs license",
                        "video_id": "license-required-video",
                    }, "local")),
                    patch("app.translate_via_hf_space") as translate,
                    patch("app.process_vertical_video") as process,
                ):
                    execute_pipeline()

                translate.assert_not_called()
                process.assert_not_called()
                with get_session() as session:
                    job = session.query(VideoJob).filter_by(
                        external_id="license-required-video",
                    ).one()
                    self.assertEqual(job.status, "LICENSE_PENDING")
            finally:
                database.engine.dispose()
                database.engine = original_engine
                database.SessionLocal = original_sessions


class AppStartupTests(unittest.TestCase):
    @patch("app.run_daily_analytics")
    @patch("app.start_watcher")
    def test_starts_watcher_without_waiting_in_existing_cli_modes(
        self,
        start_watcher,
        run_analytics,
    ):
        main(["analytics"])

        start_watcher.assert_called_once_with()
        start_watcher.return_value.join.assert_not_called()
        run_analytics.assert_called_once_with()

    @patch("app.start_watcher")
    def test_watch_mode_keeps_the_watcher_alive(self, start_watcher):
        main(["watch"])

        start_watcher.assert_called_once_with()
        start_watcher.return_value.join.assert_called_once_with()

    @patch("app.process_pending_links")
    @patch("app.execute_pipeline")
    @patch("app.execute_discovery")
    def test_automation_cycle_runs_discovery_download_then_publish(
        self,
        discovery,
        pipeline,
        download,
    ):
        calls = []
        discovery.side_effect = lambda: calls.append("discover")
        download.side_effect = lambda: calls.append("download")
        pipeline.side_effect = lambda: calls.append("publish")

        run_automation_cycle()

        self.assertEqual(calls, ["discover", "download", "publish"])

    @patch("app.run_continuous_automation")
    @patch("app.start_watcher")
    def test_auto_mode_starts_full_automation_without_separate_watcher(
        self,
        start_watcher,
        run_automation,
    ):
        main(["auto"])

        run_automation.assert_called_once_with()
        start_watcher.assert_not_called()

    @patch("app.run_automation_cycle")
    def test_continuous_automation_runs_now_then_waits(self, run_cycle):
        class StopAfterWait:
            def __init__(self):
                self.waited = False
                self.wait_seconds = None

            def is_set(self):
                return False

            def wait(self, seconds):
                self.wait_seconds = seconds
                self.waited = True
                return True

        stop_event = StopAfterWait()
        run_continuous_automation(interval_seconds=86400, stop_event=stop_event)

        run_cycle.assert_called_once_with()
        self.assertTrue(stop_event.waited)
        self.assertEqual(stop_event.wait_seconds, 86400)

    @patch("app.start_watcher")
    def test_invalid_mode_does_not_start_a_watcher(self, start_watcher):
        with self.assertRaisesRegex(ValueError, "Unknown mode"):
            main(["invalid"])

        start_watcher.assert_not_called()


if __name__ == "__main__":
    unittest.main()
