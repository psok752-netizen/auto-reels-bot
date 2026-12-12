import unittest
from unittest.mock import patch

import worker


class WorkerStartupTests(unittest.TestCase):
    def test_main_starts_heartbeat_thread_before_loop(self):
        class StoppedEvent:
            def is_set(self):
                return True

        with (
            patch.object(worker, "STOP_EVENT", StoppedEvent()),
            patch("worker.init_database"),
            patch("worker.signal.signal"),
            patch("worker.threading.Thread") as thread,
            patch("worker.get_session") as get_session,
        ):
            db_session = get_session.return_value.__enter__.return_value
            db_session.query.return_value.filter_by.return_value.one_or_none.return_value = None

            worker.main()

        thread.assert_called_once_with(
            target=worker.heartbeat,
            name="worker-heartbeat",
            daemon=True,
        )
        thread.return_value.start.assert_called_once_with()

    def test_failed_discovery_does_not_run_empty_pipeline_on_each_poll(self):
        class StopAfterSecondPoll:
            def __init__(self):
                self.wait_count = 0

            def is_set(self):
                return self.wait_count >= 2

            def wait(self, _seconds):
                self.wait_count += 1
                return True

        stop_event = StopAfterSecondPoll()
        with (
            patch.object(worker, "STOP_EVENT", stop_event),
            patch("worker.init_database"),
            patch("worker.signal.signal"),
            patch("worker.threading.Thread"),
            patch("worker.get_session") as get_session,
            patch("worker.publish_approved_jobs"),
            patch("worker.recover_stale_jobs"),
            patch("worker.run_automation_cycle", side_effect=RuntimeError("AI response invalid")),
            patch("worker.process_pending_links", return_value=0),
            patch("worker.process_next_queued_job", return_value=False) as process_queue,
            patch("worker.has_authorized_video", return_value=False) as has_video,
            patch("worker.execute_pipeline") as pipeline,
        ):
            db_session = get_session.return_value.__enter__.return_value
            db_session.query.return_value.filter_by.return_value.one_or_none.return_value = None

            worker.main()

        self.assertEqual(stop_event.wait_count, 2)
        process_queue.assert_called_once_with(worker.WORKER_ID)
        has_video.assert_called_once_with()
        pipeline.assert_not_called()


if __name__ == "__main__":
    unittest.main()
