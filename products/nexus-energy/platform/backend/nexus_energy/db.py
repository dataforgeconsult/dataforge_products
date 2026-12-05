"""Database models. Every tenant-owned row carries org_id; all queries are scoped through deps.Ctx."""
from __future__ import annotations

import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator, Optional

from sqlalchemy import (JSON, Boolean, LargeBinary, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint,
                        create_engine, event, inspect)
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from .settings import get_settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON, bytes: LargeBinary}


def _ts() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


def _org() -> Mapped[str]:
    return mapped_column(String(32), ForeignKey("orgs.id", ondelete="CASCADE"), index=True, nullable=False)


# ------------------------------------------------------------------ platform
class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160), default="")
    password_hash: Mapped[Optional[str]] = mapped_column(String(255))
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    is_superadmin: Mapped[bool] = mapped_column(Boolean, default=False)
    mfa_secret: Mapped[Optional[str]] = mapped_column(String(255))       # encrypted base32 TOTP secret
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    sso_subject: Mapped[Optional[str]] = mapped_column(String(255), index=True)
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _ts()
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class Org(Base):
    __tablename__ = "orgs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    country: Mapped[str] = mapped_column(String(2), default="NG")
    segment: Mapped[str] = mapped_column(String(60), default="")       # IOC, NOC, independent, marketer, utility …
    size: Mapped[str] = mapped_column(String(30), default="")
    plan: Mapped[str] = mapped_column(String(20), default="modules")
    status: Mapped[str] = mapped_column(String(20), default="trialing")   # trialing active past_due cancelled pending_sales suspended
    trial_ends_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    modules: Mapped[list[Any]] = mapped_column(JSON, default=list)
    region: Mapped[str] = mapped_column(String(40), default="lagos")
    currency: Mapped[str] = mapped_column(String(3), default="NGN")
    onboarding: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # steps completed
    settings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)    # require_mfa, sso_enforced, retention …
    created_at: Mapped[datetime] = _ts()


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("org_id", "user_id"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20), default="viewer")    # owner admin analyst viewer field_agent
    created_at: Mapped[datetime] = _ts()


class Invite(Base):
    __tablename__ = "invites"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    email: Mapped[str] = mapped_column(String(254))
    role: Mapped[str] = mapped_column(String(20))
    token_hash: Mapped[str] = mapped_column(String(64), index=True)
    invited_by: Mapped[Optional[str]] = mapped_column(String(32))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _ts()


