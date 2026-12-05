"""F6 Real-time promotion engine.

Feature store: daily sell-out per store and SKU with shelf price, competitor price, rainfall and promotion depth. Per SKU and
region a log-linear demand model is fitted by least squares:

    log(units + 1) = a + e * log(price / list_price) + c * log(competitor / list_price) + r * rain + b * promo + day-of-week

e is the price elasticity (clipped to [-4, -0.2] so a thin history can't produce nonsense), b the extra lift a promotion gets
beyond its price effect (display, awareness). The model is held out on the last 14 days to report MAPE.

Simulation for a depth d over n days: baseline units at list price from the store's last 28 days, promo units = baseline x
(1-d)^e x exp(b); revenue and margin against unit cost. The recommendation is the depth from 0 to 40% that maximises
incremental gross margin. Coefficients are cached in memory and in the model store, so a simulation is a few milliseconds.
"""
from __future__ import annotations

import io
import json
import math
import time
from datetime import date, datetime, timedelta
from typing import Any, Optional

import numpy as np
from sqlalchemy import func, select

from ..db import ModelArtifact, Product, Promotion, Region, SalesDaily, Store, session_scope, to_dict, utcnow
from ..services import audit
from .common import parse_dt

_CACHE: dict[str, dict[str, Any]] = {}
DEPTHS = [round(x * 0.05, 2) for x in range(0, 9)]


def _dow(day: str) -> int:
    return date.fromisoformat(day).weekday()


def fit(org_id: str, actor: str = "system") -> dict[str, Any]:
    t0 = time.perf_counter()
    with session_scope() as s:
        stores = {x.id: x.region_id for x in s.execute(select(Store).where(Store.org_id == org_id)).scalars()}
        lists = {p.sku: p.price_minor for p in s.execute(select(Product).where(Product.org_id == org_id)).scalars()}
        rows = s.execute(select(SalesDaily.store_id, SalesDaily.sku, SalesDaily.day, SalesDaily.units, SalesDaily.price_minor,
                                SalesDaily.competitor_price_minor, SalesDaily.rain_mm, SalesDaily.promo_depth)
                         .where(SalesDaily.org_id == org_id, SalesDaily.day >= (utcnow() - timedelta(days=400)).date().isoformat())).all()
    groups: dict[tuple[str, str], list[Any]] = {}
    for r in rows:
        groups.setdefault((r.sku, stores.get(r.store_id) or ""), []).append(r)
    models, skipped = {}, 0
    for (sku, region), g in groups.items():
        lp = lists.get(sku) or max(x.price_minor for x in g)
        if len(g) < 60 or lp <= 0:
            skipped += 1
            continue
        g = sorted(g, key=lambda x: x.day)
        X, y = [], []
        for x in g:
            p = max(x.price_minor, 1) / lp
            c = (x.competitor_price_minor or lp) / lp
            row = [1.0, math.log(p), math.log(max(c, 0.01)), float(x.rain_mm or 0) / 10, 1.0 if x.promo_depth > 0 else 0.0]
            row += [1.0 if _dow(x.day) == k else 0.0 for k in range(1, 7)]
            X.append(row)
            y.append(math.log(x.units + 1))
        X, y = np.array(X), np.array(y)
        cut = max(30, len(y) - 14 * len({x.store_id for x in g}))
        coef, *_ = np.linalg.lstsq(X[:cut], y[:cut], rcond=None)
        pred = np.exp(X[cut:] @ coef) - 1
        act = np.exp(y[cut:]) - 1
        mape = float(np.mean(np.abs(pred - act) / np.maximum(act, 1))) if len(act) else None
        coef, *_ = np.linalg.lstsq(X, y, rcond=None)                 # refit on everything for serving
        e = float(np.clip(coef[1], -4.0, -0.2))
        models[f"{sku}|{region}"] = {"sku": sku, "region_id": region, "elasticity": round(e, 3), "competitor": round(float(coef[2]), 3),
                                     "rain": round(float(coef[3]), 3), "promo_lift": round(float(np.clip(coef[4], 0, 0.8)), 3),
                                     "mape": None if mape is None else round(mape, 3), "n": len(y), "list_price_minor": lp}
    blob = json.dumps(models).encode()
    with session_scope() as s:
        ver = (s.scalar(select(func.max(ModelArtifact.version)).where(ModelArtifact.org_id == org_id, ModelArtifact.kind == "promo")) or 0) + 1
        s.query(ModelArtifact).filter(ModelArtifact.org_id == org_id, ModelArtifact.kind == "promo").update({"active": False})
        mapes = [m["mape"] for m in models.values() if m["mape"] is not None]
        metrics = {"models": len(models), "skipped": skipped, "median_mape": round(float(np.median(mapes)), 3) if mapes else None,
                   "seconds": round(time.perf_counter() - t0, 2)}
        s.add(ModelArtifact(org_id=org_id, kind="promo", version=ver, metrics=metrics, blob=blob, active=True))
        audit(s, org_id, actor, "promo.trained", f"v{ver}", metrics)
    _CACHE[org_id] = {"version": ver, "models": models}
    return {"version": ver, **metrics}


