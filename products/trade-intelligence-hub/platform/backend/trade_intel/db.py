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
    segment: Mapped[str] = mapped_column(String(60), default="")       # manufacturer, distributor, retailer …
    size: Mapped[str] = mapped_column(String(30), default="")
    plan: Mapped[str] = mapped_column(String(20), default="starter")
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


# ================================================================== shared master data
class Region(Base):
    """Sales territory / market area. Agents, stores and retailers belong to one."""
    __tablename__ = "regions"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(120))
    country: Mapped[str] = mapped_column(String(2), default="NG")
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)
    radius_km: Mapped[float] = mapped_column(Float, default=60)


class Product(Base):
    """Product master. global_sku is the harmonised code the data mesh maps every brand's local SKUs onto."""
    __tablename__ = "products"
    __table_args__ = (UniqueConstraint("org_id", "sku"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    sku: Mapped[str] = mapped_column(String(60))
    name: Mapped[str] = mapped_column(String(200))
    brand: Mapped[str] = mapped_column(String(120), default="")
    category: Mapped[str] = mapped_column(String(80), default="")
    pack: Mapped[str] = mapped_column(String(60), default="")
    price_minor: Mapped[int] = mapped_column(Integer, default=0)       # list price per unit
    cost_minor: Mapped[int] = mapped_column(Integer, default=0)
    weight_kg: Mapped[float] = mapped_column(Float, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Agent(Base):
    __tablename__ = "agents"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    code: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(160))
    phone: Mapped[str] = mapped_column(String(40), default="")
    email: Mapped[str] = mapped_column(String(254), default="", index=True)   # links to a user with the agent role
    region_id: Mapped[Optional[str]] = mapped_column(String(32))
    wallets: Mapped[list[Any]] = mapped_column(JSON, default=list)            # [{"provider":"paga","account":"..."}] for cash matching
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_lat: Mapped[Optional[float]] = mapped_column(Float)
    last_lon: Mapped[Optional[float]] = mapped_column(Float)
    created_at: Mapped[datetime] = _ts()


class Store(Base):
    """A modern-trade store (POS + shelf cameras) used by promotions and stockout prediction."""
    __tablename__ = "stores"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    code: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(160))
    region_id: Mapped[Optional[str]] = mapped_column(String(32))
    channel: Mapped[str] = mapped_column(String(30), default="modern_trade")
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)
    alert_contact: Mapped[str] = mapped_column(String(200), default="")


# ================================================================== F1 field pipeline
class SyncDoc(Base):
    __tablename__ = "sync_docs"
    __table_args__ = (UniqueConstraint("org_id", "collection", "doc_id"), Index("ix_sync_org_hlc", "org_id", "max_hlc"))
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    collection: Mapped[str] = mapped_column(String(60))
    doc_id: Mapped[str] = mapped_column(String(80))
    owner: Mapped[str] = mapped_column(String(32), default="", index=True)     # agent id; agents only pull their own docs
    fields: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)          # {field: {"v":..., "hlc":"..."}}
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


