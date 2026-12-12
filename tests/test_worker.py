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


if __name__ == "__main__":
    unittest.main()
