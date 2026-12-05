"""Organisation workspace: profile, onboarding, team & invites, API keys, usage, audit, billing, jobs."""
from __future__ import annotations

from datetime import timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from .. import billing
from ..db import (ApiKey, AuditLog, Invite, Invoice, Job, Membership, Org, Subscription, User, aware, session_scope, to_dict,
                  utcnow)
from ..deps import Ctx, current, org_ctx, role_at_least
from ..plans import MODULES, ROLES, plan, public_catalog
from ..security import new_api_key, random_token, sha256
from ..services import audit, send_email, usage, verify_audit_chain
from ..settings import get_settings

SETTING_RANGES = {"failure_alert_threshold": (0.05, 0.99), "leak_imbalance_pct": (0.2, 20), "leak_persist_minutes": (1, 60),
                  "volume_tolerance_pct": (0, 5), "route_corridor_km": (0.2, 50), "stop_minutes": (5, 600), "flare_cap_intensity": (0, 50),
                  "flare_penalty_usd_per_mscf": (0, 100), "carbon_price_usd": (0, 1000), "theft_threshold": (10, 100), "tco2e_per_mscf": (0.01, 0.5),
                  "backbill_months": (1, 36), "economic_limit_bpd": (0, 1000), "archie_rw": (0.005, 2)}

router = APIRouter(prefix="/api/org", tags=["organisation"])


@router.get("")
def get_org(c: Ctx = Depends(org_ctx)):
    with session_scope() as s:
        o = s.get(Org, c.org_id)
        p = plan(o.plan)
        members = s.execute(select(func.count(Membership.id)).where(Membership.org_id == o.id)).scalar()
        u = usage(s, o.id)
        return {**to_dict(o), "plan_detail": {k: v for k, v in p.items() if k != "prices"}, "members": members, "usage": u,
                "limits": {"seats": p.get("seats"), "api_calls_month": p.get("api_calls_month"), "facilities": p.get("facilities")}}


class OrgPatch(BaseModel):
    name: Optional[str] = None
    country: Optional[str] = None
    segment: Optional[str] = None
    size: Optional[str] = None
    region: Optional[str] = None
    settings: Optional[dict[str, Any]] = None


@router.patch("")
def patch_org(body: OrgPatch, c: Ctx = Depends(role_at_least("admin"))):
    with session_scope() as s:
        o = s.get(Org, c.org_id)
        for k in ("name", "country", "segment", "size", "region"):
            v = getattr(body, k)
            if v is not None:
                setattr(o, k, v)
        if body.settings is not None:
            allowed = {"require_mfa", "sso_enforced", "data_retention_days", "default_zone", "sla_hours", "reminder_days_before_due",
                       "billing_interval", "onboarding_dismissed", "alert_webhooks", "failure_alert_threshold", "leak_imbalance_pct",
                       "leak_persist_minutes", "volume_tolerance_pct", "route_corridor_km", "stop_minutes", "flare_cap_intensity",
                       "flare_penalty_usd_per_mscf", "carbon_price_usd", "theft_threshold", "reporting_currency", "tco2e_per_mscf",
                       "tariff_ngn_kwh", "backbill_months", "economic_limit_bpd", "archie_rw", "fuel_prices_usd"}
            for k, (lo, hi) in SETTING_RANGES.items():
                v = body.settings.get(k)
                if v is None:
                    continue
                if not isinstance(v, (int, float)) or isinstance(v, bool) or not lo <= v <= hi:
                    raise HTTPException(422, f"{k} must be a number between {lo} and {hi}")
            for k in ("tariff_ngn_kwh", "fuel_prices_usd"):
                v = body.settings.get(k)
                if v is not None and (not isinstance(v, dict) or not all(isinstance(x, (int, float)) and 0 < x < 100000 for x in v.values())):
                    raise HTTPException(422, f"{k} must map names to positive prices")
            if body.settings.get("sso_enforced") and not plan(o.plan).get("sso"):
                raise HTTPException(403, "Single sign-on is available on Suite and Enterprise")
            o.settings = {**(o.settings or {}), **{k: v for k, v in body.settings.items() if k in allowed}}
        audit(s, o.id, c.actor, "org.updated", o.slug, body.model_dump(exclude_none=True), c.ip)
        return to_dict(o)


