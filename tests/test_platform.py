import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from license_manager import LicenseError, verify_license


class LicenseManagerTests(unittest.TestCase):
    def approved_license(self):
        return {
            "source_name": "Owner Archive",
            "creator": "Licensed Creator",
            "license_type": "CC BY 4.0",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "attribution_requirements": "Credit creator",
            "commercial_use": True,
            "modification_allowed": True,
            "proof_url": "https://example.test/permission",
            "approved": True,
        }

    def test_accepts_approved_commercial_license(self):
        result = verify_license({"license": self.approved_license()})
        self.assertTrue(result["commercial_use"])
        self.assertIn("verification_date", result)

    def test_rejects_missing_license(self):
        with self.assertRaisesRegex(LicenseError, "No verified license"):
            verify_license({})

    def test_rejects_pending_license(self):
        license_data = self.approved_license()
        license_data["approved"] = False
        with self.assertRaisesRegex(LicenseError, "pending"):
            verify_license({"license": license_data})

    def test_rejects_noncommercial_license(self):
        license_data = self.approved_license()
        license_data["commercial_use"] = False
        with self.assertRaisesRegex(LicenseError, "commercial use"):
            verify_license({"license": license_data})

    def test_rejects_modification_denied_license(self):
        license_data = self.approved_license()
        license_data["modification_allowed"] = False
        with self.assertRaisesRegex(LicenseError, "modification"):
            verify_license({"license": license_data})

    def test_rejects_expired_license(self):
        license_data = self.approved_license()
        license_data["expires_at"] = "2000-01-01T00:00:00Z"
        with self.assertRaisesRegex(LicenseError, "expired"):
            verify_license({"license": license_data})

    def test_rejects_revoked_license(self):
        license_data = self.approved_license()
        license_data["revoked"] = True
        with self.assertRaisesRegex(LicenseError, "revoked"):
            verify_license({"license": license_data})


class HealthEndpointTests(unittest.TestCase):
    def test_health_and_ready_return_json(self):
        from webapp import create_app

        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict(
                os.environ,
                {
                    "DATABASE_URL": f"sqlite:///{temp_dir}/test.db",
                    "FORCE_HTTPS": "false",
                },
                clear=False,
            ):
                app = create_app()
                client = app.test_client()
                health = client.get("/health")
                ready = client.get("/ready")

        self.assertEqual(health.status_code, 200)
        self.assertIn("application", health.get_json())
        self.assertTrue(ready.get_json()["ready"])


class LicenseReviewApiTests(unittest.TestCase):
    def test_license_submission_requires_review_before_approval(self):
        import database
        from webapp import create_app

        with tempfile.TemporaryDirectory() as temp_dir:
            original_engine = database.engine
            original_sessions = database.SessionLocal
            database.engine = database.create_engine(
                f"sqlite:///{Path(temp_dir) / 'license-api.db'}",
                future=True,
            )
            database.SessionLocal = database.sessionmaker(
                bind=database.engine,
                expire_on_commit=False,
                autoflush=False,
            )
            try:
                env_patch = patch.dict(os.environ, {
                    "DASHBOARD_PASSWORD": "test-password",
                    "FORCE_HTTPS": "false",
                })
                env_patch.start()
                self.addCleanup(env_patch.stop)
                app = create_app()
                app.config["WTF_CSRF_ENABLED"] = False
                client = app.test_client()
                with client.session_transaction() as browser_session:
                    browser_session["admin"] = "admin"
                dashboard = client.get("/")
                self.assertEqual(dashboard.status_code, 200)
                self.assertIn(b"Submit license for review", dashboard.data)

                response = client.post("/api/licenses", json={
                    "video_id": "video-license-review",
                    "source_name": "Rights Archive",
                    "source_url": "https://archive.example/video",
                    "owner_rights_holder": "Rights Holder",
                    "license_type": "Written permission",
                    "license_url": "https://archive.example/license",
                    "proof_url": "https://archive.example/proof",
                    "commercial_use": True,
                    "modification_allowed": True,
                    "attribution_requirements": "Credit holder",
                })
                self.assertEqual(response.status_code, 201)
                license_id = response.get_json()["license_id"]

                from database import LicenseRecord, get_session
                with get_session() as session:
                    record = session.query(LicenseRecord).filter_by(id=license_id).one()
                    self.assertEqual(record.approval_status, "PENDING")
                    self.assertFalse(record.approved)

                approved = client.post(f"/api/licenses/{license_id}/approve", json={})
                self.assertEqual(approved.status_code, 200)
                with get_session() as session:
                    record = session.query(LicenseRecord).filter_by(id=license_id).one()
                    self.assertEqual(record.approval_status, "APPROVED")
                    self.assertEqual(record.approver, "admin")
                history = client.get(f"/api/licenses/{license_id}/events")
                self.assertEqual(len(history.get_json()["events"]), 2)

                media_path = Path(temp_dir) / "approved-reel.mp4"
                media_path.write_bytes(b"processed media")
                from database import JobEvent, VideoJob
                with get_session() as session:
                    review_job = VideoJob(
                        external_id="video-license-review",
                        status="READY_FOR_REVIEW",
                        approval_status="PENDING",
                        final_path=str(media_path),
                        caption="សាកល្បង",
                    )
                    session.add(review_job)
                    session.commit()
                    job_id = review_job.id
                job_approval = client.post(f"/api/jobs/{job_id}/approve", json={})
                self.assertEqual(job_approval.status_code, 200)
                with (
                    patch.dict(os.environ, {"AUTO_PUBLISH_REELS": "true"}),
                    patch("app.publish_reel", return_value=("fb-review-post", "https://facebook.example/reel")),
                ):
                    from app import publish_approved_jobs
                    self.assertEqual(publish_approved_jobs("review-worker"), 1)
                with get_session() as session:
                    published_job = session.query(VideoJob).filter_by(external_id="video-license-review").one()
                    self.assertEqual(published_job.status, "PUBLISHED")
                    self.assertGreaterEqual(
                        session.query(JobEvent).filter_by(status="APPROVED").count(),
                        1,
                    )
                revoked = client.post(
                    f"/api/licenses/{license_id}/revoke",
                    json={"reason": "End-to-end test"},
                )
                self.assertEqual(revoked.status_code, 200)
                history = client.get(f"/api/licenses/{license_id}/events")
                self.assertEqual(len(history.get_json()["events"]), 3)
            finally:
                database.engine.dispose()
                database.engine = original_engine
                database.SessionLocal = original_sessions


class DeploymentConfigurationTests(unittest.TestCase):
    def test_render_and_docker_configuration_exist(self):
        root = Path(__file__).resolve().parents[1]
        render = (root / "render.yaml").read_text(encoding="utf-8")
        dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("type: web", render)
        self.assertIn("type: worker", render)
        self.assertIn("databases:", render)
        self.assertIn("dockerCommand: python worker.py", render)
        self.assertNotIn("startCommand: python worker.py", render)
        self.assertIn("ffmpeg", dockerfile.lower())


if __name__ == "__main__":
    unittest.main()
