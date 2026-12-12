import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database
from app import publish_approved_jobs
from database import LicenseRecord, PublishedVideo, VideoJob, get_session, init_database


class ApprovedPublishingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_engine = database.engine
        self.original_sessions = database.SessionLocal
        database.engine = database.create_engine(
            f"sqlite:///{Path(self.temp_dir.name) / 'publishing.db'}",
            future=True,
        )
        database.SessionLocal = database.sessionmaker(
            bind=database.engine,
            expire_on_commit=False,
            autoflush=False,
        )
        init_database()
        self.media_path = Path(self.temp_dir.name) / "ready.mp4"
        self.media_path.write_bytes(b"encoded video")
        with get_session() as session:
            session.add(LicenseRecord(
                video_id="licensed-video",
                source_name="Rights Archive",
                source_url="https://archive.example/video",
                owner_rights_holder="Rights Holder",
                creator="Rights Holder",
                license_type="Written permission",
                license_url="https://archive.example/license",
                proof_url="https://archive.example/proof",
                commercial_use=True,
                modification_allowed=True,
                approved=True,
                approval_status="APPROVED",
                approver="reviewer",
            ))
            session.add(VideoJob(
                external_id="licensed-video",
                status="APPROVED",
                approval_status="APPROVED",
                approved_by="reviewer",
                final_path=str(self.media_path),
                caption="Approved caption",
            ))
            session.commit()

    def tearDown(self):
        database.engine.dispose()
        database.engine = self.original_engine
        database.SessionLocal = self.original_sessions
        self.temp_dir.cleanup()

    def test_worker_publishes_approved_job_and_persists_facebook_post(self):
        with (
            patch.dict(os.environ, {"AUTO_PUBLISH_REELS": "true"}),
            patch("app.publish_reel", return_value=("fb-post-1", "https://facebook.example/post/1")) as publish,
        ):
            count = publish_approved_jobs("test-worker")

        self.assertEqual(count, 1)
        publish.assert_called_once_with(str(self.media_path), "Approved caption")
        with get_session() as session:
            job = session.query(VideoJob).filter_by(external_id="licensed-video").one()
            post = session.query(PublishedVideo).filter_by(video_id="licensed-video").one()
            self.assertEqual(job.status, "PUBLISHED")
            self.assertEqual(post.facebook_video_id, "fb-post-1")
            self.assertEqual(post.facebook_url, "https://facebook.example/post/1")

    def test_publish_is_disabled_by_default(self):
        with patch.dict(os.environ, {}, clear=True), patch("app.publish_reel") as publish:
            self.assertEqual(publish_approved_jobs("test-worker"), 0)
        publish.assert_not_called()

    def test_does_not_claim_job_without_approval_or_license(self):
        with get_session() as session:
            job = session.query(VideoJob).filter_by(external_id="licensed-video").one()
            job.approval_status = "PENDING"
            session.commit()

        with (
            patch.dict(os.environ, {"AUTO_PUBLISH_REELS": "true"}),
            patch("app.publish_reel") as publish,
        ):
            self.assertEqual(publish_approved_jobs("test-worker"), 0)
        publish.assert_not_called()

    def test_unavailable_database_license_blocks_publish(self):
        with get_session() as session:
            session.query(LicenseRecord).filter_by(video_id="licensed-video").delete()
            session.commit()

        with (
            patch.dict(os.environ, {"AUTO_PUBLISH_REELS": "true"}),
            patch("app.publish_reel") as publish,
        ):
            self.assertEqual(publish_approved_jobs("test-worker"), 0)
        publish.assert_not_called()
        with get_session() as session:
            job = session.query(VideoJob).filter_by(external_id="licensed-video").one()
            self.assertEqual(job.status, "FAILED")
            self.assertIn("license record", job.error)

    def test_uncertain_facebook_result_is_not_retried_automatically(self):
        with (
            patch.dict(os.environ, {"AUTO_PUBLISH_REELS": "true"}),
            patch("app.publish_reel", side_effect=TimeoutError("request timed out")) as publish,
        ):
            self.assertEqual(publish_approved_jobs("test-worker"), 0)
            self.assertEqual(publish_approved_jobs("test-worker"), 0)

        publish.assert_called_once()
        with get_session() as session:
            job = session.query(VideoJob).filter_by(external_id="licensed-video").one()
            self.assertEqual(job.status, "PUBLISHING")
            self.assertIn("manual reconciliation", job.error)


if __name__ == "__main__":
    unittest.main()
