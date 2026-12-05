"""Sign-up (with tier selection), sign-in with optional TOTP, email verification, password reset, invites, SSO (OIDC)."""
from __future__ import annotations

import re
from datetime import timedelta
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..db import EmailToken, Invite, Lead, Membership, Org, User, aware, session_scope, to_dict, utcnow
from ..deps import CSRF_COOKIE, SESSION_COOKIE, Ctx, client_ip, current, optional_ctx
from ..plans import MODULE_IDS, plan, validate_modules
from ..security import (decrypt, encrypt, hash_password, issue_session, limiter, new_totp_secret, password_problems, random_token,
                        read_state, sha256, sign_state, totp_uri, verify_password, verify_totp)
from ..services import audit, emit, send_email
from ..settings import get_settings

router = APIRouter(prefix="/api/auth", tags=["auth"])
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[A-Za-z]{2,}$")


def _email(e: str) -> str:
    e = (e or "").strip().lower()
    if not EMAIL_RE.match(e):
        raise HTTPException(422, "Enter a valid email address")
    return e


def _slug(name: str, s) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "org"
    slug, i = base, 1
    while s.execute(select(Org.id).where(Org.slug == slug)).first():
        i += 1
        slug = f"{base}-{i}"
    return slug


def _set_session(resp: Response, user_id: str, org_id: Optional[str], mfa: bool = False):
    st = get_settings()
    tok = issue_session(user_id, org_id, mfa)
    resp.set_cookie(SESSION_COOKIE, tok, httponly=True, secure=st.cookie_secure, samesite="lax", max_age=st.session_hours * 3600, path="/")
    resp.set_cookie(CSRF_COOKIE, random_token(16), httponly=False, secure=st.cookie_secure, samesite="lax", max_age=st.session_hours * 3600, path="/")


def _email_token(s, user_id: str, purpose: str, hours: int) -> str:
    tok = random_token()
    s.add(EmailToken(user_id=user_id, purpose=purpose, token_hash=sha256(tok), expires_at=utcnow() + timedelta(hours=hours)))
    return tok


def _orgs_for(s, user_id: str) -> list[dict[str, Any]]:
    rows = s.execute(select(Org, Membership.role).join(Membership, Membership.org_id == Org.id).where(Membership.user_id == user_id)
                     .order_by(Org.created_at)).all()
    return [{"id": o.id, "name": o.name, "slug": o.slug, "plan": o.plan, "status": o.status, "role": r} for o, r in rows]


def me_payload(c: Ctx) -> dict[str, Any]:
    with session_scope() as s:
        u = s.get(User, c.user_id) if c.user_id else None
        return {"user": {"id": u.id, "email": u.email, "name": u.name, "email_verified": u.email_verified, "mfa_enabled": u.mfa_enabled,
                         "is_superadmin": u.is_superadmin} if u else {"email": c.email},
                "org": c.org or None, "role": c.role, "via": c.via, "mfa": c.mfa,
                "orgs": _orgs_for(s, u.id) if u else []}


# ------------------------------------------------------------------ sign up
class SignupIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    email: str
    password: str
    company: str = Field(min_length=2, max_length=200)
    country: str = "NG"
    segment: str = ""
    size: str = ""
    phone: str = ""
    plan: str = "starter"
    modules: list[str] = []
    currency: str = "NGN"
    interval: str = "month"
    accept_terms: bool = False
    message: str = ""


