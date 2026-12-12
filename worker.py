import os
import signal
import threading
import time
import uuid
from datetime import datetime, timezone

from database import WorkerHeartbeat, get_session, init_database
from app import run_automation_cycle
from pipeline_jobs import recover_stale_jobs


STOP_EVENT = threading.Event()
WORKER_ID = os.getenv("RENDER_SERVICE_ID", str(uuid.uuid4()))


def heartbeat() -> None:
    while not STOP_EVENT.is_set():
        with get_session() as session:
            heartbeat = session.query(WorkerHeartbeat).filter_by(worker_id=WORKER_ID).one_or_none()
            if heartbeat is None:
                heartbeat = WorkerHeartbeat(worker_id=WORKER_ID)
                session.add(heartbeat)
            heartbeat.last_seen = datetime.now(timezone.utc)
            heartbeat.status = "running"
            session.commit()
        STOP_EVENT.wait(30)


def stop_handler(signum, frame) -> None:
    STOP_EVENT.set()


def main() -> None:
    init_database()
    signal.signal(signal.SIGTERM, stop_handler)
    signal.signal(signal.SIGINT, stop_handler)
    threading.Thread(target=heartbeat, name="worker-heartbeat", daemon=True).start()
    interval = int(os.getenv("WORKER_INTERVAL_SECONDS", "86400"))
    while not STOP_EVENT.is_set():
        try:
            recover_stale_jobs()
            run_automation_cycle()
        except Exception as exc:
            print(f"Worker cycle failed: {exc}", flush=True)
        STOP_EVENT.wait(interval)
    with get_session() as session:
        heartbeat = session.query(WorkerHeartbeat).filter_by(worker_id=WORKER_ID).one_or_none()
        if heartbeat is not None:
            heartbeat.status = "stopped"
            heartbeat.last_seen = datetime.now(timezone.utc)
            session.commit()


if __name__ == "__main__":
    main()
