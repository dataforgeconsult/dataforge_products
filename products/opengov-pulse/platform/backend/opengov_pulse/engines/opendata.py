"""Open data: dataset catalogue with freshness and reliability scores, tamper-evident publication chain, community flags,
missing-data red-flag board and the serialisers behind the public API (/api/v1/{workspace}/...)."""
from __future__ import annotations

import csv
import io
import json
from datetime import timedelta
from typing import Any, Callable

import httpx
from sqlalchemy import func, select

from ..db import (Agency, Anomaly, Bill, BudgetLine, Case, Contract, DatasetVersion, Document, Facility, FacilityStat, Grievance, Org, Project,
                  RecordFlag, Ruling, Tender, Vendor, VendorPayment, aware, session_scope, to_dict, utcnow)
from ..services import audit
from ..settings import get_settings
from .common import h

GENESIS = "0" * 64


def _budget(s, org_id):
    ag = {a.id: a.name for a in s.execute(select(Agency).where(Agency.org_id == org_id)).scalars()}
    return [{"agency": ag.get(b.agency_id, ""), "fiscal_year": b.fiscal_year, "period": b.period, "sector": b.sector, "programme": b.programme,
             "economic_class": b.economic_class, "appropriated": b.appropriated, "released": b.released, "actual": b.actual}
            for b in s.execute(select(BudgetLine).where(BudgetLine.org_id == org_id).order_by(BudgetLine.period)).scalars()]


def _contracts(s, org_id):
    ag = {a.id: a.name for a in s.execute(select(Agency).where(Agency.org_id == org_id)).scalars()}
    vn = {v.id: v.name for v in s.execute(select(Vendor).where(Vendor.org_id == org_id)).scalars()}
    return [{"ref": c.ref, "title": c.title, "agency": ag.get(c.agency_id, ""), "vendor": vn.get(c.vendor_id, ""), "sector": c.sector, "method": c.method,
             "item": c.item, "unit": c.unit, "quantity": c.quantity, "unit_price": c.unit_price, "value": c.value, "bidders": c.bidders,
             "awarded_at": to_dict(c)["awarded_at"], "anomaly_score": c.anomaly_score}
            for c in s.execute(select(Contract).where(Contract.org_id == org_id, Contract.classification == "public").order_by(Contract.awarded_at)).scalars()]


def _tenders(s, org_id):
    ag = {a.id: a.name for a in s.execute(select(Agency).where(Agency.org_id == org_id)).scalars()}
    return [{**{k: v for k, v in to_dict(t).items() if k not in ("id", "org_id", "agency_id")}, "agency": ag.get(t.agency_id, "")}
            for t in s.execute(select(Tender).where(Tender.org_id == org_id).order_by(Tender.published_at)).scalars()]


def _anomalies(s, org_id):
    return [{"kind": a.kind, "title": a.title, "score": a.score, "status": a.status, "sector": a.sector, "amount_at_risk": a.amount_at_risk,
             "reasons": a.reasons, "detected_at": to_dict(a)["detected_at"]}
            for a in s.execute(select(Anomaly).where(Anomaly.org_id == org_id, Anomaly.published.is_(True)).order_by(Anomaly.detected_at)).scalars()]


def _bills(s, org_id):
    return [{k: v for k, v in to_dict(b).items() if k not in ("id", "org_id", "sponsor_id")}
            for b in s.execute(select(Bill).where(Bill.org_id == org_id).order_by(Bill.introduced_at)).scalars()]


def _cases(s, org_id):
    from ..db import Court

    ct = {c.id: c for c in s.execute(select(Court).where(Court.org_id == org_id)).scalars()}
    return [{"court": ct[c.court_id].name if c.court_id in ct else "", "court_type": ct[c.court_id].court_type if c.court_id in ct else "",
             "category": c.category, "filed_month": aware(c.filed_at).strftime("%Y-%m"), "disposed_month": aware(c.disposed_at).strftime("%Y-%m") if c.disposed_at else None,
             "status": c.status} for c in s.execute(select(Case).where(Case.org_id == org_id, Case.sensitive.is_(False))).scalars()]


def _grievances(s, org_id):
    ag = {a.id: a.name for a in s.execute(select(Agency).where(Agency.org_id == org_id)).scalars()}
    return [{"code": g.code, "agency": ag.get(g.agency_id or "", ""), "category": g.category, "channel": g.channel, "status": g.status,
             "filed": aware(g.created_at).date().isoformat(), "resolved": aware(g.resolved_at).date().isoformat() if g.resolved_at else None}
            for g in s.execute(select(Grievance).where(Grievance.org_id == org_id).order_by(Grievance.created_at)).scalars()]


def _projects(s, org_id):
    return [{k: v for k, v in to_dict(p, exclude=("inspections",)).items() if k not in ("org_id", "contract_id")}
            for p in s.execute(select(Project).where(Project.org_id == org_id)).scalars()]