def _models(org_id: str) -> dict[str, Any]:
    if org_id not in _CACHE:
        with session_scope() as s:
            a = s.execute(select(ModelArtifact).where(ModelArtifact.org_id == org_id, ModelArtifact.kind == "promo", ModelArtifact.active.is_(True))
                          .order_by(ModelArtifact.version.desc()).limit(1)).scalar_one_or_none()
            _CACHE[org_id] = {"version": a.version if a else None, "models": json.loads(a.blob) if a else {}, "metrics": a.metrics if a else {}}
    return _CACHE[org_id]


def features(org_id: str, sku: str, region_id: str) -> dict[str, Any]:
    since = (utcnow() - timedelta(days=28)).date().isoformat()
    with session_scope() as s:
        store_ids = [x for (x,) in s.execute(select(Store.id).where(Store.org_id == org_id, Store.region_id == region_id))]
        rows = s.execute(select(SalesDaily).where(SalesDaily.org_id == org_id, SalesDaily.sku == sku, SalesDaily.store_id.in_(store_ids),
                                                  SalesDaily.day >= since)).scalars().all() if store_ids else []
        prod = s.execute(select(Product).where(Product.org_id == org_id, Product.sku == sku)).scalar_one_or_none()
    reg = [r for r in rows if r.promo_depth == 0]
    days = len({r.day for r in rows}) or 1
    last7 = (utcnow() - timedelta(days=7)).date().isoformat()
    return {"stores": len(store_ids), "baseline_daily_units": round(sum(r.units for r in reg) / max(1, len({r.day for r in reg})), 2) if reg else 0.0,
            "units_7d": round(sum(r.units for r in rows if r.day >= last7), 1), "units_28d": round(sum(r.units for r in rows), 1),
            "avg_price_minor": round(sum(r.price_minor for r in rows) / len(rows)) if rows else (prod.price_minor if prod else 0),
            "competitor_gap": round(sum(((r.competitor_price_minor or r.price_minor) - r.price_minor) / max(r.price_minor, 1) for r in rows) / len(rows), 3) if rows else 0,
            "rain_days_28d": len({r.day for r in rows if (r.rain_mm or 0) > 5}), "days_observed": days,
            "list_price_minor": prod.price_minor if prod else 0, "unit_cost_minor": prod.cost_minor if prod else 0, "name": prod.name if prod else sku}


def simulate(org_id: str, sku: str, region_id: str, depth: float, days: int = 7) -> dict[str, Any]:
    t0 = time.perf_counter()
    depth = max(0.0, min(0.6, float(depth)))
    days = max(1, min(60, int(days)))
    m = _models(org_id)["models"].get(f"{sku}|{region_id}")
    if not m:
        raise ValueError("No demand model for this product in this region yet: load sales history and train")
    f = features(org_id, sku, region_id)
    lp, cost = f["list_price_minor"] or m["list_price_minor"], f["unit_cost_minor"]
    base = f["baseline_daily_units"] * days

    def at(d: float) -> dict[str, float]:
        mult = (1 - d) ** m["elasticity"] * (math.exp(m["promo_lift"]) if d > 0 else 1.0)
        u = base * mult
        price = lp * (1 - d)
        return {"depth": d, "units": round(u, 1), "revenue_minor": round(u * price), "margin_minor": round(u * (price - cost))}

    b, p = at(0.0), at(depth)
    curve = [at(d) for d in DEPTHS]
    best = max(curve, key=lambda x: x["margin_minor"])
    return {"sku": sku, "name": f["name"], "region_id": region_id, "days": days, "depth": depth, "model": m, "features": f,
            "baseline": b, "promo": p, "uplift_pct": round((p["units"] / b["units"] - 1) * 100, 1) if b["units"] else None,
            "incremental_margin_minor": p["margin_minor"] - b["margin_minor"], "curve": curve,
            "recommended_depth": best["depth"], "recommended_margin_minor": best["margin_minor"] - b["margin_minor"],
            "ms": round((time.perf_counter() - t0) * 1000, 2)}


