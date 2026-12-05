"""Citizen channels: grievances (web, SMS, USSD), end-to-end encrypted whistleblowing, citizen scorecards."""
from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from datetime import timedelta
from typing import Any, Optional

from sqlalchemy import func, select

from ..db import Agency, Grievance, Jurisdiction, Org, Survey, SurveyResponse, WhistleKey, WhistleReport, aware, session_scope, to_dict, utcnow
from ..security import encrypt
from ..services import audit, emit
from .common import code, h, pin, pin_hash, redact

CATEGORIES = ["Service delay", "Staff conduct", "Billing or payment", "Infrastructure", "Documentation", "Corruption or bribe request", "Other"]
STATUSES = ["received", "acknowledged", "in_progress", "resolved", "closed", "rejected"]


# ------------------------------------------------------------------ grievances
def file_grievance(org_id: str, agency_id: Optional[str], category: str, description: str, channel: str = "web", contact: str = "",
                   jurisdiction_id: Optional[str] = None) -> dict[str, Any]:
    if len((description or "").strip()) < 10:
        raise ValueError("Please describe the problem in a few words")
    red, n = redact(description.strip()[:4000])
    p = pin()
    with session_scope() as s:
        ag = s.get(Agency, agency_id) if agency_id else None
        if agency_id and (not ag or ag.org_id != org_id):
            raise ValueError("Unknown agency")
        c = code("G")
        while s.execute(select(Grievance.id).where(Grievance.org_id == org_id, Grievance.code == c)).first():
            c = code("G")
        g = Grievance(org_id=org_id, code=c, pin_hash=pin_hash(p, c), agency_id=agency_id, jurisdiction_id=jurisdiction_id or (ag.jurisdiction_id if ag else None),
                      category=category if category in CATEGORIES else "Other", description=red, channel=channel,
                      contact_token=encrypt(contact, "vault") if contact else "", due_at=utcnow() + timedelta(days=ag.grievance_sla_days if ag else 30),
                      history=[{"at": utcnow().isoformat(), "status": "received", "note": f"Received via {channel}"}])
        s.add(g)
        s.flush()
        out = {"code": c, "pin": p, "agency": ag.name if ag else "Unassigned", "due_at": aware(g.due_at).isoformat(), "redactions": n}
    emit("grievance.filed", {"org_id": org_id, "code": out["code"], "channel": channel})
    return out


def track(org_id: str, code_: str, pin_: str = "") -> dict[str, Any]:
    with session_scope() as s:
        g = s.execute(select(Grievance).where(Grievance.org_id == org_id, Grievance.code == code_.strip().upper())).scalar_one_or_none()
        if not g:
            raise KeyError(code_)
        ag = s.get(Agency, g.agency_id) if g.agency_id else None
        private = bool(pin_) and pin_hash(pin_.strip(), g.code) == g.pin_hash
        d = {"code": g.code, "agency": ag.name if ag else "Unassigned", "category": g.category, "status": g.status, "filed": aware(g.created_at).date().isoformat(),
             "due": aware(g.due_at).date().isoformat(), "overdue": g.status not in ("resolved", "closed", "rejected") and aware(g.due_at) < utcnow(),
             "history": [{"at": x["at"][:10], "status": x["status"], **({"note": x.get("public_note", "")} if x.get("public_note") else {})} for x in g.history]}
        if private:
            d["description"] = g.description
        return d


def update_grievance(org_id: str, gid: str, status: str, note: str, public_note: str, agency_id: Optional[str], actor: str) -> dict[str, Any]:
    if status and status not in STATUSES:
        raise ValueError("bad status")
    with session_scope() as s:
        g = s.get(Grievance, gid)
        if not g or g.org_id != org_id:
            raise KeyError(gid)
        now = utcnow()
        if agency_id and agency_id != g.agency_id:
            g.agency_id = agency_id
            g.history = [*g.history, {"at": now.isoformat(), "status": g.status, "note": "Reassigned", "by": actor}]
        if status and status != g.status:
            g.status = status
            if status == "acknowledged" and not g.acknowledged_at:
                g.acknowledged_at = now
            if status in ("resolved", "closed") and not g.resolved_at:
                g.resolved_at = now
            g.history = [*g.history, {"at": now.isoformat(), "status": status, "note": note, "public_note": public_note, "by": actor}]
        audit(s, org_id, actor, "grievance.updated", g.code, {"status": g.status})
        return to_dict(g, exclude=("pin_hash", "contact_token"))


