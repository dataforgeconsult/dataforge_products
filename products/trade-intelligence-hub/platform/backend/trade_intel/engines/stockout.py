"""F8 Shelf stockout prediction.

Inputs: an edge camera in each store counts the units visible for each planogram slot every few hours (the model runs on the
device; only counts are sent), and the POS sends hourly sales. For every store x SKU:

  units now   the last count minus POS units sold since that count (never below zero)
  demand      the mean units sold for each hour of the day over the last 14 days (falls back to the overall hourly mean)
  P(empty)    the Poisson probability that demand over the next 6 hours reaches the units now, times the chance nobody
              refills it first - learned per shelf from how often a low shelf has been refilled at each round of counts
  calibrated  once there are 200+ labelled windows with both outcomes, a gradient-boosting classifier trained on past windows
              (units now, expected demand, fill ratio, hours since count, hour, weekday) is averaged with the Poisson value -
              but only if, on held-out windows, it reaches 60% precision, beats the Poisson rule's precision, and keeps 30% recall
  ETA         hours until cumulative expected demand reaches the units now

An alert is raised at `stockout_threshold` (default 0.6), one open alert per store and SKU, and sent to the store's contact and
the organisation's webhooks. After the horizon each alert is checked against the next counts: a count at or under 5% of
capacity means the shelf ran out (true positive), otherwise it held (false positive). Precision is reported from those outcomes.
"""
from __future__ import annotations

import io
import math
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Optional

import joblib
import numpy as np
from sqlalchemy import func, select

from ..db import EdgeDevice, ModelArtifact, PosHourly, Product, ShelfObservation, StockoutAlert, Store, session_scope, to_dict, utcnow, aware
from ..security import sha256
from ..services import audit
from .common import notify, org_settings, parse_dt

HORIZON = 6
EMPTY_SHARE = 0.05


def poisson_tail(n: float, lam: float) -> float:
    """P(X >= n) for X ~ Poisson(lam)."""
    k = max(0, math.ceil(n))
    if k == 0:
        return 1.0
    if lam <= 0:
        return 0.0
    term = math.exp(-lam)
    cdf = term
    for i in range(1, k):
        term *= lam / i
        cdf += term
    return max(0.0, min(1.0, 1 - cdf))


# ------------------------------------------------------------------ ingestion
def device_auth(org_id: str, code: str, key: str) -> Optional[dict[str, Any]]:
    with session_scope() as s:
        d = s.execute(select(EdgeDevice).where(EdgeDevice.org_id == org_id, EdgeDevice.code == code)).scalar_one_or_none()
        if not d or not key or d.key_hash != sha256(key):
            return None
        d.last_seen_at = utcnow()
        return to_dict(d)


def observe(org_id: str, store_id: str, rows: list[dict[str, Any]], source: str = "edge_cam") -> int:
    n = 0
    with session_scope() as s:
        for r in rows[:2000]:
            try:
                s.add(ShelfObservation(org_id=org_id, store_id=store_id, sku=str(r["sku"])[:60], observed_at=parse_dt(r.get("observed_at")) or utcnow(),
                                       units_visible=max(0.0, float(r["units_visible"])), capacity=max(1.0, float(r.get("capacity") or 1)),
                                       confidence=float(r.get("confidence") or 1.0), source=source))
                n += 1
            except (KeyError, TypeError, ValueError):
                continue
    return n


def pos(org_id: str, store_id: str, rows: list[dict[str, Any]]) -> int:
    n = 0
    with session_scope() as s:
        for r in rows[:5000]:
            try:
                hour = parse_dt(r["hour"]).replace(minute=0, second=0, microsecond=0)
                ex = s.execute(select(PosHourly).where(PosHourly.org_id == org_id, PosHourly.store_id == store_id, PosHourly.sku == str(r["sku"]),
                                                       PosHourly.hour == hour)).scalar_one_or_none()
                if ex:
                    ex.units = float(r["units"])
                else:
                    s.add(PosHourly(org_id=org_id, store_id=store_id, sku=str(r["sku"])[:60], hour=hour, units=float(r["units"])))
                n += 1
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
    return n