def create(org_id: str, body: dict[str, Any], actor: str) -> dict[str, Any]:
    sim = simulate(org_id, body["sku"], body["region_id"], body["depth"], (date.fromisoformat(body["ends"]) - date.fromisoformat(body["starts"])).days + 1)
    with session_scope() as s:
        p = Promotion(org_id=org_id, name=body.get("name") or f"{sim['name']} {int(sim['depth'] * 100)}% off", sku=body["sku"], region_id=body["region_id"],
                      depth=sim["depth"], starts=body["starts"], ends=body["ends"], created_by=actor,
                      forecast={"baseline_units": sim["baseline"]["units"], "promo_units": sim["promo"]["units"], "uplift_pct": sim["uplift_pct"],
                                "incremental_margin_minor": sim["incremental_margin_minor"], "model_version": _models(org_id)["version"]})
        s.add(p)
        s.flush()
        audit(s, org_id, actor, "promo.created", p.name, {"depth": p.depth})
        return to_dict(p)


def evaluate(org_id: str) -> int:
    """Close finished promotions with their actual sell-out against the forecast (measured, not assumed)."""
    today = utcnow().date().isoformat()
    n = 0
    with session_scope() as s:
        for p in s.execute(select(Promotion).where(Promotion.org_id == org_id, Promotion.status.in_(["planned", "live"]))).scalars():
            if p.starts <= today <= p.ends:
                p.status = "live"
            if p.ends < today:
                stores = [x for (x,) in s.execute(select(Store.id).where(Store.org_id == org_id, Store.region_id == p.region_id))]
                units = s.scalar(select(func.sum(SalesDaily.units)).where(SalesDaily.org_id == org_id, SalesDaily.sku == p.sku,
                                                                          SalesDaily.store_id.in_(stores), SalesDaily.day >= p.starts, SalesDaily.day <= p.ends)) or 0
                fc = p.forecast or {}
                p.actual = {"units": round(float(units), 1), "uplift_pct": round((units / fc["baseline_units"] - 1) * 100, 1) if fc.get("baseline_units") else None,
                            "forecast_error_pct": round((units / fc["promo_units"] - 1) * 100, 1) if fc.get("promo_units") else None}
                p.status = "completed"
                n += 1
    return n


def overview(org_id: str) -> dict[str, Any]:
    md = _models(org_id)
    with session_scope() as s:
        promos = s.execute(select(Promotion).where(Promotion.org_id == org_id).order_by(Promotion.starts.desc()).limit(100)).scalars().all()
        regions = {r.id: r.name for r in s.execute(select(Region).where(Region.org_id == org_id)).scalars()}
        names = {p.sku: p.name for p in s.execute(select(Product).where(Product.org_id == org_id)).scalars()}
        art = s.execute(select(ModelArtifact).where(ModelArtifact.org_id == org_id, ModelArtifact.kind == "promo", ModelArtifact.active.is_(True))).scalar_one_or_none()
    done = [p for p in promos if p.status == "completed" and p.actual.get("forecast_error_pct") is not None]
    models = [{**m, "product": names.get(m["sku"], m["sku"]), "region": regions.get(m["region_id"], "")} for m in md["models"].values()]
    return {"model_version": md["version"], "metrics": art.metrics if art else {}, "models": sorted(models, key=lambda x: x["elasticity"]),
            "promotions": [{**to_dict(p), "region": regions.get(p.region_id or "", ""), "product": names.get(p.sku, p.sku)} for p in promos],
            "forecast_accuracy": round(100 - sum(abs(p.actual["forecast_error_pct"]) for p in done) / len(done), 1) if done else None,
            "margin_from_promos_minor": sum((p.forecast or {}).get("incremental_margin_minor", 0) for p in promos if p.status in ("live", "completed"))}