def _schools(s, org_id):
    fs = {f.id: f for f in s.execute(select(Facility).where(Facility.org_id == org_id, Facility.kind == "school")).scalars()}
    rows = []
    for st in s.execute(select(FacilityStat).where(FacilityStat.org_id == org_id)).scalars():
        if st.facility_id in fs:
            m = dict(st.metrics)
            m.pop("teacher_attendance", None)   # published only aggregated (Education module)
            rows.append({"school": fs[st.facility_id].name, "period": st.period, "students": fs[st.facility_id].capacity, **m})
    return rows


DATASETS: dict[str, dict[str, Any]] = {
    "budget-execution": {"title": "Budget execution (appropriated, released, actual)", "module": "executive", "fn": _budget, "cadence_days": 31},
    "contracts": {"title": "Contracts awarded", "module": "executive", "fn": _contracts, "cadence_days": 31},
    "tenders": {"title": "Tenders published", "module": "executive", "fn": _tenders, "cadence_days": 31},
    "anomaly-signals": {"title": "Published anomaly signals", "module": "executive", "fn": _anomalies, "cadence_days": 31},
    "bills": {"title": "Bills and their stages", "module": "legislative", "fn": _bills, "cadence_days": 14},
    "court-cases": {"title": "Court caseload (non-sensitive, monthly granularity)", "module": "judicial", "fn": _cases, "cadence_days": 92},
    "grievances": {"title": "Public grievances (no personal data)", "module": "grievances", "fn": _grievances, "cadence_days": 7},
    "projects": {"title": "Capital projects", "module": "infrastructure", "fn": _projects, "cadence_days": 31},
    "school-statistics": {"title": "School funding and outcomes", "module": "education", "fn": _schools, "cadence_days": 92},
}


def rows(org_id: str, slug: str) -> list[dict[str, Any]]:
    with session_scope() as s:
        return [{k: (round(v, 2) if isinstance(v, float) else v) for k, v in r.items()} for r in DATASETS[slug]["fn"](s, org_id)]


def published_rows(org_id: str, slug: str) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    """The latest published snapshot of a dataset. The open API serves only this, never live rows, so what people download
    is exactly what was hashed onto the chain and nothing unreviewed leaks before publication."""
    with session_scope() as s:
        v = s.execute(select(DatasetVersion).where(DatasetVersion.org_id == org_id, DatasetVersion.dataset == slug)
                      .order_by(DatasetVersion.version.desc()).limit(1)).scalar_one_or_none()
        if not v:
            return None
        return to_dict(v, exclude=("snapshot",)), list(v.snapshot or [])


def available(org_id: str, modules: list[str]) -> list[str]:
    return [k for k, d in DATASETS.items() if d["module"] in modules]


def publish(org_id: str, slug: str, actor: str) -> dict[str, Any]:
    """Snapshot the dataset, hash it and chain the hash to the previous publication of any dataset in this workspace."""
    data = rows(org_id, slug)
    content = h(json.dumps(data, sort_keys=True, default=str))
    with session_scope() as s:
        last_any = s.execute(select(DatasetVersion).where(DatasetVersion.org_id == org_id).order_by(DatasetVersion.published_at.desc(),
                                                                                                   DatasetVersion.id.desc()).limit(1)).scalar_one_or_none()
        last = s.execute(select(DatasetVersion).where(DatasetVersion.org_id == org_id, DatasetVersion.dataset == slug)
                         .order_by(DatasetVersion.version.desc()).limit(1)).scalar_one_or_none()
        if last and last.content_hash == content:
            return {**to_dict(last, exclude=("snapshot",)), "unchanged": True}
        prev = last_any.chain_hash if last_any else GENESIS
        ver = (last.version + 1) if last else 1
        chain = h(f"{prev}|{slug}|{ver}|{content}")
        anchor = ""
        if get_settings().anchor_url:
            try:
                anchor = str(httpx.post(get_settings().anchor_url, json={"hash": chain}, timeout=5).json().get("ref", ""))
            except Exception:
                anchor = ""
        v = DatasetVersion(org_id=org_id, dataset=slug, version=ver, rows=len(data), content_hash=content, prev_hash=prev, chain_hash=chain, anchor_ref=anchor,
                           snapshot=json.loads(json.dumps(data, default=str)))
        s.add(v)
        audit(s, org_id, actor, "opendata.published", slug, {"version": ver, "rows": len(data), "hash": content[:16]})
        s.flush()
        return to_dict(v, exclude=("snapshot",))


def verify_chain(org_id: str) -> dict[str, Any]:
    with session_scope() as s:
        vs = s.execute(select(DatasetVersion).where(DatasetVersion.org_id == org_id).order_by(DatasetVersion.published_at, DatasetVersion.id)).scalars().all()
    prev = GENESIS
    for v in vs:
        if v.prev_hash != prev or h(f"{v.prev_hash}|{v.dataset}|{v.version}|{v.content_hash}") != v.chain_hash:
            return {"valid": False, "broken_at": f"{v.dataset} v{v.version}", "versions": len(vs)}
        prev = v.chain_hash
    return {"valid": True, "versions": len(vs), "head": prev}


