from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Iterable

from sqlalchemy.exc import IntegrityError

from database import JobEvent, VideoJob, get_session

VALID_STATUSES = {
    "DISCOVERED",
    "LICENSE_PENDING",
    "LICENSE_APPROVED",
    "REJECTED",
    "QUEUED",
    "DOWNLOADING",
    "PROCESSING",
    "TRANSLATING",
    "READY_FOR_REVIEW",
    "APPROVED",
    "PUBLISHING",
    "PUBLISHED",
    "FAILED",
}

logger = logging.getLogger("auto_reels.jobs")


def create_or_get_job(external_id: str, **values: object) -> tuple[VideoJob, bool]:
    with get_session() as session:
        job = session.query(VideoJob).filter_by(external_id=external_id).one_or_none()
        if job is not None:
            session.expunge(job)
            return job, False
        job = VideoJob(external_id=external_id, status="DISCOVERED")
        for name, value in values.items():
            if hasattr(job, name):
                setattr(job, name, value)
        session.add(job)
        try:
            session.commit()
            session.refresh(job)
            session.expunge(job)
            return job, True
        except IntegrityError:
            session.rollback()
            job = session.query(VideoJob).filter_by(external_id=external_id).one()
            session.expunge(job)
            return job, False


def transition_job(
    external_id: str,
    status: str,
    message: str | None = None,
    **updates: object,
) -> VideoJob:
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid pipeline status: {status}")
    with get_session() as session:
        job = session.query(VideoJob).filter_by(external_id=external_id).one()
        job.status = status
        job.updated_at = datetime.now(timezone.utc)
        if status == "FAILED":
            job.error = message
        elif status in {"PUBLISHED", "READY_FOR_REVIEW", "QUEUED"}:
            job.error = None
        for name, value in updates.items():
            if hasattr(job, name):
                setattr(job, name, value)
        session.flush()
        session.add(JobEvent(job_id=job.id, status=status, message=message))
        session.commit()
        session.refresh(job)
        session.expunge(job)
        logger.info("job_transition", extra={"job_id": external_id, "status": status})
        return job
