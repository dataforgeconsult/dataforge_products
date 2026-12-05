"""Privacy data mesh (NDPR / GDPR).

* Tokenisation: deterministic, format-preserving tokens (digits stay digits, letters stay letters, separators and e-mail
  domains are kept) keyed per organisation, so tokenised datasets still join across domains.  The original value is
  encrypted in a vault; erasing a data subject crypto-shreds their vault entries so tokens can never be reversed again.
* Policy engine: ordered allow / mask / deny rules over role, purpose, data domain and classification, with consent
  checks.  If DFRE_OPA_URL is set, decisions are delegated to Open Policy Agent (same input document).
* Consent ledger and data-subject requests (access, erasure, rectification) with statutory due dates.
"""
from __future__ import annotations

import hashlib
import hmac
from datetime import timedelta
from typing import Any, Optional

import httpx
from sqlalchemy import select

from ..db import (Consent, DataDomain, DataRequest, Policy, Tenant, Ticket, Title, VaultToken, session_scope, to_dict, utcnow)
from ..security import decrypt, derive, encrypt
from ..services import audit
from ..settings import get_settings

CLASSIFICATIONS = ["public", "internal", "confidential", "pii", "sensitive_pii"]
DEFAULT_DOMAINS = [
    {"name": "property", "description": "Golden property records, listings and valuations",
     "products": [{"name": "golden_properties", "fields": [{"name": "name", "classification": "public"}, {"name": "lat", "classification": "internal"},
                                                           {"name": "list_price", "classification": "confidential"}]}]},
    {"name": "tenancy", "description": "Tenants, payments and risk scores",
     "products": [{"name": "tenants", "fields": [{"name": "name", "classification": "pii"}, {"name": "phone", "classification": "pii"},
                                                 {"name": "income_monthly", "classification": "sensitive_pii"}, {"name": "score", "classification": "confidential"}]}]},
    {"name": "registry", "description": "Land titles and ownership history",
     "products": [{"name": "titles", "fields": [{"name": "owner_name", "classification": "pii"}, {"name": "title_no", "classification": "internal"}]}]},
    {"name": "operations", "description": "Maintenance tickets and field data",
     "products": [{"name": "tickets", "fields": [{"name": "reporter", "classification": "pii"}, {"name": "text", "classification": "internal"}]}]},
]
DEFAULT_POLICIES = [
    {"name": "Owners and admins see PII for operations", "effect": "allow", "priority": 10,
     "rule": {"roles": ["owner", "admin"], "classifications": ["pii"], "purposes": ["operations", "support", "dsar"]}},
    {"name": "Credit scoring needs consent", "effect": "allow", "priority": 20,
     "rule": {"roles": ["owner", "admin", "analyst"], "classifications": ["sensitive_pii", "pii"], "purposes": ["credit_scoring"], "require_consent": True}},
    {"name": "Analysts get masked PII", "effect": "mask", "priority": 50, "rule": {"roles": ["analyst"], "classifications": ["pii", "sensitive_pii"]}},
    {"name": "Marketing requires consent", "effect": "allow", "priority": 30,
     "rule": {"classifications": ["pii"], "purposes": ["marketing"], "require_consent": True}},
    {"name": "Default deny for personal data", "effect": "deny", "priority": 1000, "rule": {"classifications": ["pii", "sensitive_pii"]}},
]


def _key(org_id: str) -> bytes:
    return derive("tokenize:" + org_id)


def _stream(key: bytes, msg: str, n: int) -> bytes:
    out, i = b"", 0
    while len(out) < n:
        out += hmac.new(key, f"{i}|{msg}".encode(), hashlib.sha256).digest()
        i += 1
    return out[:n]


def fpe_token(org_id: str, field: str, value: str) -> str:
    value = str(value).strip()
    norm = value.lower() if "@" in value else value
    local, _, domain = norm.partition("@") if "@" in norm else (norm, "", "")
    ks = _stream(_key(org_id), f"{field}|{norm}", len(local) + 4)
    out = []
    for ch, b in zip(local, ks):
        if ch.isdigit():
            out.append(str(b % 10))
        elif ch.isalpha():
            c = chr(ord("a") + b % 26)
            out.append(c.upper() if ch.isupper() else c)
        else:
            out.append(ch)
    tok = "".join(out)
    # keep well-known prefixes (country codes) so formats validate downstream
    if field in ("phone",) and value.startswith("+") and len(value) > 4:
        tok = value[:4] + tok[4:]
    if domain:
        tok += "@" + domain
    tag = ks[-4:].hex()[:4]
    return f"tk_{tag}_{tok}" if field not in ("phone", "email") else tok


