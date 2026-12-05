"""Flare-Guard: measured flaring checked against satellite, intensity against the cap, penalties, regulator reports and credits.

Satellite check: night-time detections (VIIRS Nightfire style: position and radiant heat in MW) within 1 km of a stack are
attributed to the nearest one. A VIIRS pixel is about 750 m across, so stacks closer together than that cannot be told apart
and should be registered as one stack for this check. Radiant heat is converted to volume with a factor learned from days when both meter and satellite saw the
stack (least squares through the origin); until there are 10 such days a default of 1 MW ~ 95 mscf/d is used, and the result
says which. A metered day under 60% of the satellite estimate is flagged as possible under-reporting; detections with no
stack within 1 km are listed as unregistered flares.

Intensity: flared gas per barrel of oil (mscf/bbl) against `flare_cap_intensity`.

Penalties: the Nigerian Flare Gas (Prevention of Waste and Pollution) Regulations 2018 set USD 2.00 per mscf for facilities
producing 10,000 bbl/d or more and USD 0.50 below that. Both rates are defaults to check against current NUPRC guidance; an
organisation can set its own with `flare_penalty_usd_per_mscf`.

Regulator report: a monthly record per facility (gas produced, utilised, flared, intensity, penalty, satellite variance) that
can be exported as CSV. Its columns are a working template; align them with the current NUPRC / NOSDRA return before filing.

Credits: avoided flaring against a project's baseline, converted at 0.066 tCO2e per mscf (combustion plus 2% methane slip at
GWP-100 of 28). The factor depends on the methodology a registry approves; it is a setting, and estimates are labelled as
such until a verifier signs them off. Each lifecycle step (verified, issued, sold, retired) is written to the signed ledger.
"""
from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Optional

import numpy as np
from sqlalchemy import select

from ..db import CarbonCredit, CarbonProject, Facility, FlareDaily, FlareReport, FlareStack, SatDetection, session_scope, to_dict, utcnow
from ..services import audit
from .common import haversine_km, ledger_append, notify, org_settings

DEFAULT_MSCF_PER_MW = 95.0
TCO2E_PER_MSCF = 0.066
UNDER_REPORT = 0.6


def penalty_rate(org_id: str, fac: Facility) -> tuple[float, str]:
    cfg = org_settings(org_id)
    if cfg.get("flare_penalty_usd_per_mscf") not in (None, ""):
        return float(cfg["flare_penalty_usd_per_mscf"]), "organisation setting"
    big = (fac.oil_bpd_class or 0) >= 10000
    return (2.0 if big else 0.5), f"Flare Gas Regulations 2018 default ({'>=' if big else '<'}10,000 bbl/d); verify current rates"


# ------------------------------------------------------------------ satellite reconciliation
def attribute(org_id: str) -> dict[str, Any]:
    """Attach detections to stacks, learn MW -> mscf/d, estimate volumes and return the factor used."""
    with session_scope() as s:
        stacks = s.execute(select(FlareStack).where(FlareStack.org_id == org_id)).scalars().all()
        dets = s.execute(select(SatDetection).where(SatDetection.org_id == org_id)).scalars().all()
        for d in dets:
            best, bd = None, 1.0
            for st in stacks:
                km = haversine_km(d.lat, d.lon, st.lat, st.lon)
                if km <= bd:
                    best, bd = st, km
            d.stack_id = best.id if best else None
        s.flush()
        metered = {(r.stack_id, r.day): r.flared_mscf for r in s.execute(select(FlareDaily).where(FlareDaily.org_id == org_id)).scalars()}
        pairs = [(d.radiant_heat_mw, metered[(d.stack_id, d.day)]) for d in dets if d.stack_id and (d.stack_id, d.day) in metered and metered[(d.stack_id, d.day)] > 0]
        # calibrate on the stacks' typical days, not on the outliers we are trying to catch
        if len(pairs) >= 10:
            x = np.array([p[0] for p in pairs])
            y = np.array([p[1] for p in pairs])
            ratio = y / np.maximum(x, 1e-6)
            keep = (ratio > np.percentile(ratio, 20)) & (ratio < np.percentile(ratio, 95))
            factor, src = float(np.sum(x[keep] * y[keep]) / np.sum(x[keep] ** 2)), f"calibrated on {int(keep.sum())} matched days"
        else:
            factor, src = DEFAULT_MSCF_PER_MW, "default (fewer than 10 matched days)"
        for d in dets:
            d.est_mscf = round(d.radiant_heat_mw * factor, 1)
        return {"factor_mscf_per_mw": round(factor, 2), "source": src, "detections": len(dets)}


