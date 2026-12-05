"""Sentinel-PIPE: leak detection, third-party interference and corrosion forecasting for pipelines.

Leaks (computational pipeline monitoring, in the spirit of API RP 1130):
  For each pair of neighbouring stations the engine compares flow in and flow out minute by minute. Line pack is handled by
  comparing rolling 3-minute means rather than single readings. When the imbalance exceeds `leak_imbalance_pct` (default 2%)
  of throughput for `leak_persist_minutes` (default 3) and the pressure at both ends has fallen, a leak is raised. The
  location comes from the pressure drops: a leak pulls pressure down most at the nearer station, so the distance from the
  upstream station is L * dP_down / (dP_up + dP_down). Detection time (first imbalance to alarm) is recorded per event.

Interference: distributed acoustic sensing (DAS) events are classified from duration, energy and dominant frequency against
  class signatures (tapping, digging, vehicle, footsteps, background). Signatures are a starting point and should be calibrated
  on each fibre. Two or more tapping/digging events within 200 m and 2 hours raise an interference incident.

Corrosion: two or more inline-inspection runs give a wall-loss rate per 100 m bin. Bins projected to reach the minimum
  allowable wall within 5 years raise a corrosion forecast with the year it is reached.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import timedelta
from typing import Any, Optional

import numpy as np
from sqlalchemy import select

from ..db import DasEvent, FlowReading, IliReading, PipeEvent, Pipeline, PipeStation, session_scope, to_dict, utcnow, aware
from ..services import audit
from .common import haversine_km, notify, org_settings, parse_dt

# mean, spread of (log10 duration s, energy dB, log10 Hz) for each class
SIGNATURES = {
    "tapping":    ((0.9, 0.35), (34, 6), (math.log10(900), 0.25)),
    "digging":    ((2.2, 0.4), (40, 7), (math.log10(120), 0.25)),
    "vehicle":    ((1.4, 0.3), (28, 6), (math.log10(25), 0.3)),
    "footsteps":  ((1.2, 0.4), (14, 5), (math.log10(4), 0.3)),
    "background": ((0.5, 0.6), (8, 5), (math.log10(60), 0.6)),
}
THREAT = {"tapping", "digging"}


# ------------------------------------------------------------------ geometry
def point_at_km(route: list[Any], km: float) -> tuple[Optional[float], Optional[float]]:
    if not route:
        return None, None
    if len(route) == 1:
        return route[0][0], route[0][1]
    acc = 0.0
    for a, b in zip(route, route[1:]):
        seg = haversine_km(a[0], a[1], b[0], b[1])
        if acc + seg >= km and seg > 0:
            f = (km - acc) / seg
            return a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1])
        acc += seg
    return route[-1][0], route[-1][1]


# ------------------------------------------------------------------ ingest
def ingest_flow(org_id: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok = bad = 0
    with session_scope() as s:
        st = {x.code.upper(): x.id for x in s.execute(select(PipeStation).where(PipeStation.org_id == org_id)).scalars()}
        batch = []
        for r in rows:
            sid = st.get(str(r.get("station") or "").upper())
            ts = parse_dt(r.get("ts"))
            try:
                p, q = float(r["pressure_bar"]), float(r["flow_m3h"])
            except (KeyError, TypeError, ValueError):
                p = q = None
            if not sid or ts is None or p is None or q is None:
                bad += 1
                continue
            batch.append(FlowReading(org_id=org_id, station_id=sid, ts=ts, pressure_bar=p, flow_m3h=q))
            ok += 1
        s.add_all(batch)
    return {"accepted": ok, "rejected": bad}


def classify(duration_s: float, energy_db: float, hz: float) -> tuple[str, float]:
    x = (math.log10(max(duration_s, 0.1)), energy_db, math.log10(max(hz, 0.5)))
    ll = {}
    for cls, sig in SIGNATURES.items():
        ll[cls] = -sum(((xi - m) / sd) ** 2 / 2 + math.log(sd) for xi, (m, sd) in zip(x, sig))
    mx = max(ll.values())
    p = {k: math.exp(v - mx) for k, v in ll.items()}
    tot = sum(p.values())
    best = max(p, key=p.get)
    return best, round(p[best] / tot, 3)


def ingest_das(org_id: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok = bad = 0
    with session_scope() as s:
        pipes = {p.code.upper(): p.id for p in s.execute(select(Pipeline).where(Pipeline.org_id == org_id)).scalars()}
        for r in rows:
            pid = pipes.get(str(r.get("pipeline") or "").upper())
            ts = parse_dt(r.get("ts"))
            try:
                km, dur, en, hz = float(r["km"]), float(r["duration_s"]), float(r["energy_db"]), float(r["dominant_hz"])
            except (KeyError, TypeError, ValueError):
                pid = None
            if not pid or ts is None:
                bad += 1
                continue
            cls, conf = classify(dur, en, hz)
            s.add(DasEvent(org_id=org_id, pipeline_id=pid, km=km, ts=ts, duration_s=dur, energy_db=en, dominant_hz=hz, cls=cls, confidence=conf))
            ok += 1
    return {"accepted": ok, "rejected": bad}


def ingest_ili(org_id: str, pipeline_code: str, run_date: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok = bad = 0
    with session_scope() as s:
        p = s.execute(select(Pipeline).where(Pipeline.org_id == org_id, Pipeline.code == pipeline_code.upper())).scalar_one_or_none()
        if not p:
            raise KeyError(pipeline_code)
        for r in rows:
            try:
                s.add(IliReading(org_id=org_id, pipeline_id=p.id, run_date=run_date, km=float(r["km"]), wall_mm=float(r["wall_mm"])))
                ok += 1
            except (KeyError, TypeError, ValueError):
                bad += 1
    return {"accepted": ok, "rejected": bad}


# ------------------------------------------------------------------ leak detection
def _minute_series(s, org_id: str, station_id: str, since) -> dict[Any, tuple[float, float]]:
    out = {}
    for ts, p, q in s.execute(select(FlowReading.ts, FlowReading.pressure_bar, FlowReading.flow_m3h).where(
            FlowReading.org_id == org_id, FlowReading.station_id == station_id, FlowReading.ts >= since).order_by(FlowReading.ts)):
        out[aware(ts).replace(second=0, microsecond=0)] = (p, q)
    return out


def detect_leaks(org_id: str, hours: int = 48, actor: str = "system") -> dict[str, Any]:
    cfg = org_settings(org_id)
    pct, persist = float(cfg["leak_imbalance_pct"]) / 100, int(cfg["leak_persist_minutes"])
    since = utcnow() - timedelta(hours=hours)
    raised = []
    with session_scope() as s:
        for pipe in s.execute(select(Pipeline).where(Pipeline.org_id == org_id)).scalars():
            stations = s.execute(select(PipeStation).where(PipeStation.org_id == org_id, PipeStation.pipeline_id == pipe.id).order_by(PipeStation.km)).scalars().all()
            for up, dn in zip(stations, stations[1:]):
                a, b = _minute_series(s, org_id, up.id, since), _minute_series(s, org_id, dn.id, since)
                times = sorted(set(a) & set(b))
                if len(times) < 30:
                    continue
                qa = np.array([a[t][1] for t in times])
                qb = np.array([b[t][1] for t in times])
                pa = np.array([a[t][0] for t in times])
                pb = np.array([b[t][0] for t in times])
                k = 3
                ma = np.convolve(qa, np.ones(k) / k, mode="same")
                mb = np.convolve(qb, np.ones(k) / k, mode="same")
                imb = (ma - mb) / np.maximum(ma, 1e-6)
                run, start = 0, None
                i = 30
                while i < len(times):
                    if imb[i] > pct:
                        start = i if run == 0 else start
                        run += 1
                        if run >= persist:
                            j0 = max(0, start - 30)
                            dpu = float(np.mean(pa[j0:start - 2]) - np.mean(pa[i - 2:i + 1])) if start - 2 > j0 else 0.0
                            dpd = float(np.mean(pb[j0:start - 2]) - np.mean(pb[i - 2:i + 1])) if start - 2 > j0 else 0.0
                            if dpu > 0.05 and dpd > 0.05:
                                L = dn.km - up.km
                                km = up.km + L * dpd / (dpu + dpd)
                                t0, t1 = times[start], times[i]
                                dup = s.execute(select(PipeEvent).where(PipeEvent.org_id == org_id, PipeEvent.pipeline_id == pipe.id, PipeEvent.kind == "leak",
                                                                       PipeEvent.started_at >= t0 - timedelta(hours=2), PipeEvent.started_at <= t0 + timedelta(hours=2))).first()
                                if not dup:
                                    lost = float(np.mean(ma[start:i + 1] - mb[start:i + 1]))
                                    lat, lon = point_at_km(pipe.route, km)
                                    conf = min(0.99, 0.5 + 0.1 * run + min(0.3, (dpu + dpd) / 4))
                                    ev = PipeEvent(org_id=org_id, pipeline_id=pipe.id, kind="leak", km=round(km, 2), lat=lat, lon=lon, started_at=t0, detected_at=t1,
                                                   confidence=round(conf, 2), severity=min(100, int(40 + lost / max(1, np.mean(ma[j0:start] if start > j0 else ma)) * 1000)),
                                                   title=f"Probable leak on {pipe.code} near km {km:.1f} between {up.code} and {dn.code}",
                                                   detail={"imbalance_pct": round(float(imb[i]) * 100, 2), "lost_m3h": round(lost, 1), "dp_up_bar": round(dpu, 2),
                                                           "dp_down_bar": round(dpd, 2), "segment": [up.code, dn.code], "detection_minutes": round((t1 - t0).total_seconds() / 60, 1),
                                                           "location_uncertainty_km": round(max(0.5, 0.08 * L), 1)})
                                    s.add(ev)
                                    s.flush()
                                    raised.append((pipe.code, ev.title, to_dict(ev)))
                            # skip past this episode
                            while i < len(times) and imb[i] > pct * 0.5:
                                i += 1
                            run, start = 0, None
                    else:
                        run, start = 0, None
                    i += 1
        audit(s, org_id, actor, "sentinel.leak_scan", None, {"raised": len(raised)})
    for code, title, ev in raised:
        notify(org_id, "leak", title, {"pipeline": code, "km": ev["km"], "lat": ev["lat"], "lon": ev["lon"], "confidence": ev["confidence"]})
    return {"leaks": len(raised)}


def detect_interference(org_id: str, hours: int = 72) -> dict[str, Any]:
    since = utcnow() - timedelta(hours=hours)
    raised = []
    with session_scope() as s:
        pipes = {p.id: p for p in s.execute(select(Pipeline).where(Pipeline.org_id == org_id)).scalars()}
        evs = s.execute(select(DasEvent).where(DasEvent.org_id == org_id, DasEvent.ts >= since, DasEvent.cls.in_(THREAT), DasEvent.confidence >= 0.5)
                        .order_by(DasEvent.ts)).scalars().all()
        groups: list[list[DasEvent]] = []
        for e in evs:
            for g in groups:
                if g[0].pipeline_id == e.pipeline_id and abs(g[-1].km - e.km) <= 0.2 and aware(e.ts) - aware(g[-1].ts) <= timedelta(hours=2):
                    g.append(e)
                    break
            else:
                groups.append([e])
        for g in groups:
            if len(g) < 2:
                continue
            pipe = pipes[g[0].pipeline_id]
            t0 = aware(g[0].ts)
            km = round(float(np.mean([e.km for e in g])), 2)
            if s.execute(select(PipeEvent.id).where(PipeEvent.org_id == org_id, PipeEvent.pipeline_id == pipe.id, PipeEvent.kind == "interference",
                                                    PipeEvent.km.between(km - 0.3, km + 0.3), PipeEvent.started_at >= t0 - timedelta(hours=3),
                                                    PipeEvent.started_at <= t0 + timedelta(hours=3))).first():
                continue
            kinds = defaultdict(int)
            for e in g:
                kinds[e.cls] += 1
            main = max(kinds, key=kinds.get)
            lat, lon = point_at_km(pipe.route, km)
            ev = PipeEvent(org_id=org_id, pipeline_id=pipe.id, kind="interference", km=km, lat=lat, lon=lon, started_at=t0, detected_at=aware(g[1].ts),
                           confidence=round(float(np.mean([e.confidence for e in g])), 2), severity=85 if main == "tapping" else 65,
                           title=f"{'Hot-tap' if main == 'tapping' else 'Excavation'} activity on {pipe.code} at km {km:.1f}",
                           detail={"events": len(g), "classes": dict(kinds), "window_min": round((aware(g[-1].ts) - t0).total_seconds() / 60)})
            s.add(ev)
            s.flush()
            raised.append((pipe.code, ev.title, km, lat, lon))
    for code, title, km, lat, lon in raised:
        notify(org_id, "interference", title, {"pipeline": code, "km": km, "lat": lat, "lon": lon})
    return {"incidents": len(raised)}


# ------------------------------------------------------------------ corrosion
def corrosion(org_id: str, pipeline_id: str, bin_km: float = 0.1) -> list[dict[str, Any]]:
    with session_scope() as s:
        p = s.get(Pipeline, pipeline_id)
        if not p or p.org_id != org_id:
            raise KeyError(pipeline_id)
        runs = defaultdict(lambda: defaultdict(list))
        for r in s.execute(select(IliReading).where(IliReading.org_id == org_id, IliReading.pipeline_id == pipeline_id)).scalars():
            runs[r.run_date][int(r.km / bin_km)].append(r.wall_mm)
        nominal, minimum = p.nominal_wall_mm, p.min_wall_mm
    dates = sorted(runs)
    if len(dates) < 2:
        return []
    d0, d1 = dates[0], dates[-1]
    from datetime import date

    years = max(0.1, (date.fromisoformat(d1) - date.fromisoformat(d0)).days / 365.25)
    this_year = utcnow().year
    out = []
    for b in sorted(set(runs[d0]) & set(runs[d1])):
        w0, w1 = min(runs[d0][b]), min(runs[d1][b])
        rate = max(0.0, (w0 - w1) / years)
        yrs = (w1 - minimum) / rate if rate > 0 else None
        out.append({"km": round(b * bin_km, 2), "wall_mm": round(w1, 2), "loss_pct": round((nominal - w1) / nominal * 100, 1),
                    "rate_mm_yr": round(rate, 3), "years_left": None if yrs is None else round(yrs, 1),
                    "reach_min_year": None if yrs is None else int(int(d1[:4]) + yrs)})
    return out


def forecast_corrosion(org_id: str) -> dict[str, Any]:
    raised = 0
    with session_scope() as s:
        pipes = s.execute(select(Pipeline).where(Pipeline.org_id == org_id)).scalars().all()
        pids = [(p.id, p.code, p.route) for p in pipes]
    for pid, code, route in pids:
        bins = [b for b in corrosion(org_id, pid) if b["years_left"] is not None and b["years_left"] < 5]
        # merge neighbouring bins into features
        feats: list[list[dict]] = []
        for b in bins:
            if feats and b["km"] - feats[-1][-1]["km"] <= 0.21:
                feats[-1].append(b)
            else:
                feats.append([b])
        with session_scope() as s:
            for f in feats:
                worst = min(f, key=lambda x: x["years_left"])
                km = worst["km"]
                if s.execute(select(PipeEvent.id).where(PipeEvent.org_id == org_id, PipeEvent.pipeline_id == pid, PipeEvent.kind == "corrosion",
                                                        PipeEvent.km.between(f[0]["km"] - 0.05, f[-1]["km"] + 0.05))).first():
                    continue
                lat, lon = point_at_km(route, km)
                s.add(PipeEvent(org_id=org_id, pipeline_id=pid, kind="corrosion", km=km, lat=lat, lon=lon, confidence=0.8,
                                severity=min(100, int(100 - worst["years_left"] * 12)),
                                title=f"{code} km {f[0]['km']:.1f}–{f[-1]['km'] + 0.1:.1f}: wall reaches minimum around {worst['reach_min_year']}",
                                detail={"from_km": f[0]["km"], "to_km": round(f[-1]["km"] + 0.1, 2), "wall_mm": worst["wall_mm"], "rate_mm_yr": worst["rate_mm_yr"],
                                        "years_left": worst["years_left"], "reach_min_year": worst["reach_min_year"]}))
                raised += 1
    return {"forecasts": raised}


# ------------------------------------------------------------------ views
def events(org_id: str, kind: str = "", status: str = "") -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(PipeEvent).where(PipeEvent.org_id == org_id)
        if kind:
            q = q.where(PipeEvent.kind == kind)
        if status == "open":
            q = q.where(PipeEvent.status.in_(["open", "dispatched"]))
        elif status:
            q = q.where(PipeEvent.status == status)
        codes = {p.id: p.code for p in s.execute(select(Pipeline).where(Pipeline.org_id == org_id)).scalars()}
        return [{**to_dict(e), "pipeline": codes.get(e.pipeline_id, "")} for e in s.execute(q.order_by(PipeEvent.detected_at.desc()).limit(300)).scalars()]


def update_event(org_id: str, eid: str, status: str, note: str, actor: str) -> dict[str, Any]:
    if status not in ("open", "dispatched", "confirmed", "false_alarm", "resolved"):
        raise ValueError("unknown status")
    with session_scope() as s:
        e = s.get(PipeEvent, eid)
        if not e or e.org_id != org_id:
            raise KeyError(eid)
        e.status = status
        if note:
            e.note = (e.note + "\n" if e.note else "") + note[:2000]
        if status in ("resolved", "false_alarm"):
            e.resolved_at = utcnow()
        audit(s, org_id, actor, f"pipe_event.{status}", e.id, {"kind": e.kind})
        return to_dict(e)


def network(org_id: str) -> dict[str, Any]:
    with session_scope() as s:
        pipes = s.execute(select(Pipeline).where(Pipeline.org_id == org_id)).scalars().all()
        st = s.execute(select(PipeStation).where(PipeStation.org_id == org_id)).scalars().all()
        latest = {}
        for x in st:
            r = s.execute(select(FlowReading).where(FlowReading.org_id == org_id, FlowReading.station_id == x.id).order_by(FlowReading.ts.desc()).limit(1)).scalar_one_or_none()
            latest[x.id] = r
        return {"pipelines": [to_dict(p) for p in pipes],
                "stations": [{**to_dict(x), "pressure_bar": latest[x.id].pressure_bar if latest[x.id] else None,
                              "flow_m3h": latest[x.id].flow_m3h if latest[x.id] else None, "at": to_dict(latest[x.id])["ts"] if latest[x.id] else None} for x in st],
                "events": [e for e in events(org_id, status="open")]}


def segment_trace(org_id: str, pipeline_id: str, hours: int = 6) -> dict[str, Any]:
    since = utcnow() - timedelta(hours=hours)
    with session_scope() as s:
        st = s.execute(select(PipeStation).where(PipeStation.org_id == org_id, PipeStation.pipeline_id == pipeline_id).order_by(PipeStation.km)).scalars().all()
        out = []
        for x in st:
            ser = _minute_series(s, org_id, x.id, since)
            pts = sorted(ser.items())[::5]
            out.append({"code": x.code, "km": x.km, "points": [{"t": t.isoformat(), "p": round(v[0], 2), "q": round(v[1], 1)} for t, v in pts]})
        das = s.execute(select(DasEvent).where(DasEvent.org_id == org_id, DasEvent.pipeline_id == pipeline_id, DasEvent.ts >= utcnow() - timedelta(days=3))
                        .order_by(DasEvent.ts.desc()).limit(300)).scalars().all()
        return {"stations": out, "das": [to_dict(d) for d in das]}


def overview(org_id: str) -> dict[str, Any]:
    ev = events(org_id)
    leaks = [e for e in ev if e["kind"] == "leak"]
    det = [e["detail"].get("detection_minutes") for e in leaks if e["detail"].get("detection_minutes") is not None]
    with session_scope() as s:
        km = sum(p.length_km for p in s.execute(select(Pipeline).where(Pipeline.org_id == org_id)).scalars())
    return {"km_monitored": round(km), "open": sum(1 for e in ev if e["status"] in ("open", "dispatched")),
            "leaks_30d": sum(1 for e in leaks if aware(parse_dt(e["detected_at"])) >= utcnow() - timedelta(days=30)),
            "median_detection_min": round(float(np.median(det)), 1) if det else None,
            "interference_30d": sum(1 for e in ev if e["kind"] == "interference" and aware(parse_dt(e["detected_at"])) >= utcnow() - timedelta(days=30)),
            "corrosion_forecasts": sum(1 for e in ev if e["kind"] == "corrosion" and e["status"] in ("open", "dispatched"))}
