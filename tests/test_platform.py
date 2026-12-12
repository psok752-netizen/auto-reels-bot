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


class DeploymentConfigurationTests(unittest.TestCase):
    def test_render_and_docker_configuration_exist(self):
        root = Path(__file__).resolve().parents[1]
        render = (root / "render.yaml").read_text(encoding="utf-8")
        dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("type: web", render)
        self.assertIn("type: worker", render)
        self.assertIn("databases:", render)
        self.assertIn("ffmpeg", dockerfile.lower())


if __name__ == "__main__":
    unittest.main()