def reconcile(org_id: str, days: int = 90) -> dict[str, Any]:
    cal = attribute(org_id)
    since = (utcnow() - timedelta(days=days)).date().isoformat()
    with session_scope() as s:
        stacks = {x.id: x for x in s.execute(select(FlareStack).where(FlareStack.org_id == org_id)).scalars()}
        facs = {f.id: f for f in s.execute(select(Facility).where(Facility.org_id == org_id)).scalars()}
        metered = {(r.stack_id, r.day): r.flared_mscf for r in s.execute(select(FlareDaily).where(FlareDaily.org_id == org_id, FlareDaily.day >= since)).scalars()}
        dets = s.execute(select(SatDetection).where(SatDetection.org_id == org_id, SatDetection.day >= since)).scalars().all()
        under, unknown = [], []
        for d in dets:
            if not d.stack_id:
                unknown.append({"day": d.day, "lat": d.lat, "lon": d.lon, "radiant_heat_mw": d.radiant_heat_mw, "est_mscf": d.est_mscf})
                continue
            m = metered.get((d.stack_id, d.day))
            if m is not None and d.est_mscf and m < UNDER_REPORT * d.est_mscf:
                st = stacks[d.stack_id]
                under.append({"day": d.day, "stack": st.code, "facility": facs[st.facility_id].name if st.facility_id in facs else "", "metered_mscf": round(m, 1),
                              "satellite_mscf": d.est_mscf, "gap_mscf": round(d.est_mscf - m, 1)})
    under.sort(key=lambda x: -x["gap_mscf"])
    return {**cal, "under_reported": under, "unregistered": unknown, "under_reported_mscf": round(sum(u["gap_mscf"] for u in under), 1)}


# ------------------------------------------------------------------ intensity, penalties, reports
def monthly(org_id: str, period: str) -> list[dict[str, Any]]:
    with session_scope() as s:
        stacks = {x.id: x for x in s.execute(select(FlareStack).where(FlareStack.org_id == org_id)).scalars()}
        facs = {f.id: f for f in s.execute(select(Facility).where(Facility.org_id == org_id)).scalars()}
        rows = s.execute(select(FlareDaily).where(FlareDaily.org_id == org_id, FlareDaily.day.like(f"{period}-%"))).scalars().all()
        sats = s.execute(select(SatDetection).where(SatDetection.org_id == org_id, SatDetection.day.like(f"{period}-%"))).scalars().all()
    cap = float(org_settings(org_id)["flare_cap_intensity"])
    agg = defaultdict(lambda: {"flared": 0.0, "gas": 0.0, "oil": 0.0, "days": set(), "sat": 0.0, "seen": 0.0})
    metered = {}
    for r in rows:
        st = stacks.get(r.stack_id)
        if not st:
            continue
        a = agg[st.facility_id]
        a["flared"] += r.flared_mscf
        a["gas"] += r.gas_produced_mscf
        a["oil"] += r.oil_bbl
        a["days"].add(r.day)
        metered[(r.stack_id, r.day)] = r.flared_mscf
    seen = set()
    for d in sats:                         # compare only stack-days the satellite actually saw (clouds hide some nights)
        if d.stack_id and d.stack_id in stacks and (d.stack_id, d.day) in metered:
            a = agg[stacks[d.stack_id].facility_id]
            a["sat"] += d.est_mscf or 0
            if (d.stack_id, d.day) not in seen:
                a["seen"] += metered[(d.stack_id, d.day)]
                seen.add((d.stack_id, d.day))
    out = []
    for fid, a in agg.items():
        f = facs[fid]
        rate, basis = penalty_rate(org_id, f)
        inten = a["flared"] / a["oil"] if a["oil"] else None
        out.append({"facility_id": fid, "facility": f.name, "code": f.code, "period": period, "days": len(a["days"]), "gas_produced_mscf": round(a["gas"]),
                    "flared_mscf": round(a["flared"]), "utilised_mscf": round(max(0.0, a["gas"] - a["flared"])),
                    "utilisation_pct": round((1 - a["flared"] / a["gas"]) * 100, 1) if a["gas"] else None, "oil_bbl": round(a["oil"]),
                    "intensity_mscf_per_bbl": None if inten is None else round(inten, 3), "cap": cap, "over_cap": bool(inten is not None and inten > cap),
                    "penalty_rate_usd": rate, "penalty_basis": basis, "penalty_usd": round(a["flared"] * rate, 2),
                    "satellite_mscf": round(a["sat"]), "satellite_variance_pct": round((a["sat"] - a["seen"]) / a["seen"] * 100, 1) if a["seen"] and a["sat"] else None,
                    "tco2e": round(a["flared"] * float(org_settings(org_id).get("tco2e_per_mscf", TCO2E_PER_MSCF)), 1)})
    return sorted(out, key=lambda x: -x["flared_mscf"])