class OnboardIn(BaseModel):
    step: str
    done: bool = True


@router.post("/onboarding")
def onboarding(body: OnboardIn, c: Ctx = Depends(org_ctx)):
    steps = {"profile", "modules", "team", "data", "api", "complete"}
    if body.step not in steps:
        raise HTTPException(422, "unknown step")
    with session_scope() as s:
        o = s.get(Org, c.org_id)
        o.onboarding = {**(o.onboarding or {}), body.step: body.done}
        return o.onboarding


# ------------------------------------------------------------------ team
@router.get("/members")
def members(c: Ctx = Depends(org_ctx)):
    with session_scope() as s:
        rows = s.execute(select(Membership, User).join(User, User.id == Membership.user_id).where(Membership.org_id == c.org_id)).all()
        inv = s.execute(select(Invite).where(Invite.org_id == c.org_id, Invite.accepted_at.is_(None))).scalars().all()
        return {"members": [{"id": m.id, "user_id": u.id, "email": u.email, "name": u.name, "role": m.role, "mfa": u.mfa_enabled,
                             "last_login_at": aware(u.last_login_at).isoformat() if u.last_login_at else None} for m, u in rows],
                "invites": [{"id": i.id, "email": i.email, "role": i.role, "expires_at": aware(i.expires_at).isoformat(),
                             "expired": aware(i.expires_at) < utcnow()} for i in inv], "roles": ROLES}


class InviteIn(BaseModel):
    email: str
    role: str = "analyst"


@router.post("/invites")
def invite(body: InviteIn, c: Ctx = Depends(role_at_least("admin"))):
    st = get_settings()
    if body.role not in ROLES or (body.role == "owner" and c.role != "owner"):
        raise HTTPException(422, "Choose a valid role")
    email = body.email.strip().lower()
    with session_scope() as s:
        o = s.get(Org, c.org_id)
        seats = plan(o.plan).get("seats")
        used = s.execute(select(func.count(Membership.id)).where(Membership.org_id == o.id)).scalar() + \
            s.execute(select(func.count(Invite.id)).where(Invite.org_id == o.id, Invite.accepted_at.is_(None), Invite.expires_at > utcnow())).scalar()
        if seats and used >= seats:
            raise HTTPException(402, f"Your {plan(o.plan)['name']} plan includes {seats} seats. Upgrade to add more people.")
        exists = s.execute(select(Membership.id).join(User, User.id == Membership.user_id)
                           .where(Membership.org_id == o.id, func.lower(User.email) == email)).first()
        if exists:
            raise HTTPException(409, "That person is already a member")
        tok = random_token()
        s.add(Invite(org_id=o.id, email=email, role=body.role, token_hash=sha256(tok), invited_by=c.user_id, expires_at=utcnow() + timedelta(days=7)))
        audit(s, o.id, c.actor, "team.invited", email, {"role": body.role}, c.ip)
        org_name = o.name
    link = f"{st.base_url}/invite?token={tok}"
    send_email(email, f"You're invited to {org_name} on {st.product_name}",
               f"{c.email} invited you to join {org_name} as {body.role}.\n\nAccept within 7 days:\n{link}")
    return {"ok": True, "link": link if not st.smtp_host else None}


@router.delete("/invites/{iid}")
def revoke_invite(iid: str, c: Ctx = Depends(role_at_least("admin"))):
    with session_scope() as s:
        i = s.get(Invite, iid)
        if not i or i.org_id != c.org_id:
            raise HTTPException(404, "Not found")
        s.delete(i)
        audit(s, c.org_id, c.actor, "team.invite_revoked", i.email)
    return {"ok": True}


class RoleIn(BaseModel):
    role: str