@router.post("/signup")
def signup(body: SignupIn, request: Request, response: Response):
    st = get_settings()
    if not st.signup_enabled:
        raise HTTPException(403, "Self-service sign-up is disabled. Contact sales.")
    if not body.accept_terms:
        raise HTTPException(422, "Please accept the terms of service and privacy notice")
    ip = client_ip(request)
    if not limiter.hit("signup:" + ip, st.signup_rate_per_hour, 3600):
        raise HTTPException(429, "Too many sign-ups from this network. Try again later.")
    email = _email(body.email)
    probs = password_problems(body.password, email)
    if probs:
        raise HTTPException(422, "Password needs " + "; ".join(probs))
    try:
        p = plan(body.plan)
        mods = validate_modules(body.plan, body.modules) if body.plan != "enterprise" else list(MODULE_IDS)
    except KeyError:
        raise HTTPException(422, "Unknown plan")
    except ValueError as e:
        raise HTTPException(422, str(e))
    cur = body.currency.upper() if body.currency.upper() in ("NGN", "USD") else "NGN"
    with session_scope() as s:
        if s.execute(select(User.id).where(func.lower(User.email) == email)).first():
            raise HTTPException(409, "An account with this email already exists. Sign in instead.")
        u = User(email=email, name=body.name.strip(), password_hash=hash_password(body.password),
                 is_superadmin=email in [e.lower() for e in st.superadmin_emails])
        s.add(u)
        s.flush()
        o = Org(name=body.company.strip(), slug=_slug(body.company, s), country=(body.country or "NG")[:2].upper(), segment=body.segment,
                size=body.size, plan=body.plan, modules=mods, currency=cur, status="trialing",
                trial_ends_at=utcnow() + timedelta(days=st.trial_days),
                onboarding={"profile": True, "modules": True}, settings={"billing_interval": body.interval})
        s.add(o)
        s.flush()
        s.add(Membership(org_id=o.id, user_id=u.id, role="owner"))
        if body.plan == "enterprise":
            s.add(Lead(company=o.name, name=u.name, email=email, phone=body.phone, country=o.country, plan="enterprise", modules=mods,
                       message=body.message, org_id=o.id))
        tok = _email_token(s, u.id, "verify", 72)
        audit(s, o.id, email, "org.created", o.slug, {"plan": body.plan, "modules": mods}, ip)
        uid, oid, org_name = u.id, o.id, o.name
    send_email(email, f"Verify your email for {st.product_name}",
               f"Hi {body.name},\n\nConfirm your email to finish setting up {org_name}:\n{st.base_url}/verify-email?token={tok}\n\n"
               f"Your {p['name']} trial runs for {st.trial_days} days.\n\n{st.company_name}")
    if body.plan == "enterprise":
        send_email(st.sales_notify_email, f"Enterprise sign-up: {body.company}",
                   f"{body.name} <{email}> {body.phone}\nCountry: {body.country}\nSegment: {body.segment} Size: {body.size}\n\n{body.message}")
    emit("org.signed_up", {"org_id": oid, "plan": body.plan})
    _set_session(response, uid, oid)
    return {"ok": True, "org_id": oid, "verify_required": True}


class LeadIn(BaseModel):
    company: str
    name: str
    email: str
    phone: str = ""
    country: str = "NG"
    modules: list[str] = []
    message: str = ""


@router.post("/contact-sales")
def contact_sales(body: LeadIn, request: Request):
    if not limiter.hit("lead:" + client_ip(request), 20, 3600):
        raise HTTPException(429, "Too many requests")
    email = _email(body.email)
    with session_scope() as s:
        s.add(Lead(company=body.company, name=body.name, email=email, phone=body.phone, country=body.country[:2].upper(),
                   modules=[m for m in body.modules if m in MODULE_IDS], message=body.message))
    send_email(get_settings().sales_notify_email, f"Sales enquiry: {body.company}", f"{body.name} <{email}> {body.phone}\n\n{body.message}")
    return {"ok": True}


