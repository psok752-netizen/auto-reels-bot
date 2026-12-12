import os
from datetime import datetime, timezone
from typing import Iterator

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker


class Base(DeclarativeBase):
    pass


class VideoJob(Base):
    __tablename__ = "video_jobs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    external_id: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(32), index=True, default="DISCOVERED")
    original_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    source_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    creator: Mapped[str | None] = mapped_column(String(255), nullable=True)
    title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    raw_path: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    final_path: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    caption: Mapped[str | None] = mapped_column(Text, nullable=True)
    license_status: Mapped[str] = mapped_column(String(32), default="LICENSE_PENDING")
    qc_status: Mapped[str] = mapped_column(String(32), default="PENDING")
    approval_status: Mapped[str] = mapped_column(String(32), default="PENDING")
    approved_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(255), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    idempotency_key: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_analysis: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


class JobEvent(Base):
    __tablename__ = "job_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(String(32))
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))


class LicenseRecord(Base):
    __tablename__ = "license_records"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    video_id: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    source_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    creator: Mapped[str | None] = mapped_column(String(255), nullable=True)
    license_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    license_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    attribution_requirements: Mapped[str | None] = mapped_column(Text, nullable=True)
    commercial_use: Mapped[bool] = mapped_column(Boolean, default=False)
    modification_allowed: Mapped[bool] = mapped_column(Boolean, default=False)
    verified_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    proof_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    verification_date: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    approval_status: Mapped[str] = mapped_column(String(32), default="PENDING")
    owner_rights_holder: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    approver: Mapped[str | None] = mapped_column(String(255), nullable=True)
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


class LicenseEvent(Base):
    __tablename__ = "license_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    license_id: Mapped[int] = mapped_column(ForeignKey("license_records.id"), index=True)
    status: Mapped[str] = mapped_column(String(32))
    actor: Mapped[str] = mapped_column(String(255))
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))


class PublishedVideo(Base):
    __tablename__ = "published_videos"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    video_id: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    facebook_video_id: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    facebook_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    published_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))


class AnalyticsRecord(Base):
    __tablename__ = "analytics_records"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    published_video_id: Mapped[str] = mapped_column(String(255), index=True)
    metric_name: Mapped[str] = mapped_column(String(64))
    metric_value: Mapped[float] = mapped_column(Float)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
    __table_args__ = (UniqueConstraint("published_video_id", "metric_name", "recorded_at"),)


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"
    worker_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
    status: Mapped[str] = mapped_column(String(32), default="running")


def database_url() -> str:
    url = os.getenv("DATABASE_URL", "sqlite:///data/reels.db").strip()
    # Render may provide either legacy postgres:// or postgresql:// URLs.
    # This project installs psycopg v3 (not psycopg2), so select its SQLAlchemy
    # dialect explicitly for both URL forms.
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    if url.startswith("sqlite:///") and not url.startswith("sqlite:////"):
        relative = url[len("sqlite:///"):]
        directory = os.path.dirname(relative)
        if directory:
            os.makedirs(directory, exist_ok=True)
    return url


engine = create_engine(database_url(), pool_pre_ping=True, future=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


def init_database() -> None:
    os.makedirs("data", exist_ok=True)
    Base.metadata.create_all(engine)
    _ensure_legacy_columns()


def _ensure_legacy_columns() -> None:
    """Best-effort additive migration for existing SQLite/PostgreSQL databases."""
    inspector = __import__("sqlalchemy").inspect(engine)
    with engine.begin() as connection:
        job_columns = {column["name"] for column in inspector.get_columns("video_jobs")}
        for name, definition in {
            "approved_by": "VARCHAR(255)",
            "approved_at": "TIMESTAMP",
            "lease_owner": "VARCHAR(255)",
            "lease_until": "TIMESTAMP",
            "next_retry_at": "TIMESTAMP",
            "retry_count": "INTEGER",
            "idempotency_key": "VARCHAR(255)",
            "caption": "TEXT",
        }.items():
            if name not in job_columns:
                connection.exec_driver_sql(f'ALTER TABLE video_jobs ADD COLUMN {name} {definition}')
        license_columns = {column["name"] for column in inspector.get_columns("license_records")}
        for name, definition in {
            "approval_status": "VARCHAR(32)",
            "owner_rights_holder": "VARCHAR(255)",
            "source_url": "VARCHAR(2048)",
            "expires_at": "TIMESTAMP",
            "revoked": "BOOLEAN",
            "approved_at": "TIMESTAMP",
            "approver": "VARCHAR(255)",
            "review_notes": "TEXT",
            "created_at": "TIMESTAMP",
            "updated_at": "TIMESTAMP",
        }.items():
            if name not in license_columns:
                connection.exec_driver_sql(f'ALTER TABLE license_records ADD COLUMN {name} {definition}')
                if name in {"created_at", "updated_at"}:
                    connection.exec_driver_sql(
                        f"UPDATE license_records SET {name} = CURRENT_TIMESTAMP WHERE {name} IS NULL"
                    )


def get_session() -> Session:
    return SessionLocal()
