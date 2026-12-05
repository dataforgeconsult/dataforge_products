"""F4 Cash reconciliation ledger.

Agents declare the cash they collected and how they remitted it. Money events arrive from Paga / OPay / bank webhooks (or CSV
statements). The matcher runs in passes, per agent, oldest first:
  1. reference  the declaration's reference appears in the event's provider reference or narration
  2. amount     one event within `cash_tolerance_minor` (default N200) and `cash_window_hours` (default 4 h) of the declaration
  3. split      two or three events in the window that add up to the declaration within tolerance
  4. closest    one event in the window within 15% of the declaration: matched, but recorded as a variance to explain
Duplicate provider references are flagged, never matched twice. When the window has passed, an unmatched declaration
becomes "missing_settlement" and an unmatched receipt "unexpected_receipt": both need a person.

Cash on hand is collections recorded in the field (orders) minus what has been remitted; a pickup is suggested when it is over
`cash_pickup_threshold_minor`, or is forecast to cross it within a day at the agent's recent collection rate.
"""
from __future__ import annotations

import hashlib
import hmac
import itertools
import re
from datetime import timedelta
from typing import Any, Optional

from sqlalchemy import func, select

from ..db import Agent, Capture, CashDeclaration, CashMatch, MoneyEvent, Org, session_scope, to_dict, utcnow, aware
from ..security import decrypt, encrypt, random_token
from ..services import audit
from .common import notify, org_settings, parse_dt, phone_norm

PROVIDERS = ("paga", "opay", "bank", "manual")
AGENT_CODE = re.compile(r"\b(AG-?\d{1,6})\b", re.I)


# ------------------------------------------------------------------ inputs
def declare(org_id: str, agent_id: str, amount_minor: int, channel: str, reference: str = "", note: str = "", declared_at=None, actor: str = "") -> dict[str, Any]:
    if amount_minor <= 0:
        raise ValueError("Amount must be positive")
    if channel not in ("paga", "opay", "bank", "cash_pickup"):
        raise ValueError("channel must be paga, opay, bank or cash_pickup")
    with session_scope() as s:
        a = s.get(Agent, agent_id)
        if not a or a.org_id != org_id:
            raise KeyError(agent_id)
        d = CashDeclaration(org_id=org_id, agent_id=agent_id, amount_minor=int(amount_minor), channel=channel, reference=reference.strip()[:80],
                            note=note[:1000], declared_at=parse_dt(declared_at) or utcnow())
        s.add(d)
        s.flush()
        audit(s, org_id, actor or a.email or a.code, "cash.declared", d.id, {"amount_minor": d.amount_minor, "channel": channel})
        return to_dict(d)


def _agent_by(s, org_id: str, provider: str, account: str, narration: str) -> Optional[str]:
    acc = phone_norm(account) or account.strip().lower()
    for a in s.execute(select(Agent).where(Agent.org_id == org_id)).scalars():
        for w in a.wallets or []:
            wa = phone_norm(str(w.get("account", ""))) or str(w.get("account", "")).strip().lower()
            if wa and wa == acc and (not w.get("provider") or w["provider"] == provider):
                return a.id
    m = AGENT_CODE.search(narration or "")
    if m:
        code = m.group(1).upper().replace("AG", "AG-").replace("--", "-")
        a = s.execute(select(Agent).where(Agent.org_id == org_id, func.upper(Agent.code) == code)).scalar_one_or_none()
        if a:
            return a.id
    return None