# ------------------------------------------------------------------ sign in
class LoginIn(BaseModel):
    email: str
    password: str
    code: str = ""


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response):
    email = (body.email or "").strip().lower()
    ip = client_ip(request)
    if not limiter.hit("login:" + email, get_settings().login_max_attempts, 900) or not limiter.hit("loginip:" + ip, 60, 900):
        raise HTTPException(429, "Too many sign-in attempts. Wait 15 minutes or reset your password.")
    with session_scope() as s:
        u = s.execute(select(User).where(func.lower(User.email) == email)).scalar_one_or_none()
        if not u or u.disabled or not verify_password(body.password, u.password_hash):
            audit(s, None, email, "auth.login_failed", "", {}, ip)
            raise HTTPException(401, "Email or password is incorrect")
        if u.mfa_enabled:
            if not body.code:
                return {"mfa_required": True}
            if not verify_totp(decrypt(u.mfa_secret, "mfa"), body.code):
                raise HTTPException(401, "That code is not valid. Use the current code from your authenticator app.")
        orgs = _orgs_for(s, u.id)
        org_id = orgs[0]["id"] if orgs else None
        u.last_login_at = utcnow()
        audit(s, org_id, email, "auth.login", "", {"mfa": u.mfa_enabled}, ip)
        uid, mfa = u.id, u.mfa_enabled
    limiter.reset("login:" + email)
    _set_session(response, uid, org_id, mfa)
    return {"ok": True}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(request: Request):
    c = optional_ctx(request)
    if not c:
        return {"user": None}
    return me_payload(c)


class SwitchIn(BaseModel):
    org_id: str


@router.post("/switch-org")
def switch_org(body: SwitchIn, response: Response, c: Ctx = Depends(current)):
    with session_scope() as s:
        ok = s.execute(select(Membership.id).where(Membership.org_id == body.org_id, Membership.user_id == c.user_id)).first()
        if not ok and not c.is_superadmin:
            raise HTTPException(403, "You are not a member of that organisation")
    _set_session(response, c.user_id, body.org_id, c.mfa)
    return {"ok": True}


# ------------------------------------------------------------------ email verification / password reset
class TokenIn(BaseModel):
    token: str


@router.post("/verify-email")
def verify_email(body: TokenIn):
    with session_scope() as s:
        t = s.execute(select(EmailToken).where(EmailToken.token_hash == sha256(body.token), EmailToken.purpose == "verify")).scalar_one_or_none()
        if not t or t.used_at or aware(t.expires_at) < utcnow():
            raise HTTPException(400, "This link is invalid or has expired. Request a new one from your profile.")
        t.used_at = utcnow()
        s.get(User, t.user_id).email_verified = True
    return {"ok": True}


@router.post("/resend-verification")
def resend(c: Ctx = Depends(current)):
    st = get_settings()
    with session_scope() as s:
        tok = _email_token(s, c.user_id, "verify", 72)
    send_email(c.email, "Verify your email", f"Confirm your email:\n{st.base_url}/verify-email?token={tok}")
    return {"ok": True}


class ForgotIn(BaseModel):
    email: str


@router.post("/forgot-password")
def forgot(body: ForgotIn, request: Request):
    if not limiter.hit("forgot:" + client_ip(request), 10, 3600):
        raise HTTPException(429, "Too many requests")
    st = get_settings()
    email = (body.email or "").strip().lower()
    with session_scope() as s:
        u = s.execute(select(User).where(func.lower(User.email) == email)).scalar_one_or_none()
        if u and not u.disabled:
            tok = _email_token(s, u.id, "reset", 1)
            send_email(email, "Reset your password", f"Reset your password (link valid for 1 hour):\n{st.base_url}/reset-password?token={tok}\n\n"
                                                     "If you didn't ask for this, ignore this email.")
    return {"ok": True}   # same answer either way: no account enumeration


class ResetIn(BaseModel):
    token: str
    password: str


@router.post("/reset-password")
def reset(body: ResetIn, request: Request):
    with session_scope() as s:
        t = s.execute(select(EmailToken).where(EmailToken.token_hash == sha256(body.token), EmailToken.purpose == "reset")).scalar_one_or_none()
        if not t or t.used_at or aware(t.expires_at) < utcnow():
            raise HTTPException(400, "This reset link is invalid or has expired")
        u = s.get(User, t.user_id)
        probs = password_problems(body.password, u.email)
        if probs:
            raise HTTPException(422, "Password needs " + "; ".join(probs))
        u.password_hash = hash_password(body.password)
        t.used_at = utcnow()
        audit(s, None, u.email, "auth.password_reset", "", {}, client_ip(request))
    return {"ok": True}


