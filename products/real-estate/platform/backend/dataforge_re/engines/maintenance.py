"""Maintenance dispatch: classify complaints from any channel, set priority and SLA, dispatch to the right trade team.

Classifier: TF-IDF (word + character n-grams, so misspellings and Nigerian Pidgin still match) with multinomial naive
Bayes, trained on a built-in corpus plus every ticket a manager re-categorised.  If DFRE_HF_ZERO_SHOT_URL is configured, low-
confidence tickets are re-checked with a zero-shot model.  Urgency keywords (fire, sparks, flooding, gas, break-in…) raise
priority; SLA clocks follow priority and breaches are flagged.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
from datetime import timedelta
from typing import Any, Optional

import httpx
from sqlalchemy import func, select

from ..db import Org, Team, Ticket, aware, session_scope, to_dict, utcnow
from ..services import audit, emit, job_handler, meter
from ..settings import get_settings
from . import models

CATEGORIES = ["plumbing", "electrical", "hvac", "structural", "security", "pest", "cleaning", "appliance"]
CORPUS: dict[str, list[str]] = {
    "plumbing": ["no water since morning pipe leaking under the kitchen sink", "toilet is blocked and overflowing", "water no dey run for my flat",
                 "burst pipe flooding the bathroom", "tap dripping all night", "low water pressure in the shower", "sewage smell from the drain",
                 "water heater leaking", "borehole pump not pumping water", "overhead tank overflowing", "WC cistern not filling", "drain blocked in compound"],
    "electrical": ["no light in my apartment since yesterday", "light no dey for the whole block", "socket sparking when I plug in", "breaker keeps tripping",
                   "generator not starting", "inverter battery not charging", "prepaid meter not loading units", "bulbs flickering in the sitting room",
                   "wires burning smell from the switch", "NEPA light came but our flat has no power", "power outage in unit", "changeover switch faulty"],
    "hvac": ["air conditioner not cooling", "AC leaking water inside the room", "split unit making loud noise", "ceiling fan not working",
             "the room is too hot AC blowing warm air", "AC remote not responding", "ventilation fan in kitchen broken"],
    "structural": ["crack on the wall getting bigger", "roof leaking when it rains", "ceiling board falling", "door frame broken", "window glass shattered",
                   "staircase railing loose", "tiles lifting in the kitchen", "plaster peeling off the wall", "water seeping through the wall"],
    "security": ["gate lock is broken", "intercom not working", "someone tried to break into the flat", "CCTV camera not recording", "security light off at night",
                 "estate gate remote not working", "burglary proof loose", "main door key jammed"],
    "pest": ["cockroaches everywhere in the kitchen", "rats in the ceiling", "termites eating the door", "mosquitoes breeding in stagnant water",
             "bedbugs in the flat", "snake seen in the compound"],
    "cleaning": ["refuse not collected for a week", "common area very dirty", "staircase not swept", "waste bin overflowing", "gutter full of dirt",
                 "pool water green and dirty"],
    "appliance": ["fridge provided by landlord not cooling", "cooker gas not igniting", "washing machine not spinning", "water dispenser broken",
                  "microwave not heating", "elevator stuck between floors", "lift not working"],
}
URGENT = {"P1": [r"\bfire\b", r"spark", r"smoke", r"\bgas\b.*(leak|smell)", r"electrocut", r"flood", r"burst", r"collaps", r"break[- ]?in", r"burglar",
                 r"stuck in (the )?(lift|elevator)", r"snake", r"sewage"],
          "P2": [r"no water", r"water no dey", r"no light", r"light no dey", r"no power", r"leak", r"overflow", r"broken (gate|lock|door)", r"tripping",
                 r"not cooling", r"roof"]}
DEFAULT_PRIORITY = {"plumbing": "P3", "electrical": "P3", "hvac": "P3", "structural": "P3", "security": "P2", "pest": "P4", "cleaning": "P4", "appliance": "P4"}
SLA_HOURS = {"P1": 4, "P2": 24, "P3": 72, "P4": 168}


def _train_corpus(org_id: str) -> tuple[list[str], list[str]]:
    texts, labels = [], []
    for c, xs in CORPUS.items():
        texts += xs
        labels += [c] * len(xs)
    with session_scope() as s:
        for t in s.execute(select(Ticket).where(Ticket.org_id == org_id, Ticket.classifier == "manual")).scalars():
            texts.append(t.text)
            labels.append(t.category)
    return texts, labels


def train(org_id: str) -> dict[str, Any]:
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.naive_bayes import ComplementNB
    from sklearn.pipeline import FeatureUnion, Pipeline

    texts, labels = _train_corpus(org_id)
    pipe = Pipeline([("f", FeatureUnion([("w", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, lowercase=True)),
                                         ("c", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True))])),
                     ("nb", ComplementNB(alpha=0.3))])
    pipe.fit(texts, labels)
    art = models.save(org_id, "maintenance", pipe, {"examples": len(texts), "corrections": len(texts) - sum(len(v) for v in CORPUS.values())})
    return {"version": art["version"], "examples": len(texts)}


@job_handler("maintenance.train")
def _train_job(org_id: str, params: dict[str, Any]) -> dict[str, Any]:
    return train(org_id)


def _zero_shot(text: str) -> Optional[tuple[str, float]]:
    st = get_settings()
    if not st.hf_zero_shot_url:
        return None
    try:
        r = httpx.post(st.hf_zero_shot_url, headers={"Authorization": f"Bearer {st.hf_api_key}"} if st.hf_api_key else {},
                       json={"inputs": text, "parameters": {"candidate_labels": CATEGORIES}}, timeout=8)
        js = r.json()
        return js["labels"][0], float(js["scores"][0])
    except Exception:
        return None


def classify(org_id: str, text: str) -> dict[str, Any]:
    model, ver, _ = models.load(org_id, "maintenance")
    if model is None:
        train(org_id)
        model, ver, _ = models.load(org_id, "maintenance")
    probs = model.predict_proba([text])[0]
    classes = list(model.classes_)
    order = sorted(range(len(classes)), key=lambda i: -probs[i])
    cat, conf = classes[order[0]], float(probs[order[0]])
    method = f"nb-v{ver}"
    if conf < 0.45:
        zs = _zero_shot(text)
        if zs and zs[1] > conf:
            cat, conf, method = zs[0], zs[1], "zero-shot"
    low = text.lower()
    pri = DEFAULT_PRIORITY.get(cat, "P3")
    for p in ("P1", "P2"):
        if any(re.search(rx, low) for rx in URGENT[p]):
            pri = min(pri, p)
            break
    return {"category": cat, "confidence": round(conf, 3), "priority": pri, "classifier": method,
            "alternatives": [{"category": classes[i], "confidence": round(float(probs[i]), 3)} for i in order[1:3]], "sla_hours": SLA_HOURS[pri]}


def _sla_hours(org_id: str, pri: str) -> int:
    with session_scope() as s:
        o = s.get(Org, org_id)
        custom = (o.settings or {}).get("sla_hours") if o else None
    return int((custom or {}).get(pri, SLA_HOURS[pri])) if isinstance(custom, dict) else SLA_HOURS[pri]


def _pick_team(s, org_id: str, category: str, zone: str = "") -> Optional[Team]:
    teams = s.execute(select(Team).where(Team.org_id == org_id, Team.active.is_(True), Team.trade.in_([category, "general"]))).scalars().all()
    if not teams:
        return None

    def load(t):
        return s.execute(select(func.count(Ticket.id)).where(Ticket.team_id == t.id, Ticket.status.in_(["dispatched", "in_progress"]))).scalar() or 0

    teams.sort(key=lambda t: (t.trade != category, zone not in (t.zones or []) if zone else False, load(t)))
    return teams[0]


def create(org_id: str, text: str, channel: str = "web", reporter: str = "", unit_code: str = "", zone: str = "", actor: str = "system") -> dict[str, Any]:
    from .privacy import tokenize

    text = (text or "").strip()
    if len(text) < 3:
        raise ValueError("Describe the problem")
    c = classify(org_id, text)
    rep = tokenize(org_id, "phone" if reporter.startswith("+") or reporter.replace(" ", "").isdigit() else "reporter", reporter) if reporter else ""
    now = utcnow()
    with session_scope() as s:
        num = (s.execute(select(func.max(Ticket.number)).where(Ticket.org_id == org_id)).scalar() or 1000) + 1
        team = _pick_team(s, org_id, c["category"], zone)
        t = Ticket(org_id=org_id, number=num, channel=channel, reporter=rep, unit_code=unit_code, text=text[:4000], category=c["category"],
                   category_confidence=c["confidence"], classifier=c["classifier"], priority=c["priority"], team_id=team.id if team else None,
                   status="dispatched" if team else "new", sla_due_at=now + timedelta(hours=_sla_hours(org_id, c["priority"])),
                   history=[{"at": now.isoformat(), "event": "created", "by": actor, "channel": channel},
                            *([{"at": now.isoformat(), "event": "dispatched", "team": team.name}] if team else [])])
        s.add(t)
        meter(s, org_id, "tickets")
        s.flush()
        out = {**to_dict(t), "team": team.name if team else None, "classification": c}
    emit("maintenance.ticket_created", {"org_id": org_id, "number": out["number"], "category": c["category"], "priority": c["priority"]})
    return out


def update(org_id: str, tid: str, changes: dict[str, Any], actor: str) -> dict[str, Any]:
    with session_scope() as s:
        t = s.get(Ticket, tid)
        if not t or t.org_id != org_id:
            raise KeyError(tid)
        now = utcnow()
        hist = list(t.history or [])
        if changes.get("category") and changes["category"] != t.category:
            if changes["category"] not in CATEGORIES:
                raise ValueError("unknown category")
            hist.append({"at": now.isoformat(), "event": "recategorised", "from": t.category, "to": changes["category"], "by": actor})
            t.category, t.classifier, t.category_confidence = changes["category"], "manual", 1.0
            team = _pick_team(s, org_id, t.category)
            t.team_id = team.id if team else t.team_id
        if changes.get("priority") and changes["priority"] in SLA_HOURS and changes["priority"] != t.priority:
            t.priority = changes["priority"]
            t.sla_due_at = aware(t.created_at) + timedelta(hours=_sla_hours(org_id, t.priority))
            hist.append({"at": now.isoformat(), "event": "priority", "to": t.priority, "by": actor})
        if changes.get("team_id"):
            t.team_id = changes["team_id"]
            hist.append({"at": now.isoformat(), "event": "reassigned", "by": actor})
        st = changes.get("status")
        if st and st != t.status:
            if st not in ("new", "dispatched", "in_progress", "resolved", "closed"):
                raise ValueError("bad status")
            if st == "in_progress" and not t.first_response_at:
                t.first_response_at = now
            if st in ("resolved", "closed") and not t.resolved_at:
                t.resolved_at = now
            hist.append({"at": now.isoformat(), "event": st, "by": actor, "note": changes.get("note", "")})
            t.status = st
        elif changes.get("note"):
            hist.append({"at": now.isoformat(), "event": "note", "by": actor, "note": changes["note"]})
        t.history = hist
        return to_dict(t)


def board(org_id: str) -> dict[str, Any]:
    now = utcnow()
    with session_scope() as s:
        ts = s.execute(select(Ticket).where(Ticket.org_id == org_id).order_by(Ticket.created_at.desc()).limit(500)).scalars().all()
        teams = {t.id: t.name for t in s.execute(select(Team).where(Team.org_id == org_id)).scalars()}
        rows = []
        for t in ts:
            d = to_dict(t)
            d["team"] = teams.get(t.team_id)
            open_ = t.status not in ("resolved", "closed")
            d["breached"] = (aware(t.resolved_at) or now) > aware(t.sla_due_at)
            d["minutes_to_sla"] = round((aware(t.sla_due_at) - now).total_seconds() / 60) if open_ else None
            rows.append(d)
    resolved = [r for r in rows if r["resolved_at"]]
    from datetime import datetime

    ttr = [(datetime.fromisoformat(r["resolved_at"]) - datetime.fromisoformat(r["created_at"])).total_seconds() / 3600 for r in resolved]
    by_cat: dict[str, int] = {}
    for r in rows:
        by_cat[r["category"]] = by_cat.get(r["category"], 0) + 1
    open_rows = [r for r in rows if r["status"] not in ("resolved", "closed")]
    return {"tickets": rows, "open": len(open_rows), "breached_open": sum(1 for r in open_rows if r["breached"]),
            "sla_met_pct": round(sum(1 for r in resolved if not r["breached"]) / len(resolved) * 100, 1) if resolved else None,
            "mean_hours_to_resolve": round(sum(ttr) / len(ttr), 1) if ttr else None, "by_category": by_cat,
            "teams": [{"id": k, "name": v} for k, v in teams.items()]}


def verify_twilio(url: str, params: dict[str, str], signature: str) -> bool:
    token = get_settings().twilio_auth_token
    if not token:
        return False
    data = url + "".join(k + params[k] for k in sorted(params))
    mac = base64.b64encode(hmac.new(token.encode(), data.encode(), hashlib.sha1).digest()).decode()
    return hmac.compare_digest(mac, signature or "")