def normalise(provider: str, p: dict[str, Any]) -> dict[str, Any]:
    """Map a provider payload onto (ref, amount_minor, account, at, narration). Field names differ per provider and per
    contract version: the adapters below cover the common shapes and the generic one; check them against your contract."""
    def first(*keys):
        for k in keys:
            cur: Any = p
            for part in k.split("."):
                cur = cur.get(part) if isinstance(cur, dict) else None
            if cur not in (None, ""):
                return cur
        return None
    ref = first("reference", "transactionReference", "data.reference", "data.transactionId", "orderNo", "data.orderNo", "id", "ref")
    amount = first("amount_minor", "data.amount_minor")
    if amount is None:
        major = first("amount", "data.amount", "data.amount.total", "amount.total", "transactionAmount")
        if isinstance(major, dict):
            major = major.get("total") or major.get("value")
        cur = str(first("currency", "data.currency", "data.amount.currency") or "NGN").upper()
        if major is None:
            raise ValueError("amount missing")
        # OPay-style payloads quote kobo as an integer in `amount.total`; others quote naira with decimals
        amount = int(round(float(major))) if provider == "opay" and isinstance(major, int) and major >= 10_000 else int(round(float(major) * 100))
        if cur != "NGN":
            raise ValueError(f"Only NGN settlements are reconciled here (got {cur})")
    account = str(first("account", "payerPhoneNumber", "data.payer.phone", "sender.phone", "data.senderAccount", "customerPhone", "msisdn") or "")
    at = parse_dt(first("received_at", "transactionDate", "data.createdAt", "createdAt", "timestamp", "data.timestamp")) or utcnow()
    narration = str(first("narration", "description", "data.narration", "data.remark", "remark", "note") or "")
    if not ref:
        raise ValueError("reference missing")
    return {"ref": str(ref)[:120], "amount_minor": int(amount), "account": account[:80], "at": at, "narration": narration[:300]}


def ingest_event(org_id: str, provider: str, payload: dict[str, Any], agent_id: Optional[str] = None) -> dict[str, Any]:
    if provider not in PROVIDERS:
        raise ValueError("unknown provider")
    n = normalise(provider, payload)
    with session_scope() as s:
        ex = s.execute(select(MoneyEvent).where(MoneyEvent.org_id == org_id, MoneyEvent.provider == provider, MoneyEvent.provider_ref == n["ref"])).scalar_one_or_none()
        if ex:
            return {**to_dict(ex), "duplicate": True}      # webhooks are retried: the same reference is stored once
        aid = agent_id or _agent_by(s, org_id, provider, n["account"], n["narration"])
        e = MoneyEvent(org_id=org_id, provider=provider, provider_ref=n["ref"], account=n["account"], agent_id=aid, amount_minor=n["amount_minor"],
                       received_at=n["at"], narration=n["narration"], raw=payload, status="unmatched" if aid else "unassigned")
        s.add(e)
        s.flush()
        return to_dict(e)


# webhook secrets: one per organisation and provider, generated here and shown once in the console
def webhook_secret(org_id: str, provider: str, rotate: bool = False) -> Optional[str]:
    with session_scope() as s:
        o = s.get(Org, org_id)
        sec = dict((o.settings or {}).get("webhook_secrets") or {})
        if rotate or provider not in sec:
            if not rotate:
                return None
            raw = random_token(32)
            sec[provider] = encrypt(raw, "vault")
            o.settings = {**(o.settings or {}), "webhook_secrets": sec}
            return raw
        return decrypt(sec[provider], "vault")


def verify_signature(org_id: str, provider: str, raw: bytes, signature: str) -> bool:
    sec = webhook_secret(org_id, provider)
    if not sec or not signature:
        return False
    expected = hmac.new(sec.encode(), raw, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower().removeprefix("sha512="))