def verify_current(org_id: str, slug: str) -> dict[str, Any]:
    """Does today's data still match the last published hash? (Silent edits after publication show up here.)"""
    with session_scope() as s:
        last = s.execute(select(DatasetVersion).where(DatasetVersion.org_id == org_id, DatasetVersion.dataset == slug)
                         .order_by(DatasetVersion.version.desc()).limit(1)).scalar_one_or_none()
    if not last:
        return {"published": False}
    now = h(json.dumps(rows(org_id, slug), sort_keys=True, default=str))
    return {"published": True, "version": last.version, "matches_published": now == last.content_hash, "published_hash": last.content_hash, "current_hash": now}


def catalogue(org_id: str, modules: list[str]) -> list[dict[str, Any]]:
    now = utcnow()
    out = []
    with session_scope() as s:
        flags = dict(s.execute(select(RecordFlag.dataset, func.count(RecordFlag.id)).where(RecordFlag.org_id == org_id, RecordFlag.status == "open")
                               .group_by(RecordFlag.dataset)).all())
        upheld = dict(s.execute(select(RecordFlag.dataset, func.count(RecordFlag.id)).where(RecordFlag.org_id == org_id, RecordFlag.status == "upheld")
                                .group_by(RecordFlag.dataset)).all())
        for slug in available(org_id, modules):
            d = DATASETS[slug]
            last = s.execute(select(DatasetVersion).where(DatasetVersion.org_id == org_id, DatasetVersion.dataset == slug)
                             .order_by(DatasetVersion.version.desc()).limit(1)).scalar_one_or_none()
            age = (now - aware(last.published_at)).days if last else None
            freshness = 1.0 if age is not None and age <= d["cadence_days"] else (max(0.0, 1 - (age - d["cadence_days"]) / (2 * d["cadence_days"])) if age is not None else 0.0)
            n = last.rows if last else 0
            reliability = max(0.0, 1 - (upheld.get(slug, 0) * 5 + flags.get(slug, 0)) / max(n, 20)) if last else None
            out.append({"slug": slug, "title": d["title"], "module": d["module"], "cadence_days": d["cadence_days"], "version": last.version if last else 0,
                        "rows": n, "published_at": to_dict(last, exclude=("snapshot",))["published_at"] if last else None, "content_hash": last.content_hash if last else None,
                        "freshness": round(freshness, 2), "reliability": round(reliability, 2) if reliability is not None else None,
                        "open_flags": flags.get(slug, 0), "stale": age is None or age > d["cadence_days"]})
    return out


def missing_data(org_id: str) -> list[dict[str, Any]]:
    """Agencies that owe datasets (expected_datasets on each agency) and haven't published on time: the red-flag board."""
    now = utcnow()
    out = []
    with session_scope() as s:
        latest = {}
        for v in s.execute(select(DatasetVersion).where(DatasetVersion.org_id == org_id)).scalars():
            if v.dataset not in latest or v.published_at > latest[v.dataset].published_at:
                latest[v.dataset] = v
        for a in s.execute(select(Agency).where(Agency.org_id == org_id)).scalars():
            for exp in a.expected_datasets or []:
                v = latest.get(exp["dataset"])
                days = (now - aware(v.published_at)).days if v else None
                late = days is None or days > exp.get("cadence_days", 31)
                if late:
                    out.append({"agency": a.name, "dataset": exp["dataset"], "title": DATASETS.get(exp["dataset"], {}).get("title", exp["dataset"]),
                                "cadence_days": exp.get("cadence_days", 31), "days_since": days, "never_published": v is None})
    return sorted(out, key=lambda x: (not x["never_published"], -(x["days_since"] or 0)))


def to_csv(data: list[dict[str, Any]]) -> str:
    if not data:
        return ""
    buf = io.StringIO()
    keys = list(dict.fromkeys(k for r in data for k in r))
    w = csv.DictWriter(buf, fieldnames=keys)
    w.writeheader()
    for r in data:
        w.writerow({k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in r.items()})
    return buf.getvalue()


def flag_record(org_id: str, dataset: str, record_id: str, reason: str) -> dict[str, Any]:
    if dataset not in DATASETS or len(reason.strip()) < 10:
        raise ValueError("Choose a dataset and explain what looks wrong")
    from .common import redact

    red, _ = redact(reason.strip()[:2000])
    with session_scope() as s:
        f = RecordFlag(org_id=org_id, dataset=dataset, record_id=record_id[:80], reason=red)
        s.add(f)
        s.flush()
        return {"id": f.id, "status": "open"}


def resolve_flag(org_id: str, fid: str, status: str, resolution: str, actor: str):
    with session_scope() as s:
        f = s.get(RecordFlag, fid)
        if not f or f.org_id != org_id:
            raise KeyError(fid)
        f.status, f.resolution, f.resolved_by = status, resolution, actor
        audit(s, org_id, actor, f"opendata.flag_{status}", f.dataset, {"record": f.record_id})
