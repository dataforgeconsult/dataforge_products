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


# ------------------------------------------------------------------ structure: jurisdictions and agencies
class Jurisdiction(Base):
    __tablename__ = "jurisdictions"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(120))
    level: Mapped[str] = mapped_column(String(20), default="state")          # country state lga city
    parent_id: Mapped[Optional[str]] = mapped_column(String(32))
    country: Mapped[str] = mapped_column(String(2), default="NG")
    population: Mapped[Optional[int]] = mapped_column(Integer)
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)


class Agency(Base):
    __tablename__ = "agencies"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    jurisdiction_id: Mapped[Optional[str]] = mapped_column(String(32))
    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(200))
    arm: Mapped[str] = mapped_column(String(20), default="executive")       # executive legislative judicial
    sector: Mapped[str] = mapped_column(String(30), default="general")      # health education infrastructure defense general
    contact_email: Mapped[str] = mapped_column(String(254), default="")
    grievance_sla_days: Mapped[int] = mapped_column(Integer, default=30)
    expected_datasets: Mapped[list[Any]] = mapped_column(JSON, default=list)  # [{"dataset": slug, "cadence_days": 30}]


# ------------------------------------------------------------------ executive: budget, procurement, anomalies
class BudgetLine(Base):
    __tablename__ = "budget_lines"
    __table_args__ = (Index("ix_budget_org_year", "org_id", "fiscal_year"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    agency_id: Mapped[str] = mapped_column(String(32), index=True)
    jurisdiction_id: Mapped[Optional[str]] = mapped_column(String(32))
    fiscal_year: Mapped[int] = mapped_column(Integer)
    period: Mapped[str] = mapped_column(String(7))                          # YYYY-MM
    sector: Mapped[str] = mapped_column(String(30), default="general")
    programme: Mapped[str] = mapped_column(String(200), default="")
    economic_class: Mapped[str] = mapped_column(String(20), default="capital")  # capital recurrent personnel
    appropriated: Mapped[float] = mapped_column(Float, default=0)
    released: Mapped[float] = mapped_column(Float, default=0)
    actual: Mapped[float] = mapped_column(Float, default=0)


class Vendor(Base):
    __tablename__ = "vendors"
    __table_args__ = (UniqueConstraint("org_id", "reg_no"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    name: Mapped[str] = mapped_column(String(200))
    reg_no: Mapped[str] = mapped_column(String(40))                          # CAC RC/BN number
    registered_on: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    address: Mapped[str] = mapped_column(String(300), default="")
    directors: Mapped[list[Any]] = mapped_column(JSON, default=list)         # names (public CAC data)
    phone_token: Mapped[str] = mapped_column(String(80), default="")
    group_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)  # related-party cluster
    rating: Mapped[Optional[float]] = mapped_column(Float)                  # contractor performance 0-5
    debarred: Mapped[bool] = mapped_column(Boolean, default=False)


class Tender(Base):
    __tablename__ = "tenders"
    __table_args__ = (UniqueConstraint("org_id", "ref"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    agency_id: Mapped[str] = mapped_column(String(32), index=True)
    ref: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(300))
    sector: Mapped[str] = mapped_column(String(30), default="general")
    category: Mapped[str] = mapped_column(String(30), default="goods")       # goods works services consultancy
    method: Mapped[str] = mapped_column(String(20), default="open")          # open selective direct emergency
    estimated_value: Mapped[float] = mapped_column(Float, default=0)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closing_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    bidders: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="open")          # open evaluation awarded cancelled


class Contract(Base):
    __tablename__ = "contracts"
    __table_args__ = (UniqueConstraint("org_id", "ref"), Index("ix_contract_org_sector", "org_id", "sector"))
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    tender_id: Mapped[Optional[str]] = mapped_column(String(32))
    agency_id: Mapped[str] = mapped_column(String(32), index=True)
    vendor_id: Mapped[str] = mapped_column(String(32), index=True)
    ref: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(300))
    sector: Mapped[str] = mapped_column(String(30), default="general")
    category: Mapped[str] = mapped_column(String(30), default="goods")
    method: Mapped[str] = mapped_column(String(20), default="open")
    item: Mapped[str] = mapped_column(String(120), default="")              # standard item for price benchmarking
    unit: Mapped[str] = mapped_column(String(30), default="")
    quantity: Mapped[Optional[float]] = mapped_column(Float)
    unit_price: Mapped[Optional[float]] = mapped_column(Float)
    value: Mapped[float] = mapped_column(Float)
    bidders: Mapped[int] = mapped_column(Integer, default=0)
    awarded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    classification: Mapped[str] = mapped_column(String(20), default="public")   # public | restricted (never published)
    anomaly_score: Mapped[float] = mapped_column(Float, default=0)
    status: Mapped[str] = mapped_column(String(20), default="active")


class VendorPayment(Base):
    __tablename__ = "vendor_payments"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    contract_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    vendor_id: Mapped[str] = mapped_column(String(32), index=True)
    agency_id: Mapped[str] = mapped_column(String(32))
    amount: Mapped[float] = mapped_column(Float)
    paid_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ref: Mapped[str] = mapped_column(String(60), default="")


class ReferencePrice(Base):
    __tablename__ = "reference_prices"
    __table_args__ = (UniqueConstraint("org_id", "item"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    item: Mapped[str] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(30))
    price: Mapped[float] = mapped_column(Float)
    sector: Mapped[str] = mapped_column(String(30), default="general")
    source: Mapped[str] = mapped_column(String(200), default="")             # e.g. MSH International Price Guide, BPP price list
    tolerance: Mapped[float] = mapped_column(Float, default=0.25)            # fraction above reference before flagging


class Anomaly(Base):
    __tablename__ = "anomalies"
    __table_args__ = (UniqueConstraint("org_id", "kind", "entity_id"), Index("ix_anom_org_status", "org_id", "status"))
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    kind: Mapped[str] = mapped_column(String(40))          # above_market single_bidder contract_splitting related_parties new_vendor budget_drift payment_irregular statistical_outlier project_overrun
    entity_type: Mapped[str] = mapped_column(String(20))   # contract budget_line vendor project
    entity_id: Mapped[str] = mapped_column(String(32))
    agency_id: Mapped[Optional[str]] = mapped_column(String(32))
    sector: Mapped[str] = mapped_column(String(30), default="general")
    title: Mapped[str] = mapped_column(String(300))
    score: Mapped[float] = mapped_column(Float)
    amount_at_risk: Mapped[float] = mapped_column(Float, default=0)
    reasons: Mapped[list[Any]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="open")          # open under_review confirmed dismissed
    published: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(Text, default="")
    reviewed_by: Mapped[str] = mapped_column(String(254), default="")
    detected_at: Mapped[datetime] = _ts()


# ------------------------------------------------------------------ legislative
class Member(Base):
    __tablename__ = "members"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    name: Mapped[str] = mapped_column(String(160))
    party: Mapped[str] = mapped_column(String(40))
    constituency: Mapped[str] = mapped_column(String(160), default="")
    chamber: Mapped[str] = mapped_column(String(30), default="house")       # senate house assembly council
    jurisdiction_id: Mapped[Optional[str]] = mapped_column(String(32))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Bill(Base):
    __tablename__ = "bills"
    __table_args__ = (UniqueConstraint("org_id", "number"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    number: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(300))
    summary: Mapped[str] = mapped_column(Text, default="")
    sponsor_id: Mapped[Optional[str]] = mapped_column(String(32))
    chamber: Mapped[str] = mapped_column(String(30), default="house")
    stage: Mapped[str] = mapped_column(String(30), default="introduced")
    status: Mapped[str] = mapped_column(String(20), default="active")        # active passed assented rejected withdrawn lapsed
    topics: Mapped[list[Any]] = mapped_column(JSON, default=list)
    introduced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_action_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    comments_open: Mapped[bool] = mapped_column(Boolean, default=False)
    comment_deadline: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class BillEvent(Base):
    __tablename__ = "bill_events"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    bill_id: Mapped[str] = mapped_column(String(32), index=True)
    stage: Mapped[str] = mapped_column(String(30))
    kind: Mapped[str] = mapped_column(String(20), default="stage")          # stage amendment vote
    note: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Vote(Base):
    __tablename__ = "votes"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    bill_id: Mapped[str] = mapped_column(String(32), index=True)
    stage: Mapped[str] = mapped_column(String(30))
    held_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    result: Mapped[str] = mapped_column(String(20))                         # passed failed
    casts: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)       # {member_id: yes|no|abstain|absent}


class Sitting(Base):
    __tablename__ = "sittings"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    chamber: Mapped[str] = mapped_column(String(30))
    date: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    present: Mapped[list[Any]] = mapped_column(JSON, default=list)          # member ids


class PublicComment(Base):
    __tablename__ = "public_comments"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    bill_id: Mapped[str] = mapped_column(String(32), index=True)
    text: Mapped[str] = mapped_column(Text)                                 # already PII-redacted
    stance: Mapped[str] = mapped_column(String(10), default="neutral")      # support oppose neutral (stated or inferred)
    region: Mapped[str] = mapped_column(String(80), default="")
    status: Mapped[str] = mapped_column(String(20), default="pending")      # pending published rejected
    redactions: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _ts()


# ------------------------------------------------------------------ judicial
class Court(Base):
    __tablename__ = "courts"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    name: Mapped[str] = mapped_column(String(200))
    court_type: Mapped[str] = mapped_column(String(40))                     # High Court, Magistrate, Federal High Court, Customary, Sharia, Appeal
    jurisdiction_id: Mapped[Optional[str]] = mapped_column(String(32))
    judges: Mapped[int] = mapped_column(Integer, default=1)


class Case(Base):
    __tablename__ = "cases"
    __table_args__ = (Index("ix_case_org_court", "org_id", "court_id"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    court_id: Mapped[str] = mapped_column(String(32))
    case_ref: Mapped[str] = mapped_column(String(80))                       # pseudonymised suit number
    category: Mapped[str] = mapped_column(String(40))                       # civil criminal family land commercial election labour
    topic: Mapped[str] = mapped_column(String(80), default="")
    judge: Mapped[str] = mapped_column(String(120), default="")
    filed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    disposed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), default="pending")      # pending disposed struck_out
    adjournments: Mapped[int] = mapped_column(Integer, default=0)
    sensitive: Mapped[bool] = mapped_column(Boolean, default=False)          # minors, sexual offences, family


class Ruling(Base):
    __tablename__ = "rulings"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    case_id: Mapped[Optional[str]] = mapped_column(String(32))
    court_id: Mapped[str] = mapped_column(String(32))
    judge: Mapped[str] = mapped_column(String(120), default="")
    topic: Mapped[str] = mapped_column(String(80), default="")
    category: Mapped[str] = mapped_column(String(40), default="civil")
    delivered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    title: Mapped[str] = mapped_column(String(300))
    text: Mapped[str] = mapped_column(Text)                                 # anonymised
    redactions: Mapped[int] = mapped_column(Integer, default=0)
    publish_after: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    published: Mapped[bool] = mapped_column(Boolean, default=True)


# ------------------------------------------------------------------ sectors
class Facility(Base):
    """Health facilities and schools share one table (kind)."""
    __tablename__ = "facilities"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    kind: Mapped[str] = mapped_column(String(20))                           # hospital phc school
    name: Mapped[str] = mapped_column(String(200))
    jurisdiction_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    level: Mapped[str] = mapped_column(String(30), default="")             # tertiary secondary primary | primary/junior/senior
    capacity: Mapped[int] = mapped_column(Integer, default=0)               # beds | enrolled students
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)


class FacilityStat(Base):
    __tablename__ = "facility_stats"
    __table_args__ = (UniqueConstraint("facility_id", "period"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    facility_id: Mapped[str] = mapped_column(String(32), index=True)
    period: Mapped[str] = mapped_column(String(7))
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # hospital: occupancy, doctors, nurses, outpatients | school: funding, teachers, teacher_attendance, candidates, passes, infra_score


class Outbreak(Base):
    __tablename__ = "outbreaks"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    disease: Mapped[str] = mapped_column(String(80))
    jurisdiction_id: Mapped[Optional[str]] = mapped_column(String(32))
    alerted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    responded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cases: Mapped[int] = mapped_column(Integer, default=0)
    deaths: Mapped[int] = mapped_column(Integer, default=0)


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    agency_id: Mapped[str] = mapped_column(String(32))
    jurisdiction_id: Mapped[Optional[str]] = mapped_column(String(32))
    contract_id: Mapped[Optional[str]] = mapped_column(String(32))
    vendor_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    name: Mapped[str] = mapped_column(String(300))
    sector: Mapped[str] = mapped_column(String(30), default="infrastructure")
    kind: Mapped[str] = mapped_column(String(40), default="road")
    budget: Mapped[float] = mapped_column(Float)
    cost_to_date: Mapped[float] = mapped_column(Float, default=0)
    planned_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    planned_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actual_start: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    actual_end: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    progress_pct: Mapped[float] = mapped_column(Float, default=0)
    status: Mapped[str] = mapped_column(String(20), default="ongoing")      # planned ongoing completed stalled abandoned
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)
    inspections: Mapped[list[Any]] = mapped_column(JSON, default=list)      # [{at, quality 1-5, note}]


class Document(Base):
    """Oversight reports (defence, committees), audit reports, board decisions - with redaction and publication control."""
    __tablename__ = "documents"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    kind: Mapped[str] = mapped_column(String(30))                           # oversight_report audit_report board_decision policy
    sector: Mapped[str] = mapped_column(String(30), default="general")
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text, default="")                    # redacted text
    source_hash: Mapped[str] = mapped_column(String(64), default="")
    redactions: Mapped[int] = mapped_column(Integer, default=0)
    published: Mapped[bool] = mapped_column(Boolean, default=False)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _ts()


# ------------------------------------------------------------------ citizen channels
class Grievance(Base):
    __tablename__ = "grievances"
    __table_args__ = (UniqueConstraint("org_id", "code"), Index("ix_griev_org_status", "org_id", "status"))
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    code: Mapped[str] = mapped_column(String(16))
    pin_hash: Mapped[str] = mapped_column(String(64), default="")
    agency_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    jurisdiction_id: Mapped[Optional[str]] = mapped_column(String(32))
    category: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(Text)                         # redacted
    channel: Mapped[str] = mapped_column(String(10), default="web")         # web sms ussd api agent
    contact_token: Mapped[str] = mapped_column(String(80), default="")
    status: Mapped[str] = mapped_column(String(20), default="received")    # received acknowledged in_progress resolved closed rejected
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    history: Mapped[list[Any]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = _ts()


class WhistleKey(Base):
    __tablename__ = "whistle_keys"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    public_key: Mapped[dict[str, Any]] = mapped_column(JSON)                # RSA-OAEP JWK
    wrapped_private_key: Mapped[dict[str, Any]] = mapped_column(JSON)       # {salt, iv, ct, iterations} - wrapped in the browser with a passphrase
    fingerprint: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(254))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _ts()


class WhistleReport(Base):
    __tablename__ = "whistle_reports"
    __table_args__ = (UniqueConstraint("org_id", "ref"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    ref: Mapped[str] = mapped_column(String(20))
    pin_hash: Mapped[str] = mapped_column(String(128))
    key_id: Mapped[str] = mapped_column(String(32))
    envelope: Mapped[dict[str, Any]] = mapped_column(JSON)                  # {wrapped_key, iv, ciphertext} - server cannot read it
    category: Mapped[str] = mapped_column(String(40), default="other")      # chosen by reporter, plain, for triage
    status: Mapped[str] = mapped_column(String(20), default="received")    # received triage investigating referred closed
    updates: Mapped[list[Any]] = mapped_column(JSON, default=list)          # [{at, status, message}] visible to reporter
    created_day: Mapped[str] = mapped_column(String(10))                    # day only - no precise timestamp kept


class Survey(Base):
    __tablename__ = "surveys"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    title: Mapped[str] = mapped_column(String(200))
    agency_id: Mapped[Optional[str]] = mapped_column(String(32))
    questions: Mapped[list[Any]] = mapped_column(JSON)                      # [{id, text}] answered 1-5
    period: Mapped[str] = mapped_column(String(20))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    min_responses: Mapped[int] = mapped_column(Integer, default=10)
    created_at: Mapped[datetime] = _ts()


class SurveyResponse(Base):
    __tablename__ = "survey_responses"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    survey_id: Mapped[str] = mapped_column(String(32), index=True)
    jurisdiction_id: Mapped[Optional[str]] = mapped_column(String(32))
    answers: Mapped[dict[str, Any]] = mapped_column(JSON)
    channel: Mapped[str] = mapped_column(String(10), default="web")
    created_at: Mapped[datetime] = _ts()


# ------------------------------------------------------------------ open data: catalogue, integrity chain, community flags
class DatasetVersion(Base):
    __tablename__ = "dataset_versions"
    __table_args__ = (UniqueConstraint("org_id", "dataset", "version"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    dataset: Mapped[str] = mapped_column(String(60))
    version: Mapped[int] = mapped_column(Integer)
    rows: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[str] = mapped_column(String(64))
    prev_hash: Mapped[str] = mapped_column(String(64))
    chain_hash: Mapped[str] = mapped_column(String(64))
    anchor_ref: Mapped[str] = mapped_column(String(200), default="")
    snapshot: Mapped[list] = mapped_column(JSON, default=list)   # the exact rows that were hashed: what the open API serves
    published_at: Mapped[datetime] = _ts()


class RecordFlag(Base):
    __tablename__ = "record_flags"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    dataset: Mapped[str] = mapped_column(String(60))
    record_id: Mapped[str] = mapped_column(String(80))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="open")         # open upheld rejected
    resolution: Mapped[str] = mapped_column(Text, default="")
    resolved_by: Mapped[str] = mapped_column(String(254), default="")
    created_at: Mapped[datetime] = _ts()


class BoardMember(Base):
    __tablename__ = "board_members"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = _org()
    name: Mapped[str] = mapped_column(String(160))
    seat: Mapped[str] = mapped_column(String(30))                           # civil_society media academia retired_judge tech government_liaison
    voting: Mapped[bool] = mapped_column(Boolean, default=True)
    term_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    term_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))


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
