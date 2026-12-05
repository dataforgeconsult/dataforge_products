"""Optimus-PROD: equipment health, failure prediction, work orders and production opportunities.

Readings arrive from a SCADA / OPC UA gateway (or files) as (asset, sensor, time, value). For each asset and sensor:
  baseline   mean and spread over a reference window (days 30 to 14 before now), so slow drift is measured against normal
  level      the last 24 hours against that baseline, as a z-score, and against the sensor's alarm and trip limits
  trend      least-squares slope over the last 7 days, per day
  RUL        days until the trend reaches the trip limit (only when the trend is heading there)
Health is 100 minus penalties for level, trend and limit proximity. The 7-day failure probability comes from a logistic
blend of the same signals; once the asset history holds enough failures, a gradient-boosting model trained on past windows
(label: a recorded failure within the next 7 days) replaces it, but only if it beats the rule on held-out windows.

When the probability crosses `failure_alert_threshold` (default 0.5) or RUL falls under 7 days, a work order is raised with
the asset's parts list and a due date before the projected failure.

Production: daily well data (oil, gas, water, hours on, test potential) give deferment by cause and ranked opportunities.
"""
from __future__ import annotations

import io
import math
from collections import defaultdict
from datetime import timedelta
from typing import Any, Optional

import numpy as np
from sqlalchemy import func, select

from ..db import Asset, AssetEvent, Facility, ModelArtifact, ProductionDaily, Reading, Well, WorkOrder, session_scope, to_dict, utcnow, aware
from ..services import audit
from .common import notify, org_settings, parse_dt, short_code

PRIMARY = {"pump": "vibration_mm_s", "compressor": "vibration_mm_s", "turbine": "vibration_mm_s", "esp": "current_a", "generator": "temperature_c"}