class ChangePwIn(BaseModel):
    current_password: str
    new_password: str


@router.post("/change-password")
def change_password(body: ChangePwIn, c: Ctx = Depends(current)):
    with session_scope() as s:
        u = s.get(User, c.user_id)
        if not verify_password(body.current_password, u.password_hash):
            raise HTTPException(401, "Current password is incorrect")
        probs = password_problems(body.new_password, u.email)
        if probs:
            raise HTTPException(422, "Password needs " + "; ".join(probs))
        u.password_hash = hash_password(body.new_password)
        audit(s, c.org_id, c.email, "auth.password_changed")
    return {"ok": True}


class ProfileIn(BaseModel):
    name: str


@router.patch("/profile")
def profile(body: ProfileIn, c: Ctx = Depends(current)):
    with session_scope() as s:
        s.get(User, c.user_id).name = body.name.strip()[:160]
    return {"ok": True}


# ------------------------------------------------------------------ MFA
@router.post("/mfa/setup")
def mfa_setup(c: Ctx = Depends(current)):
    secret = new_totp_secret()
    with session_scope() as s:
        u = s.get(User, c.user_id)
        u.mfa_secret = encrypt(secret, "mfa")
        u.mfa_enabled = False
    return {"secret": secret, "otpauth_uri": totp_uri(secret, c.email, get_settings().product_name)}


class CodeIn(BaseModel):
    code: str


@router.post("/mfa/enable")
def mfa_enable(body: CodeIn, response: Response, c: Ctx = Depends(current)):
    with session_scope() as s:
        u = s.get(User, c.user_id)
        if not u.mfa_secret or not verify_totp(decrypt(u.mfa_secret, "mfa"), body.code):
            raise HTTPException(400, "Code didn't match. Check the time on your phone and try the newest code.")
        u.mfa_enabled = True
        audit(s, c.org_id, c.email, "auth.mfa_enabled")
    _set_session(response, c.user_id, c.org_id, True)
    return {"ok": True}


@router.post("/mfa/disable")
def mfa_disable(body: CodeIn, c: Ctx = Depends(current)):
    with session_scope() as s:
        u = s.get(User, c.user_id)
        if u.mfa_enabled and not verify_totp(decrypt(u.mfa_secret, "mfa"), body.code):
            raise HTTPException(400, "Code didn't match")
        u.mfa_enabled, u.mfa_secret = False, None
        audit(s, c.org_id, c.email, "auth.mfa_disabled")
    return {"ok": True}


# ------------------------------------------------------------------ invites
@router.get("/invite/{token}")
def invite_info(token: str):
    with session_scope() as s:
        i = s.execute(select(Invite).where(Invite.token_hash == sha256(token))).scalar_one_or_none()
        if not i or i.accepted_at or aware(i.expires_at) < utcnow():
            raise HTTPException(404, "This invitation is invalid or has expired")
        o = s.get(Org, i.org_id)
        exists = bool(s.execute(select(User.id).where(func.lower(User.email) == i.email.lower())).first())
        return {"email": i.email, "role": i.role, "org": o.name, "account_exists": exists}


class AcceptIn(BaseModel):
    token: str
    name: str = ""
    password: str = ""


