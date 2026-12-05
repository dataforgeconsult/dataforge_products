"""Sector modules: health, education, infrastructure, defence (non-classified)."""
from __future__ import annotations

import statistics
from collections import defaultdict
from typing import Any

from sqlalchemy import select

from ..db import (Agency, Contract, Document, Facility, FacilityStat, Jurisdiction, Org, Outbreak, Project, ReferencePrice, Vendor, aware,
                  session_scope, to_dict, utcnow)
from ..services import audit
from .common import h, redact


def _juris(s, org_id):
    return {j.id: j for j in s.execute(select(Jurisdiction).where(Jurisdiction.org_id == org_id)).scalars()}


def _min_n(s, org_id) -> int:
    o = s.get(Org, org_id)
    return int((o.settings or {}).get("min_group_size") or 5)


# ------------------------------------------------------------------ health
def health(org_id: str) -> dict[str, Any]:
    with session_scope() as s:
        refs = {r.item.lower(): r for r in s.execute(select(ReferencePrice).where(ReferencePrice.org_id == org_id, ReferencePrice.sector == "health")).scalars()}
        cs = s.execute(select(Contract).where(Contract.org_id == org_id, Contract.sector == "health", Contract.classification == "public")).scalars().all()
        drugs: dict[str, list[Contract]] = defaultdict(list)
        for c in cs:
            if c.item and c.unit_price:
                drugs[c.item].append(c)
        prices = []
        for item, xs in drugs.items():
            ref = refs.get(item.lower())
            paid = [x.unit_price for x in xs]
            med = statistics.median(paid)
            prices.append({"item": item, "unit": xs[0].unit, "purchases": len(xs), "median_paid": round(med, 2), "max_paid": max(paid),
                           "reference": ref.price if ref else None, "reference_source": ref.source if ref else "",
                           "premium_pct": round((med / ref.price - 1) * 100, 1) if ref else None,
                           "flagged": bool(ref and max(paid) > ref.price * (1 + ref.tolerance))})
        juris = _juris(s, org_id)
        facs = s.execute(select(Facility).where(Facility.org_id == org_id, Facility.kind.in_(["hospital", "phc"]))).scalars().all()
        latest: dict[str, FacilityStat] = {}
        for st in s.execute(select(FacilityStat).where(FacilityStat.org_id == org_id)).scalars():
            if st.facility_id not in latest or st.period > latest[st.facility_id].period:
                latest[st.facility_id] = st
        fac_rows = []
        for f in facs:
            m = latest.get(f.id).metrics if f.id in latest else {}
            fac_rows.append({"name": f.name, "kind": f.kind, "level": f.level, "region": juris[f.jurisdiction_id].name if f.jurisdiction_id in juris else "",
                             "beds": f.capacity, "occupancy": m.get("occupancy"), "doctors": m.get("doctors"), "nurses": m.get("nurses"),
                             "beds_per_doctor": round(f.capacity / m["doctors"], 1) if m.get("doctors") else None, "lat": f.lat, "lon": f.lon})
        obs = []
        for o in s.execute(select(Outbreak).where(Outbreak.org_id == org_id).order_by(Outbreak.alerted_at.desc())).scalars():
            hrs = (aware(o.responded_at) - aware(o.alerted_at)).total_seconds() / 3600 if o.responded_at else None
            obs.append({"disease": o.disease, "region": juris[o.jurisdiction_id].name if o.jurisdiction_id in juris else "", "alerted_at": to_dict(o)["alerted_at"],
                        "response_hours": round(hrs, 1) if hrs is not None else None, "cases": o.cases, "deaths": o.deaths})
    occ = [r["occupancy"] for r in fac_rows if r["occupancy"] is not None]
    rh = [o["response_hours"] for o in obs if o["response_hours"] is not None]
    return {"drug_prices": sorted(prices, key=lambda p: -(p["premium_pct"] or 0)), "facilities": fac_rows, "outbreaks": obs,
            "avg_occupancy": round(statistics.fmean(occ), 3) if occ else None, "median_response_hours": round(statistics.median(rh), 1) if rh else None,
            "flagged_items": sum(1 for p in prices if p["flagged"])}


# ------------------------------------------------------------------ education
def education(org_id: str) -> dict[str, Any]:
    with session_scope() as s:
        juris = _juris(s, org_id)
        min_n = _min_n(s, org_id)
        schools = {f.id: f for f in s.execute(select(Facility).where(Facility.org_id == org_id, Facility.kind == "school")).scalars()}
        stats = s.execute(select(FacilityStat).where(FacilityStat.org_id == org_id, FacilityStat.facility_id.in_(list(schools)))).scalars().all() if schools else []
    periods = sorted({x.period for x in stats})
    latest = periods[-1] if periods else None
    by_region: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    trend: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for st in stats:
        f = schools[st.facility_id]
        m = st.metrics
        trend[st.period]["candidates"] += m.get("candidates", 0)
        trend[st.period]["passes"] += m.get("passes", 0)
        if st.period != latest:
            continue
        r = juris[f.jurisdiction_id].name if f.jurisdiction_id in juris else "Unknown"
        d = by_region[r]
        d["schools"] += 1
        d["students"] += f.capacity
        d["funding"] += m.get("funding", 0)
        d["teachers"] += m.get("teachers", 0)
        d["attendance_w"] += m.get("teacher_attendance", 0) * m.get("teachers", 0)
        d["candidates"] += m.get("candidates", 0)
        d["passes"] += m.get("passes", 0)
        d["infra"] += m.get("infra_score", 0)
    regions = []
    for r, d in by_region.items():
        small = d["schools"] < min_n
        regions.append({"region": r, "schools": int(d["schools"]), "students": int(d["students"]),
                        "funding_per_student": round(d["funding"] / d["students"]) if d["students"] else None,
                        "pupil_teacher_ratio": round(d["students"] / d["teachers"], 1) if d["teachers"] else None,
                        # aggregated and suppressed below the minimum group size (privacy-preserving)
                        "teacher_attendance": None if small else (round(d["attendance_w"] / d["teachers"], 3) if d["teachers"] else None),
                        "pass_rate": round(d["passes"] / d["candidates"], 3) if d["candidates"] else None,
                        "infra_score": round(d["infra"] / d["schools"], 2) if d["schools"] else None, "suppressed": small})
    return {"period": latest, "regions": sorted(regions, key=lambda x: -(x["funding_per_student"] or 0)), "min_group_size": min_n,
            "pass_rate_trend": [{"period": p, "pass_rate": round(v["passes"] / v["candidates"], 3) if v["candidates"] else None} for p, v in sorted(trend.items())]}