# ------------------------------------------------------------------ features
def _profile(sales: list[PosHourly], now: datetime) -> tuple[list[float], float]:
    recent = [p for p in sales if aware(p.hour) >= now - timedelta(days=14)]
    days = max(1, len({aware(p.hour).date() for p in recent}))
    by_h = defaultdict(float)
    for p in recent:
        by_h[aware(p.hour).hour] += p.units
    prof = [by_h[h] / days for h in range(24)]
    return prof, (sum(prof) / 24 if prof else 0.0)


def _expected(prof: list[float], start: datetime, hours: float) -> float:
    tot, h, t = 0.0, 0.0, start
    while h < hours:
        step = min(1.0, hours - h)
        tot += prof[t.hour % 24] * step                       # the profile is keyed by UTC hour, like t
        t += timedelta(hours=1)
        h += step
    return tot


def _eta(prof: list[float], start: datetime, units: float, cap_hours: int = 48) -> Optional[float]:
    if units <= 0:
        return 0.0
    tot, t = 0.0, start
    for h in range(cap_hours):
        r = prof[t.hour % 24]
        if tot + r >= units:
            return round(h + (units - tot) / r, 1) if r > 0 else None
        tot += r
        t += timedelta(hours=1)
    return None


LOW = 0.45


def _local(d: datetime) -> int:
    return (d.hour + 1) % 24                                      # West Africa Time


def _restock_rates(obs: list[ShelfObservation]) -> dict[int, float]:
    """How often this shelf, when found low at a count, has been refilled by the next count - per local hour of the count.
    Smoothed towards 30%, the assumption for a shelf with no history yet."""
    seen: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    for a, b in zip(obs, obs[1:]):
        if a.units_visible <= LOW * a.capacity and (aware(b.observed_at) - aware(a.observed_at)) <= timedelta(hours=8):
            h = _local(aware(a.observed_at))
            seen[h][1] += 1
            seen[h][0] += 1 if b.units_visible > a.units_visible + 0.2 * a.capacity else 0
    return {h: (r + 0.6) / (n + 2) for h, (r, n) in seen.items()}


def _state(obs: list[ShelfObservation], sales: list[PosHourly], at: datetime) -> Optional[dict[str, float]]:
    last = [o for o in obs if aware(o.observed_at) <= at]
    if not last:
        return None
    o = last[-1]
    sold = sum(p.units for p in sales if aware(o.observed_at) <= aware(p.hour) < at)
    prof, _ = _profile([p for p in sales if aware(p.hour) < at], at)
    now_units = max(0.0, o.units_visible - sold)
    # the window is "until the next shelf count" (how outcomes are checked), from this shelf's own count schedule, capped at 6 h
    hours_seen = {_local(aware(x.observed_at)) for x in last[-18:]}
    nxt = next((k for k in range(1, 25) if _local(at + timedelta(hours=k)) in hours_seen), HORIZON)
    window = float(min(HORIZON, nxt + 0.25))
    lam = _expected(prof, at, window)
    tail = poisson_tail(now_units, lam)
    # chance nobody refills it before then, learned from how often this shelf was refilled after being found low
    rates = _restock_rates(last)
    r = rates.get(_local(aware(o.observed_at)), sum(rates.values()) / len(rates) if rates else 0.3)
    hold = 1 - r if o.units_visible <= LOW * o.capacity else 1 - r * 0.5
    return {"units": now_units, "lam": lam, "fill": now_units / max(o.capacity, 1), "since": (at - aware(o.observed_at)).total_seconds() / 3600,
            "hour": _local(at), "dow": at.weekday(), "capacity": o.capacity, "prof": prof, "tail": tail, "no_restock": hold, "p": tail * hold, "window": window}


def _x(st: dict[str, float]) -> list[float]:
    return [st["units"], st["lam"], st["fill"], st["since"], st["hour"], st["dow"], st["tail"], st["no_restock"], st["p"]]


