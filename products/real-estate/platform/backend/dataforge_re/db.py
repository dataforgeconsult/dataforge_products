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
    segment: Mapped[str] = mapped_column(String(60), default="")       # developer, agency, lender, REIT, government …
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


# ------------------------------------------------------------------ 1. entity resolution & lakehouse
class SourceRecord(Base):
    __tablename__ = "source_records"
    __table_args__ = (UniqueConstraint("org_id", "source", "external_id"), Index("ix_src_org_geo", "org_id", "geohash5"))
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    source: Mapped[str] = mapped_column(String(60))                     # crm, listing_scrape, registry, pdf …
    external_id: Mapped[str] = mapped_column(String(120))
    name: Mapped[str] = mapped_column(String(300), default="")
    address: Mapped[str] = mapped_column(String(400), default="")
    zone: Mapped[str] = mapped_column(String(60), default="")
    property_type: Mapped[str] = mapped_column(String(40), default="")
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)
    geohash5: Mapped[str] = mapped_column(String(12), default="")
    size_m2: Mapped[Optional[float]] = mapped_column(Float)
    units: Mapped[Optional[int]] = mapped_column(Integer)
    bedrooms: Mapped[Optional[int]] = mapped_column(Integer)
    price: Mapped[Optional[float]] = mapped_column(Float)
    raw: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    golden_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    match_score: Mapped[Optional[float]] = mapped_column(Float)
    ingested_at: Mapped[datetime] = _ts()


class GoldenProperty(Base):
    __tablename__ = "golden_properties"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    name: Mapped[str] = mapped_column(String(300))
    address: Mapped[str] = mapped_column(String(400), default="")
    zone: Mapped[str] = mapped_column(String(60), default="", index=True)
    property_type: Mapped[str] = mapped_column(String(40), default="")
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)
    size_m2: Mapped[Optional[float]] = mapped_column(Float)
    units: Mapped[Optional[int]] = mapped_column(Integer)
    bedrooms: Mapped[Optional[int]] = mapped_column(Integer)
    list_price: Mapped[Optional[float]] = mapped_column(Float)
    sources: Mapped[list[Any]] = mapped_column(JSON, default=list)
    record_count: Mapped[int] = mapped_column(Integer, default=1)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    manual_lock: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = _ts()


class MatchDecision(Base):
    """Human review queue for borderline matches (data-steward workflow)."""
    __tablename__ = "match_decisions"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    a_id: Mapped[str] = mapped_column(String(32))
    b_id: Mapped[str] = mapped_column(String(32))
    score: Mapped[float] = mapped_column(Float)
    breakdown: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending merged rejected
    decided_by: Mapped[Optional[str]] = mapped_column(String(254))
    created_at: Mapped[datetime] = _ts()