@router.post("/invite/accept")
def invite_accept(body: AcceptIn, request: Request, response: Response):
    c = optional_ctx(request)
    with session_scope() as s:
        i = s.execute(select(Invite).where(Invite.token_hash == sha256(body.token))).scalar_one_or_none()
        if not i or i.accepted_at or aware(i.expires_at) < utcnow():
            raise HTTPException(404, "This invitation is invalid or has expired")
        u = s.execute(select(User).where(func.lower(User.email) == i.email.lower())).scalar_one_or_none()
        if u:
            if not (c and c.user_id == u.id) and not verify_password(body.password, u.password_hash):
                raise HTTPException(401, "Sign in as " + i.email + " (or enter that account's password) to accept")
        else:
            probs = password_problems(body.password, i.email)
            if probs:
                raise HTTPException(422, "Password needs " + "; ".join(probs))
            u = User(email=i.email.lower(), name=body.name or i.email.split("@")[0], password_hash=hash_password(body.password), email_verified=True)
            s.add(u)
            s.flush()
        if not s.execute(select(Membership.id).where(Membership.org_id == i.org_id, Membership.user_id == u.id)).first():
            s.add(Membership(org_id=i.org_id, user_id=u.id, role=i.role))
        i.accepted_at = utcnow()
        audit(s, i.org_id, u.email, "team.invite_accepted", u.email, {"role": i.role})
        uid, oid, mfa = u.id, i.org_id, False
    _set_session(response, uid, oid, mfa)
    return {"ok": True}


# ------------------------------------------------------------------ SSO (OpenID Connect, authorization-code flow)
def _oidc_conf() -> dict[str, Any]:
    st = get_settings()
    if not (st.oidc_issuer and st.oidc_client_id):
        raise HTTPException(404, "Single sign-on is not configured")
    r = httpx.get(st.oidc_issuer.rstrip("/") + "/.well-known/openid-configuration", timeout=10)
    r.raise_for_status()
    return r.json()


@router.get("/sso/config")
def sso_config():
    st = get_settings()
    return {"enabled": bool(st.oidc_issuer and st.oidc_client_id)}


@router.get("/sso/start")
def sso_start():
    st = get_settings()
    conf = _oidc_conf()
    nonce = random_token(12)
    state = sign_state({"nonce": nonce})
    from urllib.parse import urlencode

    q = urlencode({"response_type": "code", "client_id": st.oidc_client_id, "redirect_uri": st.base_url + "/api/auth/sso/callback",
                   "scope": "openid email profile", "state": state, "nonce": nonce})
    return RedirectResponse(conf["authorization_endpoint"] + "?" + q)


@router.get("/sso/callback")
def sso_callback(code: str, state: str, request: Request):
    import jwt as pyjwt

    st = get_settings()
    stt = read_state(state)
    if not stt:
        raise HTTPException(400, "SSO session expired. Try again.")
    conf = _oidc_conf()
    tok = httpx.post(conf["token_endpoint"], data={"grant_type": "authorization_code", "code": code, "redirect_uri": st.base_url + "/api/auth/sso/callback",
                                                    "client_id": st.oidc_client_id, "client_secret": st.oidc_client_secret}, timeout=15).json()
    jwks = pyjwt.PyJWKClient(conf["jwks_uri"])
    idt = tok.get("id_token")
    key = jwks.get_signing_key_from_jwt(idt)
    claims = pyjwt.decode(idt, key.key, algorithms=["RS256", "ES256"], audience=st.oidc_client_id, issuer=conf["issuer"])
    if claims.get("nonce") != stt["nonce"]:
        raise HTTPException(400, "SSO nonce mismatch")
    email = (claims.get("email") or "").lower()
    if not email or (st.oidc_allowed_domains and email.split("@")[-1] not in st.oidc_allowed_domains):
        raise HTTPException(403, "This identity is not allowed to sign in")
    with session_scope() as s:
        u = s.execute(select(User).where(func.lower(User.email) == email)).scalar_one_or_none()
        if not u:
            raise HTTPException(403, "No account for " + email + ". Ask your administrator for an invitation.")
        u.sso_subject, u.email_verified, u.last_login_at = claims["sub"], True, utcnow()
        orgs = _orgs_for(s, u.id)
        audit(s, orgs[0]["id"] if orgs else None, email, "auth.sso_login", "", {}, client_ip(request))
        uid, oid = u.id, (orgs[0]["id"] if orgs else None)
    resp = RedirectResponse("/app")
    _set_session(resp, uid, oid, True)
    return resp