@router.patch("/members/{mid}")
def set_role(mid: str, body: RoleIn, c: Ctx = Depends(role_at_least("admin"))):
    if body.role not in ROLES:
        raise HTTPException(422, "Unknown role")
    with session_scope() as s:
        m = s.get(Membership, mid)
        if not m or m.org_id != c.org_id:
            raise HTTPException(404, "Not found")
        if (m.role == "owner" or body.role == "owner") and c.role != "owner":
            raise HTTPException(403, "Only an owner can change ownership")
        if m.role == "owner" and body.role != "owner":
            owners = s.execute(select(func.count(Membership.id)).where(Membership.org_id == c.org_id, Membership.role == "owner")).scalar()
            if owners <= 1:
                raise HTTPException(409, "An organisation needs at least one owner")
        old, m.role = m.role, body.role
        audit(s, c.org_id, c.actor, "team.role_changed", m.user_id, {"from": old, "to": body.role}, c.ip)
    return {"ok": True}


@router.delete("/members/{mid}")
def remove_member(mid: str, c: Ctx = Depends(role_at_least("admin"))):
    with session_scope() as s:
        m = s.get(Membership, mid)
        if not m or m.org_id != c.org_id:
            raise HTTPException(404, "Not found")
        if m.role == "owner":
            raise HTTPException(409, "Transfer ownership before removing an owner")
        s.delete(m)
        audit(s, c.org_id, c.actor, "team.removed", m.user_id, {}, c.ip)
    return {"ok": True}


# ------------------------------------------------------------------ API keys
@router.get("/api-keys")
def keys(c: Ctx = Depends(role_at_least("admin"))):
    with session_scope() as s:
        rows = s.execute(select(ApiKey).where(ApiKey.org_id == c.org_id).order_by(ApiKey.created_at.desc())).scalars().all()
        return [to_dict(k, exclude=("key_hash",)) for k in rows]


class KeyIn(BaseModel):
    name: str
    scopes: list[str] = ["*"]


@router.post("/api-keys")
def create_key(body: KeyIn, c: Ctx = Depends(role_at_least("admin"))):
    valid = {"*", "read", "write"} | {m["id"] for m in MODULES}
    scopes = [x for x in body.scopes if x in valid] or ["*"]
    full, prefix, h = new_api_key()
    with session_scope() as s:
        k = ApiKey(org_id=c.org_id, name=body.name[:120], prefix=prefix, key_hash=h, scopes=scopes, created_by=c.user_id)
        s.add(k)
        audit(s, c.org_id, c.actor, "apikey.created", prefix, {"scopes": scopes}, c.ip)
        s.flush()
        return {**to_dict(k, exclude=("key_hash",)), "key": full}


@router.delete("/api-keys/{kid}")
def revoke_key(kid: str, c: Ctx = Depends(role_at_least("admin"))):
    with session_scope() as s:
        k = s.get(ApiKey, kid)
        if not k or k.org_id != c.org_id:
            raise HTTPException(404, "Not found")
        k.revoked_at = utcnow()
        audit(s, c.org_id, c.actor, "apikey.revoked", k.prefix, {}, c.ip)
    return {"ok": True}


# ------------------------------------------------------------------ usage, audit, jobs
@router.get("/usage")
def get_usage(c: Ctx = Depends(org_ctx)):
    with session_scope() as s:
        o = s.get(Org, c.org_id)
        p = plan(o.plan)
        return {"period": utcnow().strftime("%Y-%m"), "usage": usage(s, o.id),
                "limits": {"api_calls": p.get("api_calls_month"), "facilities": p.get("facilities"), "seats": p.get("seats")}}


@router.get("/audit")
def get_audit(limit: int = 100, action: str = "", c: Ctx = Depends(role_at_least("admin"))):
    with session_scope() as s:
        q = select(AuditLog).where(AuditLog.org_id == c.org_id)
        if action:
            q = q.where(AuditLog.action.like(f"{action}%"))
        rows = s.execute(q.order_by(AuditLog.at.desc()).limit(min(limit, 1000))).scalars().all()
        return {"entries": [to_dict(r) for r in rows], "chain": verify_audit_chain(s, c.org_id)}