def grievance_stats(org_id: str) -> dict[str, Any]:
    now = utcnow()
    with session_scope() as s:
        gs = s.execute(select(Grievance).where(Grievance.org_id == org_id)).scalars().all()
        ag = {a.id: a.name for a in s.execute(select(Agency).where(Agency.org_id == org_id)).scalars()}
    by: dict[str, list[Grievance]] = defaultdict(list)
    for g in gs:
        by[g.agency_id or ""].append(g)
    rows = []
    for aid, xs in by.items():
        done = [x for x in xs if x.resolved_at]
        days = [(aware(x.resolved_at) - aware(x.created_at)).days for x in done]
        rows.append({"agency": ag.get(aid, "Unassigned"), "agency_id": aid, "received": len(xs), "open": sum(1 for x in xs if x.status not in ("resolved", "closed", "rejected")),
                     "resolved": len(done), "within_30_days": round(sum(1 for d in days if d <= 30) / len(done), 3) if done else None,
                     "avg_days_to_fix": round(statistics.fmean(days), 1) if days else None,
                     "overdue": sum(1 for x in xs if x.status not in ("resolved", "closed", "rejected") and aware(x.due_at) < now)})
    done = [g for g in gs if g.resolved_at]
    days = [(aware(g.resolved_at) - aware(g.created_at)).days for g in done]
    return {"total": len(gs), "open": sum(r["open"] for r in rows), "overdue": sum(r["overdue"] for r in rows),
            "closure_30d": round(sum(1 for d in days if d <= 30) / len(done), 3) if done else None,
            "avg_days_to_fix": round(statistics.fmean(days), 1) if days else None,
            "by_channel": dict(Counter(g.channel for g in gs)), "by_category": dict(Counter(g.category for g in gs)),
            "by_agency": sorted(rows, key=lambda r: -r["received"])}


# ------------------------------------------------------------------ USSD (Africa's Talking-style: sessionId, phoneNumber, text = inputs joined by '*')
def ussd(org_id: str, phone: str, text: str) -> str:
    parts = [p for p in (text or "").split("*")] if text else []
    with session_scope() as s:
        o = s.get(Org, org_id)
        agencies = s.execute(select(Agency).where(Agency.org_id == org_id, Agency.arm == "executive").order_by(Agency.name).limit(8)).scalars().all()
        ag = [(a.id, a.name) for a in agencies]
        survey = s.execute(select(Survey).where(Survey.org_id == org_id, Survey.active.is_(True)).order_by(Survey.created_at.desc()).limit(1)).scalar_one_or_none()
        sv = (survey.id, survey.title, survey.questions, survey.agency_id) if survey else None
        brand = (o.settings or {}).get("brand_name") or o.name
    if not parts:
        return f"CON {brand[:30].rstrip()}\n1. Report a problem\n2. Check a complaint\n3. Rate a public service"
    if parts[0] == "1":
        if len(parts) == 1:
            return "CON Which office?\n" + "\n".join(f"{i + 1}. {n[:28]}" for i, (_, n) in enumerate(ag))
        if len(parts) == 2:
            return "CON What kind of problem?\n" + "\n".join(f"{i + 1}. {c}" for i, c in enumerate(CATEGORIES[:6]))
        if len(parts) == 3:
            return "CON Describe the problem briefly:"
        try:
            a = ag[int(parts[1]) - 1][0]
            cat = CATEGORIES[int(parts[2]) - 1]
        except (ValueError, IndexError):
            return "END Invalid choice. Please dial again."
        r = file_grievance(org_id, a, cat, "*".join(parts[3:]), "ussd", phone)
        return f"END Logged. Code {r['code']} PIN {r['pin']}. Keep these to check progress. Response due by {r['due_at'][:10]}."
    if parts[0] == "2":
        if len(parts) == 1:
            return "CON Enter your complaint code (e.g. G-ABC123):"
        try:
            t = track(org_id, parts[1] if parts[1].upper().startswith("G-") else "G-" + parts[1])
        except KeyError:
            return "END Code not found."
        return f"END {t['code']}: {t['status'].replace('_', ' ')}. Office: {t['agency'][:30]}. Due {t['due']}{' (overdue)' if t['overdue'] else ''}."
    if parts[0] == "3":
        if not sv:
            return "END No survey is running right now. Thank you."
        sid, title, qs, said = sv
        answered = parts[1:]
        if len(answered) < len(qs):
            q = qs[len(answered)]
            return f"CON {q['text'][:100]}\n1 Very poor 2 Poor 3 Fair 4 Good 5 Very good"
        try:
            ans = {q["id"]: int(a) for q, a in zip(qs, answered) if 1 <= int(a) <= 5}
        except ValueError:
            return "END Please answer with a number from 1 to 5."
        submit_survey(org_id, sid, ans, None, "ussd")
        return "END Thank you. Your rating helps improve public services."
    return "END Invalid choice."