# ------------------------------------------------------------------ matching
def reconcile(org_id: str, actor: str = "system") -> dict[str, Any]:
    cfg = org_settings(org_id)
    tol, win = int(cfg["cash_tolerance_minor"]), timedelta(hours=float(cfg["cash_window_hours"]))
    now = utcnow()
    made = {"matched": 0, "variance": 0, "split": 0, "missing_settlement": 0, "unexpected_receipt": 0, "duplicate_ref": 0}
    alerts = []
    with session_scope() as s:
        decls = s.execute(select(CashDeclaration).where(CashDeclaration.org_id == org_id, CashDeclaration.status == "unmatched",
                                                        CashDeclaration.channel != "cash_pickup").order_by(CashDeclaration.declared_at)).scalars().all()
        events = s.execute(select(MoneyEvent).where(MoneyEvent.org_id == org_id, MoneyEvent.status == "unmatched").order_by(MoneyEvent.received_at)).scalars().all()
        free = {e.id: e for e in events}

        def match(d: CashDeclaration, evs: list[MoneyEvent], method: str):
            got = sum(e.amount_minor for e in evs)
            var = got - d.amount_minor
            status = "matched" if abs(var) <= tol else "variance"
            m = CashMatch(org_id=org_id, agent_id=d.agent_id, declaration_id=d.id, event_ids=[e.id for e in evs], declared_minor=d.amount_minor,
                          received_minor=got, variance_minor=var, status=status, method=method,
                          reason="" if status == "matched" else f"Received N{abs(var) / 100:,.2f} {'less' if var < 0 else 'more'} than declared")
            s.add(m)
            s.flush()
            d.status, d.match_id = ("matched" if status == "matched" else "variance"), m.id
            for e in evs:
                e.status, e.match_id = "matched", m.id
                free.pop(e.id, None)
            made["split" if method == "split" else status] += 1
            if status == "variance":
                alerts.append(m)

        # duplicate declarations quoting the same reference
        refs: dict[str, list[CashDeclaration]] = {}
        for d in decls:
            if d.reference:
                refs.setdefault(d.reference.upper(), []).append(d)
        for ref, ds in refs.items():
            for d in ds[1:]:
                m = CashMatch(org_id=org_id, agent_id=d.agent_id, declaration_id=d.id, declared_minor=d.amount_minor, status="duplicate_ref",
                              method="reference", reason=f"Reference {ref} was already declared")
                s.add(m)
                s.flush()
                d.status, d.match_id = "duplicate", m.id
                made["duplicate_ref"] += 1
                alerts.append(m)
        decls = [d for d in decls if d.status == "unmatched"]
        # pass 1: references
        for d in decls:
            if not d.reference:
                continue
            hit = [e for e in free.values() if e.agent_id in (d.agent_id, None) and (d.reference.upper() in e.provider_ref.upper() or d.reference.upper() in (e.narration or "").upper())]
            if hit:
                hit[0].agent_id = d.agent_id
                match(d, hit[:1], "reference")
        # pass 2: single event within tolerance and window
        for d in [x for x in decls if x.status == "unmatched"]:
            t = aware(d.declared_at)
            cands = [e for e in free.values() if e.agent_id == d.agent_id and abs(e.amount_minor - d.amount_minor) <= tol
                     and abs(aware(e.received_at) - t) <= win and (d.channel == "bank" or e.provider == d.channel or e.provider == "manual")]
            if cands:
                cands.sort(key=lambda e: (abs(aware(e.received_at) - t), abs(e.amount_minor - d.amount_minor)))
                match(d, cands[:1], "amount")
        # pass 3: split remittances
        for d in [x for x in decls if x.status == "unmatched"]:
            t = aware(d.declared_at)
            pool = [e for e in free.values() if e.agent_id == d.agent_id and abs(aware(e.received_at) - t) <= win and e.amount_minor < d.amount_minor][:12]
            done = False
            for k in (2, 3):
                for combo in itertools.combinations(pool, k):
                    if abs(sum(e.amount_minor for e in combo) - d.amount_minor) <= tol:
                        match(d, list(combo), "split")
                        done = True
                        break
                if done:
                    break
        # pass 4: the same agent and channel inside the window, within 15% - a short or over remittance, recorded as a variance
        for d in [x for x in decls if x.status == "unmatched"]:
            t = aware(d.declared_at)
            cands = [e for e in free.values() if e.agent_id == d.agent_id and abs(aware(e.received_at) - t) <= win
                     and (d.channel == "bank" or e.provider == d.channel) and abs(e.amount_minor - d.amount_minor) <= 0.15 * d.amount_minor]
            if cands:
                cands.sort(key=lambda e: abs(e.amount_minor - d.amount_minor))
                match(d, cands[:1], "closest")
        # expired windows
        for d in [x for x in decls if x.status == "unmatched" and now - aware(x.declared_at) > win]:
            m = CashMatch(org_id=org_id, agent_id=d.agent_id, declaration_id=d.id, declared_minor=d.amount_minor, variance_minor=-d.amount_minor,
                          status="missing_settlement", reason=f"No {d.channel} settlement within {win.total_seconds() / 3600:.0f} h of the declaration")
            s.add(m)
            s.flush()
            d.status, d.match_id = "missing", m.id
            made["missing_settlement"] += 1
            alerts.append(m)
        for e in [x for x in free.values() if x.agent_id and now - aware(x.received_at) > win]:
            m = CashMatch(org_id=org_id, agent_id=e.agent_id, event_ids=[e.id], received_minor=e.amount_minor, variance_minor=e.amount_minor,
                          status="unexpected_receipt", reason=f"{e.provider} receipt {e.provider_ref} with no declaration")
            s.add(m)
            s.flush()
            e.status, e.match_id = "matched", m.id
            made["unexpected_receipt"] += 1
        names = {a.id: a.name for a in s.execute(select(Agent).where(Agent.org_id == org_id)).scalars()}
        alert_rows = [(names.get(m.agent_id, ""), m.status, m.variance_minor) for m in alerts]
        audit(s, org_id, actor, "cash.reconciled", None, made)
    big = [a for a in alert_rows if a[1] in ("missing_settlement", "variance", "duplicate_ref")]
    if big:
        notify(org_id, "cash", f"Cash reconciliation: {len(big)} item(s) need review",
               {"items": [{"agent": n, "status": st, "variance_minor": v} for n, st, v in big[:20]]})
    return made