class Capture(Base):
    """A completed field record (visit, order, stock count) projected from the sync documents."""
    __tablename__ = "captures"
    __table_args__ = (UniqueConstraint("org_id", "client_id"), Index("ix_capture_agent_time", "org_id", "agent_id", "captured_at"))
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    client_id: Mapped[str] = mapped_column(String(80))                          # the device's document id (idempotent)
    agent_id: Mapped[str] = mapped_column(String(32), index=True)
    device_id: Mapped[str] = mapped_column(String(80), default="")
    kind: Mapped[str] = mapped_column(String(20), default="order")              # visit | order | stock
    retailer_name: Mapped[str] = mapped_column(String(200), default="")
    retailer_phone: Mapped[str] = mapped_column(String(40), default="")
    retailer_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)
    accuracy_m: Mapped[Optional[float]] = mapped_column(Float)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))       # device clock
    received_at: Mapped[datetime] = _ts()                                        # server clock at first sync
    lines: Mapped[list[Any]] = mapped_column(JSON, default=list)                # [{"sku","qty","price_minor"}]
    total_minor: Mapped[int] = mapped_column(Integer, default=0)
    photo_hash: Mapped[str] = mapped_column(String(64), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    flags: Mapped[list[Any]] = mapped_column(JSON, default=list)                # [{"code","detail","weight"}]
    risk: Mapped[float] = mapped_column(Float, default=0)                       # 0-100
    status: Mapped[str] = mapped_column(String(20), default="ok")               # ok flagged cleared rejected
    reviewed_by: Mapped[str] = mapped_column(String(254), default="")


# ================================================================== F2 retailer identity
class RetailerRecord(Base):
    """One sighting of an outlet from any source, before resolution."""
    __tablename__ = "retailer_records"
    __table_args__ = (UniqueConstraint("org_id", "source", "source_ref"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    source: Mapped[str] = mapped_column(String(30))                              # agent | distributor | import
    source_ref: Mapped[str] = mapped_column(String(120))
    name: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str] = mapped_column(String(40), default="")
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)
    geohash: Mapped[str] = mapped_column(String(12), default="", index=True)
    area: Mapped[str] = mapped_column(String(120), default="")
    outlet_type: Mapped[str] = mapped_column(String(40), default="")           # kiosk table shop supermarket wholesaler
    retailer_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    match_score: Mapped[Optional[float]] = mapped_column(Float)
    seen_at: Mapped[datetime] = _ts()


class Retailer(Base):
    """The persistent retailer identity (golden record)."""
    __tablename__ = "retailers"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    code: Mapped[str] = mapped_column(String(20))                                # R-7K2QF9: printed on stickers, quoted for credit
    name: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str] = mapped_column(String(40), default="")
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)
    geohash: Mapped[str] = mapped_column(String(12), default="")
    area: Mapped[str] = mapped_column(String(120), default="")
    region_id: Mapped[Optional[str]] = mapped_column(String(32))
    outlet_type: Mapped[str] = mapped_column(String(40), default="")
    sources: Mapped[int] = mapped_column(Integer, default=1)
    visits: Mapped[int] = mapped_column(Integer, default=0)
    trust: Mapped[float] = mapped_column(Float, default=0)                       # 0-100
    trust_factors: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="active")           # active merged closed
    merged_into: Mapped[Optional[str]] = mapped_column(String(32))
    first_seen: Mapped[datetime] = _ts()
    last_seen: Mapped[datetime] = _ts()


class MatchReview(Base):
    """Pairs the resolver was unsure about, for a data steward."""
    __tablename__ = "match_reviews"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    record_id: Mapped[str] = mapped_column(String(32))
    retailer_id: Mapped[str] = mapped_column(String(32))
    score: Mapped[float] = mapped_column(Float)
    reasons: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="pending")          # pending merged separate
    decided_by: Mapped[str] = mapped_column(String(254), default="")
    created_at: Mapped[datetime] = _ts()


# ================================================================== F3 counterfeit watch
class BatchRegistry(Base):
    """A sealed release of batch codes: the Merkle root is fixed when sealed, so codes can't be added later unnoticed."""
    __tablename__ = "batch_registries"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    name: Mapped[str] = mapped_column(String(160))
    plant: Mapped[str] = mapped_column(String(120), default="")
    count: Mapped[int] = mapped_column(Integer, default=0)
    merkle_root: Mapped[str] = mapped_column(String(64), default="")
    sealed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    sealed_by: Mapped[str] = mapped_column(String(254), default="")


class Batch(Base):
    __tablename__ = "batches"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    registry_id: Mapped[str] = mapped_column(String(32), index=True)
    code: Mapped[str] = mapped_column(String(60))
    sku: Mapped[str] = mapped_column(String(60), default="")
    produced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    units: Mapped[int] = mapped_column(Integer, default=0)
    leaf_index: Mapped[int] = mapped_column(Integer, default=0)
    leaf_hash: Mapped[str] = mapped_column(String(64), default="")
    destination_region_id: Mapped[Optional[str]] = mapped_column(String(32))