# ------------------------------------------------------------------ whistleblower (end-to-end encrypted; the server never sees plaintext)
def set_key(org_id: str, public_key: dict[str, Any], wrapped_private_key: dict[str, Any], actor: str) -> dict[str, Any]:
    if public_key.get("kty") != "RSA" or not public_key.get("n") or not {"salt", "iv", "ct"} <= set(wrapped_private_key):
        raise ValueError("Expected an RSA-OAEP public JWK and a passphrase-wrapped private key")
    fp = h(public_key["n"])[:32]
    with session_scope() as s:
        for k in s.execute(select(WhistleKey).where(WhistleKey.org_id == org_id, WhistleKey.active.is_(True))).scalars():
            k.active = False
        k = WhistleKey(org_id=org_id, public_key=public_key, wrapped_private_key=wrapped_private_key, fingerprint=fp, created_by=actor)
        s.add(k)
        audit(s, org_id, actor, "whistle.key_created", fp)
        s.flush()
        return {"id": k.id, "fingerprint": fp}


def active_key(org_id: str, include_private: bool = False) -> Optional[dict[str, Any]]:
    with session_scope() as s:
        k = s.execute(select(WhistleKey).where(WhistleKey.org_id == org_id, WhistleKey.active.is_(True))).scalar_one_or_none()
        if not k:
            return None
        d = {"id": k.id, "public_key": k.public_key, "fingerprint": k.fingerprint, "created_at": to_dict(k)["created_at"]}
        if include_private:
            d["wrapped_private_key"] = k.wrapped_private_key
        return d


def submit_report(org_id: str, key_id: str, envelope: dict[str, Any], category: str) -> dict[str, Any]:
    if not {"wrapped_key", "iv", "ciphertext"} <= set(envelope) or len(str(envelope.get("ciphertext", ""))) > 2_000_000:
        raise ValueError("Malformed encrypted report")
    with session_scope() as s:
        k = s.get(WhistleKey, key_id)
        if not k or k.org_id != org_id or not k.active:
            raise ValueError("This channel's key has changed. Reload the page and try again.")
        ref = code("W", 8)
        p = pin()
        s.add(WhistleReport(org_id=org_id, ref=ref, pin_hash=pin_hash(p, ref), key_id=key_id, envelope=envelope, category=category[:40],
                            created_day=utcnow().date().isoformat(), updates=[{"at": utcnow().date().isoformat(), "status": "received",
                                                                                "message": "Your report was received and is encrypted. Only the investigation team can read it."}]))
    emit("whistle.received", {"org_id": org_id})      # no reference, no metadata
    return {"ref": ref, "pin": p}


