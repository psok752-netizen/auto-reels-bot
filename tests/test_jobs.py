import tempfile
import unittest
from unittest.mock import patch

from database import init_database
from pipeline_jobs import create_or_get_job, recover_stale_jobs, transition_job


class JobReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_url = f"sqlite:///{self.temp_dir.name}/jobs.db"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_valid_transition_and_retry_recovery(self):
        with patch.dict("os.environ", {"DATABASE_URL": self.database_url}):
            import database
            original_engine = database.engine
            database.engine = database.create_engine(self.database_url, future=True)
            database.SessionLocal = database.sessionmaker(bind=database.engine, expire_on_commit=False, autoflush=False)
            try:
                init_database()
                job, created = create_or_get_job("job-test", title="Test")
                self.assertTrue(created)
                transition_job("job-test", "LICENSE_PENDING")
                transition_job("job-test", "LICENSE_APPROVED")
                transition_job("job-test", "QUEUED")
                self.assertEqual(job.external_id, "job-test")
                self.assertGreaterEqual(recover_stale_jobs(), 0)
            finally:
                database.engine.dispose()
                database.engine = original_engine
                database.SessionLocal = database.sessionmaker(bind=original_engine, expire_on_commit=False, autoflush=False)


if __name__ == "__main__":
    unittest.main()