class Scan(Base):
    __tablename__ = "scans"
    __table_args__ = (Index("ix_scan_code_time", "org_id", "code", "scanned_at"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    code: Mapped[str] = mapped_column(String(60))
    source: Mapped[str] = mapped_column(String(20), default="agent")           # agent retailer consumer distributor
    agent_id: Mapped[Optional[str]] = mapped_column(String(32))
    place: Mapped[str] = mapped_column(String(160), default="")
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)
    scanned_at: Mapped[datetime] = _ts()
    received_at: Mapped[datetime] = _ts()
    verdict: Mapped[str] = mapped_column(String(20), default="genuine")        # genuine unknown expired conflict over_scanned diverted


class CounterfeitAlert(Base):
    __tablename__ = "counterfeit_alerts"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    kind: Mapped[str] = mapped_column(String(30))                              # geo_conflict unknown_code expired over_scanned diverted
    code: Mapped[str] = mapped_column(String(60))
    sku: Mapped[str] = mapped_column(String(60), default="")
    title: Mapped[str] = mapped_column(String(300))
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    scan_ids: Mapped[list[Any]] = mapped_column(JSON, default=list)
    severity: Mapped[int] = mapped_column(Integer, default=50)
    detected_at: Mapped[datetime] = _ts()
    detection_seconds: Mapped[float] = mapped_column(Float, default=0)         # from the triggering scan to the alert
    assigned_agent_id: Mapped[Optional[str]] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(20), default="open")            # open dispatched confirmed_fake false_alarm
    note: Mapped[str] = mapped_column(Text, default="")
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


# ================================================================== F4 cash reconciliation
class CashDeclaration(Base):
    __tablename__ = "cash_declarations"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    agent_id: Mapped[str] = mapped_column(String(32), index=True)
    amount_minor: Mapped[int] = mapped_column(Integer)
    declared_at: Mapped[datetime] = _ts()
    channel: Mapped[str] = mapped_column(String(20), default="paga")           # paga opay bank cash_pickup
    reference: Mapped[str] = mapped_column(String(80), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="unmatched")       # unmatched matched variance missing duplicate resolved
    match_id: Mapped[Optional[str]] = mapped_column(String(32))


class MoneyEvent(Base):
    __tablename__ = "money_events"
    __table_args__ = (UniqueConstraint("org_id", "provider", "provider_ref"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    provider: Mapped[str] = mapped_column(String(20))                          # paga opay bank manual
    provider_ref: Mapped[str] = mapped_column(String(120))
    account: Mapped[str] = mapped_column(String(80), default="")               # payer wallet / account
    agent_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    amount_minor: Mapped[int] = mapped_column(Integer)
    received_at: Mapped[datetime] = _ts()
    narration: Mapped[str] = mapped_column(String(300), default="")
    raw: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="unmatched")       # unmatched matched unassigned
    match_id: Mapped[Optional[str]] = mapped_column(String(32))


class CashMatch(Base):
    __tablename__ = "cash_matches"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    agent_id: Mapped[str] = mapped_column(String(32), index=True)
    declaration_id: Mapped[Optional[str]] = mapped_column(String(32))
    event_ids: Mapped[list[Any]] = mapped_column(JSON, default=list)
    declared_minor: Mapped[int] = mapped_column(Integer, default=0)
    received_minor: Mapped[int] = mapped_column(Integer, default=0)
    variance_minor: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20))                            # matched variance missing_settlement unexpected_receipt duplicate_ref
    method: Mapped[str] = mapped_column(String(30), default="")                # reference exact_amount tolerance split
    reason: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = _ts()
    resolution: Mapped[str] = mapped_column(String(20), default="")            # "" accepted written_off recovered
    resolved_by: Mapped[str] = mapped_column(String(254), default="")
    note: Mapped[str] = mapped_column(Text, default="")


# ================================================================== F5 data mesh
class MeshDomain(Base):
    __tablename__ = "mesh_domains"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    name: Mapped[str] = mapped_column(String(120))
    brand: Mapped[str] = mapped_column(String(120), default="")
    owner: Mapped[str] = mapped_column(String(160), default="")
    source_system: Mapped[str] = mapped_column(String(60), default="CSV")     # SAP S/4HANA, Oracle EBS, Dynamics, Sage, CSV
    currency: Mapped[str] = mapped_column(String(3), default="NGN")
    description: Mapped[str] = mapped_column(Text, default="")


class DataProduct(Base):
    __tablename__ = "data_products"
    __table_args__ = (UniqueConstraint("org_id", "slug"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    domain_id: Mapped[str] = mapped_column(String(32), index=True)
    slug: Mapped[str] = mapped_column(String(80))
    title: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(20), default="sales")            # sales inventory
    freshness_sla_hours: Mapped[int] = mapped_column(Integer, default=24)
    certified: Mapped[bool] = mapped_column(Boolean, default=False)
    certified_by: Mapped[str] = mapped_column(String(254), default="")
    certified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    rows: Mapped[int] = mapped_column(Integer, default=0)
    last_loaded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    quality: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)        # completeness, unmapped_skus, rejected_rows
    lineage: Mapped[list[Any]] = mapped_column(JSON, default=list)