def report_status(org_id: str, ref: str, pin_: str) -> dict[str, Any]:
    with session_scope() as s:
        r = s.execute(select(WhistleReport).where(WhistleReport.org_id == org_id, WhistleReport.ref == ref.strip().upper())).scalar_one_or_none()
        if not r or pin_hash(pin_.strip(), r.ref) != r.pin_hash:
            raise KeyError("not found")
        return {"ref": r.ref, "status": r.status, "updates": r.updates}


def list_reports(org_id: str) -> list[dict[str, Any]]:
    with session_scope() as s:
        return [{"id": r.id, "ref": r.ref, "category": r.category, "status": r.status, "day": r.created_day, "key_id": r.key_id, "envelope": r.envelope,
                 "updates": r.updates} for r in s.execute(select(WhistleReport).where(WhistleReport.org_id == org_id).order_by(WhistleReport.created_day.desc())).scalars()]


def update_report(org_id: str, rid: str, status: str, message: str, actor: str) -> dict[str, Any]:
    if status not in ("received", "triage", "investigating", "referred", "closed"):
        raise ValueError("bad status")
    with session_scope() as s:
        r = s.get(WhistleReport, rid)
        if not r or r.org_id != org_id:
            raise KeyError(rid)
        r.status = status
        r.updates = [*r.updates, {"at": utcnow().date().isoformat(), "status": status, "message": message[:1000]}]
        audit(s, org_id, actor, "whistle.updated", r.ref, {"status": status})
        return {"ref": r.ref, "status": r.status}


# ------------------------------------------------------------------ citizen scorecard
def submit_survey(org_id: str, survey_id: str, answers: dict[str, int], jurisdiction_id: Optional[str], channel: str = "web") -> dict[str, Any]:
    with session_scope() as s:
        sv = s.get(Survey, survey_id)
        if not sv or sv.org_id != org_id or not sv.active:
            raise KeyError(survey_id)
        ids = {q["id"] for q in sv.questions}
        clean = {k: int(v) for k, v in answers.items() if k in ids and 1 <= int(v) <= 5}
        if not clean:
            raise ValueError("Answer at least one question with a rating from 1 to 5")
        s.add(SurveyResponse(org_id=org_id, survey_id=survey_id, jurisdiction_id=jurisdiction_id, answers=clean, channel=channel))
    return {"ok": True}


def scorecard(org_id: str, survey_id: Optional[str] = None) -> dict[str, Any]:
    with session_scope() as s:
        q = select(Survey).where(Survey.org_id == org_id)
        if survey_id:
            q = q.where(Survey.id == survey_id)
        surveys = s.execute(q.order_by(Survey.created_at.desc())).scalars().all()
        juris = {j.id: j.name for j in s.execute(select(Jurisdiction).where(Jurisdiction.org_id == org_id)).scalars()}
        ag = {a.id: a.name for a in s.execute(select(Agency).where(Agency.org_id == org_id)).scalars()}
        out = []
        for sv in surveys:
            resp = s.execute(select(SurveyResponse).where(SurveyResponse.survey_id == sv.id)).scalars().all()
            by_region: dict[str, list[SurveyResponse]] = defaultdict(list)
            for r in resp:
                by_region[juris.get(r.jurisdiction_id or "", "Unspecified")].append(r)

            def agg(rs):
                return {q["id"]: (round(statistics.fmean([r.answers[q["id"]] for r in rs if q["id"] in r.answers]), 2)
                                  if any(q["id"] in r.answers for r in rs) else None) for q in sv.questions}
            regions = []
            for reg, rs in by_region.items():
                small = len(rs) < sv.min_responses
                regions.append({"region": reg, "responses": len(rs), "suppressed": small, "scores": None if small else agg(rs)})
            out.append({**to_dict(sv), "agency": ag.get(sv.agency_id or "", "All agencies"), "responses": len(resp),
                        "overall": agg(resp) if len(resp) >= sv.min_responses else None, "regions": sorted(regions, key=lambda r: -r["responses"]),
                        "channels": dict(Counter(r.channel for r in resp))})
        return {"surveys": out}
