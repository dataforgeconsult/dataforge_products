"""Automated Valuation Model.

Hedonic gradient-boosting model on log(price) with zone, type, size, bedrooms, age, condition, coordinates and time;
quantile models give a 10th-90th percentile band.  Comparables are the closest recent sales by distance and similarity.
Before a tenant has enough transactions (MIN_TRAIN), valuations fall back to the calibrated hedonic prior (zone base rate
x size x type x age depreciation x condition) and are flagged model_version 0.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Optional

import numpy as np
from sqlalchemy import select

from ..db import Transaction, Valuation, session_scope, to_dict
from ..services import audit, job_handler, meter
from . import models
from .geo import ZONES, canonical_zone, haversine_m

MIN_TRAIN = 80
TYPES = ["flat", "terrace", "detached", "land", "commercial"]
TYPE_MULT = {"flat": 1.0, "terrace": 1.12, "detached": 1.3, "land": 0.42, "commercial": 1.18}
COND = ["excellent", "good", "fair", "poor"]
COND_MULT = {"excellent": 1.12, "good": 1.0, "fair": 0.86, "poor": 0.72}
EPOCH = datetime(2020, 1, 1, tzinfo=timezone.utc)


def _months(d: datetime) -> float:
    d = d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    return (d - EPOCH).days / 30.44


def prior_value(zone: str, ptype: str, size: float, age: float, condition: str, bedrooms: int = 0) -> float:
    base = ZONES.get(zone, (0, 0, "", 350_000))[3]
    dep = max(0.55, 1 - 0.012 * min(age, 40)) if ptype != "land" else 1.0
    bed = 1 + 0.015 * max(0, (bedrooms or 0) - 2)
    return base * size * TYPE_MULT.get(ptype, 1.0) * dep * COND_MULT.get(condition, 1.0) * bed


def features(zone: str, ptype: str, size: float, beds: int, age: float, cond: str, lat: Optional[float], lon: Optional[float], when: datetime) -> list[float]:
    z = ZONES.get(zone)
    lat = lat if lat is not None else (z[0] if z else 6.5)
    lon = lon if lon is not None else (z[1] if z else 3.4)
    zbase = math.log(z[3]) if z else math.log(350_000)
    return [zbase, TYPES.index(ptype) if ptype in TYPES else 0, math.log(max(size, 10)), beds or 0, age, COND.index(cond) if cond in COND else 1,
            lat, lon, _months(when)]


FEATURE_NAMES = ["Location (zone)", "Property type", "Size", "Bedrooms", "Age", "Condition", "Latitude", "Longitude", "Market timing"]


def train(org_id: str, actor: str = "system") -> dict[str, Any]:
    with session_scope() as s:
        tx = s.execute(select(Transaction).where(Transaction.org_id == org_id, Transaction.kind == "sale")).scalars().all()
        rows = [(features(t.zone, t.property_type, t.size_m2, t.bedrooms, t.age_years, t.condition, t.lat, t.lon, t.date), math.log(t.price)) for t in tx
                if t.price and t.size_m2]
    if len(rows) < MIN_TRAIN:
        raise ValueError(f"Need at least {MIN_TRAIN} sales to train; have {len(rows)}. Load transactions first.")
    X = np.array([r[0] for r in rows])
    y = np.array([r[1] for r in rows])
    rng = np.random.default_rng(7)
    idx = rng.permutation(len(y))
    cut = int(len(y) * 0.8)
    tr, te = idx[:cut], idx[cut:]
    point, backend = models.gbm_regressor()
    point.fit(X[tr], y[tr])
    pred = point.predict(X[te])
    ape = np.abs(np.exp(pred) - np.exp(y[te])) / np.exp(y[te])
    lo, _ = models.gbm_regressor(quantile=0.1)
    hi, _ = models.gbm_regressor(quantile=0.9)
    lo.fit(X[tr], y[tr])
    hi.fit(X[tr], y[tr])
    # split-conformal calibration: widen the quantile band so it really covers ~80% of held-out sales
    lo_te, hi_te = lo.predict(X[te]), hi.predict(X[te])
    conf_scores = np.maximum(lo_te - y[te], y[te] - hi_te)
    q = float(np.quantile(conf_scores, min(1.0, 0.8 * (1 + 1 / len(te)))))
    cover_raw = float(np.mean((y[te] >= lo_te) & (y[te] <= hi_te)))
    cover = float(np.mean((y[te] >= lo_te - q) & (y[te] <= hi_te + q)))
    # refit on all data for serving
    point.fit(X, y)
    lo.fit(X, y)
    hi.fit(X, y)
    metrics = {"backend": backend, "n_train": int(len(y)), "mape": round(float(np.mean(ape)), 4), "median_ape": round(float(np.median(ape)), 4),
               "within_10pct": round(float(np.mean(ape <= 0.10)), 4), "within_20pct": round(float(np.mean(ape <= 0.20)), 4),
               "band_coverage_80": round(cover, 4), "band_coverage_uncalibrated": round(cover_raw, 4), "conformal_adjustment": round(q, 4)}
    art = models.save(org_id, "avm", {"point": point, "lo": lo, "hi": hi, "q": q, "medians": np.median(X, axis=0).tolist()}, metrics)
    with session_scope() as s:
        audit(s, org_id, actor, "avm.trained", f"v{art['version']}", metrics)
    return {"version": art["version"], **metrics}


@job_handler("avm.train")
def _train_job(org_id: str, params: dict[str, Any]) -> dict[str, Any]:
    return train(org_id, params.get("actor", "system"))


def comparables(org_id: str, zone: str, ptype: str, size: float, lat: Optional[float], lon: Optional[float], n: int = 5) -> list[dict[str, Any]]:
    with session_scope() as s:
        tx = s.execute(select(Transaction).where(Transaction.org_id == org_id, Transaction.kind == "sale", Transaction.zone == zone)
                       .order_by(Transaction.date.desc()).limit(400)).scalars().all()
    z = ZONES.get(zone)
    lat = lat if lat is not None else (z[0] if z else None)
    lon = lon if lon is not None else (z[1] if z else None)
    scored = []
    for t in tx:
        d = haversine_m(lat, lon, t.lat, t.lon) if None not in (lat, lon, t.lat, t.lon) else 1500
        sim = (1 if t.property_type == ptype else 3) * (1 + abs(math.log(max(t.size_m2, 1) / max(size, 1)))) * (1 + d / 1000)
        scored.append((sim, d, t))
    scored.sort(key=lambda x: x[0])
    return [{"zone": t.zone, "property_type": t.property_type, "size_m2": t.size_m2, "bedrooms": t.bedrooms, "price": t.price,
             "price_per_m2": round(t.price / t.size_m2), "date": t.date.date().isoformat(), "distance_m": round(d)} for _, d, t in scored[:n]]


def value(org_id: str, inp: dict[str, Any], actor: str = "", reference: str = "", persist: bool = True) -> dict[str, Any]:
    zone = canonical_zone(inp.get("zone") or "") or inp.get("zone") or ""
    if zone not in ZONES:
        raise ValueError(f"Unknown zone '{inp.get('zone')}'. Known zones: {', '.join(sorted(ZONES))}")
    ptype = inp.get("property_type", "flat")
    if ptype not in TYPES:
        raise ValueError(f"property_type must be one of {TYPES}")
    size = float(inp.get("size_m2") or 0)
    if size <= 0:
        raise ValueError("size_m2 must be positive")
    beds = int(inp.get("bedrooms") or 0)
    age = float(inp.get("age_years") or 0)
    cond = inp.get("condition", "good")
    lat, lon = inp.get("lat"), inp.get("lon")
    now = datetime.now(timezone.utc)
    model, ver, metrics = models.load(org_id, "avm")
    drivers: list[dict[str, Any]] = []
    if model is not None:
        x = np.array([features(zone, ptype, size, beds, age, cond, lat, lon, now)])
        v = float(np.exp(model["point"].predict(x)[0]))
        q = model.get("q", 0.0)
        lo = float(np.exp(model["lo"].predict(x)[0] - q))
        hi = float(np.exp(model["hi"].predict(x)[0] + q))
        lo, hi = min(lo, v * 0.97), max(hi, v * 1.03)
        med = np.array(model["medians"])
        for i, name in enumerate(FEATURE_NAMES[:6]):
            xa = x.copy()
            xa[0, i] = med[i]
            alt = float(np.exp(model["point"].predict(xa)[0]))
            drivers.append({"factor": name, "effect_pct": round((v - alt) / alt * 100, 1)})
        drivers.sort(key=lambda d: -abs(d["effect_pct"]))
        method = f"hedonic GBM v{ver}"
    else:
        v = prior_value(zone, ptype, size, age, cond, beds)
        lo, hi = v * 0.82, v * 1.18
        method = "hedonic prior (train a model for tenant-specific accuracy)"
        drivers = [{"factor": "Location (zone)", "effect_pct": round((ZONES[zone][3] / 450_000 - 1) * 100, 1)},
                   {"factor": "Condition", "effect_pct": round((COND_MULT.get(cond, 1) - 1) * 100, 1)},
                   {"factor": "Property type", "effect_pct": round((TYPE_MULT.get(ptype, 1) - 1) * 100, 1)}]
    width = (hi - lo) / v
    conf = "high" if width < 0.25 else ("medium" if width < 0.45 else "low")
    comps = comparables(org_id, zone, ptype, size, lat, lon)
    out = {"value": round(v, -3), "low": round(lo, -3), "high": round(hi, -3), "confidence": conf, "price_per_m2": round(v / size),
           "model_version": ver, "method": method, "comparables": comps, "drivers": drivers[:5], "inputs": {**inp, "zone": zone},
           "model_metrics": metrics, "disclaimer": "Decision support, not a substitute for a physical inspection by a registered valuer."}
    if persist:
        with session_scope() as s:
            val = Valuation(org_id=org_id, inputs=out["inputs"], value=out["value"], low=out["low"], high=out["high"], confidence=conf,
                            model_version=ver, comparables=comps, drivers=out["drivers"], reference=reference[:120], requested_by=actor)
            s.add(val)
            meter(s, org_id, "valuations")
            s.flush()
            out["id"] = val.id
    return out


def recent(org_id: str, limit: int = 50) -> list[dict[str, Any]]:
    with session_scope() as s:
        return [to_dict(v) for v in s.execute(select(Valuation).where(Valuation.org_id == org_id).order_by(Valuation.created_at.desc()).limit(limit)).scalars()]
