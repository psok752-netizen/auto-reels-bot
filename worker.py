import os
import signal
import threading
import time
import uuid
from datetime import datetime, timezone

from database import WorkerHeartbeat, get_session, init_database
from app import execute_pipeline, process_next_queued_job, publish_approved_jobs, run_automation_cycle
from auto_downloader import process_pending_links
from pipeline_jobs import recover_stale_jobs
from video_scraper import has_authorized_video
from youtube_discovery import YouTubeQuotaExceeded


STOP_EVENT = threading.Event()
WORKER_ID = os.getenv("RENDER_SERVICE_ID", str(uuid.uuid4()))


def heartbeat() -> None:
    while not STOP_EVENT.is_set():
        with get_session() as session:
            heartbeat_record = session.query(WorkerHeartbeat).filter_by(worker_id=WORKER_ID).one_or_none()
            if heartbeat_record is None:
                heartbeat_record = WorkerHeartbeat(worker_id=WORKER_ID)
                session.add(heartbeat_record)
            heartbeat_record.last_seen = datetime.now(timezone.utc)
            heartbeat_record.status = "running"
            session.commit()
        STOP_EVENT.wait(30)


def stop_handler(signum, frame) -> None:
    STOP_EVENT.set()


def main() -> None:
    init_database()
    signal.signal(signal.SIGTERM, stop_handler)
    signal.signal(signal.SIGINT, stop_handler)
    threading.Thread(target=heartbeat, name="worker-heartbeat", daemon=True).start()
    interval = max(60, int(os.getenv("WORKER_INTERVAL_SECONDS", "86400")))
    retry_interval = min(
        interval,
        max(60, int(os.getenv("WORKER_RETRY_SECONDS", "300"))),
    )
    next_cycle_at = 0.0
    while not STOP_EVENT.is_set():
        try:
            publish_approved_jobs(WORKER_ID)
        except Exception as exc:
            print(f"Approved-job publishing check failed: {exc}", flush=True)

        now = time.monotonic()
        if now >= next_cycle_at:
            try:
                recover_stale_jobs()
                run_automation_cycle()
            except YouTubeQuotaExceeded as exc:
                # Search.list costs 100 quota units per request. Repeated short
                # retries cannot recover a daily quota exhaustion and only spam logs.
                cooldown = max(3600, int(os.getenv("YOUTUBE_QUOTA_COOLDOWN_SECONDS", "86400")))
                print(
                    f"YouTube quota exhausted; discovery paused for {cooldown} seconds. "
                    f"Other worker tasks remain available. Details: {exc}",
                    flush=True,
                )
                next_cycle_at = time.monotonic() + cooldown
            except Exception as exc:
                print(f"Worker cycle failed: {exc}", flush=True)
                next_cycle_at = time.monotonic() + retry_interval
            else:
                next_cycle_at = time.monotonic() + interval
        else:
            try:
                downloaded_count = process_pending_links()
                queued_processed = process_next_queued_job(WORKER_ID)
                if not queued_processed and (downloaded_count or has_authorized_video()):
                    execute_pipeline()
            except Exception as exc:
                print(f"Pending-job processing failed: {exc}", flush=True)

        STOP_EVENT.wait(min(15, max(1, next_cycle_at - time.monotonic())))
    with get_session() as session:
        heartbeat_record = session.query(WorkerHeartbeat).filter_by(worker_id=WORKER_ID).one_or_none()
        if heartbeat_record is not None:
            heartbeat_record.status = "stopped"
            heartbeat_record.last_seen = datetime.now(timezone.utc)
            session.commit()


if __name__ == "__main__":
    main()