class EmailToken(Base):
    __tablename__ = "email_tokens"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    purpose: Mapped[str] = mapped_column(String(20))                    # verify | reset
    token_hash: Mapped[str] = mapped_column(String(64), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class ApiKey(Base):
    __tablename__ = "api_keys"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    name: Mapped[str] = mapped_column(String(120))
    prefix: Mapped[str] = mapped_column(String(16), index=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scopes: Mapped[list[Any]] = mapped_column(JSON, default=list)       # ["*"] or module ids, plus "read"/"write"
    created_by: Mapped[Optional[str]] = mapped_column(String(32))
    created_at: Mapped[datetime] = _ts()
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class Subscription(Base):
    __tablename__ = "subscriptions"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    plan: Mapped[str] = mapped_column(String(20))
    interval: Mapped[str] = mapped_column(String(10), default="month")
    currency: Mapped[str] = mapped_column(String(3))
    amount_minor: Mapped[int] = mapped_column(Integer, default=0)
    provider: Mapped[str] = mapped_column(String(20), default="manual")
    provider_ref: Mapped[Optional[str]] = mapped_column(String(200), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending active past_due cancelled
    current_period_end: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _ts()


class Invoice(Base):
    __tablename__ = "invoices"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    number: Mapped[str] = mapped_column(String(30), unique=True)
    currency: Mapped[str] = mapped_column(String(3))
    amount_minor: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="open")      # open paid void
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lines: Mapped[list[Any]] = mapped_column(JSON, default=list)
    provider_ref: Mapped[Optional[str]] = mapped_column(String(200))
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _ts()


class Lead(Base):
    __tablename__ = "leads"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    company: Mapped[str] = mapped_column(String(200))
    name: Mapped[str] = mapped_column(String(160))
    email: Mapped[str] = mapped_column(String(254))
    phone: Mapped[str] = mapped_column(String(40), default="")
    country: Mapped[str] = mapped_column(String(2), default="NG")
    plan: Mapped[str] = mapped_column(String(20), default="enterprise")
    modules: Mapped[list[Any]] = mapped_column(JSON, default=list)
    message: Mapped[str] = mapped_column(Text, default="")
    org_id: Mapped[Optional[str]] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(20), default="new")       # new contacted won lost
    created_at: Mapped[datetime] = _ts()


class UsageCounter(Base):
    __tablename__ = "usage_counters"
    __table_args__ = (UniqueConstraint("org_id", "metric", "period"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    metric: Mapped[str] = mapped_column(String(60))
    period: Mapped[str] = mapped_column(String(7))                      # YYYY-MM
    count: Mapped[int] = mapped_column(Integer, default=0)


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_org_at", "org_id", "at"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    actor: Mapped[str] = mapped_column(String(254), default="system")   # email, api-key:<prefix>, system
    action: Mapped[str] = mapped_column(String(80))
    target: Mapped[str] = mapped_column(String(200), default="")
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    ip: Mapped[str] = mapped_column(String(64), default="")
    prev_hash: Mapped[str] = mapped_column(String(64), default="")      # tamper-evident chain per org
    hash: Mapped[str] = mapped_column(String(64), default="")
    at: Mapped[datetime] = _ts()


class Job(Base):
    """Background jobs (model training, batch resolution, index computation, ledger anchoring)."""
    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    kind: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(20), default="queued")    # queued running succeeded failed
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[Optional[str]] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(254), default="system")
    created_at: Mapped[datetime] = _ts()
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class ModelArtifact(Base):
    __tablename__ = "model_artifacts"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    kind: Mapped[str] = mapped_column(String(40))                       # avm | rentrisk | maintenance
    version: Mapped[int] = mapped_column(Integer)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    blob: Mapped[bytes] = mapped_column()                                # joblib bytes
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _ts()


# ================================================================== shared
class Facility(Base):
    """A field, flow station, terminal, depot, plant or distribution network. Plans limit how many an organisation has."""
    __tablename__ = "facilities"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    code: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(30), default="field")            # field flow_station terminal depot plant network
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)
    radius_m: Mapped[float] = mapped_column(Float, default=500)               # geofence (depots)
    oil_bpd_class: Mapped[Optional[float]] = mapped_column(Float)             # production class used for flare penalty rates
    created_at: Mapped[datetime] = _ts()


class Device(Base):
    """Anything that posts data: a SCADA/OPC UA gateway, a DAS interrogator, a tanker tracker, a meter head-end."""
    __tablename__ = "devices"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    code: Mapped[str] = mapped_column(String(60))
    kind: Mapped[str] = mapped_column(String(30))                             # scada das tracker meter_headend
    facility_id: Mapped[Optional[str]] = mapped_column(String(32))
    key_hash: Mapped[str] = mapped_column(String(64), default="")
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    messages: Mapped[int] = mapped_column(Integer, default=0)


class LedgerEntry(Base):
    """Tamper-evident, signed ledger: each entry hashes the previous one and is signed with the organisation's Ed25519 key."""
    __tablename__ = "ledger_entries"
    __table_args__ = (UniqueConstraint("org_id", "seq"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    seq: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(40))                             # trip.loaded trip.settled trip.disputed credit.retired …
    ref: Mapped[str] = mapped_column(String(80), default="")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))
    signature: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = _ts()


