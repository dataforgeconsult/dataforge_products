"""Judicial arm: backlog and performance analytics from case records; anonymised rulings with delayed publication."""
from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import timedelta
from typing import Any

from sqlalchemy import or_, select

from ..db import Case, Court, Org, Ruling, aware, session_scope, to_dict, utcnow
from ..services import audit
from .common import anonymise_parties

SENSITIVE = {"family", "juvenile", "sexual_offence", "child_custody"}


def _quarter(d) -> str:
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}"


def performance(org_id: str) -> dict[str, Any]:
    now = utcnow()
    with session_scope() as s:
        courts = {c.id: c for c in s.execute(select(Court).where(Court.org_id == org_id)).scalars()}
        cases = s.execute(select(Case).where(Case.org_id == org_id)).scalars().all()
        s.expunge_all()
    by_type: dict[str, dict[str, Any]] = defaultdict(lambda: {"pending": 0, "filed_12m": 0, "disposed_12m": 0, "durations": [], "age": []})
    trend: dict[str, list[float]] = defaultdict(list)
    yr = now - timedelta(days=365)
    for c in cases:
        ct = courts.get(c.court_id)
        t = ct.court_type if ct else "Unknown"
        d = by_type[t]
        filed = aware(c.filed_at)
        if c.status == "pending":
            d["pending"] += 1
            d["age"].append((now - filed).days)
        if filed >= yr:
            d["filed_12m"] += 1
        if c.disposed_at:
            disp = aware(c.disposed_at)
            months = (disp - filed).days / 30.44
            trend[_quarter(disp)].append(months)
            if disp >= yr:
                d["disposed_12m"] += 1
                d["durations"].append(months)
    rows = []
    for t, d in by_type.items():
        rows.append({"court_type": t, "pending": d["pending"], "filed_12m": d["filed_12m"], "disposed_12m": d["disposed_12m"],
                     "disposal_rate": round(d["disposed_12m"] / d["filed_12m"], 3) if d["filed_12m"] else None,
                     "avg_months_to_resolve": round(statistics.fmean(d["durations"]), 1) if d["durations"] else None,
                     "median_age_pending_days": int(statistics.median(d["age"])) if d["age"] else None,
                     "backlog_years": round(d["pending"] / d["disposed_12m"], 1) if d["disposed_12m"] else None})
    rows.sort(key=lambda r: -r["pending"])
    tot_pending = sum(r["pending"] for r in rows)
    disp = [m for v in by_type.values() for m in v["durations"]]
    filed = sum(r["filed_12m"] for r in rows)
    return {"by_court_type": rows, "pending": tot_pending, "avg_months_to_resolve": round(statistics.fmean(disp), 1) if disp else None,
            "disposal_rate": round(sum(r["disposed_12m"] for r in rows) / filed, 3) if filed else None,
            "trend": [{"quarter": q, "avg_months": round(statistics.fmean(v), 1), "disposed": len(v)} for q, v in sorted(trend.items())][-12:],
            "courts": [{"id": c.id, "name": c.name, "court_type": c.court_type, "judges": c.judges} for c in courts.values()]}


def by_court(org_id: str) -> list[dict[str, Any]]:
    now = utcnow()
    with session_scope() as s:
        courts = s.execute(select(Court).where(Court.org_id == org_id)).scalars().all()
        cases = s.execute(select(Case).where(Case.org_id == org_id)).scalars().all()
    by: dict[str, list[Case]] = defaultdict(list)
    for c in cases:
        by[c.court_id].append(c)
    out = []
    for ct in courts:
        cs = by.get(ct.id, [])
        disp = [x for x in cs if x.disposed_at and aware(x.disposed_at) > now - timedelta(days=365)]
        filed = [x for x in cs if aware(x.filed_at) > now - timedelta(days=365)]
        pend = [x for x in cs if x.status == "pending"]
        out.append({"court": ct.name, "court_type": ct.court_type, "judges": ct.judges, "pending": len(pend),
                    "pending_per_judge": round(len(pend) / max(ct.judges, 1), 1),
                    "disposal_rate": round(len(disp) / len(filed), 3) if filed else None,
                    "avg_adjournments": round(statistics.fmean([x.adjournments for x in pend]), 1) if pend else None})
    return sorted(out, key=lambda r: -r["pending"])


def add_ruling(org_id: str, data: dict[str, Any], actor: str) -> dict[str, Any]:
    text, n1 = anonymise_parties(data.get("text", ""))
    title, n2 = anonymise_parties(data.get("title", "Ruling"))
    with session_scope() as s:
        o = s.get(Org, org_id)
        delay = int((o.settings or {}).get("ruling_delay_days") or 90)
        delivered = data.get("delivered_at") or utcnow()
        sensitive = data.get("category") in SENSITIVE
        r = Ruling(org_id=org_id, court_id=data["court_id"], case_id=data.get("case_id"), judge=data.get("judge", ""), topic=data.get("topic", ""),
                   category=data.get("category", "civil"), delivered_at=aware(delivered), title=title[:300], text=text, redactions=n1 + n2,
                   publish_after=aware(delivered) + timedelta(days=delay if sensitive else 0), published=not data.get("withhold", False))
        s.add(r)
        audit(s, org_id, actor, "ruling.added", r.title[:100], {"redactions": r.redactions, "sensitive": sensitive})
        s.flush()
        return to_dict(r)


def search_rulings(org_id: str, q: str = "", judge: str = "", topic: str = "", public: bool = False, limit: int = 100) -> list[dict[str, Any]]:
    with session_scope() as s:
        stmt = select(Ruling).where(Ruling.org_id == org_id)
        if public:
            stmt = stmt.where(Ruling.published.is_(True), Ruling.publish_after <= utcnow())
        if q:
            stmt = stmt.where(or_(Ruling.title.ilike(f"%{q}%"), Ruling.text.ilike(f"%{q}%")))
        if judge:
            stmt = stmt.where(Ruling.judge.ilike(f"%{judge}%"))
        if topic:
            stmt = stmt.where(Ruling.topic == topic)
        courts = {c.id: c.name for c in s.execute(select(Court).where(Court.org_id == org_id)).scalars()}
        out = []
        for r in s.execute(stmt.order_by(Ruling.delivered_at.desc()).limit(limit)).scalars():
            d = to_dict(r)
            d["court"] = courts.get(r.court_id, "")
            d["excerpt"] = r.text[:400]
            if public:
                d.pop("case_id", None)
            out.append(d)
        return out
