"""Revenue-Shield: finds energy theft and revenue leakage at an electricity distributor, and sends inspectors to the right doors.

Meter data: five-minute interval reads (kWh per interval, plus a phase/neutral current mismatch flag where the meter reports
it) are rolled up per meter per day as they arrive, keeping the 24-hour shape. Tamper events from smart meters (cover open,
magnet, reverse energy, missing neutral, power off) are stored as they are.

Theft score (0-100), per meter, from the last 30 days against the 60 before:
  consumption_drop   use fell by 40% or more with no tariff change
  zero_reads         more than 20% of intervals at exactly zero while the transformer was loaded
  flat_profile       day-to-day shape almost constant, typical of a bypass carrying the variable load
  neutral_mismatch   phase and neutral current disagree, the signature of a partial bypass
  tamper_events      cover-open, magnet or reverse-energy events
  peer_gap           far below the median of meters with the same tariff on the same transformer
  transformer_gap    the meter's transformer delivers much more energy than its meters record
Rules give most of the score; an Isolation Forest over the same features adds up to 15 points to a meter that already shows a
signal (up to 30 to one that shows none, which keeps it under the default threshold of 60 on its own).

Energy balance: per transformer, energy out (from its meter) against the sum of customer meters. Losses above the technical
allowance (default 8%) are the commercial loss to recover.

Inspections: expected recovery = estimated unbilled kWh per month x tariff x back-billing months (default 6) x the theft
probability. The queue is sorted by expected recovery per visit. Inspectors receive assignments in the offline app (sync
collection "inspections") and record result, findings, recovered amount, location and a photo fingerprint.

Customer risk: payment behaviour over the last six bills (share paid, lateness, arrears) for collections, scored 0-100.
ATC&C loss = 1 - billing efficiency x collection efficiency.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import timedelta
from typing import Any, Optional

import numpy as np
from sqlalchemy import func, select

from ..db import Agent, Bill, Inspection, Meter, MeterDay, SyncDoc, TamperEvent, Transformer, TransformerDay, session_scope, to_dict, utcnow, aware
from ..services import audit
from .common import haversine_km, notify, org_settings, parse_dt, short_code

TARIFF_NGN_KWH = {"A": 209.5, "B": 63.0, "C": 50.0, "D": 43.0, "E": 32.0}   # placeholders: set the current approved rates in settings
TECH_LOSS = 0.08
WEIGHTS = {"consumption_drop": 25, "zero_reads": 20, "flat_profile": 12, "neutral_mismatch": 28, "tamper_events": 24, "peer_gap": 12, "transformer_gap": 10}


def tariffs(org_id: str) -> dict[str, float]:
    return {**TARIFF_NGN_KWH, **(org_settings(org_id).get("tariff_ngn_kwh") or {})}


def _band(tariff: str) -> str:
    t = (tariff or "A").strip().upper()
    return t[0] if t and t[0] in TARIFF_NGN_KWH else "A"


# ------------------------------------------------------------------ ingest
def ingest_intervals(org_id: str, rows: list[dict[str, Any]], tz_hours: int = 1) -> dict[str, Any]:
    ok = bad = 0
    agg: dict[tuple[str, str], dict[str, Any]] = {}
    with session_scope() as s:
        meters = {m.meter_no.upper(): m.id for m in s.execute(select(Meter).where(Meter.org_id == org_id)).scalars()}
    for r in rows:
        mid = meters.get(str(r.get("meter") or "").upper())
        ts = parse_dt(r.get("ts"))
        try:
            kwh = float(r["kwh"])
        except (KeyError, TypeError, ValueError):
            kwh = None
        if not mid or ts is None or kwh is None or kwh < 0:
            bad += 1
            continue
        local = aware(ts) + timedelta(hours=tz_hours)
        k = (mid, local.date().isoformat())
        a = agg.setdefault(k, {"kwh": 0.0, "night": 0.0, "max_kw": 0.0, "n": 0, "zero": 0, "nm": 0, "hourly": [0.0] * 24})
        a["kwh"] += kwh
        a["hourly"][local.hour] += kwh
        if local.hour < 5:
            a["night"] += kwh
        a["max_kw"] = max(a["max_kw"], kwh * 12)
        a["n"] += 1
        a["zero"] += kwh == 0
        a["nm"] += str(r.get("neutral_mismatch", "")).lower() in ("1", "true", "yes")
        ok += 1
    with session_scope() as s:
        for (mid, day), a in agg.items():
            d = s.execute(select(MeterDay).where(MeterDay.org_id == org_id, MeterDay.meter_id == mid, MeterDay.day == day)).scalar_one_or_none()
            if d is None:
                d = MeterDay(org_id=org_id, meter_id=mid, day=day, kwh=0, night_kwh=0, max_kw=0, intervals=0, zero_intervals=0, neutral_mismatch=0, hourly=[0.0] * 24)
                s.add(d)
            d.kwh += a["kwh"]
            d.night_kwh += a["night"]
            d.max_kw = max(d.max_kw, a["max_kw"])
            d.intervals += a["n"]
            d.zero_intervals += a["zero"]
            d.neutral_mismatch += a["nm"]
            d.hourly = [round(x + y, 4) for x, y in zip(d.hourly or [0.0] * 24, a["hourly"])]
    return {"accepted": ok, "rejected": bad, "meter_days": len(agg)}


def ingest_tamper(org_id: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok = bad = 0
    kinds = {"cover_open", "magnet", "reverse_energy", "neutral_missing", "power_off"}
    with session_scope() as s:
        meters = {m.meter_no.upper(): m.id for m in s.execute(select(Meter).where(Meter.org_id == org_id)).scalars()}
        for r in rows:
            mid, ts, k = meters.get(str(r.get("meter") or "").upper()), parse_dt(r.get("ts")), str(r.get("kind") or "")
            if not mid or ts is None or k not in kinds:
                bad += 1
                continue
            s.add(TamperEvent(org_id=org_id, meter_id=mid, ts=ts, kind=k))
            ok += 1
    return {"accepted": ok, "rejected": bad}


# ------------------------------------------------------------------ scoring
def _features(org_id: str) -> tuple[list[str], np.ndarray, dict[str, dict[str, Any]]]:
    now = utcnow().date()
    d30, d90 = (now - timedelta(days=30)).isoformat(), (now - timedelta(days=90)).isoformat()
    with session_scope() as s:
        meters = {m.id: m for m in s.execute(select(Meter).where(Meter.org_id == org_id)).scalars()}
        days = s.execute(select(MeterDay).where(MeterDay.org_id == org_id, MeterDay.day >= d90)).scalars().all()
        tamper = defaultdict(lambda: defaultdict(int))
        for t in s.execute(select(TamperEvent).where(TamperEvent.org_id == org_id, TamperEvent.ts >= utcnow() - timedelta(days=30))).scalars():
            tamper[t.meter_id][t.kind] += 1
        tx_out = defaultdict(float)
        for t in s.execute(select(TransformerDay).where(TransformerDay.org_id == org_id, TransformerDay.day >= d30)).scalars():
            tx_out[t.transformer_id] += t.kwh_out
        meta = {mid: {"meter_no": m.meter_no, "tariff": m.tariff, "transformer_id": m.transformer_id, "changed": m.tariff_changed_on} for mid, m in meters.items()}
    per = defaultdict(lambda: {"recent": [], "prior": []})
    for d in days:
        per[d.meter_id]["recent" if d.day >= d30 else "prior"].append(d)
    stats: dict[str, dict[str, Any]] = {}
    for mid, v in per.items():
        r, p = v["recent"], v["prior"]
        if len(r) < 10:
            continue
        rk = float(np.mean([x.kwh for x in r]))
        pk = float(np.mean([x.kwh for x in p])) if len(p) >= 10 else None
        n = sum(x.intervals for x in r) or 1
        prof = np.array([x.hourly for x in sorted(r, key=lambda x: x.day)[-14:] if x.hourly and sum(x.hourly) > 0])
        flat = None
        if len(prof) >= 7:                 # how much each hour's share of the day varies from day to day (coefficient of variation)
            norm = prof / prof.sum(axis=1, keepdims=True)
            flat = float(np.mean(np.std(norm, axis=0) / np.maximum(norm.mean(axis=0), 1e-9)))
        stats[mid] = {"recent": rk, "prior": pk, "zero_share": sum(x.zero_intervals for x in r) / n, "nm_share": sum(x.neutral_mismatch for x in r) / n,
                      "flat": flat, "tamper": dict(tamper.get(mid, {}))}
    # peers: same transformer and tariff band
    groups = defaultdict(list)
    for mid, st in stats.items():
        groups[(meta[mid]["transformer_id"], _band(meta[mid]["tariff"]))].append(st["recent"])
    tx_meter = defaultdict(float)
    for mid, st in stats.items():
        tx_meter[meta[mid]["transformer_id"]] += st["recent"] * 30
    ids, X = [], []
    for mid, st in stats.items():
        peers = groups[(meta[mid]["transformer_id"], _band(meta[mid]["tariff"]))]
        st["peer_median"] = float(np.median(peers)) if len(peers) >= 4 else None
        tid = meta[mid]["transformer_id"]
        st["tx_loss"] = (1 - tx_meter[tid] / tx_out[tid]) if tx_out.get(tid) else None
        st.update(meta[mid])
        drop = (1 - st["recent"] / st["prior"]) if st["prior"] else 0.0
        ids.append(mid)
        X.append([drop, st["zero_share"], st["nm_share"], (0.1 - st["flat"]) if st["flat"] is not None else 0.0, sum(st["tamper"].values()),
                  (1 - st["recent"] / st["peer_median"]) if st["peer_median"] else 0.0, st["tx_loss"] or 0.0])
    return ids, np.array(X) if X else np.zeros((0, 7)), stats


def score(org_id: str, actor: str = "system") -> dict[str, Any]:
    from sklearn.ensemble import IsolationForest

    ids, X, stats = _features(org_id)
    if not ids:
        return {"scored": 0}
    iso = None
    if len(ids) >= 50:
        f = IsolationForest(n_estimators=200, contamination="auto", random_state=11).fit(X)
        raw = -f.score_samples(X)
        iso = (raw - raw.min()) / max(raw.max() - raw.min(), 1e-9)
    now = utcnow()
    results = {}
    for i, mid in enumerate(ids):
        st = stats[mid]
        f: list[dict[str, Any]] = []

        def add(code: str, detail: str, k: float = 1.0):
            f.append({"code": code, "detail": detail, "weight": round(WEIGHTS[code] * k, 1)})

        changed_recent = bool(st["changed"] and st["changed"] >= (now.date() - timedelta(days=90)).isoformat())
        if st["prior"] and st["recent"] <= 0.6 * st["prior"] and not changed_recent:
            add("consumption_drop", f"Down {1 - st['recent'] / st['prior']:.0%}: {st['recent']:.1f} kWh/day against {st['prior']:.1f} before", min(1.5, (1 - st["recent"] / st["prior"]) / 0.4))
        if st["zero_share"] > 0.2:
            add("zero_reads", f"{st['zero_share']:.0%} of intervals read exactly zero", min(1.5, st["zero_share"] / 0.3))
        if st["flat"] is not None and st["flat"] < 0.02:
            add("flat_profile", "Daily load shape barely changes from day to day")
        if st["nm_share"] > 0.05:
            add("neutral_mismatch", f"Phase and neutral current disagree in {st['nm_share']:.0%} of intervals", min(1.3, st["nm_share"] / 0.1))
        if st["tamper"]:
            add("tamper_events", ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in st["tamper"].items()), min(1.4, 0.6 + 0.2 * sum(st["tamper"].values())))
        if st["peer_median"] and st["recent"] < 0.35 * st["peer_median"]:
            add("peer_gap", f"{st['recent']:.1f} kWh/day against {st['peer_median']:.1f} for similar customers on the same transformer")
        if st["tx_loss"] is not None and st["tx_loss"] > TECH_LOSS + 0.12 and f:
            add("transformer_gap", f"Its transformer loses {st['tx_loss']:.0%} of energy (allowance {TECH_LOSS:.0%})")
        rule = min(100.0, sum(x["weight"] for x in f))
        bonus = 0.0 if iso is None else float(iso[i]) * (15 if f else 30)     # unusual alone can't cross the threshold
        sc = rule + bonus
        if iso is not None and iso[i] > 0.75:
            f.append({"code": "unusual_pattern", "detail": "Combination of signals unlike other meters (isolation forest)", "weight": round(bonus, 1)})
        results[mid] = (round(min(100.0, sc), 1), f)
    with session_scope() as s:
        for m in s.execute(select(Meter).where(Meter.org_id == org_id, Meter.id.in_(list(results)))).scalars():
            m.theft_score, m.factors = results[m.id]
            m.scored_at = now
        audit(s, org_id, actor, "revenue.scored", None, {"meters": len(results)})
    return {"scored": len(results), "isolation_forest": iso is not None}


def risk(org_id: str) -> int:
    """Customer payment risk from the last six bills."""
    with session_scope() as s:
        bills = defaultdict(list)
        for b in s.execute(select(Bill).where(Bill.org_id == org_id).order_by(Bill.period)).scalars():
            bills[b.meter_id].append(b)
        n = 0
        for m in s.execute(select(Meter).where(Meter.org_id == org_id, Meter.id.in_(list(bills)))).scalars():
            last = bills[m.id][-6:]
            billed = sum(b.amount_minor for b in last) or 1
            paid = sum(b.paid_minor for b in last)
            unpaid = sum(1 for b in last if b.paid_minor < b.amount_minor * 0.9)
            late = sum(1 for b in last if b.paid_at and (aware(b.paid_at).date().isoformat()[:7] > b.period))
            m.risk_score = round(min(100.0, 60 * (1 - min(1, paid / billed)) + 6 * unpaid + 3 * late), 1)
            n += 1
        return n


# ------------------------------------------------------------------ balance and losses
def balance(org_id: str, days: int = 30) -> list[dict[str, Any]]:
    since = (utcnow() - timedelta(days=days)).date().isoformat()
    with session_scope() as s:
        txs = {t.id: t for t in s.execute(select(Transformer).where(Transformer.org_id == org_id)).scalars()}
        out_kwh = defaultdict(float)
        for t in s.execute(select(TransformerDay).where(TransformerDay.org_id == org_id, TransformerDay.day >= since)).scalars():
            out_kwh[t.transformer_id] += t.kwh_out
        meter_tx = {m.id: m.transformer_id for m in s.execute(select(Meter).where(Meter.org_id == org_id)).scalars()}
        rec = defaultdict(float)
        for mid, kwh in s.execute(select(MeterDay.meter_id, func.sum(MeterDay.kwh)).where(MeterDay.org_id == org_id, MeterDay.day >= since).group_by(MeterDay.meter_id)):
            rec[meter_tx.get(mid)] += kwh or 0
        flagged = defaultdict(int)
        thr = float(org_settings(org_id)["theft_threshold"])
        for m in s.execute(select(Meter).where(Meter.org_id == org_id, Meter.theft_score >= thr)).scalars():
            flagged[m.transformer_id] += 1
        n_m = defaultdict(int)
        for tid in meter_tx.values():
            n_m[tid] += 1
    rate = tariffs(org_id)
    out = []
    for tid, t in txs.items():
        o = out_kwh.get(tid, 0.0)
        if not o:
            continue
        loss = 1 - rec[tid] / o
        excess = max(0.0, (loss - TECH_LOSS) * o)
        out.append({"transformer_id": tid, "code": t.code, "zone": t.zone, "feeder": t.feeder, "lat": t.lat, "lon": t.lon, "meters": n_m[tid],
                    "kwh_out": round(o), "kwh_metered": round(rec[tid]), "loss_pct": round(loss * 100, 1), "excess_kwh": round(excess),
                    "excess_value_minor": int(excess * rate["B"] * 100), "flagged_meters": flagged[tid]})
    return sorted(out, key=lambda x: -x["excess_kwh"])


def build_queue(org_id: str, actor: str = "system", limit: int = 60) -> dict[str, Any]:
    cfg = org_settings(org_id)
    thr = float(cfg["theft_threshold"])
    months = int(cfg.get("backbill_months", 6))
    rate = tariffs(org_id)
    made = 0
    with session_scope() as s:
        open_ids = {i.meter_id for i in s.execute(select(Inspection).where(Inspection.org_id == org_id, Inspection.status.in_(["queued", "assigned"]))).scalars()}
        recent = {i.meter_id for i in s.execute(select(Inspection).where(Inspection.org_id == org_id, Inspection.status == "done",
                                                                          Inspection.done_at >= utcnow() - timedelta(days=60))).scalars()}
        cands = s.execute(select(Meter).where(Meter.org_id == org_id, Meter.theft_score >= thr).order_by(Meter.theft_score.desc())).scalars().all()
        since = (utcnow() - timedelta(days=90)).date().isoformat()
        for m in cands:
            if m.id in open_ids or m.id in recent or made >= limit:
                continue
            rows = s.execute(select(MeterDay.day, MeterDay.kwh).where(MeterDay.org_id == org_id, MeterDay.meter_id == m.id, MeterDay.day >= since)).all()
            if not rows:
                continue
            d30 = (utcnow() - timedelta(days=30)).date().isoformat()
            rk = np.mean([k for d, k in rows if d >= d30] or [0])
            pk = np.mean([k for d, k in rows if d < d30] or [rk])
            peer = next((f for f in (m.factors or []) if f["code"] == "peer_gap"), None)
            gap_day = max(pk - rk, 0.0)
            if peer and gap_day < rk:
                gap_day = max(gap_day, rk)                 # at least doubles when it is far under its peers
            gap_day = max(gap_day, 2.0)
            p = min(0.95, m.theft_score / 100)
            exp = int(gap_day * 30 * months * rate[_band(m.tariff)] * 100 * p)
            s.add(Inspection(org_id=org_id, code=short_code("IN", 6), meter_id=m.id, reason="; ".join(f["detail"] for f in (m.factors or [])[:3])[:300],
                             expected_recovery_minor=exp, priority=round(exp / 1e6, 2), lat=m.lat, lon=m.lon))
            made += 1
        audit(s, org_id, actor, "revenue.queue_built", None, {"created": made})
    return {"created": made}


def assign(org_id: str, iid: str, agent_id: str, actor: str) -> dict[str, Any]:
    from .field import server_hlc

    with session_scope() as s:
        i = s.get(Inspection, iid)
        a = s.get(Agent, agent_id)
        if not i or i.org_id != org_id or not a or a.org_id != org_id:
            raise KeyError("inspection or inspector not found")
        if i.status not in ("queued", "assigned"):
            raise ValueError(f"inspection is {i.status}")
        m = s.get(Meter, i.meter_id)
        prev = i.agent_id
        i.agent_id, i.status = a.id, "assigned"
        if prev and prev != a.id:          # take the job off the previous inspector's phone
            old = s.execute(select(SyncDoc).where(SyncDoc.org_id == org_id, SyncDoc.collection == "inspections", SyncDoc.doc_id == i.code)).scalar_one_or_none()
            if old:
                s.delete(old)
                s.flush()
        hlc = server_hlc()
        fields = {k: {"v": v, "hlc": hlc} for k, v in {"code": i.code, "meter_no": m.meter_no, "customer": m.customer, "tariff": m.tariff, "zone": m.zone,
                                                        "meter_lat": m.lat, "meter_lon": m.lon, "reason": i.reason, "expected_minor": i.expected_recovery_minor}.items()}
        doc = s.execute(select(SyncDoc).where(SyncDoc.org_id == org_id, SyncDoc.collection == "inspections", SyncDoc.doc_id == i.code)).scalar_one_or_none()
        if doc is None:
            doc = SyncDoc(org_id=org_id, collection="inspections", doc_id=i.code, owner=a.id, fields={})
            s.add(doc)
        doc.owner, doc.fields, doc.max_hlc, doc.deleted_hlc = a.id, {**(doc.fields or {}), **fields}, hlc, ""
        audit(s, org_id, actor, "inspection.assigned", i.code, {"agent": a.code})
        return to_dict(i)


def auto_assign(org_id: str, actor: str = "system", per_agent: int = 8) -> dict[str, Any]:
    with session_scope() as s:
        agents = s.execute(select(Agent).where(Agent.org_id == org_id, Agent.active.is_(True))).scalars().all()
        load = {a.id: s.scalar(select(func.count()).select_from(Inspection).where(Inspection.org_id == org_id, Inspection.agent_id == a.id,
                                                                                    Inspection.status == "assigned")) or 0 for a in agents}
        q = s.execute(select(Inspection, Meter.zone).join(Meter, Meter.id == Inspection.meter_id)
                      .where(Inspection.org_id == org_id, Inspection.status == "queued").order_by(Inspection.priority.desc())).all()
        zones = {a.id: a.zone for a in agents}
        plan = []
        for insp, zone in q:
            cands = [a for a in agents if load[a.id] < per_agent and (not zones[a.id] or zones[a.id] == zone)]
            if not cands:
                continue
            a = min(cands, key=lambda x: load[x.id])
            load[a.id] += 1
            plan.append((insp.id, a.id))
    for iid, aid in plan:
        assign(org_id, iid, aid, actor)
    return {"assigned": len(plan)}


def apply_result(s, org_id: str, code: str, data: dict[str, Any], agent_id: str) -> bool:
    """Called by the sync projection when an inspector submits a result."""
    i = s.execute(select(Inspection).where(Inspection.org_id == org_id, Inspection.code == code)).scalar_one_or_none()
    if not i or i.agent_id != agent_id or not data.get("submitted"):
        return False
    result = str(data.get("result") or "")
    if result not in ("theft_confirmed", "no_issue", "faulty_meter", "no_access"):
        return False
    try:
        rec = int(float(data.get("recovered_minor") or 0))
    except (TypeError, ValueError):
        rec = 0
    i.result, i.findings, i.recovered_minor = result, str(data.get("findings") or "")[:2000], max(0, rec)
    lat, lon = data.get("lat"), data.get("lon")
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        lat = lon = None
    m = s.get(Meter, i.meter_id)
    away = None
    if lat is not None and m and m.lat is not None:
        away = haversine_km(lat, lon, m.lat, m.lon) * 1000
        if away > 300:
            i.findings = (i.findings + f"\n[check] Recorded {away:.0f} m from the meter's location").strip()
    i.lat, i.lon = lat, lon
    i.photo_hash = str(data.get("photo_hash") or "")[:64]
    if i.status != "done":
        i.status, i.done_at = "done", parse_dt(data.get("done_at")) or utcnow()
    if m and result == "theft_confirmed":
        m.factors = (m.factors or []) + [{"code": "confirmed", "detail": f"Theft confirmed on inspection {i.code}", "weight": 0}]
    if m and result == "no_issue":
        m.theft_score = round((m.theft_score or 0) * 0.5, 1)       # cooled down so it is not sent again next week
    return True


def inspections(org_id: str, status: str = "") -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(Inspection).where(Inspection.org_id == org_id)
        if status:
            q = q.where(Inspection.status == status)
        mm = {m.id: m for m in s.execute(select(Meter).where(Meter.org_id == org_id)).scalars()}
        ag = {a.id: a.name for a in s.execute(select(Agent).where(Agent.org_id == org_id)).scalars()}
        return [{**to_dict(i), "meter_no": mm[i.meter_id].meter_no if i.meter_id in mm else "", "customer": mm[i.meter_id].customer if i.meter_id in mm else "",
                 "zone": mm[i.meter_id].zone if i.meter_id in mm else "", "theft_score": mm[i.meter_id].theft_score if i.meter_id in mm else None,
                 "agent": ag.get(i.agent_id or "", "")} for i in s.execute(q.order_by(Inspection.priority.desc()).limit(400)).scalars()]


def meters(org_id: str, q: str = "", min_score: float = 0) -> list[dict[str, Any]]:
    with session_scope() as s:
        qq = select(Meter).where(Meter.org_id == org_id)
        if q:
            qq = qq.where((Meter.meter_no.ilike(f"%{q}%")) | (Meter.customer.ilike(f"%{q}%")))
        if min_score:
            qq = qq.where(Meter.theft_score >= min_score)
        tx = {t.id: t.code for t in s.execute(select(Transformer).where(Transformer.org_id == org_id)).scalars()}
        return [{**to_dict(m), "transformer": tx.get(m.transformer_id or "", "")} for m in s.execute(qq.order_by(Meter.theft_score.desc().nulls_last()).limit(300)).scalars()]


def meter_detail(org_id: str, mid: str) -> dict[str, Any]:
    with session_scope() as s:
        m = s.get(Meter, mid)
        if not m or m.org_id != org_id:
            raise KeyError(mid)
        days = s.execute(select(MeterDay).where(MeterDay.org_id == org_id, MeterDay.meter_id == mid).order_by(MeterDay.day.desc()).limit(90)).scalars().all()
        bills = s.execute(select(Bill).where(Bill.org_id == org_id, Bill.meter_id == mid).order_by(Bill.period.desc()).limit(12)).scalars().all()
        tam = s.execute(select(TamperEvent).where(TamperEvent.org_id == org_id, TamperEvent.meter_id == mid).order_by(TamperEvent.ts.desc()).limit(30)).scalars().all()
        ins = s.execute(select(Inspection).where(Inspection.org_id == org_id, Inspection.meter_id == mid).order_by(Inspection.created_at.desc())).scalars().all()
        return {**to_dict(m), "days": [{"day": d.day, "kwh": round(d.kwh, 2), "night_kwh": round(d.night_kwh, 2), "zero": d.zero_intervals, "nm": d.neutral_mismatch} for d in reversed(days)],
                "bills": [to_dict(b) for b in bills], "tamper": [to_dict(t) for t in tam], "inspections": [to_dict(i) for i in ins]}


def collections(org_id: str) -> dict[str, Any]:
    with session_scope() as s:
        rows = s.execute(select(Bill.period, func.sum(Bill.kwh), func.sum(Bill.amount_minor), func.sum(Bill.paid_minor)).where(Bill.org_id == org_id)
                         .group_by(Bill.period).order_by(Bill.period)).all()
        tx = defaultdict(float)
        for t in s.execute(select(TransformerDay).where(TransformerDay.org_id == org_id)).scalars():
            tx[t.day[:7]] += t.kwh_out
        risky = s.execute(select(Meter).where(Meter.org_id == org_id, Meter.risk_score >= 50).order_by(Meter.risk_score.desc()).limit(25)).scalars().all()
        arrears = {}
        for m in risky:
            arrears[m.id] = s.scalar(select(func.sum(Bill.amount_minor - Bill.paid_minor)).where(Bill.org_id == org_id, Bill.meter_id == m.id)) or 0
        risky = [{**to_dict(m), "arrears_minor": int(arrears[m.id])} for m in risky]
    out = []
    for period, kwh, amt, paid in rows:
        ce = (paid or 0) / amt if amt else None
        be = (kwh or 0) / tx[period] if tx.get(period) else None
        out.append({"period": period, "billed_kwh": round(kwh or 0), "input_kwh": round(tx.get(period, 0)), "billed_minor": int(amt or 0), "collected_minor": int(paid or 0),
                    "collection_eff": None if ce is None else round(ce, 3), "billing_eff": None if be is None else round(min(be, 1.0), 3),
                    "atcc_loss": None if ce is None or be is None else round(1 - min(be, 1.0) * ce, 3)})
    return {"months": out, "at_risk": risky}


def overview(org_id: str) -> dict[str, Any]:
    thr = float(org_settings(org_id)["theft_threshold"])
    with session_scope() as s:
        n = s.scalar(select(func.count()).select_from(Meter).where(Meter.org_id == org_id)) or 0
        flagged = s.scalar(select(func.count()).select_from(Meter).where(Meter.org_id == org_id, Meter.theft_score >= thr)) or 0
        done = s.execute(select(Inspection).where(Inspection.org_id == org_id, Inspection.status == "done")).scalars().all()
        queued = s.scalar(select(func.count()).select_from(Inspection).where(Inspection.org_id == org_id, Inspection.status.in_(["queued", "assigned"]))) or 0
    hits = [i for i in done if i.result in ("theft_confirmed", "faulty_meter")]
    visited = [i for i in done if i.result != "no_access"]
    col = collections(org_id)["months"]
    bal = balance(org_id)
    return {"meters": n, "flagged": flagged, "inspections_open": queued, "inspections_done": len(done),
            "hit_rate": round(len(hits) / len(visited), 3) if visited else None, "recovered_minor": sum(i.recovered_minor for i in done),
            "atcc_loss": col[-1]["atcc_loss"] if col else None, "collection_eff": col[-1]["collection_eff"] if col else None,
            "excess_loss_kwh_30d": sum(b["excess_kwh"] for b in bal), "currency": "NGN"}