class Agent(Base):
    """A field inspector (Revenue-Shield). Linked to a user with the inspector role by email."""
    __tablename__ = "agents"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    code: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(160))
    phone: Mapped[str] = mapped_column(String(40), default="")
    email: Mapped[str] = mapped_column(String(254), default="", index=True)
    zone: Mapped[str] = mapped_column(String(80), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _ts()


class SyncDoc(Base):
    __tablename__ = "sync_docs"
    __table_args__ = (UniqueConstraint("org_id", "collection", "doc_id"), Index("ix_sync_org_hlc", "org_id", "max_hlc"))
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    collection: Mapped[str] = mapped_column(String(60))
    doc_id: Mapped[str] = mapped_column(String(80))
    owner: Mapped[str] = mapped_column(String(32), default="", index=True)
    fields: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    deleted_hlc: Mapped[str] = mapped_column(String(60), default="")
    max_hlc: Mapped[str] = mapped_column(String(60), default="")
    updated_at: Mapped[datetime] = _ts()


class SyncDevice(Base):
    __tablename__ = "sync_devices"
    __table_args__ = (UniqueConstraint("org_id", "device_id"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    device_id: Mapped[str] = mapped_column(String(80))
    agent_id: Mapped[str] = mapped_column(String(32), default="")
    user_email: Mapped[str] = mapped_column(String(254), default="")
    last_push_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_pull_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    pushed_ops: Mapped[int] = mapped_column(Integer, default=0)
    conflicts_resolved: Mapped[int] = mapped_column(Integer, default=0)


# ================================================================== Optimus-PROD
class Asset(Base):
    __tablename__ = "assets"
    __table_args__ = (UniqueConstraint("org_id", "tag"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    facility_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    tag: Mapped[str] = mapped_column(String(40))                              # P-101A, K-201, ESP-OB12
    name: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(30))                             # pump compressor turbine esp generator
    criticality: Mapped[int] = mapped_column(Integer, default=2)              # 1 high .. 3 low
    limits: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)        # {sensor: {"alarm": x, "trip": y}}
    parts: Mapped[list[Any]] = mapped_column(JSON, default=list)              # [{"part","qty","lead_days"}]
    health: Mapped[Optional[float]] = mapped_column(Float)                   # 0-100
    failure_prob: Mapped[Optional[float]] = mapped_column(Float)             # next 7 days
    rul_days: Mapped[Optional[float]] = mapped_column(Float)
    drivers: Mapped[list[Any]] = mapped_column(JSON, default=list)
    scored_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), default="running")       # running standby down


class Reading(Base):
    __tablename__ = "readings"
    __table_args__ = (Index("ix_reading_asset_sensor_ts", "org_id", "asset_id", "sensor", "ts"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    asset_id: Mapped[str] = mapped_column(String(32))
    sensor: Mapped[str] = mapped_column(String(40))                           # vibration_mm_s temperature_c pressure_bar current_a flow_m3h
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    value: Mapped[float] = mapped_column(Float)


class AssetEvent(Base):
    """Failures, trips and maintenance: the labels the failure model learns from."""
    __tablename__ = "asset_events"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    asset_id: Mapped[str] = mapped_column(String(32), index=True)
    kind: Mapped[str] = mapped_column(String(20))                             # failure trip maintenance
    at: Mapped[datetime] = _ts()
    mode: Mapped[str] = mapped_column(String(80), default="")                 # bearing wear, seal leak, …
    note: Mapped[str] = mapped_column(Text, default="")


class WorkOrder(Base):
    __tablename__ = "work_orders"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    code: Mapped[str] = mapped_column(String(20))
    asset_id: Mapped[str] = mapped_column(String(32), index=True)
    title: Mapped[str] = mapped_column(String(300))
    priority: Mapped[str] = mapped_column(String(10), default="P2")           # P1 P2 P3
    status: Mapped[str] = mapped_column(String(20), default="open")          # open scheduled done cancelled
    source: Mapped[str] = mapped_column(String(20), default="predictive")
    due_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    parts: Mapped[list[Any]] = mapped_column(JSON, default=list)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = _ts()
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    note: Mapped[str] = mapped_column(Text, default="")


class Well(Base):
    __tablename__ = "wells"
    __table_args__ = (UniqueConstraint("org_id", "name"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    facility_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    name: Mapped[str] = mapped_column(String(60))
    kind: Mapped[str] = mapped_column(String(20), default="oil")             # oil gas injector
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)
    x_km: Mapped[Optional[float]] = mapped_column(Float)                      # position on the field grid
    y_km: Mapped[Optional[float]] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), default="producing")
    porosity: Mapped[Optional[float]] = mapped_column(Float)                 # pay-zone averages from logs
    sw: Mapped[Optional[float]] = mapped_column(Float)
    net_pay_m: Mapped[Optional[float]] = mapped_column(Float)
    perm_md: Mapped[Optional[float]] = mapped_column(Float)


class ProductionDaily(Base):
    __tablename__ = "production_daily"
    __table_args__ = (UniqueConstraint("org_id", "well_id", "day"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    well_id: Mapped[str] = mapped_column(String(32), index=True)
    day: Mapped[str] = mapped_column(String(10))
    oil_bbl: Mapped[float] = mapped_column(Float, default=0)
    gas_mscf: Mapped[float] = mapped_column(Float, default=0)
    water_bbl: Mapped[float] = mapped_column(Float, default=0)
    hours_on: Mapped[float] = mapped_column(Float, default=24)
    potential_bbl: Mapped[Optional[float]] = mapped_column(Float)            # from the last well test
    downtime_cause: Mapped[str] = mapped_column(String(60), default="")


# ================================================================== Sentinel-PIPE
class Pipeline(Base):
    __tablename__ = "pipelines"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(160))
    product: Mapped[str] = mapped_column(String(20), default="crude")
    diameter_in: Mapped[float] = mapped_column(Float, default=24)
    length_km: Mapped[float] = mapped_column(Float, default=0)
    route: Mapped[list[Any]] = mapped_column(JSON, default=list)              # [[lat, lon], ...]
    mop_bar: Mapped[float] = mapped_column(Float, default=70)
    nominal_wall_mm: Mapped[float] = mapped_column(Float, default=12.7)
    min_wall_mm: Mapped[float] = mapped_column(Float, default=7.0)


class PipeStation(Base):
    __tablename__ = "pipe_stations"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    pipeline_id: Mapped[str] = mapped_column(String(32), index=True)
    code: Mapped[str] = mapped_column(String(30))
    km: Mapped[float] = mapped_column(Float)
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)


class FlowReading(Base):
    __tablename__ = "flow_readings"
    __table_args__ = (Index("ix_flow_station_ts", "org_id", "station_id", "ts"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    station_id: Mapped[str] = mapped_column(String(32))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    pressure_bar: Mapped[float] = mapped_column(Float)
    flow_m3h: Mapped[float] = mapped_column(Float)


class DasEvent(Base):
    __tablename__ = "das_events"
    __table_args__ = (Index("ix_das_pipe_ts", "org_id", "pipeline_id", "ts"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    pipeline_id: Mapped[str] = mapped_column(String(32))
    km: Mapped[float] = mapped_column(Float)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    duration_s: Mapped[float] = mapped_column(Float)
    energy_db: Mapped[float] = mapped_column(Float)
    dominant_hz: Mapped[float] = mapped_column(Float)
    cls: Mapped[str] = mapped_column(String(20), default="")                  # tapping digging vehicle footsteps background
    confidence: Mapped[float] = mapped_column(Float, default=0)


class PipeEvent(Base):
    """An incident on a pipeline: a leak, third-party interference, a pressure excursion or a corrosion forecast."""
    __tablename__ = "pipe_events"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    pipeline_id: Mapped[str] = mapped_column(String(32), index=True)
    kind: Mapped[str] = mapped_column(String(20))                             # leak interference pressure corrosion
    title: Mapped[str] = mapped_column(String(300))
    km: Mapped[Optional[float]] = mapped_column(Float)
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)
    started_at: Mapped[datetime] = _ts()
    detected_at: Mapped[datetime] = _ts()
    confidence: Mapped[float] = mapped_column(Float, default=0)
    severity: Mapped[int] = mapped_column(Integer, default=50)
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="open")          # open dispatched confirmed false_alarm resolved
    note: Mapped[str] = mapped_column(Text, default="")
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class IliReading(Base):
    """Inline inspection (intelligent pig) wall-thickness readings."""
    __tablename__ = "ili_readings"
    __table_args__ = (Index("ix_ili_pipe_km", "org_id", "pipeline_id", "km"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    pipeline_id: Mapped[str] = mapped_column(String(32))
    run_date: Mapped[str] = mapped_column(String(10))
    km: Mapped[float] = mapped_column(Float)
    wall_mm: Mapped[float] = mapped_column(Float)


# ================================================================== Fuel-Chain
class Tanker(Base):
    __tablename__ = "tankers"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    code: Mapped[str] = mapped_column(String(20))
    plate: Mapped[str] = mapped_column(String(20), default="")
    carrier: Mapped[str] = mapped_column(String(120), default="")
    capacity_l: Mapped[float] = mapped_column(Float, default=33000)
    last_lat: Mapped[Optional[float]] = mapped_column(Float)
    last_lon: Mapped[Optional[float]] = mapped_column(Float)
    last_ping_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class FuelStation(Base):
    __tablename__ = "fuel_stations"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(160))
    city: Mapped[str] = mapped_column(String(80), default="")
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    radius_m: Mapped[float] = mapped_column(Float, default=250)


class Trip(Base):
    __tablename__ = "trips"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    code: Mapped[str] = mapped_column(String(20))
    tanker_id: Mapped[str] = mapped_column(String(32), index=True)
    depot_id: Mapped[str] = mapped_column(String(32))
    station_id: Mapped[str] = mapped_column(String(32))
    product: Mapped[str] = mapped_column(String(10), default="PMS")          # PMS AGO DPK
    loaded_l: Mapped[float] = mapped_column(Float)
    loaded_at: Mapped[datetime] = _ts()
    planned_km: Mapped[float] = mapped_column(Float, default=0)
    planned_route: Mapped[list[Any]] = mapped_column(JSON, default=list)
    eta_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    delivered_l: Mapped[Optional[float]] = mapped_column(Float)
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), default="in_transit")    # in_transit arrived settled disputed cancelled
    flags: Mapped[list[Any]] = mapped_column(JSON, default=list)
    settlement: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    km_driven: Mapped[float] = mapped_column(Float, default=0)


class GpsPing(Base):
    __tablename__ = "gps_pings"
    __table_args__ = (Index("ix_ping_trip_ts", "org_id", "trip_id", "ts"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    tanker_id: Mapped[str] = mapped_column(String(32))
    trip_id: Mapped[Optional[str]] = mapped_column(String(32))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    speed_kmh: Mapped[float] = mapped_column(Float, default=0)
    valve_open: Mapped[bool] = mapped_column(Boolean, default=False)


# ================================================================== Reservoir AI
class RDataset(Base):
    """The data catalogue: every file loaded, its type, well and summary."""
    __tablename__ = "r_datasets"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    kind: Mapped[str] = mapped_column(String(40))                             # well_log production seismic_attribute core pvt well_header
    name: Mapped[str] = mapped_column(String(200))
    well_id: Mapped[Optional[str]] = mapped_column(String(32))
    rows: Mapped[int] = mapped_column(Integer, default=0)
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    uploaded_by: Mapped[str] = mapped_column(String(254), default="")
    uploaded_at: Mapped[datetime] = _ts()


class SeismicCell(Base):
    __tablename__ = "seismic_cells"
    __table_args__ = (Index("ix_seis_org", "org_id", "field_id"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    field_id: Mapped[str] = mapped_column(String(32))
    x_km: Mapped[float] = mapped_column(Float)
    y_km: Mapped[float] = mapped_column(Float)
    amplitude: Mapped[float] = mapped_column(Float)                           # normalised attribute, e.g. RMS amplitude


# ================================================================== Flare-Guard
class FlareStack(Base):
    __tablename__ = "flare_stacks"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    facility_id: Mapped[str] = mapped_column(String(32), index=True)
    code: Mapped[str] = mapped_column(String(30))
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)


class FlareDaily(Base):
    __tablename__ = "flare_daily"
    __table_args__ = (UniqueConstraint("org_id", "stack_id", "day"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    stack_id: Mapped[str] = mapped_column(String(32))
    day: Mapped[str] = mapped_column(String(10))
    flared_mscf: Mapped[float] = mapped_column(Float, default=0)             # metered
    gas_produced_mscf: Mapped[float] = mapped_column(Float, default=0)
    oil_bbl: Mapped[float] = mapped_column(Float, default=0)


class SatDetection(Base):
    """Night-time satellite flare detections (VIIRS Nightfire-style): location and radiant heat."""
    __tablename__ = "sat_detections"
    __table_args__ = (Index("ix_sat_org_day", "org_id", "day"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    day: Mapped[str] = mapped_column(String(10))
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    radiant_heat_mw: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(40), default="VIIRS")
    stack_id: Mapped[Optional[str]] = mapped_column(String(32))
    est_mscf: Mapped[Optional[float]] = mapped_column(Float)


class CarbonProject(Base):
    __tablename__ = "carbon_projects"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    name: Mapped[str] = mapped_column(String(200))
    facility_id: Mapped[str] = mapped_column(String(32))
    methodology: Mapped[str] = mapped_column(String(120), default="")
    registry_name: Mapped[str] = mapped_column("registry", String(80), default="")
    baseline_mscf_day: Mapped[float] = mapped_column(Float, default=0)
    start_day: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(20), default="operating")


class CarbonCredit(Base):
    __tablename__ = "carbon_credits"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    project_id: Mapped[str] = mapped_column(String(32), index=True)
    vintage: Mapped[str] = mapped_column(String(7))                           # YYYY-MM
    tco2e: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), default="estimated")     # estimated verified issued sold retired
    serial: Mapped[str] = mapped_column(String(120), default="")
    price_usd: Mapped[Optional[float]] = mapped_column(Float)
    buyer: Mapped[str] = mapped_column(String(160), default="")
    updated_at: Mapped[datetime] = _ts()


class FlareReport(Base):
    __tablename__ = "flare_reports"
    __table_args__ = (UniqueConstraint("org_id", "facility_id", "period"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    facility_id: Mapped[str] = mapped_column(String(32))
    period: Mapped[str] = mapped_column(String(7))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    generated_at: Mapped[datetime] = _ts()
    generated_by: Mapped[str] = mapped_column(String(254), default="")
    status: Mapped[str] = mapped_column(String(20), default="draft")         # draft approved submitted


# ================================================================== Revenue-Shield
class Transformer(Base):
    __tablename__ = "transformers"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    code: Mapped[str] = mapped_column(String(30))
    zone: Mapped[str] = mapped_column(String(80), default="")
    feeder: Mapped[str] = mapped_column(String(80), default="")
    capacity_kva: Mapped[float] = mapped_column(Float, default=500)
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)


class Meter(Base):
    __tablename__ = "meters"
    __table_args__ = (UniqueConstraint("org_id", "meter_no"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    meter_no: Mapped[str] = mapped_column(String(30))
    customer: Mapped[str] = mapped_column(String(160), default="")
    tariff: Mapped[str] = mapped_column(String(20), default="A-R")           # service band A-E, then R residential / C commercial / D industrial
    zone: Mapped[str] = mapped_column(String(80), default="")
    transformer_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)
    payment: Mapped[str] = mapped_column(String(10), default="postpaid")     # prepaid postpaid
    tariff_changed_on: Mapped[Optional[str]] = mapped_column(String(10))
    theft_score: Mapped[Optional[float]] = mapped_column(Float)
    risk_score: Mapped[Optional[float]] = mapped_column(Float)
    factors: Mapped[list[Any]] = mapped_column(JSON, default=list)
    scored_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class MeterDay(Base):
    """Five-minute interval reads are aggregated per meter per day on ingest: 288 reads become one row with the shape kept."""
    __tablename__ = "meter_days"
    __table_args__ = (UniqueConstraint("org_id", "meter_id", "day"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    meter_id: Mapped[str] = mapped_column(String(32))
    day: Mapped[str] = mapped_column(String(10))
    kwh: Mapped[float] = mapped_column(Float, default=0)
    night_kwh: Mapped[float] = mapped_column(Float, default=0)                # 00:00-05:00 local
    max_kw: Mapped[float] = mapped_column(Float, default=0)
    intervals: Mapped[int] = mapped_column(Integer, default=0)
    zero_intervals: Mapped[int] = mapped_column(Integer, default=0)
    neutral_mismatch: Mapped[int] = mapped_column(Integer, default=0)         # intervals where phase and neutral current disagree
    hourly: Mapped[list[Any]] = mapped_column(JSON, default=list)             # 24 hourly kWh (local time)


class TransformerDay(Base):
    __tablename__ = "transformer_days"
    __table_args__ = (UniqueConstraint("org_id", "transformer_id", "day"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    transformer_id: Mapped[str] = mapped_column(String(32))
    day: Mapped[str] = mapped_column(String(10))
    kwh_out: Mapped[float] = mapped_column(Float)


class TamperEvent(Base):
    __tablename__ = "tamper_events"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    meter_id: Mapped[str] = mapped_column(String(32), index=True)
    ts: Mapped[datetime] = _ts()
    kind: Mapped[str] = mapped_column(String(30))                             # cover_open magnet reverse_energy neutral_missing power_off


class Bill(Base):
    __tablename__ = "bills"
    __table_args__ = (UniqueConstraint("org_id", "meter_id", "period"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    meter_id: Mapped[str] = mapped_column(String(32))
    period: Mapped[str] = mapped_column(String(7))
    kwh: Mapped[float] = mapped_column(Float)
    amount_minor: Mapped[int] = mapped_column(Integer)
    paid_minor: Mapped[int] = mapped_column(Integer, default=0)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class Inspection(Base):
    __tablename__ = "inspections"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    code: Mapped[str] = mapped_column(String(20))
    meter_id: Mapped[str] = mapped_column(String(32), index=True)
    reason: Mapped[str] = mapped_column(String(300), default="")
    expected_recovery_minor: Mapped[int] = mapped_column(Integer, default=0)
    priority: Mapped[float] = mapped_column(Float, default=0)
    status: Mapped[str] = mapped_column(String(20), default="queued")        # queued assigned done cancelled
    agent_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    result: Mapped[str] = mapped_column(String(20), default="")              # theft_confirmed no_issue faulty_meter no_access
    findings: Mapped[str] = mapped_column(Text, default="")
    recovered_minor: Mapped[int] = mapped_column(Integer, default=0)
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)
    photo_hash: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = _ts()
    done_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


# ------------------------------------------------------------------ engine/session
_engine = None
_Session = None


def engine():
    global _engine, _Session
    if _engine is None:
        s = get_settings()
        kw: dict[str, Any] = {"pool_pre_ping": True}
        if s.is_sqlite:
            kw["connect_args"] = {"check_same_thread": False, "timeout": 30}
        else:
            kw.update(pool_size=s.db_pool_size, max_overflow=s.db_pool_size)
        _engine = create_engine(s.database_url, **kw)
        if s.is_sqlite:
            @event.listens_for(_engine, "connect")
            def _pragma(conn, _):
                cur = conn.cursor()
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA foreign_keys=ON")
                cur.close()
        _Session = sessionmaker(_engine, expire_on_commit=False)
    return _engine


def reset_engine():
    global _engine, _Session
    if _engine is not None:
        _engine.dispose()
    _engine = _Session = None


def init_db(retries: int = 5):
    for i in range(retries):
        try:
            Base.metadata.create_all(engine())
            return
        except OperationalError:
            if i == retries - 1:
                raise
            time.sleep(1 + i)


@contextmanager
def session_scope() -> Iterator[Session]:
    engine()
    s = _Session()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def to_dict(obj, exclude: tuple[str, ...] = ()) -> dict[str, Any]:
    out = {}
    for c in inspect(obj).mapper.column_attrs:
        if c.key in exclude:
            continue
        v = getattr(obj, c.key)
        if isinstance(v, datetime):
            if v.tzinfo is None:
                v = v.replace(tzinfo=timezone.utc)
            v = v.isoformat()
        elif isinstance(v, bytes):
            continue
        out[c.key] = v
    return out


def aware(d: Optional[datetime]) -> Optional[datetime]:
    if d is not None and d.tzinfo is None:
        return d.replace(tzinfo=timezone.utc)
    return d