def resolve_match(org_id: str, mid: str, resolution: str, note: str, actor: str) -> dict[str, Any]:
    if resolution not in ("accepted", "written_off", "recovered"):
        raise ValueError("resolution must be accepted, written_off or recovered")
    with session_scope() as s:
        m = s.get(CashMatch, mid)
        if not m or m.org_id != org_id:
            raise KeyError(mid)
        m.resolution, m.resolved_by, m.note = resolution, actor, note[:1000]
        if m.declaration_id:
            d = s.get(CashDeclaration, m.declaration_id)
            if d:
                d.status = "resolved"
        audit(s, org_id, actor, f"cash.{resolution}", mid, {"variance_minor": m.variance_minor, "status": m.status})
        return to_dict(m)


# ------------------------------------------------------------------ views
def summary(org_id: str, days: int = 7) -> dict[str, Any]:
    now = utcnow()
    since = now - timedelta(days=days)
    with session_scope() as s:
        decls = s.execute(select(CashDeclaration).where(CashDeclaration.org_id == org_id, CashDeclaration.declared_at >= since)).scalars().all()
        events = s.execute(select(MoneyEvent).where(MoneyEvent.org_id == org_id, MoneyEvent.received_at >= since)).scalars().all()
        matches = s.execute(select(CashMatch).where(CashMatch.org_id == org_id, CashMatch.created_at >= since)).scalars().all()
        dmap = {d.id: d for d in decls}
    remitted = [d for d in decls if d.channel != "cash_pickup"]
    auto = [m for m in matches if m.status in ("matched", "variance") and m.declaration_id in dmap]
    emap = {e.id: e for e in events}
    hours = sorted(max(abs((aware(emap[e].received_at) - aware(dmap[m.declaration_id].declared_at)).total_seconds()) for e in m.event_ids if e in emap) / 3600
                   for m in auto if any(e in emap for e in (m.event_ids or [])))
    review = [m for m in matches if m.status != "matched" and not m.resolution]
    return {"declared_minor": sum(d.amount_minor for d in remitted), "received_minor": sum(e.amount_minor for e in events),
            "auto_matched_share": round(len([d for d in remitted if d.status == "matched"]) / len(remitted), 3) if remitted else None,
            "under_review_minor": sum(abs(m.variance_minor) for m in review), "open_items": len(review),
            "median_hours_to_settle": round(hours[len(hours) // 2], 2) if hours else None,
            "within_window_share": round(sum(1 for h in hours if h <= float(org_settings(org_id)["cash_window_hours"])) / len(hours), 3) if hours else None,
            "unassigned_events": sum(1 for e in events if e.status == "unassigned"),
            "by_status": {k: sum(1 for m in matches if m.status == k) for k in ("matched", "variance", "missing_settlement", "unexpected_receipt", "duplicate_ref")},
            "by_provider": {p: sum(e.amount_minor for e in events if e.provider == p) for p in PROVIDERS}}


def ledger(org_id: str, status: str = "", limit: int = 300) -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(CashDeclaration).where(CashDeclaration.org_id == org_id)
        if status:
            q = q.where(CashDeclaration.status == status)
        decls = s.execute(q.order_by(CashDeclaration.declared_at.desc()).limit(limit)).scalars().all()
        mids = [d.match_id for d in decls if d.match_id]
        matches = {m.id: m for m in s.execute(select(CashMatch).where(CashMatch.id.in_(mids))).scalars()} if mids else {}
        eids = [e for m in matches.values() for e in (m.event_ids or [])]
        events = {e.id: e for e in s.execute(select(MoneyEvent).where(MoneyEvent.id.in_(eids))).scalars()} if eids else {}
        names = {a.id: (a.name, a.code) for a in s.execute(select(Agent).where(Agent.org_id == org_id)).scalars()}
    out = []
    for d in decls:
        m = matches.get(d.match_id or "")
        evs = [events[e] for e in (m.event_ids if m else []) if e in events]
        out.append({**to_dict(d), "agent": names.get(d.agent_id, ("", ""))[0], "agent_code": names.get(d.agent_id, ("", ""))[1],
                    "received_minor": sum(e.amount_minor for e in evs) if m else None, "variance_minor": m.variance_minor if m else None,
                    "match_status": m.status if m else "", "method": m.method if m else "", "match_id": m.id if m else None,
                    "resolution": m.resolution if m else "", "refs": [f"{e.provider}:{e.provider_ref}" for e in evs]})
    return out


def exceptions(org_id: str) -> list[dict[str, Any]]:
    with session_scope() as s:
        rows = s.execute(select(CashMatch).where(CashMatch.org_id == org_id, CashMatch.status != "matched", CashMatch.resolution == "")
                         .order_by(CashMatch.created_at.desc()).limit(300)).scalars().all()
        names = {a.id: a.name for a in s.execute(select(Agent).where(Agent.org_id == org_id)).scalars()}
        return [{**to_dict(m), "agent": names.get(m.agent_id, "")} for m in rows]


def pickups(org_id: str) -> list[dict[str, Any]]:
    cfg = org_settings(org_id)
    threshold = int(cfg["cash_pickup_threshold_minor"])
    now = utcnow()
    since = now - timedelta(days=14)
    with session_scope() as s:
        agents = s.execute(select(Agent).where(Agent.org_id == org_id, Agent.active.is_(True))).scalars().all()
        caps = s.execute(select(Capture.agent_id, Capture.total_minor, Capture.captured_at).where(
            Capture.org_id == org_id, Capture.kind == "order", Capture.status.in_(["ok", "cleared", "flagged"]), Capture.captured_at >= since)).all()
        evs = s.execute(select(MoneyEvent.agent_id, MoneyEvent.amount_minor).where(MoneyEvent.org_id == org_id, MoneyEvent.received_at >= since)).all()
        picked = s.execute(select(CashDeclaration.agent_id, CashDeclaration.amount_minor).where(
            CashDeclaration.org_id == org_id, CashDeclaration.channel == "cash_pickup", CashDeclaration.declared_at >= since)).all()
    out = []
    for a in agents:
        coll = sum(c.total_minor for c in caps if c.agent_id == a.id)
        rem = sum(e.amount_minor for e in evs if e.agent_id == a.id) + sum(p.amount_minor for p in picked if p.agent_id == a.id)
        on_hand = max(0, coll - rem)
        rate = coll / 14
        days_to = None if rate <= 0 else max(0.0, (threshold - on_hand) / rate)
        if on_hand >= threshold or (days_to is not None and days_to <= 1):
            out.append({"agent_id": a.id, "agent": a.name, "code": a.code, "on_hand_minor": on_hand, "daily_collection_minor": round(rate),
                        "pickup_by": (now + timedelta(days=days_to or 0)).date().isoformat(), "urgent": on_hand >= threshold,
                        "lat": a.last_lat, "lon": a.last_lon})
    return sorted(out, key=lambda x: -x["on_hand_minor"])