@router.get("/jobs")
def jobs(limit: int = 30, c: Ctx = Depends(org_ctx)):
    with session_scope() as s:
        rows = s.execute(select(Job).where(Job.org_id == c.org_id).order_by(Job.created_at.desc()).limit(limit)).scalars().all()
        return [to_dict(j) for j in rows]


@router.get("/jobs/{jid}")
def job(jid: str, c: Ctx = Depends(org_ctx)):
    with session_scope() as s:
        j = s.get(Job, jid)
        if not j or j.org_id != c.org_id:
            raise HTTPException(404, "Not found")
        return to_dict(j)


# ------------------------------------------------------------------ billing
@router.get("/billing")
def get_billing(c: Ctx = Depends(org_ctx)):
    st = get_settings()
    with session_scope() as s:
        o = s.get(Org, c.org_id)
        subs = s.execute(select(Subscription).where(Subscription.org_id == o.id).order_by(Subscription.created_at.desc()).limit(10)).scalars().all()
        inv = s.execute(select(Invoice).where(Invoice.org_id == o.id).order_by(Invoice.created_at.desc()).limit(24)).scalars().all()
        return {"plan": o.plan, "status": o.status, "modules": o.modules, "currency": o.currency,
                "trial_ends_at": aware(o.trial_ends_at).isoformat() if o.trial_ends_at else None,
                "provider": st.billing_provider, "subscriptions": [to_dict(x) for x in subs], "invoices": [to_dict(x) for x in inv],
                "catalog": public_catalog(o.currency)}


class CheckoutIn(BaseModel):
    plan: str
    modules: list[str]
    interval: str = "month"


@router.post("/billing/checkout")
def checkout(body: CheckoutIn, c: Ctx = Depends(role_at_least("owner"))):
    try:
        return billing.start_checkout(c.org_id, body.plan, body.modules, body.interval, c.email)
    except (billing.BillingError, ValueError, KeyError) as e:
        raise HTTPException(422, str(e))


class ConfirmIn(BaseModel):
    reference: str


@router.post("/billing/confirm")
def confirm(body: ConfirmIn, c: Ctx = Depends(role_at_least("owner"))):
    try:
        return billing.confirm_reference(body.reference, c.email) if get_settings().billing_provider != "manual" else {"status": "pending"}
    except billing.BillingError as e:
        raise HTTPException(422, str(e))


class ModulesIn(BaseModel):
    modules: list[str]


@router.post("/billing/modules")
def set_modules(body: ModulesIn, c: Ctx = Depends(role_at_least("owner"))):
    try:
        return billing.change_modules(c.org_id, body.modules, c.email)
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.post("/billing/cancel")
def cancel(c: Ctx = Depends(role_at_least("owner"))):
    billing.cancel(c.org_id, c.email)
    return {"ok": True}


class NewOrgIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    modules: list[str] = Field(default_factory=lambda: ["optimus", "sentinel"])


@router.post("/new")
def new_org(body: NewOrgIn, c: Ctx = Depends(current)):
    """Create an additional workspace (e.g. a subsidiary). Starts on a Modules trial with the two modules chosen."""
    from ..plans import validate_modules
    from .auth import _slug

    st = get_settings()
    try:
        mods = validate_modules("modules", body.modules)
    except ValueError as e:
        raise HTTPException(422, str(e))
    with session_scope() as s:
        o = Org(name=body.name.strip(), slug=_slug(body.name, s), plan="modules", modules=mods, status="trialing",
                trial_ends_at=utcnow() + timedelta(days=st.trial_days), onboarding={"profile": True})
        s.add(o)
        s.flush()
        s.add(Membership(org_id=o.id, user_id=c.user_id, role="owner"))
        audit(s, o.id, c.email, "org.created", o.slug, {"plan": "modules", "modules": mods})
        return {"id": o.id}