def trend(org_id: str, days: int = 120) -> list[dict[str, Any]]:
    since = (utcnow() - timedelta(days=days)).date().isoformat()
    with session_scope() as s:
        rows = s.execute(select(FlareDaily).where(FlareDaily.org_id == org_id, FlareDaily.day >= since)).scalars().all()
    by = defaultdict(lambda: [0.0, 0.0, 0.0])
    for r in rows:
        by[r.day][0] += r.flared_mscf
        by[r.day][1] += r.gas_produced_mscf
        by[r.day][2] += r.oil_bbl
    return [{"day": d, "flared": round(v[0]), "gas": round(v[1]), "intensity": round(v[0] / v[2], 3) if v[2] else None} for d, v in sorted(by.items())]


def generate_report(org_id: str, facility_id: str, period: str, actor: str) -> dict[str, Any]:
    row = next((r for r in monthly(org_id, period) if r["facility_id"] == facility_id), None)
    if not row:
        raise KeyError("no flaring data for that facility and month")
    rec = reconcile(org_id)
    row = {**row, "under_reported_days": [u for u in rec["under_reported"] if u["day"].startswith(period) and u["facility"] == row["facility"]],
           "satellite_factor": rec["factor_mscf_per_mw"], "template_note": "Working template: align with the current NUPRC / NOSDRA return before filing."}
    with session_scope() as s:
        r = s.execute(select(FlareReport).where(FlareReport.org_id == org_id, FlareReport.facility_id == facility_id, FlareReport.period == period)).scalar_one_or_none()
        if r and r.status != "draft":
            raise ValueError(f"the {period} report is already {r.status}")
        if r is None:
            r = FlareReport(org_id=org_id, facility_id=facility_id, period=period)
            s.add(r)
        r.payload, r.generated_by, r.generated_at = row, actor, utcnow()
        audit(s, org_id, actor, "flare.report_generated", f"{row['code']} {period}", {"flared": row["flared_mscf"]})
        s.flush()
        return to_dict(r)


def set_report_status(org_id: str, rid: str, status: str, actor: str) -> dict[str, Any]:
    if status not in ("approved", "submitted"):
        raise ValueError("status must be approved or submitted")
    with session_scope() as s:
        r = s.get(FlareReport, rid)
        if not r or r.org_id != org_id:
            raise KeyError(rid)
        if status == "submitted" and r.status != "approved":
            raise ValueError("approve the report before marking it submitted")
        r.status = status
        ledger_append(s, org_id, f"flare_report.{status}", f"{r.payload.get('code')} {r.period}", {"flared_mscf": r.payload.get("flared_mscf"), "penalty_usd": r.payload.get("penalty_usd")})
        audit(s, org_id, actor, f"flare.report_{status}", r.period, {})
        return to_dict(r)


def reports(org_id: str) -> list[dict[str, Any]]:
    with session_scope() as s:
        return [to_dict(r) for r in s.execute(select(FlareReport).where(FlareReport.org_id == org_id).order_by(FlareReport.period.desc())).scalars()]


def report_csv(org_id: str, rid: str) -> tuple[str, str]:
    with session_scope() as s:
        r = s.get(FlareReport, rid)
        if not r or r.org_id != org_id:
            raise KeyError(rid)
        p = r.payload
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["field", "value"])
        for k in ("facility", "code", "period", "days", "gas_produced_mscf", "utilised_mscf", "flared_mscf", "utilisation_pct", "oil_bbl",
                  "intensity_mscf_per_bbl", "cap", "penalty_rate_usd", "penalty_usd", "penalty_basis", "satellite_mscf", "satellite_variance_pct", "tco2e"):
            w.writerow([k, p.get(k)])
        w.writerow([])
        w.writerow(["under_reported_day", "stack", "metered_mscf", "satellite_mscf"])
        for u in p.get("under_reported_days", []):
            w.writerow([u["day"], u["stack"], u["metered_mscf"], u["satellite_mscf"]])
        w.writerow([])
        w.writerow(["status", r.status])
        w.writerow(["note", p.get("template_note")])
        return f"flare-{p.get('code')}-{r.period}.csv", buf.getvalue()