def subject_token(org_id: str, identity: str) -> str:
    return "subj_" + hmac.new(_key(org_id), ("subject|" + identity.strip().lower()).encode(), hashlib.sha256).hexdigest()[:24]


def tokenize(org_id: str, field: str, value: str, subject: Optional[str] = None) -> str:
    if value in (None, ""):
        return ""
    tok = fpe_token(org_id, field, value)
    subj = subject_token(org_id, subject or value)
    with session_scope() as s:
        row = s.execute(select(VaultToken).where(VaultToken.org_id == org_id, VaultToken.token == tok)).scalar_one_or_none()
        if row is None:
            s.add(VaultToken(org_id=org_id, token=tok, field=field, ciphertext=encrypt(str(value), "vault"), subject_token=subj))
        elif row.erased_at:
            row.ciphertext, row.erased_at, row.subject_token = encrypt(str(value), "vault"), None, subj
    return tok


def detokenize(org_id: str, token: str) -> Optional[str]:
    with session_scope() as s:
        row = s.execute(select(VaultToken).where(VaultToken.org_id == org_id, VaultToken.token == token)).scalar_one_or_none()
        if not row or row.erased_at or not row.ciphertext:
            return None
        return decrypt(row.ciphertext, "vault")


def mask(value: str) -> str:
    v = str(value or "")
    if "@" in v:
        a, _, d = v.partition("@")
        return (a[:1] + "***@" + d) if a else v
    return (v[:2] + "*" * max(0, len(v) - 4) + v[-2:]) if len(v) > 4 else "****"


# ------------------------------------------------------------------ policy engine
def ensure_defaults(org_id: str):
    with session_scope() as s:
        if not s.execute(select(DataDomain.id).where(DataDomain.org_id == org_id)).first():
            for d in DEFAULT_DOMAINS:
                s.add(DataDomain(org_id=org_id, **d))
        if not s.execute(select(Policy.id).where(Policy.org_id == org_id)).first():
            for p in DEFAULT_POLICIES:
                s.add(Policy(org_id=org_id, **p))


def has_consent(s, org_id: str, subj: str, purpose: str) -> bool:
    row = s.execute(select(Consent).where(Consent.org_id == org_id, Consent.subject_token == subj, Consent.purpose == purpose)
                    .order_by(Consent.at.desc()).limit(1)).scalar_one_or_none()
    return bool(row and row.granted)


def decide(org_id: str, role: str, purpose: str, classification: str, domain: str = "", subject: str = "") -> dict[str, Any]:
    inp = {"role": role, "purpose": purpose, "classification": classification, "domain": domain, "subject": subject}
    st = get_settings()
    if st.opa_url:
        try:
            r = httpx.post(st.opa_url, json={"input": {**inp, "org_id": org_id}}, timeout=5)
            res = r.json().get("result") or {}
            return {"effect": res.get("effect", "deny"), "policy": res.get("policy", "opa"), "engine": "opa", "input": inp}
        except Exception as e:
            return {"effect": "deny", "policy": "opa-unreachable", "engine": "opa", "error": str(e), "input": inp}
    if classification in ("public", "internal"):
        return {"effect": "allow", "policy": "non-personal data", "engine": "builtin", "input": inp}
    ensure_defaults(org_id)
    with session_scope() as s:
        pols = s.execute(select(Policy).where(Policy.org_id == org_id, Policy.enabled.is_(True)).order_by(Policy.priority)).scalars().all()
        for p in pols:
            r = p.rule or {}
            if r.get("roles") and role not in r["roles"]:
                continue
            if r.get("purposes") and purpose not in r["purposes"]:
                continue
            if r.get("classifications") and classification not in r["classifications"]:
                continue
            if r.get("domains") and domain not in r["domains"]:
                continue
            if r.get("require_consent"):
                if not subject or not has_consent(s, org_id, subject, purpose):
                    continue   # rule needs consent we don't have: fall through to stricter rules
            return {"effect": p.effect, "policy": p.name, "engine": "builtin", "input": inp}
    return {"effect": "deny", "policy": "no matching policy", "engine": "builtin", "input": inp}