# ------------------------------------------------------------------ infrastructure & defence projects
def projects(org_id: str, sector: str = "infrastructure") -> dict[str, Any]:
    now = utcnow()
    with session_scope() as s:
        juris = _juris(s, org_id)
        vend = {v.id: v for v in s.execute(select(Vendor).where(Vendor.org_id == org_id)).scalars()}
        ag = {a.id: a.name for a in s.execute(select(Agency).where(Agency.org_id == org_id)).scalars()}
        ps = s.execute(select(Project).where(Project.org_id == org_id, Project.sector == sector)).scalars().all()
        rows = []
        perf: dict[str, list[float]] = defaultdict(list)
        for p in ps:
            planned = max((aware(p.planned_end) - aware(p.planned_start)).days, 1)
            end = aware(p.actual_end) if p.actual_end else now
            elapsed = (end - aware(p.actual_start or p.planned_start)).days
            exp = min(100.0, max(0.0, elapsed / planned * 100))
            cost_over = (p.cost_to_date / p.budget - 1) if p.budget else 0
            forecast_end = aware(p.actual_start or p.planned_start) + (end - aware(p.actual_start or p.planned_start)) * (100 / max(p.progress_pct, 1)) \
                if p.status != "completed" else end
            delay_days = max(0, (forecast_end - aware(p.planned_end)).days)
            q = [i.get("quality", 3) for i in (p.inspections or [])]
            rows.append({**to_dict(p, exclude=("inspections",)), "agency": ag.get(p.agency_id, ""), "contractor": vend[p.vendor_id].name if p.vendor_id in vend else "",
                         "region": juris[p.jurisdiction_id].name if p.jurisdiction_id in juris else "", "expected_progress": round(exp, 1),
                         "cost_overrun_pct": round(cost_over * 100, 1), "forecast_delay_days": delay_days,
                         "quality": round(statistics.fmean(q), 1) if q else None,
                         "flag": cost_over > 0.2 or (p.status != "completed" and exp - p.progress_pct > 35) or p.status in ("stalled", "abandoned")})
            if p.vendor_id:
                on_time = 1.0 if delay_days <= 30 else max(0.0, 1 - delay_days / 365)
                cost_ok = 1.0 if cost_over <= 0.05 else max(0.0, 1 - cost_over)
                perf[p.vendor_id].append(5 * (0.4 * on_time + 0.35 * cost_ok + 0.25 * ((statistics.fmean(q) / 5) if q else 0.6)))
        ratings = []
        for vid, xs in perf.items():
            r = round(statistics.fmean(xs), 2)
            if vid in vend:
                vend[vid].rating = r
                ratings.append({"contractor": vend[vid].name, "projects": len(xs), "rating": r})
    total_b = sum(r["budget"] for r in rows)
    return {"projects": sorted(rows, key=lambda r: (not r["flag"], -r["budget"])), "contractors": sorted(ratings, key=lambda r: -r["rating"]),
            "budget": total_b, "spent": sum(r["cost_to_date"] for r in rows), "flagged": sum(1 for r in rows if r["flag"]),
            "avg_delay_days": round(statistics.fmean([r["forecast_delay_days"] for r in rows]), 0) if rows else None}


# ------------------------------------------------------------------ documents (oversight reports, audits, board decisions)
def add_document(org_id: str, kind: str, title: str, body: str, sector: str, publish: bool, actor: str) -> dict[str, Any]:
    red, n = redact(body)
    with session_scope() as s:
        d = Document(org_id=org_id, kind=kind, sector=sector, title=title[:300], body=red, source_hash=h(body), redactions=n,
                     published=publish, published_at=utcnow() if publish else None)
        s.add(d)
        audit(s, org_id, actor, "document.added", title[:100], {"kind": kind, "redactions": n, "published": publish})
        s.flush()
        return to_dict(d)


def documents(org_id: str, kind: str = "", sector: str = "", public: bool = False) -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(Document).where(Document.org_id == org_id)
        if kind:
            q = q.where(Document.kind == kind)
        if sector:
            q = q.where(Document.sector == sector)
        if public:
            q = q.where(Document.published.is_(True))
        return [to_dict(d) for d in s.execute(q.order_by(Document.created_at.desc())).scalars()]