# ------------------------------------------------------------------ utilisation options
def options(org_id: str, facility_id: str, gas_price_usd_mmbtu: float = 2.5, power_usd_mwh: float = 90.0) -> dict[str, Any]:
    with session_scope() as s:
        f = s.get(Facility, facility_id)
        if not f or f.org_id != org_id:
            raise KeyError(facility_id)
        ids = [x.id for x in s.execute(select(FlareStack).where(FlareStack.org_id == org_id, FlareStack.facility_id == facility_id)).scalars()]
        since = (utcnow() - timedelta(days=90)).date().isoformat()
        vals = [r.flared_mscf for r in s.execute(select(FlareDaily).where(FlareDaily.org_id == org_id, FlareDaily.stack_id.in_(ids), FlareDaily.day >= since)).scalars()]
        rate, _ = penalty_rate(org_id, f)
    if not vals:
        return {"facility": f.name, "options": [], "note": "No flaring recorded in the last 90 days"}
    q = float(np.sum(vals)) / 90                          # all stacks at the facility, mscf per day
    mmbtu = q * 1.037
    avoided_penalty = q * rate * 365
    opts = [
        {"option": "Gas-to-power", "fit": "on-site or grid power", "size": f"{mmbtu / 24 / 9.5:.1f} MW (heat rate 9.5 MMBtu/MWh)",
         "revenue_usd_yr": round(mmbtu / 9.5 * power_usd_mwh * 365 * 0.9), "capex_usd": [round(mmbtu / 24 / 9.5 * 0.9e6), round(mmbtu / 24 / 9.5 * 1.4e6)], "min_mscfd": 500},
        {"option": "CNG trucking", "fit": "industrial buyers within ~200 km", "size": f"{q:,.0f} mscf/d",
         "revenue_usd_yr": round(mmbtu * gas_price_usd_mmbtu * 1.6 * 365 * 0.85), "capex_usd": [round(q * 2500), round(q * 4000)], "min_mscfd": 300},
        {"option": "Mini-LNG", "fit": "larger, steady volumes", "size": f"{q * 1.037 / 52:,.0f} t/d LNG",
         "revenue_usd_yr": round(mmbtu * gas_price_usd_mmbtu * 2.4 * 365 * 0.85), "capex_usd": [round(q * 6000), round(q * 9000)], "min_mscfd": 3000},
        {"option": "Re-injection", "fit": "pressure support where the reservoir allows", "size": f"{q:,.0f} mscf/d",
         "revenue_usd_yr": 0, "capex_usd": [round(q * 1500), round(q * 3000)], "min_mscfd": 200},
    ]
    for o in opts:
        o["viable"] = q >= o["min_mscfd"]
        o["avoided_penalty_usd_yr"] = round(avoided_penalty)
        o["credits_tco2e_yr"] = round(q * 365 * TCO2E_PER_MSCF * (0.85 if o["option"] != "Re-injection" else 0.95))
        mid = sum(o["capex_usd"]) / 2
        annual = o["revenue_usd_yr"] + o["avoided_penalty_usd_yr"]
        o["payback_years"] = round(mid / annual, 1) if annual else None
    return {"facility": f.name, "flared_mscfd": round(q), "penalty_rate_usd": rate, "options": opts,
            "assumptions": {"gas_price_usd_mmbtu": gas_price_usd_mmbtu, "power_usd_mwh": power_usd_mwh,
                            "note": "Screening estimates only: capex ranges and uplifts are indicative and need a vendor quote."}}