def reveal(org_id: str, token: str, role: str, purpose: str, actor: str, classification: str = "pii") -> dict[str, Any]:
    with session_scope() as s:
        row = s.execute(select(VaultToken).where(VaultToken.org_id == org_id, VaultToken.token == token)).scalar_one_or_none()
        subj = row.subject_token if row else ""
    d = decide(org_id, role, purpose, classification, subject=subj)
    val = detokenize(org_id, token) if d["effect"] in ("allow", "mask") else None
    out = {"token": token, "decision": d, "value": (mask(val) if d["effect"] == "mask" and val else (val if d["effect"] == "allow" else None)),
           "erased": bool(row and row.erased_at)}
    with session_scope() as s:
        audit(s, org_id, actor, "privacy.reveal", token, {"purpose": purpose, "effect": d["effect"], "policy": d["policy"]})
    return out


def record_consent(org_id: str, identity: str, purpose: str, granted: bool, source: str, actor: str, lawful_basis: str = "consent") -> dict[str, Any]:
    subj = identity if identity.startswith("subj_") else subject_token(org_id, identity)
    with session_scope() as s:
        c = Consent(org_id=org_id, subject_token=subj, purpose=purpose, granted=granted, source=source, lawful_basis=lawful_basis)
        s.add(c)
        audit(s, org_id, actor, "privacy.consent_" + ("granted" if granted else "withdrawn"), subj, {"purpose": purpose, "source": source})
        s.flush()
        return to_dict(c)


def open_request(org_id: str, kind: str, identity: str, actor: str) -> dict[str, Any]:
    if kind not in ("access", "erasure", "rectification", "portability"):
        raise ValueError("kind must be access, erasure, rectification or portability")
    subj = identity if identity.startswith("subj_") else subject_token(org_id, identity)
    with session_scope() as s:
        r = DataRequest(org_id=org_id, kind=kind, subject_token=subj, due_at=utcnow() + timedelta(days=30))
        s.add(r)
        audit(s, org_id, actor, "privacy.request_opened", subj, {"kind": kind})
        s.flush()
        return to_dict(r)


def fulfil_request(org_id: str, rid: str, actor: str) -> dict[str, Any]:
    with session_scope() as s:
        r = s.get(DataRequest, rid)
        if not r or r.org_id != org_id:
            raise KeyError(rid)
        toks = s.execute(select(VaultToken).where(VaultToken.org_id == org_id, VaultToken.subject_token == r.subject_token)).scalars().all()
        tokset = {t.token for t in toks}
        tenants = s.execute(select(Tenant).where(Tenant.org_id == org_id, (Tenant.name_token.in_(tokset)) | (Tenant.phone_token.in_(tokset)))).scalars().all() if tokset else []
        titles = s.execute(select(Title).where(Title.org_id == org_id, Title.owner_token.in_(tokset))).scalars().all() if tokset else []
        tickets = s.execute(select(Ticket).where(Ticket.org_id == org_id, Ticket.reporter.in_(tokset))).scalars().all() if tokset else []
        consents = s.execute(select(Consent).where(Consent.org_id == org_id, Consent.subject_token == r.subject_token)).scalars().all()
        result: dict[str, Any] = {"tokens": len(toks), "tenancies": len(tenants), "titles": len(titles), "tickets": len(tickets), "consents": len(consents)}
        if r.kind in ("access", "portability"):
            result["export"] = {
                "personal_data": [{"field": t.field, "value": decrypt(t.ciphertext, "vault") if not t.erased_at else None} for t in toks],
                "tenancies": [{"ref": t.ref, "property": t.property_name, "monthly_rent": t.monthly_rent, "risk_band": t.band} for t in tenants],
                "titles": [{"title_no": t.title_no, "lga": t.lga, "status": t.status} for t in titles],
                "tickets": [{"number": t.number, "category": t.category, "status": t.status} for t in tickets],
                "consents": [{"purpose": c.purpose, "granted": c.granted, "at": to_dict(c)["at"]} for c in consents]}
        elif r.kind == "erasure":
            for t in toks:
                t.ciphertext, t.erased_at = "", utcnow()      # crypto-shred: tokens stay for referential integrity, can never be reversed
            for t in tickets:
                t.text = "[erased at data subject's request]"
            result["erased_tokens"] = len(toks)
            result["note"] = "Land-title ledger entries are retained under legal obligation; the owner identity behind them is no longer recoverable."
        r.status, r.result, r.closed_at = "completed", result, utcnow()
        audit(s, org_id, actor, "privacy.request_completed", r.subject_token, {"kind": r.kind, **{k: v for k, v in result.items() if k != "export"}})
        return to_dict(r)
