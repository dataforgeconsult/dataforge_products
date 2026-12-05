"""Real estate price index.

* Hedonic time-dummy index per zone and composite: OLS of log(price) on characteristics + month dummies; the index is
  100 x exp(month effect) rebased to the first month, with 95% confidence intervals from the coefficient covariance.
* Repeat-sales index (Bailey-Muth-Nourse) from properties sold more than once (linked by entity resolution golden ids).
Months with too few observations are omitted rather than extrapolated.
"""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

import numpy as np
from sqlalchemy import delete, select

from ..db import IndexPoint, Transaction, session_scope, to_dict, utcnow
from ..services import audit, job_handler
from .avm import COND, TYPES

MIN_PER_MONTH = 4


def _ols(X: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    resid = y - X @ beta
    dof = max(1, len(y) - X.shape[1])
    sigma2 = float(resid @ resid) / dof
    cov = sigma2 * np.linalg.pinv(X.T @ X)
    return beta, cov


def hedonic(rows: list[Transaction]) -> list[dict[str, Any]]:
    by_m: dict[str, int] = defaultdict(int)
    for t in rows:
        by_m[t.date.strftime("%Y-%m")] += 1
    months = sorted(m for m, n in by_m.items() if n >= MIN_PER_MONTH)
    if len(months) < 3:
        return []
    rows = [t for t in rows if t.date.strftime("%Y-%m") in months]
    zones = sorted({t.zone for t in rows})
    Xs, ys = [], []
    for t in rows:
        f = [1.0, math.log(max(t.size_m2, 10)), t.bedrooms or 0, t.age_years or 0, COND.index(t.condition) if t.condition in COND else 1]
        f += [1.0 if t.property_type == ty else 0.0 for ty in TYPES[1:]]
        f += [1.0 if t.zone == z else 0.0 for z in zones[1:]]
        f += [1.0 if t.date.strftime("%Y-%m") == m else 0.0 for m in months[1:]]
        Xs.append(f)
        ys.append(math.log(t.price))
    X, y = np.array(Xs), np.array(ys)
    beta, cov = _ols(X, y)
    k0 = X.shape[1] - (len(months) - 1)
    out = [{"period": months[0], "value": 100.0, "n_obs": by_m[months[0]], "ci_low": 100.0, "ci_high": 100.0}]
    for i, m in enumerate(months[1:]):
        b, se = beta[k0 + i], math.sqrt(max(cov[k0 + i, k0 + i], 0))
        out.append({"period": m, "value": round(100 * math.exp(b), 2), "n_obs": by_m[m], "ci_low": round(100 * math.exp(b - 1.96 * se), 2),
                    "ci_high": round(100 * math.exp(b + 1.96 * se), 2)})
    return out


def repeat_sales(rows: list[Transaction]) -> list[dict[str, Any]]:
    by_g: dict[str, list[Transaction]] = defaultdict(list)
    for t in rows:
        if t.golden_id:
            by_g[t.golden_id].append(t)
    pairs = []
    for ts in by_g.values():
        ts.sort(key=lambda t: t.date)
        for a, b in zip(ts, ts[1:]):
            if a.date.strftime("%Y-%m") != b.date.strftime("%Y-%m"):
                pairs.append((a, b))
    if len(pairs) < 15:
        return []
    months = sorted({p.date.strftime("%Y-%m") for pr in pairs for p in pr})
    pos = {m: i for i, m in enumerate(months)}
    X = np.zeros((len(pairs), len(months) - 1))
    y = np.zeros(len(pairs))
    for r, (a, b) in enumerate(pairs):
        ia, ib = pos[a.date.strftime("%Y-%m")], pos[b.date.strftime("%Y-%m")]
        if ia > 0:
            X[r, ia - 1] = -1
        if ib > 0:
            X[r, ib - 1] = 1
        y[r] = math.log(b.price / a.price)
    beta, cov = _ols(X, y)
    cnt: dict[str, int] = defaultdict(int)
    for a, b in pairs:
        cnt[a.date.strftime("%Y-%m")] += 1
        cnt[b.date.strftime("%Y-%m")] += 1
    out = [{"period": months[0], "value": 100.0, "n_obs": cnt[months[0]], "ci_low": 100.0, "ci_high": 100.0}]
    for i, m in enumerate(months[1:]):
        se = math.sqrt(max(cov[i, i], 0))
        out.append({"period": m, "value": round(100 * math.exp(beta[i]), 2), "n_obs": cnt[m], "ci_low": round(100 * math.exp(beta[i] - 1.96 * se), 2),
                    "ci_high": round(100 * math.exp(beta[i] + 1.96 * se), 2)})
    return out


def compute(org_id: str, kind: str = "sale", actor: str = "system") -> dict[str, Any]:
    with session_scope() as s:
        rows = s.execute(select(Transaction).where(Transaction.org_id == org_id, Transaction.kind == kind)).scalars().all()
        s.expunge_all()
    if not rows:
        raise ValueError("No transactions loaded yet")
    series: dict[tuple[str, str], list[dict[str, Any]]] = {}
    series[("ALL", "hedonic")] = hedonic(rows)
    by_zone: dict[str, list[Transaction]] = defaultdict(list)
    for t in rows:
        by_zone[t.zone].append(t)
    for z, zr in by_zone.items():
        if len(zr) >= 40:
            pts = hedonic(zr)
            if pts:
                series[(z, "hedonic")] = pts
    rs = repeat_sales(rows)
    if rs:
        series[("ALL", "repeat_sales")] = rs
    with session_scope() as s:
        s.execute(delete(IndexPoint).where(IndexPoint.org_id == org_id, IndexPoint.kind == kind))
        n = 0
        for (zone, method), pts in series.items():
            for p in pts:
                s.add(IndexPoint(org_id=org_id, zone=zone, kind=kind, method=method, **p))
                n += 1
        audit(s, org_id, actor, "index.computed", kind, {"series": len(series), "points": n})
    summary = []
    for (zone, method), pts in series.items():
        if len(pts) >= 2:
            yoy = None
            if len(pts) >= 13:
                yoy = round((pts[-1]["value"] / pts[-13]["value"] - 1) * 100, 2)
            summary.append({"zone": zone, "method": method, "months": len(pts), "latest": pts[-1]["value"], "latest_period": pts[-1]["period"], "yoy_pct": yoy})
    return {"kind": kind, "series": sorted(summary, key=lambda x: (x["zone"] != "ALL", x["zone"])), "transactions": len(rows)}


@job_handler("index.compute")
def _job(org_id: str, params: dict[str, Any]) -> dict[str, Any]:
    return compute(org_id, params.get("kind", "sale"), params.get("actor", "system"))


def series(org_id: str, zone: str = "ALL", method: str = "hedonic", kind: str = "sale", published_only: bool = False) -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(IndexPoint).where(IndexPoint.org_id == org_id, IndexPoint.zone == zone, IndexPoint.method == method, IndexPoint.kind == kind)
        if published_only:
            q = q.where(IndexPoint.published.is_(True))
        return [{"period": p.period, "value": p.value, "n_obs": p.n_obs, "ci_low": p.ci_low, "ci_high": p.ci_high, "published": p.published}
                for p in s.execute(q.order_by(IndexPoint.period)).scalars()]


def available(org_id: str) -> list[dict[str, Any]]:
    from sqlalchemy import func

    with session_scope() as s:
        rows = s.execute(select(IndexPoint.zone, IndexPoint.method, IndexPoint.kind, func.count(IndexPoint.id), func.max(IndexPoint.period))
                         .where(IndexPoint.org_id == org_id).group_by(IndexPoint.zone, IndexPoint.method, IndexPoint.kind)).all()
        return [{"zone": z, "method": m, "kind": k, "points": n, "latest_period": lp} for z, m, k, n, lp in rows]


def publish(org_id: str, through_period: str, actor: str) -> dict[str, Any]:
    with session_scope() as s:
        n = 0
        for p in s.execute(select(IndexPoint).where(IndexPoint.org_id == org_id, IndexPoint.period <= through_period)).scalars():
            p.published = True
            n += 1
        audit(s, org_id, actor, "index.published", through_period, {"points": n})
    return {"published_points": n, "through": through_period}