class SkuMap(Base):
    __tablename__ = "sku_maps"
    __table_args__ = (UniqueConstraint("org_id", "brand", "sku_local"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    brand: Mapped[str] = mapped_column(String(120))
    sku_local: Mapped[str] = mapped_column(String(80))
    name_local: Mapped[str] = mapped_column(String(200), default="")
    sku_global: Mapped[str] = mapped_column(String(60), default="")
    confidence: Mapped[float] = mapped_column(Float, default=0)
    method: Mapped[str] = mapped_column(String(20), default="auto")           # auto manual unmapped


class MeshFact(Base):
    """Harmonised facts every data product loads into: one row per period x local SKU x region (x warehouse)."""
    __tablename__ = "mesh_facts"
    __table_args__ = (Index("ix_mesh_org_period", "org_id", "period"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    product_id: Mapped[str] = mapped_column(String(32), index=True)
    period: Mapped[str] = mapped_column(String(10))                            # YYYY-MM-DD
    brand: Mapped[str] = mapped_column(String(120))
    market: Mapped[str] = mapped_column(String(60), default="")               # country / region label
    sku_local: Mapped[str] = mapped_column(String(80))
    warehouse: Mapped[str] = mapped_column(String(80), default="")
    revenue: Mapped[float] = mapped_column(Float, default=0)                    # in reporting currency (converted at load)
    cost: Mapped[float] = mapped_column(Float, default=0)
    units: Mapped[float] = mapped_column(Float, default=0)
    stock_units: Mapped[Optional[float]] = mapped_column(Float)
    daily_demand: Mapped[Optional[float]] = mapped_column(Float)


class FxRate(Base):
    __tablename__ = "fx_rates"
    __table_args__ = (UniqueConstraint("org_id", "currency"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    currency: Mapped[str] = mapped_column(String(3))
    to_base: Mapped[float] = mapped_column(Float)                              # 1 unit of currency = to_base units of reporting currency
    as_of: Mapped[datetime] = _ts()


# ================================================================== F6 promotions
class SalesDaily(Base):
    """Feature-store source: daily sell-out per store and SKU with price, competitor price and weather."""
    __tablename__ = "sales_daily"
    __table_args__ = (UniqueConstraint("org_id", "store_id", "sku", "day"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    store_id: Mapped[str] = mapped_column(String(32), index=True)
    sku: Mapped[str] = mapped_column(String(60))
    day: Mapped[str] = mapped_column(String(10))
    units: Mapped[float] = mapped_column(Float, default=0)
    price_minor: Mapped[int] = mapped_column(Integer, default=0)
    competitor_price_minor: Mapped[Optional[int]] = mapped_column(Integer)
    rain_mm: Mapped[Optional[float]] = mapped_column(Float)
    promo_depth: Mapped[float] = mapped_column(Float, default=0)


class Promotion(Base):
    __tablename__ = "promotions"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    name: Mapped[str] = mapped_column(String(200))
    sku: Mapped[str] = mapped_column(String(60))
    region_id: Mapped[Optional[str]] = mapped_column(String(32))
    depth: Mapped[float] = mapped_column(Float)                                 # 0.15 = 15% off
    starts: Mapped[str] = mapped_column(String(10))
    ends: Mapped[str] = mapped_column(String(10))
    forecast: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)       # baseline/promo units, uplift, revenue, margin
    actual: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="planned")        # planned live completed cancelled
    created_by: Mapped[str] = mapped_column(String(254), default="")
    created_at: Mapped[datetime] = _ts()


# ================================================================== F7 scope 3
class Material(Base):
    __tablename__ = "materials"
    __table_args__ = (UniqueConstraint("org_id", "name"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    name: Mapped[str] = mapped_column(String(160))
    supplier: Mapped[str] = mapped_column(String(160), default="")
    factor_kg: Mapped[float] = mapped_column(Float)                            # kg CO2e per kg of material
    source: Mapped[str] = mapped_column(String(200), default="")              # supplier EPD, database name and version
    primary_data: Mapped[bool] = mapped_column(Boolean, default=False)


class BomLine(Base):
    __tablename__ = "bom_lines"
    __table_args__ = (UniqueConstraint("org_id", "sku", "material_id"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    sku: Mapped[str] = mapped_column(String(60))
    material_id: Mapped[str] = mapped_column(String(32))
    kg_per_unit: Mapped[float] = mapped_column(Float)


class EmissionZone(Base):
    """Area where road transport emits more per tonne-km (congestion, terrain); multiplier applies to route km inside it."""
    __tablename__ = "emission_zones"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    name: Mapped[str] = mapped_column(String(120))
    min_lat: Mapped[float] = mapped_column(Float)
    min_lon: Mapped[float] = mapped_column(Float)
    max_lat: Mapped[float] = mapped_column(Float)
    max_lon: Mapped[float] = mapped_column(Float)
    multiplier: Mapped[float] = mapped_column(Float, default=1.0)
    source: Mapped[str] = mapped_column(String(200), default="")


class Shipment(Base):
    __tablename__ = "shipments"
    __table_args__ = (UniqueConstraint("org_id", "bol"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    bol: Mapped[str] = mapped_column(String(60))                               # bill of lading / waybill number
    batch_code: Mapped[str] = mapped_column(String(60), default="", index=True)
    sku: Mapped[str] = mapped_column(String(60), default="")
    leg: Mapped[str] = mapped_column(String(20), default="inbound")           # inbound (raw materials) | outbound (distribution)
    mode: Mapped[str] = mapped_column(String(20), default="road")             # road rail sea air
    origin: Mapped[str] = mapped_column(String(160), default="")
    destination: Mapped[str] = mapped_column(String(160), default="")
    weight_kg: Mapped[float] = mapped_column(Float, default=0)
    units: Mapped[int] = mapped_column(Integer, default=0)
    departed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    route: Mapped[list[Any]] = mapped_column(JSON, default=list)              # [[lat, lon], ...] GPS track or waypoints
    declared_km: Mapped[Optional[float]] = mapped_column(Float)
    distance_km: Mapped[float] = mapped_column(Float, default=0)
    kgco2e: Mapped[float] = mapped_column(Float, default=0)
    data_quality: Mapped[str] = mapped_column(String(20), default="")         # gps declared estimated
    calc: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)          # factor, zone km, method: the audit trail


# ================================================================== F8 stockouts
class EdgeDevice(Base):
    __tablename__ = "edge_devices"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    store_id: Mapped[str] = mapped_column(String(32))
    code: Mapped[str] = mapped_column(String(40))
    key_hash: Mapped[str] = mapped_column(String(64), default="")
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class ShelfObservation(Base):
    __tablename__ = "shelf_observations"
    __table_args__ = (Index("ix_shelf_store_sku_time", "org_id", "store_id", "sku", "observed_at"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    store_id: Mapped[str] = mapped_column(String(32))
    sku: Mapped[str] = mapped_column(String(60))
    observed_at: Mapped[datetime] = _ts()
    units_visible: Mapped[float] = mapped_column(Float)                        # counted by the on-device model
    capacity: Mapped[float] = mapped_column(Float)                             # planogram facings x depth
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    source: Mapped[str] = mapped_column(String(20), default="edge_cam")        # edge_cam manual


class PosHourly(Base):
    __tablename__ = "pos_hourly"
    __table_args__ = (UniqueConstraint("org_id", "store_id", "sku", "hour"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    store_id: Mapped[str] = mapped_column(String(32))
    sku: Mapped[str] = mapped_column(String(60))
    hour: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    units: Mapped[float] = mapped_column(Float, default=0)


class StockoutAlert(Base):
    __tablename__ = "stockout_alerts"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    store_id: Mapped[str] = mapped_column(String(32), index=True)
    sku: Mapped[str] = mapped_column(String(60))
    created_at: Mapped[datetime] = _ts()
    horizon_hours: Mapped[float] = mapped_column(Float, default=6)
    probability: Mapped[float] = mapped_column(Float)
    eta_hours: Mapped[Optional[float]] = mapped_column(Float)
    units_left: Mapped[float] = mapped_column(Float, default=0)
    reasons: Mapped[list[Any]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="open")           # open acknowledged restocked
    outcome: Mapped[str] = mapped_column(String(20), default="")              # "" ran_out (true positive) held (false positive)
    outcome_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    notified: Mapped[list[Any]] = mapped_column(JSON, default=list)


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