# ------------------------------------------------------------------ training and prediction
def train(org_id: str, actor: str = "system") -> dict[str, Any]:
    from sklearn.ensemble import GradientBoostingClassifier

    now = utcnow()
    X, y = [], []
    with session_scope() as s:
        pairs = s.execute(select(ShelfObservation.store_id, ShelfObservation.sku).where(ShelfObservation.org_id == org_id).distinct()).all()
        for store_id, sku in pairs:
            obs = s.execute(select(ShelfObservation).where(ShelfObservation.org_id == org_id, ShelfObservation.store_id == store_id, ShelfObservation.sku == sku,
                                                           ShelfObservation.observed_at >= now - timedelta(days=45)).order_by(ShelfObservation.observed_at)).scalars().all()
            sales = s.execute(select(PosHourly).where(PosHourly.org_id == org_id, PosHourly.store_id == store_id, PosHourly.sku == sku,
                                                      PosHourly.hour >= now - timedelta(days=60))).scalars().all()
            for i, o in enumerate(obs[:-1]):
                at = aware(o.observed_at) + timedelta(minutes=30)
                st = _state(obs[: i + 1], sales, at)
                nxt = [x for x in obs[i + 1:] if aware(x.observed_at) <= at + timedelta(hours=HORIZON)]
                if not st or not nxt:
                    continue
                X.append(_x(st))
                y.append(1 if min(x.units_visible for x in nxt) <= EMPTY_SHARE * o.capacity else 0)
    if len(y) < 200 or len(set(y)) < 2:
        return {"trained": False, "samples": len(y), "reason": "Need 200+ labelled windows with both outcomes; using the rule with the default threshold meanwhile"}
    X, y = np.array(X), np.array(y)
    curve = _curve(X[:, -1], y)
    chosen = _choose(curve)
    idx = np.arange(len(y))
    test = idx % 5 == 0
    clf = GradientBoostingClassifier(n_estimators=150, max_depth=3, learning_rate=0.08, random_state=7).fit(X[~test], y[~test])
    p = clf.predict_proba(X[test])[:, 1]
    thr = chosen["threshold"]
    tp = int(((p >= thr) & (y[test] == 1)).sum())
    fp = int(((p >= thr) & (y[test] == 0)).sum())
    fn = int(((p < thr) & (y[test] == 1)).sum())
    base = np.array([row[-1] for row in X[test]])                       # the rule (Poisson x no-restock) on the same windows
    btp, bfp = int(((base >= thr) & (y[test] == 1)).sum()), int(((base >= thr) & (y[test] == 0)).sum())
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    bprec = btp / (btp + bfp) if btp + bfp else 0.0
    metrics = {"samples": int(len(y)), "positives": int(y.sum()), "threshold": thr, "rule_precision": chosen["precision"], "rule_recall": chosen["recall"],
               "classifier_precision": round(prec, 3), "classifier_recall": round(rec, 3), "baseline_precision": round(bprec, 3), "curve": curve,
               "used": bool(prec >= max(0.6, bprec) and rec >= 0.3)}
    clf = GradientBoostingClassifier(n_estimators=150, max_depth=3, learning_rate=0.08, random_state=7).fit(X, y)
    buf = io.BytesIO()
    joblib.dump(clf, buf)
    with session_scope() as s:
        ver = (s.scalar(select(func.max(ModelArtifact.version)).where(ModelArtifact.org_id == org_id, ModelArtifact.kind == "stockout")) or 0) + 1
        s.query(ModelArtifact).filter(ModelArtifact.org_id == org_id, ModelArtifact.kind == "stockout").update({"active": False})
        s.add(ModelArtifact(org_id=org_id, kind="stockout", version=ver, metrics=metrics, blob=buf.getvalue(), active=True))
        audit(s, org_id, actor, "stockout.trained", f"v{ver}", metrics)
    return {"trained": True, "version": ver, **metrics}


THRESHOLDS = [round(0.2 + 0.05 * i, 2) for i in range(15)]


def _curve(p: np.ndarray, y: np.ndarray) -> list[dict[str, Any]]:
    out = []
    for t in THRESHOLDS:
        tp, fp, fn = int(((p >= t) & (y == 1)).sum()), int(((p >= t) & (y == 0)).sum()), int(((p < t) & (y == 1)).sum())
        out.append({"threshold": t, "alerts": tp + fp, "precision": round(tp / (tp + fp), 3) if tp + fp else None, "recall": round(tp / (tp + fn), 3) if tp + fn else None})
    return out


