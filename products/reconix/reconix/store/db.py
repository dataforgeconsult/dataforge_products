"""Metadata store (PostgreSQL in production, SQLite for dev) - SQLAlchemy 2.0 ORM."""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator, Optional

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint,
                        create_engine, event)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from ..settings import get_settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:20]}"


class Base(DeclarativeBase):
    pass


class Recon(Base):
    __tablename__ = "recons"
    recon_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    name: Mapped[str] = mapped_column(String(256))
    description: Mapped[Optional[str]] = mapped_column(Text)
    owner: Mapped[Optional[str]] = mapped_column(String(256))
    tags: Mapped[list] = mapped_column(JSON, default=list)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ReconVersion(Base):
    __tablename__ = "recon_versions"
    __table_args__ = (UniqueConstraint("recon_id", "version"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recon_id: Mapped[str] = mapped_column(ForeignKey("recons.recon_id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    config: Mapped[dict] = mapped_column(JSON)
    config_yaml: Mapped[str] = mapped_column(Text)
    comment: Mapped[Optional[str]] = mapped_column(Text)
    created_by: Mapped[Optional[str]] = mapped_column(String(256))
    source: Mapped[str] = mapped_column(String(32), default="manual")  # manual | ai_draft | api
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Run(Base):
    __tablename__ = "runs"
    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    recon_id: Mapped[str] = mapped_column(String(128), index=True)
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32), index=True)  # QUEUED RUNNING COMPLETED FAILED CANCEL_REQUESTED CANCELLED
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    context: Mapped[Optional[dict]] = mapped_column(JSON)  # resolved variables, frozen at first attempt
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    resume: Mapped[bool] = mapped_column(Boolean, default=False)
    resume_from_stage: Mapped[Optional[str]] = mapped_column(String(128))
    business_date: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    triggered_by: Mapped[Optional[str]] = mapped_column(String(256))
    worker: Mapped[Optional[str]] = mapped_column(String(256))
    pid: Mapped[Optional[int]] = mapped_column(Integer)
    spark_app_id: Mapped[Optional[str]] = mapped_column(String(128))
    current_stage: Mapped[Optional[str]] = mapped_column(String(128))
    error: Mapped[Optional[str]] = mapped_column(Text)
    summary: Mapped[Optional[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    duration_seconds: Mapped[Optional[float]] = mapped_column(Float)


class RunStage(Base):
    __tablename__ = "run_stages"
    __table_args__ = (UniqueConstraint("run_id", "name"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(32))  # dataset | leg | sink | metrics | notify
    seq: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32), default="PENDING")  # PENDING RUNNING COMPLETED FAILED SKIPPED
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    checkpoint_path: Mapped[Optional[str]] = mapped_column(Text)
    metrics: Mapped[Optional[dict]] = mapped_column(JSON)
    error: Mapped[Optional[str]] = mapped_column(Text)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    duration_seconds: Mapped[Optional[float]] = mapped_column(Float)


class RunEvent(Base):
    __tablename__ = "run_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    recon_id: Mapped[str] = mapped_column(String(128), index=True)
    event_type: Mapped[str] = mapped_column(String(64))
    stage: Mapped[Optional[str]] = mapped_column(String(160))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recon_id: Mapped[str] = mapped_column(String(128), index=True)
    run_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    leg: Mapped[Optional[str]] = mapped_column(String(128))
    rule: Mapped[str] = mapped_column(String(64))
    severity: Mapped[str] = mapped_column(String(16))  # INFO WARNING CRITICAL
    message: Mapped[str] = mapped_column(Text)
    value: Mapped[Optional[float]] = mapped_column(Float)
    threshold: Mapped[Optional[float]] = mapped_column(Float)
    acknowledged: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class AIReport(Base):
    __tablename__ = "ai_reports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recon_id: Mapped[str] = mapped_column(String(128), index=True)
    run_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(32))  # RUN_REPORT | INSIGHTS
    model: Mapped[Optional[str]] = mapped_column(String(128))
    content: Mapped[str] = mapped_column(Text)
    data: Mapped[Optional[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ConfigDraft(Base):
    __tablename__ = "config_drafts"
    draft_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    recon_id: Mapped[Optional[str]] = mapped_column(String(128))
    source_filename: Mapped[Optional[str]] = mapped_column(String(512))
    source_text: Mapped[Optional[str]] = mapped_column(Text)
    config_yaml: Mapped[Optional[str]] = mapped_column(Text)
    assumptions: Mapped[list] = mapped_column(JSON, default=list)
    open_questions: Mapped[list] = mapped_column(JSON, default=list)
    field_sources: Mapped[list] = mapped_column(JSON, default=list)
    validation_errors: Mapped[list] = mapped_column(JSON, default=list)
    confidence: Mapped[Optional[float]] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(32), default="PENDING_REVIEW")  # PENDING_REVIEW APPROVED REJECTED FAILED
    model: Mapped[Optional[str]] = mapped_column(String(128))
    created_by: Mapped[Optional[str]] = mapped_column(String(256))
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(256))
    review_comment: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class Schedule(Base):
    __tablename__ = "schedules"
    schedule_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    recon_id: Mapped[str] = mapped_column(ForeignKey("recons.recon_id"), index=True)
    name: Mapped[str] = mapped_column(String(256))
    cron: Mapped[str] = mapped_column(String(128))  # 5-field cron (min hour dom mon dow)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    params: Mapped[dict] = mapped_column(JSON, default=dict)  # runtime params (templated at run time)
    version: Mapped[Optional[int]] = mapped_column(Integer)  # pin a config version; null = current
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    overlap: Mapped[str] = mapped_column(String(16), default="skip")  # skip | queue
    catchup: Mapped[bool] = mapped_column(Boolean, default=False)
    skip_dates: Mapped[list] = mapped_column(JSON, default=list)  # holidays, YYYY-MM-DD (schedule tz)
    start_at: Mapped[Optional[datetime]] = mapped_column(DateTime)  # UTC
    end_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    next_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime, index=True)  # UTC, naive
    last_fired_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    last_run_id: Mapped[Optional[str]] = mapped_column(String(64))
    last_outcome: Mapped[Optional[str]] = mapped_column(String(256))  # QUEUED run / SKIPPED reason
    fire_count: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[Optional[str]] = mapped_column(String(256))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Connection(Base):
    """A saved source/target connection. Secret fields are Fernet-encrypted (RECONIX_SECRET_KEY)."""

    __tablename__ = "connections"
    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    type: Mapped[str] = mapped_column(String(32), index=True)
    description: Mapped[Optional[str]] = mapped_column(Text)
    config: Mapped[dict] = mapped_column(JSON, default=dict)  # non-secret fields
    secrets_enc: Mapped[Optional[str]] = mapped_column(Text)  # encrypted JSON of secret fields
    tags: Mapped[list] = mapped_column(JSON, default=list)
    created_by: Mapped[Optional[str]] = mapped_column(String(256))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    last_test_ok: Mapped[Optional[bool]] = mapped_column(Boolean)
    last_test_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    last_test_message: Mapped[Optional[str]] = mapped_column(Text)


_engine = None
_Session: Optional[sessionmaker] = None


def get_engine(url: Optional[str] = None):
    global _engine, _Session
    if _engine is None or url:
        url = url or get_settings().database_url
        kw: dict[str, Any] = {"pool_pre_ping": True, "future": True}
        if url.startswith("sqlite"):
            kw["connect_args"] = {"check_same_thread": False, "timeout": 30}
        else:
            kw["pool_size"] = get_settings().db_pool_size
        _engine = create_engine(url, **kw)
        if url.startswith("sqlite"):
            @event.listens_for(_engine, "connect")
            def _wal(dbapi_conn, _):  # concurrent readers + one writer
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA journal_mode=WAL")
                cur.close()
        _Session = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def init_db(url: Optional[str] = None, attempts: int = 5) -> None:
    """Idempotent and safe when several processes (API replicas, workers) start at the same time."""
    import time

    from sqlalchemy.exc import DatabaseError

    for i in range(attempts):
        try:
            Base.metadata.create_all(get_engine(url))
            return
        except DatabaseError as e:  # a concurrent process created a table between check and create
            if i == attempts - 1:
                raise
            time.sleep(0.5 * (i + 1))


def reset_engine() -> None:
    global _engine, _Session
    if _engine is not None:
        _engine.dispose()
    _engine, _Session = None, None


@contextmanager
def session_scope() -> Iterator[Session]:
    get_engine()
    assert _Session is not None
    s = _Session()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def to_dict(obj: Any) -> dict[str, Any]:
    out = {}
    for c in obj.__table__.columns:
        v = getattr(obj, c.name)
        out[c.name] = v.isoformat() + "Z" if isinstance(v, datetime) else v
    return out
