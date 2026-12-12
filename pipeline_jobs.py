from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Iterable
import uuid

from sqlalchemy.exc import IntegrityError

from database import JobEvent, PublishedVideo, VideoJob, get_session

VALID_STATUSES = {
    "DISCOVERED",
    "LICENSE_PENDING",
    "LICENSE_APPROVED",
    "REJECTED",
    "QUEUED",
    "DOWNLOADING",
    "DOWNLOADED",
    "PROCESSING",
    "TRANSLATING",
    "READY_FOR_REVIEW",
    "APPROVED",
    "PUBLISHING",
    "PUBLISHED",
    "FAILED",
    "RETRY_PENDING",
    "CANCELLED",
}

ALLOWED_TRANSITIONS = {
    "DISCOVERED": {"LICENSE_PENDING", "LICENSE_APPROVED", "QUEUED", "REJECTED", "CANCELLED", "FAILED"},
    "LICENSE_PENDING": {"LICENSE_APPROVED", "REJECTED", "CANCELLED", "FAILED"},
    "LICENSE_APPROVED": {"QUEUED", "DOWNLOADING", "PROCESSING", "REJECTED", "CANCELLED", "FAILED"},
    "QUEUED": {"DOWNLOADING", "PROCESSING", "LICENSE_APPROVED", "CANCELLED", "FAILED", "RETRY_PENDING"},
    "DOWNLOADING": {"DOWNLOADED", "FAILED", "RETRY_PENDING", "CANCELLED"},
    "DOWNLOADED": {"PROCESSING", "FAILED", "RETRY_PENDING", "CANCELLED"},
    "PROCESSING": {"TRANSLATING", "READY_FOR_REVIEW", "FAILED", "RETRY_PENDING", "CANCELLED"},
    "TRANSLATING": {"READY_FOR_REVIEW", "PROCESSING", "FAILED", "RETRY_PENDING", "CANCELLED"},
    "READY_FOR_REVIEW": {"APPROVED", "REJECTED", "CANCELLED", "FAILED"},
    "APPROVED": {"PUBLISHING", "REJECTED", "CANCELLED", "FAILED"},
    "PUBLISHING": {"PUBLISHED", "FAILED", "RETRY_PENDING", "CANCELLED"},
    "FAILED": {"RETRY_PENDING", "QUEUED", "CANCELLED"},
    "RETRY_PENDING": {"QUEUED", "CANCELLED", "FAILED"},
    "REJECTED": {"CANCELLED", "DISCOVERED"},
    "PUBLISHED": set(),
    "CANCELLED": set(),
}

logger = logging.getLogger("auto_reels.jobs")


def claim_approved_job(worker_id: str | None = None, lease_seconds: int = 900) -> VideoJob | None:
    worker_id = worker_id or str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    with get_session() as session:
        job = session.query(VideoJob).filter(
            VideoJob.status == "APPROVED",
            VideoJob.approval_status == "APPROVED",
            ((VideoJob.lease_until.is_(None)) | (VideoJob.lease_until <= now)),
        ).order_by(VideoJob.approved_at.asc()).with_for_update(skip_locked=True).first()
        if job is None:
            return None
        existing = session.query(PublishedVideo).filter_by(video_id=job.external_id).one_or_none()
        if existing and existing.facebook_video_id:
            job.status = "PUBLISHED"
            job.error = None
            session.add(JobEvent(job_id=job.id, status="PUBLISHED", message="Existing Facebook post detected; duplicate prevented"))
            session.commit()
            return None
        job.status = "PUBLISHING"
        job.lease_owner = worker_id
        job.lease_until = now + timedelta(seconds=lease_seconds)
        job.idempotency_key = job.idempotency_key or str(
            uuid.uuid5(uuid.NAMESPACE_URL, f"facebook-reel:{job.external_id}")
        )
        job.updated_at = now
        session.add(JobEvent(job_id=job.id, status="PUBLISHING", message=f"Claimed for publishing by {worker_id}"))
        session.commit()
        session.refresh(job)
        session.expunge(job)
        return job


def claim_next_job(worker_id: str | None = None, lease_seconds: int = 900) -> VideoJob | None:
    worker_id = worker_id or str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    lease_until = now + timedelta(seconds=lease_seconds)
    with get_session() as session:
        job = session.query(VideoJob).filter(
            VideoJob.status.in_(("QUEUED", "LICENSE_APPROVED", "RETRY_PENDING")),
            ((VideoJob.lease_until.is_(None)) | (VideoJob.lease_until <= now)),
            ((VideoJob.next_retry_at.is_(None)) | (VideoJob.next_retry_at <= now)),
        ).order_by(VideoJob.created_at.asc()).with_for_update(skip_locked=True).first()
        if job is None:
            return None
        job.status = "DOWNLOADING"
        job.lease_owner = worker_id
        job.lease_until = lease_until
        job.updated_at = now
        session.add(JobEvent(job_id=job.id, status="DOWNLOADING", message=f"Claimed by {worker_id}"))
        session.commit()
        session.refresh(job)
        session.expunge(job)
        return job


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
        allowed = ALLOWED_TRANSITIONS.get(job.status, set())
        if status != job.status and status not in allowed:
            raise ValueError(f"Invalid transition: {job.status} -> {status}")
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


def recover_stale_jobs() -> int:
    now = datetime.now(timezone.utc)
    recovered = 0
    with get_session() as session:
        stale = session.query(VideoJob).filter(
            VideoJob.status.in_(("DOWNLOADING", "PROCESSING", "TRANSLATING")),
            VideoJob.lease_until.is_not(None),
            VideoJob.lease_until <= now,
        ).all()
        for job in stale:
            job.status = "RETRY_PENDING"
            job.retry_count = (job.retry_count or 0) + 1
            delay = min(3600, 30 * (2 ** min(job.retry_count, 7)))
            job.next_retry_at = now + timedelta(seconds=delay)
            job.lease_owner = None
            job.lease_until = None
            session.add(JobEvent(job_id=job.id, status="RETRY_PENDING", message="Lease expired; retry scheduled"))
            recovered += 1
        session.commit()
    return recovered