def _choose(curve: list[dict[str, Any]]) -> dict[str, Any]:
    """The lowest threshold that reaches 80% precision (most recall at that precision); else the best F1."""
    ok = [c for c in curve if c["precision"] is not None and c["precision"] >= 0.8 and c["recall"] and c["alerts"] >= 10]
    if ok:
        return max(ok, key=lambda c: (c["recall"], -c["threshold"]))
    f1 = [(2 * c["precision"] * c["recall"] / (c["precision"] + c["recall"]), c) for c in curve if c["precision"] and c["recall"] and c["alerts"] >= 10]
    return max(f1, key=lambda x: x[0])[1] if f1 else {"threshold": 0.6, "precision": None, "recall": None}


def threshold(org_id: str) -> tuple[float, str]:
    from ..db import Org

    with session_scope() as s:
        o = s.get(Org, org_id)
        if o and "stockout_threshold" in (o.settings or {}):
            return float(o.settings["stockout_threshold"]), "set by your team"
    _, _, m = _model(org_id)
    return (float(m["threshold"]), "calibrated on this workspace's history") if m.get("threshold") else (0.6, "default")


def _model(org_id: str):
    with session_scope() as s:
        a = s.execute(select(ModelArtifact).where(ModelArtifact.org_id == org_id, ModelArtifact.kind == "stockout", ModelArtifact.active.is_(True))
                      .order_by(ModelArtifact.version.desc()).limit(1)).scalar_one_or_none()
        if not a:
            return None, None, {}
        # a classifier that doesn't beat the Poisson baseline on held-out windows is kept for reference but not used
        return (joblib.load(io.BytesIO(a.blob)) if (a.metrics or {}).get("used") else None), a.version, a.metrics


def predict(org_id: str, actor: str = "system") -> dict[str, Any]:
    now = utcnow()
    thr, _src = threshold(org_id)
    clf, ver, _ = _model(org_id)
    raised, checked, new_alerts = 0, 0, []
    with session_scope() as s:
        stores = {x.id: x for x in s.execute(select(Store).where(Store.org_id == org_id)).scalars()}
        names = {p.sku: p.name for p in s.execute(select(Product).where(Product.org_id == org_id)).scalars()}
        pairs = s.execute(select(ShelfObservation.store_id, ShelfObservation.sku).where(ShelfObservation.org_id == org_id,
                                                                                        ShelfObservation.observed_at >= now - timedelta(days=2)).distinct()).all()
        for store_id, sku in pairs:
            obs = s.execute(select(ShelfObservation).where(ShelfObservation.org_id == org_id, ShelfObservation.store_id == store_id, ShelfObservation.sku == sku,
                                                           ShelfObservation.observed_at >= now - timedelta(days=2)).order_by(ShelfObservation.observed_at)).scalars().all()
            sales = s.execute(select(PosHourly).where(PosHourly.org_id == org_id, PosHourly.store_id == store_id, PosHourly.sku == sku,
                                                      PosHourly.hour >= now - timedelta(days=15))).scalars().all()
            st = _state(obs, sales, now)
            if not st:
                continue
            checked += 1
            p = st["p"]
            if clf is not None:
                p = 0.5 * p + 0.5 * float(clf.predict_proba(np.array([_x(st)]))[0, 1])
            if p < thr:
                continue
            ex = s.execute(select(StockoutAlert).where(StockoutAlert.org_id == org_id, StockoutAlert.store_id == store_id, StockoutAlert.sku == sku,
                                                       StockoutAlert.status.in_(["open", "acknowledged"]))).scalar_one_or_none()
            reasons = [("Probably empty already: the last count minus sales since then is zero" if st["units"] <= 0 else f"About {st['units']:.0f} units left ({st['fill']:.0%} of the slot)"), f"{st['lam']:.1f} units expected to sell before the next count ({st['window']:.1f} h)",
                       f"{st['no_restock']:.0%} chance nobody refills it first, from this shelf's restock history", f"Last shelf count {st['since']:.1f} h ago"]
            eta = _eta(st["prof"], now, st["units"])
            if ex:
                ex.probability, ex.eta_hours, ex.units_left, ex.reasons = round(p, 3), eta, round(st["units"], 1), reasons
                continue
            a = StockoutAlert(org_id=org_id, store_id=store_id, sku=sku, probability=round(p, 3), eta_hours=eta, units_left=round(st["units"], 1),
                              reasons=reasons, horizon_hours=HORIZON)
            s.add(a)
            raised += 1
            store = stores.get(store_id)
            new_alerts.append((store.name if store else store_id, names.get(sku, sku), p, eta, store.alert_contact if store else ""))
    for store_name, prod, p, eta, contact in new_alerts[:50]:
        notify(org_id, "stockout", f"Shelf alert: {prod} at {store_name} likely empty in {eta if eta is not None else '<6'} h ({p:.0%})",
               {"store": store_name, "product": prod, "probability": round(p, 3), "eta_hours": eta, "contact": contact})
    return {"checked": checked, "raised": raised, "threshold": thr, "model": "classifier + rule" if clf is not None else "rule", "model_version": ver}