def ingest(org_id: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok, bad = 0, 0
    with session_scope() as s:
        tags = {a.tag.upper(): a.id for a in s.execute(select(Asset).where(Asset.org_id == org_id)).scalars()}
        batch = []
        for r in rows:
            aid = tags.get(str(r.get("asset") or r.get("tag") or "").upper())
            ts = parse_dt(r.get("ts") or r.get("time"))
            try:
                v = float(r["value"])
            except (KeyError, TypeError, ValueError):
                v = None
            if not aid or ts is None or v is None or not r.get("sensor") or math.isnan(v):
                bad += 1
                continue
            batch.append(Reading(org_id=org_id, asset_id=aid, sensor=str(r["sensor"])[:40], ts=ts, value=v))
            ok += 1
        s.add_all(batch)
    return {"accepted": ok, "rejected": bad}


def _series(s, org_id: str, asset_id: str, since) -> dict[str, list[tuple[Any, float]]]:
    out: dict[str, list[tuple[Any, float]]] = defaultdict(list)
    for sensor, ts, v in s.execute(select(Reading.sensor, Reading.ts, Reading.value).where(
            Reading.org_id == org_id, Reading.asset_id == asset_id, Reading.ts >= since).order_by(Reading.ts)):
        out[sensor].append((aware(ts), v))
    return out


def _features(asset: Asset, series: dict[str, list[tuple[Any, float]]], at) -> Optional[dict[str, Any]]:
    """Signals for one asset at time `at` (only data before `at` is used)."""
    sens = {}
    for sensor, pts in series.items():
        base = [v for t, v in pts if at - timedelta(days=30) <= t < at - timedelta(days=14)]
        last = [v for t, v in pts if at - timedelta(hours=24) <= t < at]
        week = [(t, v) for t, v in pts if at - timedelta(days=7) <= t < at]
        if len(base) < 24 or len(last) < 3 or len(week) < 12:
            continue
        mu = float(np.median(base))                       # robust: a past failure inside the window doesn't move "normal"
        sd = float(1.4826 * np.median(np.abs(np.array(base) - mu))) or float(np.std(base)) or 1e-6
        x = np.array([(t - at).total_seconds() / 86400 for t, _ in week])
        y = np.array([v for _, v in week])
        slope = float(np.polyfit(x, y, 1)[0]) if len(set(x)) > 1 else 0.0
        cur = float(np.mean(last))
        lim = (asset.limits or {}).get(sensor, {})
        alarm, trip = lim.get("alarm"), lim.get("trip")
        rul = None
        if trip is not None and slope > 0 and cur < trip:
            rul = (trip - cur) / slope
        elif trip is not None and cur >= trip:
            rul = 0.0
        sens[sensor] = {"z": (cur - mu) / sd, "slope": slope, "slope_sd": slope / sd, "cur": cur, "base": mu, "alarm": alarm, "trip": trip,
                        "alarm_ratio": (cur / alarm) if alarm else None, "rul": rul}
    if not sens:
        return None
    zmax = max(v["z"] for v in sens.values())            # degradation shows as readings rising above normal
    trend = max(v["slope_sd"] for v in sens.values())
    ratio = max((v["alarm_ratio"] or 0) for v in sens.values())
    ruls = [v["rul"] for v in sens.values() if v["rul"] is not None]
    rul = min(ruls) if ruls else None
    return {"sensors": sens, "zmax": zmax, "trend": trend, "ratio": ratio, "rul": rul,
            "x": [zmax, trend, ratio, (1 / (1 + rul)) if rul is not None else 0.0, asset.criticality]}


def _rule_prob(f: dict[str, Any]) -> float:
    rul_term = 0.0 if f["rul"] is None else max(0.0, (14 - f["rul"]) / 14) * 2.5
    z = -4.2 + 0.55 * max(0, f["zmax"] - 1) + 1.6 * max(0, f["trend"]) + 2.2 * max(0, f["ratio"] - 0.8) + rul_term
    return 1 / (1 + math.exp(-z))


def _drivers(f: dict[str, Any]) -> list[str]:
    out = []
    for sensor, v in sorted(f["sensors"].items(), key=lambda kv: -kv[1]["z"]):
        if v["z"] < 2 and v["slope_sd"] < 0.3 and (v["alarm_ratio"] or 0) < 0.9:
            continue
        name = sensor.replace("_mm_s", " (mm/s)").replace("_c", " (°C)").replace("_bar", " (bar)").replace("_a", " (A)").replace("_m3h", " (m³/h)").replace("_", " ")
        txt = f"{name} {v['cur']:.1f} vs normal {v['base']:.1f}"
        if v["slope"] > 0 and v["slope_sd"] >= 0.3:
            txt += f", rising {v['slope']:.2f}/day"
        if v["alarm"]:
            txt += f" (alarm {v['alarm']}, trip {v['trip']})"
        if v["rul"] is not None and v["rul"] < 60:
            txt += f"; reaches trip in about {v['rul']:.0f} days"
        out.append(txt[:1].upper() + txt[1:])
    return out[:4]


def train(org_id: str, actor: str = "system") -> dict[str, Any]:
    from sklearn.ensemble import GradientBoostingClassifier
    from sklearn.metrics import roc_auc_score

    import joblib

    now = utcnow()
    X, y, rule = [], [], []
    with session_scope() as s:
        assets = s.execute(select(Asset).where(Asset.org_id == org_id)).scalars().all()
        fails = defaultdict(list)
        for e in s.execute(select(AssetEvent).where(AssetEvent.org_id == org_id, AssetEvent.kind == "failure")).scalars():
            fails[e.asset_id].append(aware(e.at))
        for a in assets:
            ser = _series(s, org_id, a.id, now - timedelta(days=150))
            for d in range(30, 140, 2):
                at = now - timedelta(days=d)
                f = _features(a, ser, at)
                if not f:
                    continue
                X.append(f["x"])
                rule.append(_rule_prob(f))
                y.append(1 if any(at < t <= at + timedelta(days=7) for t in fails[a.id]) else 0)
    if len(y) < 150 or sum(y) < 8 or sum(y) == len(y):
        return {"trained": False, "windows": len(y), "failures": int(sum(y)), "reason": "Not enough recorded failures yet; using the rule"}
    X, y, rule = np.array(X), np.array(y), np.array(rule)
    test = np.arange(len(y)) % 4 == 0
    clf = GradientBoostingClassifier(n_estimators=120, max_depth=2, random_state=3).fit(X[~test], y[~test])
    auc = roc_auc_score(y[test], clf.predict_proba(X[test])[:, 1]) if len(set(y[test])) > 1 else None
    rauc = roc_auc_score(y[test], rule[test]) if len(set(y[test])) > 1 else None
    used = bool(auc is not None and rauc is not None and auc > rauc + 0.02)
    buf = io.BytesIO()
    joblib.dump(GradientBoostingClassifier(n_estimators=120, max_depth=2, random_state=3).fit(X, y), buf)
    metrics = {"windows": int(len(y)), "failures": int(y.sum()), "auc": None if auc is None else round(auc, 3),
               "rule_auc": None if rauc is None else round(rauc, 3), "used": used}
    with session_scope() as s:
        ver = (s.scalar(select(func.max(ModelArtifact.version)).where(ModelArtifact.org_id == org_id, ModelArtifact.kind == "optimus")) or 0) + 1
        s.query(ModelArtifact).filter(ModelArtifact.org_id == org_id, ModelArtifact.kind == "optimus").update({"active": False})
        s.add(ModelArtifact(org_id=org_id, kind="optimus", version=ver, metrics=metrics, blob=buf.getvalue(), active=True))
        audit(s, org_id, actor, "optimus.trained", f"v{ver}", metrics)
    return {"trained": True, "version": ver, **metrics}


def _model(org_id: str):
    import joblib

    with session_scope() as s:
        a = s.execute(select(ModelArtifact).where(ModelArtifact.org_id == org_id, ModelArtifact.kind == "optimus", ModelArtifact.active.is_(True))).scalar_one_or_none()
        if a and (a.metrics or {}).get("used"):
            return joblib.load(io.BytesIO(a.blob)), a.metrics
        return None, (a.metrics if a else {})


def score(org_id: str, actor: str = "system") -> dict[str, Any]:
    now = utcnow()
    thr = float(org_settings(org_id)["failure_alert_threshold"])
    clf, _m = _model(org_id)
    raised, scored = [], 0
    with session_scope() as s:
        for a in s.execute(select(Asset).where(Asset.org_id == org_id)).scalars():
            f = _features(a, _series(s, org_id, a.id, now - timedelta(days=31)), now)
            if not f:
                continue
            scored += 1
            p = _rule_prob(f)
            if clf is not None:
                p = 0.5 * p + 0.5 * float(clf.predict_proba(np.array([f["x"]]))[0, 1])
            health = 100 - min(35, 6 * max(0, f["zmax"] - 1)) - min(30, 25 * max(0, f["trend"])) - min(35, 70 * max(0, f["ratio"] - 0.5))
            a.health, a.failure_prob, a.rul_days = round(max(0, health), 1), round(p, 3), None if f["rul"] is None else round(f["rul"], 1)
            a.drivers, a.scored_at = _drivers(f), now
            due_days = 7 if f["rul"] is None else max(0.5, min(7, f["rul"] * 0.7))
            if (p >= thr or (f["rul"] is not None and f["rul"] < 7)) and a.status != "down":
                if not s.execute(select(WorkOrder.id).where(WorkOrder.org_id == org_id, WorkOrder.asset_id == a.id,
                                                            WorkOrder.status.in_(["open", "scheduled"]))).first():
                    wo = WorkOrder(org_id=org_id, code=short_code("WO", 5), asset_id=a.id, title=f"{a.tag} {a.name}: {(a.drivers or ['condition deteriorating'])[0]}",
                                   priority="P1" if p >= 0.75 or (f["rul"] is not None and f["rul"] < 3) else "P2", source="predictive",
                                   due_at=now + timedelta(days=due_days), parts=a.parts or [],
                                   evidence={"failure_prob": a.failure_prob, "rul_days": a.rul_days, "health": a.health, "drivers": a.drivers})
                    s.add(wo)
                    s.flush()
                    raised.append((a.tag, a.name, p, wo.code))
        audit(s, org_id, actor, "optimus.scored", None, {"assets": scored, "work_orders": len(raised)})
    for tag, name, p, code in raised:
        notify(org_id, "maintenance", f"Predictive alert: {tag} {name}, {p:.0%} chance of failure in 7 days ({code})", {"asset": tag, "probability": p, "work_order": code})
    return {"scored": scored, "work_orders": len(raised), "model": "gradient boosting + rule" if clf is not None else "rule"}


def assets(org_id: str) -> list[dict[str, Any]]:
    with session_scope() as s:
        fac = {f.id: f.name for f in s.execute(select(Facility).where(Facility.org_id == org_id)).scalars()}
        rows = s.execute(select(Asset).where(Asset.org_id == org_id)).scalars().all()
        return sorted([{**to_dict(a), "facility": fac.get(a.facility_id or "", "")} for a in rows], key=lambda x: -(x["failure_prob"] or 0))


def asset_detail(org_id: str, aid: str) -> dict[str, Any]:
    now = utcnow()
    with session_scope() as s:
        a = s.get(Asset, aid)
        if not a or a.org_id != org_id:
            raise KeyError(aid)
        ser = _series(s, org_id, aid, now - timedelta(days=21))
        evs = s.execute(select(AssetEvent).where(AssetEvent.org_id == org_id, AssetEvent.asset_id == aid).order_by(AssetEvent.at.desc()).limit(20)).scalars().all()
        wos = s.execute(select(WorkOrder).where(WorkOrder.org_id == org_id, WorkOrder.asset_id == aid).order_by(WorkOrder.created_at.desc()).limit(10)).scalars().all()
        series = {}
        for sensor, pts in ser.items():
            daily = defaultdict(list)
            for t, v in pts:
                daily[(t.date().isoformat(), t.hour // 6)].append(v)
            series[sensor] = [{"t": f"{d}T{q * 6:02d}", "v": round(float(np.mean(v)), 3)} for (d, q), v in sorted(daily.items())]
        return {**to_dict(a), "series": series, "events": [to_dict(e) for e in evs], "work_orders": [to_dict(w) for w in wos]}


def work_orders(org_id: str, status: str = "") -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(WorkOrder).where(WorkOrder.org_id == org_id)
        if status == "open":
            q = q.where(WorkOrder.status.in_(["open", "scheduled"]))
        elif status:
            q = q.where(WorkOrder.status == status)
        tags = {a.id: (a.tag, a.name) for a in s.execute(select(Asset).where(Asset.org_id == org_id)).scalars()}
        return [{**to_dict(w), "asset_tag": tags.get(w.asset_id, ("", ""))[0], "asset": tags.get(w.asset_id, ("", ""))[1]}
                for w in s.execute(q.order_by(WorkOrder.created_at.desc()).limit(300)).scalars()]


def update_wo(org_id: str, wid: str, status: str, note: str, failure_found: str, actor: str) -> dict[str, Any]:
    if status not in ("open", "scheduled", "done", "cancelled"):
        raise ValueError("unknown status")
    with session_scope() as s:
        w = s.get(WorkOrder, wid)
        if not w or w.org_id != org_id:
            raise KeyError(wid)
        w.status, w.note = status, (note or w.note)
        if status == "done":
            w.completed_at = utcnow()
            s.add(AssetEvent(org_id=org_id, asset_id=w.asset_id, kind="maintenance", mode=failure_found[:80], note=note[:2000]))
            if failure_found:     # what the technician found is the label the model learns from
                s.add(AssetEvent(org_id=org_id, asset_id=w.asset_id, kind="failure", mode=failure_found[:80], note="found during predictive work order " + w.code))
        audit(s, org_id, actor, f"workorder.{status}", w.code, {"found": failure_found})
        return to_dict(w)


# ------------------------------------------------------------------ production
def production(org_id: str, days: int = 30, oil_price_usd: float = 75.0) -> dict[str, Any]:
    now = utcnow()
    since = (now - timedelta(days=days)).date().isoformat()
    prev0 = (now - timedelta(days=days * 2)).date().isoformat()
    with session_scope() as s:
        wells = {w.id: w for w in s.execute(select(Well).where(Well.org_id == org_id)).scalars()}
        rows = s.execute(select(ProductionDaily).where(ProductionDaily.org_id == org_id, ProductionDaily.day >= prev0)).scalars().all()
    cur = [r for r in rows if r.day >= since]
    prev = [r for r in rows if r.day < since]
    by_day = defaultdict(lambda: {"oil": 0.0, "potential": 0.0, "gas": 0.0, "water": 0.0})
    for r in cur:
        d = by_day[r.day]
        d["oil"] += r.oil_bbl
        d["potential"] += r.potential_bbl or r.oil_bbl
        d["gas"] += r.gas_mscf
        d["water"] += r.water_bbl
    causes = defaultdict(float)
    per_well = defaultdict(lambda: {"oil": 0.0, "pot": 0.0, "water": 0.0, "hours": 0.0, "days": 0, "causes": defaultdict(float)})
    for r in cur:
        w = per_well[r.well_id]
        w["oil"] += r.oil_bbl
        w["pot"] += r.potential_bbl or r.oil_bbl
        w["water"] += r.water_bbl
        w["hours"] += r.hours_on
        w["days"] += 1
        lost = max(0.0, (r.potential_bbl or r.oil_bbl) - r.oil_bbl)
        cause = r.downtime_cause or ("underperformance" if lost > 0 else "")
        if lost > 0:
            causes[cause] += lost
            w["causes"][cause] += lost
    prev_wc = defaultdict(lambda: [0.0, 0.0])
    for r in prev:
        prev_wc[r.well_id][0] += r.water_bbl
        prev_wc[r.well_id][1] += r.water_bbl + r.oil_bbl
    opps = []
    for wid, w in per_well.items():
        if not w["days"]:
            continue
        uptime = w["hours"] / (24 * w["days"])
        wc = w["water"] / (w["water"] + w["oil"]) if w["water"] + w["oil"] else 0
        pwc = prev_wc[wid][0] / prev_wc[wid][1] if prev_wc[wid][1] else wc
        deferred = (w["pot"] - w["oil"]) / w["days"]
        actions = []
        top = max(w["causes"].items(), key=lambda kv: kv[1])[0] if w["causes"] else ""
        if uptime < 0.85:
            actions.append(f"Chronic downtime: on line {uptime:.0%} of hours, mostly {top or 'unrecorded causes'}")
        if uptime >= 0.9 and w["oil"] < 0.85 * w["pot"]:
            actions.append(f"Producing {w['oil'] / w['pot']:.0%} of its last test with good uptime: retest, check choke and artificial lift")
        if wc - pwc > 0.05:
            actions.append(f"Water cut up from {pwc:.0%} to {wc:.0%}: review choke and zone isolation")
        if deferred > 5 and actions:
            name = wells[wid].name if wid in wells else wid
            opps.append({"well_id": wid, "well": name, "deferred_bpd": round(deferred, 1), "value_usd_month": round(deferred * 30 * oil_price_usd),
                         "uptime": round(uptime, 3), "water_cut": round(wc, 3), "actions": actions})
    tot_oil, tot_pot = sum(d["oil"] for d in by_day.values()), sum(d["potential"] for d in by_day.values())
    return {"days": days, "oil_price_usd": oil_price_usd, "trend": [{"day": k, **{kk: round(vv, 1) for kk, vv in v.items()}} for k, v in sorted(by_day.items())],
            "avg_bpd": round(tot_oil / max(1, len(by_day)), 1), "efficiency": round(tot_oil / tot_pot, 3) if tot_pot else None,
            "deferment_by_cause": sorted([{"cause": k, "bbl": round(v)} for k, v in causes.items()], key=lambda x: -x["bbl"]),
            "opportunities": sorted(opps, key=lambda x: -x["deferred_bpd"])[:20]}


def overview(org_id: str) -> dict[str, Any]:
    a = assets(org_id)
    with session_scope() as s:
        open_wo = s.scalar(select(func.count()).select_from(WorkOrder).where(WorkOrder.org_id == org_id, WorkOrder.status.in_(["open", "scheduled"]))) or 0
    _, m = _model(org_id)
    scored = [x for x in a if x["health"] is not None]
    return {"assets": len(a), "at_risk": sum(1 for x in a if (x["failure_prob"] or 0) >= float(org_settings(org_id)["failure_alert_threshold"])),
            "avg_health": round(sum(x["health"] for x in scored) / len(scored), 1) if scored else None, "open_work_orders": open_wo, "model": m}
