"""Request context: who is calling (session cookie or API key), for which organisation, with which role and entitlements."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select

from .db import ApiKey, Membership, Org, User, aware, session_scope, utcnow
from .plans import MODULES, ROLE_RANK, plan
from .security import limiter, read_session, sha256
from .services import meter, usage
from .settings import get_settings

SESSION_COOKIE = "ogp_session"
CSRF_COOKIE = "ogp_csrf"
SAFE = {"GET", "HEAD", "OPTIONS"}


@dataclass
class Ctx:
    user_id: Optional[str]
    email: str
    org_id: Optional[str]
    role: str
    via: str                                  # session | api_key
    is_superadmin: bool = False
    org: dict[str, Any] = field(default_factory=dict)
    scopes: list[str] = field(default_factory=list)
    mfa: bool = False
    ip: str = ""

    @property
    def actor(self) -> str:
        return self.email

    def has_module(self, mid: str) -> bool:
        return mid in (self.org.get("modules") or [])


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    return (fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else ""))


def _org_dict(o: Org) -> dict[str, Any]:
    return {"id": o.id, "name": o.name, "slug": o.slug, "plan": o.plan, "status": o.status, "modules": list(o.modules or []),
            "trial_ends_at": aware(o.trial_ends_at).isoformat() if o.trial_ends_at else None, "settings": dict(o.settings or {}),
            "currency": o.currency, "country": o.country, "region": o.region}


def optional_ctx(request: Request) -> Optional[Ctx]:
    ip = client_ip(request)
    key = request.headers.get("x-api-key")
    auth = request.headers.get("authorization", "")
    if not key and auth.lower().startswith("bearer ogp_"):
        key = auth[7:].strip()
    if key:
        if not limiter.hit("key:" + key[:16], get_settings().rate_limit_per_minute, 60):
            raise HTTPException(429, "Rate limit exceeded")
        with session_scope() as s:
            k = s.execute(select(ApiKey).where(ApiKey.key_hash == sha256(key), ApiKey.revoked_at.is_(None))).scalar_one_or_none()
            if not k:
                raise HTTPException(401, "Invalid API key")
            o = s.get(Org, k.org_id)
            k.last_used_at = utcnow()
            return Ctx(None, f"api-key:{k.prefix}", o.id, "analyst" if "write" in (k.scopes or []) or "*" in (k.scopes or []) else "viewer",
                       "api_key", org=_org_dict(o), scopes=list(k.scopes or []), ip=ip)
    tok = request.cookies.get(SESSION_COOKIE)
    if not tok and auth.lower().startswith("bearer "):
        tok = auth[7:].strip()
    if not tok:
        return None
    data = read_session(tok)
    if not data:
        return None
    if request.method not in SAFE and request.cookies.get(SESSION_COOKIE):
        # double-submit CSRF check for cookie-authenticated writes
        if not request.headers.get("x-csrf-token") or request.headers.get("x-csrf-token") != request.cookies.get(CSRF_COOKIE):
            raise HTTPException(403, "Missing or invalid CSRF token")
    with session_scope() as s:
        u = s.get(User, data["sub"])
        if not u or u.disabled:
            return None
        org_id, role, org = data.get("org"), "", {}
        if org_id:
            m = s.execute(select(Membership).where(Membership.org_id == org_id, Membership.user_id == u.id)).scalar_one_or_none()
            o = s.get(Org, org_id)
            if m and o:
                role, org = m.role, _org_dict(o)
            elif not u.is_superadmin:
                org_id = None
            elif o:
                role, org = "admin", _org_dict(o)
        return Ctx(u.id, u.email, org_id, role, "session", is_superadmin=u.is_superadmin, org=org, mfa=bool(data.get("mfa")), ip=ip)


def current(request: Request) -> Ctx:
    c = optional_ctx(request)
    if not c:
        raise HTTPException(401, "Sign in required")
    return c


def org_ctx(c: Ctx = Depends(current)) -> Ctx:
    if not c.org_id:
        raise HTTPException(409, "Create or select an organisation first")
    st = c.org.get("status")
    if st in ("suspended", "cancelled"):
        raise HTTPException(402, f"Organisation is {st}. Contact support or update billing.")
    if st == "trialing" and c.org.get("trial_ends_at"):
        from datetime import datetime

        if datetime.fromisoformat(c.org["trial_ends_at"]) < utcnow():
            raise HTTPException(402, "Your free trial has ended. Choose a payment method under Settings > Billing to continue.")
    if c.via == "session" and c.org.get("settings", {}).get("require_mfa") and not c.mfa:
        raise HTTPException(403, "Your organisation requires two-factor authentication. Set it up under your profile.")
    return c


def role_at_least(min_role: str) -> Callable[[Ctx], Ctx]:
    def dep(c: Ctx = Depends(org_ctx)) -> Ctx:
        if c.is_superadmin:
            return c
        if ROLE_RANK.get(c.role, 0) < ROLE_RANK[min_role]:
            raise HTTPException(403, f"Requires the {min_role} role or higher")
        return c
    return dep


def module(mid: str, write: bool = False, metric: Optional[str] = None) -> Callable[..., Ctx]:
    name = next((m["name"] for m in MODULES if m["id"] == mid), mid)

    def dep(request: Request, c: Ctx = Depends(org_ctx)) -> Ctx:
        if not c.has_module(mid) and not c.is_superadmin:
            raise HTTPException(403, f"{name} is not included in your plan. Upgrade under Settings > Billing.")
        if c.via == "api_key" and not ({"*", mid} & set(c.scopes)):
            raise HTTPException(403, f"API key is not scoped for {mid}")
        is_write = write or request.method not in SAFE
        if is_write and c.role == "viewer" and not c.is_superadmin:
            raise HTTPException(403, "Viewers have read-only access")
        if c.role == "investigator" and mid not in ("whistleblower", "grievances"):
            raise HTTPException(403, "Investigators can only use the whistleblower and grievance modules")
        if c.via == "api_key":
            with session_scope() as s:
                limit = plan(c.org["plan"]).get("api_calls_month")
                if limit and usage(s, c.org_id).get("api_calls", 0) >= limit:
                    raise HTTPException(429, "Monthly API call quota reached for your plan")
                meter(s, c.org_id, "api_calls")
        if metric:
            with session_scope() as s:
                meter(s, c.org_id, metric)
        return c
    return dep


def superadmin(c: Ctx = Depends(current)) -> Ctx:
    if not c.is_superadmin:
        raise HTTPException(403, "DataForge staff only")
    return c