# ------------------------------------------------------------------ 2. land registry
class Title(Base):
    __tablename__ = "titles"
    __table_args__ = (UniqueConstraint("org_id", "title_no"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    title_no: Mapped[str] = mapped_column(String(80))
    title_type: Mapped[str] = mapped_column(String(40), default="C of O")
    lga: Mapped[str] = mapped_column(String(80), default="")
    state: Mapped[str] = mapped_column(String(40), default="Lagos")
    owner_token: Mapped[str] = mapped_column(String(80))                # tokenized owner identity (privacy vault)
    area_m2: Mapped[Optional[float]] = mapped_column(Float)
    plot_ref: Mapped[str] = mapped_column(String(120), default="")
    golden_id: Mapped[Optional[str]] = mapped_column(String(32))
    doc_hash: Mapped[str] = mapped_column(String(64))
    doc_cid: Mapped[str] = mapped_column(String(80), default="")         # content id in object store / IPFS
    ocr_text: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="pending")   # pending anchored disputed revoked
    dispute_note: Mapped[str] = mapped_column(Text, default="")
    block_height: Mapped[Optional[int]] = mapped_column(Integer)
    created_at: Mapped[datetime] = _ts()


class LedgerEntry(Base):
    """Append-only, hash-chained ledger of title events (register/transfer/dispute/resolve)."""
    __tablename__ = "ledger_entries"
    __table_args__ = (UniqueConstraint("org_id", "seq"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    seq: Mapped[int] = mapped_column(Integer)
    title_id: Mapped[str] = mapped_column(String(32), index=True)
    event: Mapped[str] = mapped_column(String(20))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    payload_hash: Mapped[str] = mapped_column(String(64))
    prev_hash: Mapped[str] = mapped_column(String(64))
    entry_hash: Mapped[str] = mapped_column(String(64))
    block_height: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    actor: Mapped[str] = mapped_column(String(254))
    at: Mapped[datetime] = _ts()


class LedgerBlock(Base):
    __tablename__ = "ledger_blocks"
    __table_args__ = (UniqueConstraint("org_id", "height"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    height: Mapped[int] = mapped_column(Integer)
    prev_block_hash: Mapped[str] = mapped_column(String(64))
    merkle_root: Mapped[str] = mapped_column(String(64))
    entry_count: Mapped[int] = mapped_column(Integer)
    block_hash: Mapped[str] = mapped_column(String(64))
    signature: Mapped[str] = mapped_column(Text)
    signer_key_id: Mapped[str] = mapped_column(String(32))
    anchor_ref: Mapped[str] = mapped_column(String(200), default="")     # external anchor (Fabric tx id, etc.)
    at: Mapped[datetime] = _ts()


# ------------------------------------------------------------------ 3. rent default
class Tenant(Base):
    __tablename__ = "tenants"
    __table_args__ = (UniqueConstraint("org_id", "ref"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    ref: Mapped[str] = mapped_column(String(60))
    name_token: Mapped[str] = mapped_column(String(80), default="")
    phone_token: Mapped[str] = mapped_column(String(80), default="")
    unit_id: Mapped[Optional[str]] = mapped_column(String(32))
    property_name: Mapped[str] = mapped_column(String(200), default="")
    monthly_rent: Mapped[float] = mapped_column(Float, default=0)
    income_monthly: Mapped[Optional[float]] = mapped_column(Float)
    tenancy_months: Mapped[int] = mapped_column(Integer, default=0)
    mobile_money: Mapped[str] = mapped_column(String(20), default="none")  # verified partial none
    utility_on_time_ratio: Mapped[Optional[float]] = mapped_column(Float)
    deposit_months: Mapped[float] = mapped_column(Float, default=1)
    score: Mapped[Optional[float]] = mapped_column(Float)
    band: Mapped[str] = mapped_column(String(10), default="")
    factors: Mapped[list[Any]] = mapped_column(JSON, default=list)
    scored_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    actions: Mapped[list[Any]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = _ts()


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    tenant_id: Mapped[str] = mapped_column(String(32), ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    due_date: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    amount: Mapped[float] = mapped_column(Float)
    channel: Mapped[str] = mapped_column(String(30), default="transfer")


# ------------------------------------------------------------------ 4/7. AVM + price index
class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (Index("ix_tx_org_zone_date", "org_id", "zone", "date"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    golden_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    kind: Mapped[str] = mapped_column(String(10), default="sale")        # sale | rent | listing
    zone: Mapped[str] = mapped_column(String(60))
    property_type: Mapped[str] = mapped_column(String(40))
    size_m2: Mapped[float] = mapped_column(Float)
    bedrooms: Mapped[int] = mapped_column(Integer, default=0)
    age_years: Mapped[float] = mapped_column(Float, default=0)
    condition: Mapped[str] = mapped_column(String(20), default="good")
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)
    price: Mapped[float] = mapped_column(Float)
    date: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(60), default="")


class Valuation(Base):
    __tablename__ = "valuations"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    inputs: Mapped[dict[str, Any]] = mapped_column(JSON)
    value: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    confidence: Mapped[str] = mapped_column(String(10))
    model_version: Mapped[int] = mapped_column(Integer)
    comparables: Mapped[list[Any]] = mapped_column(JSON, default=list)
    drivers: Mapped[list[Any]] = mapped_column(JSON, default=list)
    reference: Mapped[str] = mapped_column(String(120), default="")
    requested_by: Mapped[str] = mapped_column(String(254), default="")
    created_at: Mapped[datetime] = _ts()


class IndexPoint(Base):
    __tablename__ = "index_points"
    __table_args__ = (UniqueConstraint("org_id", "zone", "kind", "method", "period"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    zone: Mapped[str] = mapped_column(String(60))                        # "ALL" for composite
    kind: Mapped[str] = mapped_column(String(10), default="sale")
    method: Mapped[str] = mapped_column(String(20))                      # hedonic | repeat_sales
    period: Mapped[str] = mapped_column(String(7))
    value: Mapped[float] = mapped_column(Float)
    n_obs: Mapped[int] = mapped_column(Integer)
    ci_low: Mapped[Optional[float]] = mapped_column(Float)
    ci_high: Mapped[Optional[float]] = mapped_column(Float)
    published: Mapped[bool] = mapped_column(Boolean, default=False)
    computed_at: Mapped[datetime] = _ts()


# ------------------------------------------------------------------ 5. vacancy (IoT)
class Unit(Base):
    __tablename__ = "units"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    code: Mapped[str] = mapped_column(String(60))
    property_name: Mapped[str] = mapped_column(String(200), default="")
    golden_id: Mapped[Optional[str]] = mapped_column(String(32))
    zone: Mapped[str] = mapped_column(String(60), default="")
    use: Mapped[str] = mapped_column(String(20), default="residential")  # residential | commercial
    size_m2: Mapped[Optional[float]] = mapped_column(Float)
    asking_rent: Mapped[Optional[float]] = mapped_column(Float)
    lease_start: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    lease_end: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    occupancy: Mapped[str] = mapped_column(String(20), default="unknown")   # occupied vacant suspected_vacant unknown
    occupancy_confidence: Mapped[float] = mapped_column(Float, default=0)
    occupancy_since: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    recommendation: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = _ts()


class Sensor(Base):
    __tablename__ = "sensors"
    __table_args__ = (UniqueConstraint("org_id", "device_id"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    unit_id: Mapped[str] = mapped_column(String(32), ForeignKey("units.id", ondelete="CASCADE"), index=True)
    device_id: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(20))                         # electricity_kwh | water_l | motion | door
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class Reading(Base):
    __tablename__ = "readings"
    __table_args__ = (Index("ix_read_sensor_ts", "sensor_id", "ts"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[str] = mapped_column(String(32), index=True)
    sensor_id: Mapped[str] = mapped_column(String(32), ForeignKey("sensors.id", ondelete="CASCADE"))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    value: Mapped[float] = mapped_column(Float)


# ------------------------------------------------------------------ 6. maintenance
class Team(Base):
    __tablename__ = "teams"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    name: Mapped[str] = mapped_column(String(120))
    trade: Mapped[str] = mapped_column(String(30))                       # plumbing electrical hvac structural security cleaning pest general
    contact: Mapped[str] = mapped_column(String(120), default="")
    zones: Mapped[list[Any]] = mapped_column(JSON, default=list)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Ticket(Base):
    __tablename__ = "tickets"
    __table_args__ = (Index("ix_ticket_org_status", "org_id", "status"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    number: Mapped[int] = mapped_column(Integer)
    channel: Mapped[str] = mapped_column(String(20), default="web")      # whatsapp email voice sms web api
    reporter: Mapped[str] = mapped_column(String(120), default="")       # tokenized
    unit_code: Mapped[str] = mapped_column(String(60), default="")
    text: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(30))
    category_confidence: Mapped[float] = mapped_column(Float)
    classifier: Mapped[str] = mapped_column(String(30), default="nb")
    priority: Mapped[str] = mapped_column(String(10))                    # P1..P4
    team_id: Mapped[Optional[str]] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(20), default="new")       # new dispatched in_progress resolved closed
    sla_due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    first_response_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    history: Mapped[list[Any]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = _ts()


# ------------------------------------------------------------------ 8. privacy data mesh
class DataDomain(Base):
    __tablename__ = "data_domains"
    __table_args__ = (UniqueConstraint("org_id", "name"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    name: Mapped[str] = mapped_column(String(80))
    owner_email: Mapped[str] = mapped_column(String(254), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    products: Mapped[list[Any]] = mapped_column(JSON, default=list)      # [{name, fields:[{name,pii,classification}]}]


class Policy(Base):
    __tablename__ = "policies"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    name: Mapped[str] = mapped_column(String(120))
    effect: Mapped[str] = mapped_column(String(10))                      # allow | deny | mask
    rule: Mapped[dict[str, Any]] = mapped_column(JSON)                   # {roles, purposes, classifications, domains, require_consent}
    priority: Mapped[int] = mapped_column(Integer, default=100)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class Consent(Base):
    __tablename__ = "consents"
    __table_args__ = (Index("ix_consent_subject", "org_id", "subject_token", "purpose"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    subject_token: Mapped[str] = mapped_column(String(80))
    purpose: Mapped[str] = mapped_column(String(60))                     # marketing credit_scoring analytics …
    granted: Mapped[bool] = mapped_column(Boolean)
    source: Mapped[str] = mapped_column(String(60), default="")
    lawful_basis: Mapped[str] = mapped_column(String(40), default="consent")
    at: Mapped[datetime] = _ts()


class VaultToken(Base):
    __tablename__ = "vault_tokens"
    __table_args__ = (UniqueConstraint("org_id", "token"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    token: Mapped[str] = mapped_column(String(80))
    field: Mapped[str] = mapped_column(String(40))
    ciphertext: Mapped[str] = mapped_column(Text)
    subject_token: Mapped[str] = mapped_column(String(80), default="", index=True)
    erased_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _ts()


class DataRequest(Base):
    """NDPR/GDPR data-subject requests (access, erasure, rectification)."""
    __tablename__ = "data_requests"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    kind: Mapped[str] = mapped_column(String(20))
    subject_token: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20), default="open")
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = _ts()
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


# ------------------------------------------------------------------ 9. offline-first sync
class SyncDoc(Base):
    __tablename__ = "sync_docs"
    __table_args__ = (UniqueConstraint("org_id", "collection", "doc_id"), Index("ix_sync_org_hlc", "org_id", "max_hlc"))
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    collection: Mapped[str] = mapped_column(String(60))
    doc_id: Mapped[str] = mapped_column(String(80))
    fields: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)   # {field: {"v":..., "hlc":"..."}}
    deleted_hlc: Mapped[str] = mapped_column(String(60), default="")
    max_hlc: Mapped[str] = mapped_column(String(60), default="")
    updated_at: Mapped[datetime] = _ts()


class SyncDevice(Base):
    __tablename__ = "sync_devices"
    __table_args__ = (UniqueConstraint("org_id", "device_id"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    device_id: Mapped[str] = mapped_column(String(80))
    user_email: Mapped[str] = mapped_column(String(254), default="")
    label: Mapped[str] = mapped_column(String(120), default="")
    last_push_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_pull_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    pushed_ops: Mapped[int] = mapped_column(Integer, default=0)
    conflicts_resolved: Mapped[int] = mapped_column(Integer, default=0)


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