# ------------------------------------------------------------------ credits
def estimate_credits(org_id: str, period: str, actor: str = "system") -> int:
    factor = float(org_settings(org_id).get("tco2e_per_mscf", TCO2E_PER_MSCF))
    made = 0
    with session_scope() as s:
        for p in s.execute(select(CarbonProject).where(CarbonProject.org_id == org_id)).scalars():
            if p.start_day > f"{period}-31":
                continue
            ids = [x.id for x in s.execute(select(FlareStack).where(FlareStack.org_id == org_id, FlareStack.facility_id == p.facility_id)).scalars()]
            rows = s.execute(select(FlareDaily).where(FlareDaily.org_id == org_id, FlareDaily.stack_id.in_(ids), FlareDaily.day.like(f"{period}-%"),
                                                      FlareDaily.day >= p.start_day)).scalars().all()
            days = len({r.day for r in rows})
            if not days:
                continue
            avoided = max(0.0, p.baseline_mscf_day * days - sum(r.flared_mscf for r in rows))
            c = s.execute(select(CarbonCredit).where(CarbonCredit.org_id == org_id, CarbonCredit.project_id == p.id, CarbonCredit.vintage == period)).scalar_one_or_none()
            if c is None:
                c = CarbonCredit(org_id=org_id, project_id=p.id, vintage=period, tco2e=0, status="estimated")
                s.add(c)
            if c.status == "estimated":
                c.tco2e, c.updated_at = round(avoided * factor, 1), utcnow()
                made += 1
    return made


def credit_action(org_id: str, cid: str, action: str, actor: str, serial: str = "", price_usd: Optional[float] = None, buyer: str = "") -> dict[str, Any]:
    flow = {"verify": ("estimated", "verified"), "issue": ("verified", "issued"), "sell": ("issued", "sold"), "retire": (("issued", "sold"), "retired")}
    if action not in flow:
        raise ValueError("unknown action")
    frm, to = flow[action]
    with session_scope() as s:
        c = s.get(CarbonCredit, cid)
        if not c or c.org_id != org_id:
            raise KeyError(cid)
        if c.status not in (frm if isinstance(frm, tuple) else (frm,)):
            raise ValueError(f"a credit that is {c.status} cannot be {to}")
        if action == "issue":
            if not serial:
                raise ValueError("the registry serial range is required to issue")
            c.serial = serial[:120]
        if action == "sell":
            if price_usd is None or price_usd <= 0 or not buyer:
                raise ValueError("price and buyer are required to record a sale")
            c.price_usd, c.buyer = price_usd, buyer[:160]
        if action == "retire" and buyer:
            c.buyer = buyer[:160]
        c.status, c.updated_at = to, utcnow()
        ledger_append(s, org_id, f"credit.{to}", f"{c.vintage}:{c.id[:8]}", {"tco2e": c.tco2e, "serial": c.serial, "price_usd": c.price_usd, "buyer": c.buyer})
        audit(s, org_id, actor, f"credit.{to}", c.vintage, {"tco2e": c.tco2e})
        return to_dict(c)


def credits(org_id: str) -> dict[str, Any]:
    with session_scope() as s:
        projects = {p.id: to_dict(p) for p in s.execute(select(CarbonProject).where(CarbonProject.org_id == org_id)).scalars()}
        rows = [{**to_dict(c), "project": projects.get(c.project_id, {}).get("name", "")}
                for c in s.execute(select(CarbonCredit).where(CarbonCredit.org_id == org_id).order_by(CarbonCredit.vintage.desc())).scalars()]
    tot = defaultdict(float)
    for r in rows:
        tot[r["status"]] += r["tco2e"]
    price = float(org_settings(org_id)["carbon_price_usd"])
    return {"projects": list(projects.values()), "credits": rows, "totals": {k: round(v, 1) for k, v in tot.items()}, "carbon_price_usd": price,
            "value_unsold_usd": round((tot["verified"] + tot["issued"]) * price), "factor_tco2e_per_mscf": float(org_settings(org_id).get("tco2e_per_mscf", TCO2E_PER_MSCF))}


def overview(org_id: str) -> dict[str, Any]:
    today = utcnow().date()
    last = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    cur = today.strftime("%Y-%m")
    m = monthly(org_id, last) or monthly(org_id, cur)       # the last complete month is what gets reported
    rec = reconcile(org_id, days=30)
    return {"period": (m[0]["period"] if m else last), "flared_mscf": sum(x["flared_mscf"] for x in m), "penalty_usd": round(sum(x["penalty_usd"] for x in m)),
            "facilities_over_cap": sum(1 for x in m if x["over_cap"]), "utilisation_pct": round(100 * (1 - sum(x["flared_mscf"] for x in m) / max(1, sum(x["gas_produced_mscf"] for x in m))), 1) if m else None,
            "under_reported_days_30d": len(rec["under_reported"]), "unregistered_flares_30d": len(rec["unregistered"]), "satellite_factor": rec["factor_mscf_per_mw"]}