def backtest(org_id: str, days: int = 14) -> dict[str, Any]:
    """Replay the rule at every past shelf count and compare with what the next counts showed. Nothing is stored."""
    now = utcnow()
    thr, src = threshold(org_id)
    tp = fp = fn = n = 0
    ps: list[float] = []
    ys: list[int] = []
    lead: list[float] = []
    with session_scope() as s:
        pairs = s.execute(select(ShelfObservation.store_id, ShelfObservation.sku).where(ShelfObservation.org_id == org_id).distinct()).all()
        for store_id, sku in pairs:
            obs = s.execute(select(ShelfObservation).where(ShelfObservation.org_id == org_id, ShelfObservation.store_id == store_id, ShelfObservation.sku == sku,
                                                           ShelfObservation.observed_at >= now - timedelta(days=days)).order_by(ShelfObservation.observed_at)).scalars().all()
            sales = s.execute(select(PosHourly).where(PosHourly.org_id == org_id, PosHourly.store_id == store_id, PosHourly.sku == sku,
                                                      PosHourly.hour >= now - timedelta(days=days + 14))).scalars().all()
            for i, o in enumerate(obs[:-1]):
                at = aware(o.observed_at) + timedelta(minutes=30)
                nxt = [x for x in obs[i + 1:] if aware(x.observed_at) <= at + timedelta(hours=HORIZON)]
                st = _state(obs[: i + 1], sales, at)
                if not st or not nxt or st["units"] <= EMPTY_SHARE * st["capacity"]:
                    continue                      # already empty: that's a stockout, not a prediction
                n += 1
                p = st["p"]
                empty = [x for x in nxt if x.units_visible <= EMPTY_SHARE * o.capacity]
                ps.append(p)
                ys.append(1 if empty else 0)
                if p >= thr and empty:
                    tp += 1
                    lead.append((aware(empty[0].observed_at) - at).total_seconds() / 3600)
                elif p >= thr:
                    fp += 1
                elif empty:
                    fn += 1
    return {"windows": n, "alerts": tp + fp, "true_positives": tp, "false_positives": fp, "missed": fn,
            "precision": round(tp / (tp + fp), 3) if tp + fp else None, "recall": round(tp / (tp + fn), 3) if tp + fn else None,
            "median_lead_hours": round(sorted(lead)[len(lead) // 2], 1) if lead else None, "threshold": thr, "threshold_source": src, "days": days,
            "curve": _curve(np.array(ps), np.array(ys)) if ps else []}


def score_outcomes(org_id: str) -> int:
    now = utcnow()
    n = 0
    with session_scope() as s:
        for a in s.execute(select(StockoutAlert).where(StockoutAlert.org_id == org_id, StockoutAlert.outcome == "")).scalars():
            end = aware(a.created_at) + timedelta(hours=a.horizon_hours)
            if now < end:
                continue
            obs = s.execute(select(ShelfObservation).where(ShelfObservation.org_id == org_id, ShelfObservation.store_id == a.store_id, ShelfObservation.sku == a.sku,
                                                           ShelfObservation.observed_at > a.created_at, ShelfObservation.observed_at <= end + timedelta(hours=1))).scalars().all()
            if not obs:
                continue
            ran_out = any(o.units_visible <= EMPTY_SHARE * o.capacity for o in obs)
            a.outcome, a.outcome_at = ("ran_out" if ran_out else "held"), now
            if a.status == "open":
                a.status = "restocked" if not ran_out else a.status
            n += 1
    return n


def update(org_id: str, aid: str, status: str, actor: str) -> dict[str, Any]:
    if status not in ("open", "acknowledged", "restocked"):
        raise ValueError("unknown status")
    with session_scope() as s:
        a = s.get(StockoutAlert, aid)
        if not a or a.org_id != org_id:
            raise KeyError(aid)
        a.status = status
        audit(s, org_id, actor, f"stockout.{status}", f"{a.store_id}:{a.sku}")
        return to_dict(a)


def overview(org_id: str) -> dict[str, Any]:
    now = utcnow()
    _, ver, metrics = _model(org_id)
    with session_scope() as s:
        alerts = s.execute(select(StockoutAlert).where(StockoutAlert.org_id == org_id, StockoutAlert.created_at >= now - timedelta(days=30))
                           .order_by(StockoutAlert.created_at.desc())).scalars().all()
        stores = {x.id: x.name for x in s.execute(select(Store).where(Store.org_id == org_id)).scalars()}
        names = {p.sku: p.name for p in s.execute(select(Product).where(Product.org_id == org_id)).scalars()}
        devices = s.execute(select(EdgeDevice).where(EdgeDevice.org_id == org_id)).scalars().all()
        obs_24h = s.scalar(select(func.count()).select_from(ShelfObservation).where(ShelfObservation.org_id == org_id, ShelfObservation.observed_at >= now - timedelta(hours=24))) or 0
    scored = [a for a in alerts if a.outcome]
    tp = sum(1 for a in scored if a.outcome == "ran_out")
    return {"open": sum(1 for a in alerts if a.status in ("open", "acknowledged")), "alerts_30d": len(alerts), "scored": len(scored),
            "precision": round(tp / len(scored), 3) if scored else None, "false_positive_rate": round(1 - tp / len(scored), 3) if scored else None,
            "model_version": ver, "model_metrics": metrics, "stores": len(stores), "devices": len(devices),
            "devices_silent": sum(1 for d in devices if not d.last_seen_at or now - aware(d.last_seen_at) > timedelta(hours=8)), "counts_24h": obs_24h,
            "alerts": [{**to_dict(a), "store": stores.get(a.store_id, ""), "product": names.get(a.sku, a.sku)} for a in alerts[:200]]}


def shelf(org_id: str, store_id: str, sku: str) -> dict[str, Any]:
    now = utcnow()
    with session_scope() as s:
        obs = s.execute(select(ShelfObservation).where(ShelfObservation.org_id == org_id, ShelfObservation.store_id == store_id, ShelfObservation.sku == sku,
                                                       ShelfObservation.observed_at >= now - timedelta(days=3)).order_by(ShelfObservation.observed_at)).scalars().all()
        sales = s.execute(select(PosHourly).where(PosHourly.org_id == org_id, PosHourly.store_id == store_id, PosHourly.sku == sku,
                                                  PosHourly.hour >= now - timedelta(days=15))).scalars().all()
    st = _state(obs, sales, now) if obs else None
    return {"observations": [{"at": to_dict(o)["observed_at"], "units": o.units_visible, "capacity": o.capacity} for o in obs],
            "sales_72h": [{"hour": to_dict(p)["hour"], "units": p.units} for p in sorted(sales, key=lambda p: p.hour) if aware(p.hour) >= now - timedelta(days=3)],
            "now": None if not st else {k: (round(v, 2) if isinstance(v, float) else v) for k, v in st.items() if k != "prof"},
            "profile": st["prof"] if st else [], "p_empty": round(st["p"], 3) if st else None}
