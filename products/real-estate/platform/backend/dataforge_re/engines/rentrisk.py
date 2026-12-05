"""Rent-default prediction: 30-day probability that the next rent payment is missed or more than 7 days late.

Training builds monthly snapshots from each tenant's payment history (features use only data before the snapshot, label is
the outcome of that month's payment) and fits a gradient-boosting classifier.  Each score comes with the factors that moved
it (feature ablation against the portfolio median) and recommended actions: reminder cadence, deposit and instalment rules.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import numpy as np
from sqlalchemy import select

from ..db import Org, Payment, Tenant, session_scope, to_dict, utcnow
from ..services import audit, emit, job_handler, meter
from . import models

FEATURES = ["rent_to_income", "on_time_ratio_12m", "late_count_3m", "avg_days_late_6m", "tenancy_months", "mobile_money", "utility_on_time",
            "deposit_months", "log_rent"]
LABELS = {"rent_to_income": "Rent-to-income ratio", "on_time_ratio_12m": "On-time payments (12 months)", "late_count_3m": "Late payments (3 months)",
          "avg_days_late_6m": "Average days late (6 months)", "tenancy_months": "Length of tenancy", "mobile_money": "Mobile-money history",
          "utility_on_time": "Utility payment record", "deposit_months": "Deposit held", "log_rent": "Rent level"}
MM = {"none": 0, "partial": 1, "verified": 2}
LATE_DAYS = 7


def _aware(d):
    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)


def feature_row(t: dict[str, Any], pays: list[tuple[datetime, Optional[datetime]]], at: datetime) -> list[float]:
    past = [(d, p) for d, p in pays if d < at]
    last12 = [x for x in past if x[0] >= at - timedelta(days=365)]
    last6 = [x for x in past if x[0] >= at - timedelta(days=183)]
    last3 = [x for x in past if x[0] >= at - timedelta(days=92)]

    def late(d, p):
        return p is None or (p - d).days > LATE_DAYS

    def days_late(d, p):
        return max(0, ((p or at) - d).days)

    on_time = (sum(1 for d, p in last12 if not late(d, p)) / len(last12)) if last12 else 0.7
    income = t.get("income_monthly") or 0
    rti = (t["monthly_rent"] / income) if income else 0.45
    return [min(rti, 3.0), on_time, sum(1 for d, p in last3 if late(d, p)), (sum(days_late(d, p) for d, p in last6) / len(last6)) if last6 else 5.0,
            float(t.get("tenancy_months") or len(past)), MM.get(t.get("mobile_money") or "none", 0),
            t.get("utility_on_time") if t.get("utility_on_time") is not None else 0.7, t.get("deposit_months") or 1.0,
            math.log(max(t["monthly_rent"], 1000))]


def _load(org_id: str):
    with session_scope() as s:
        ts = s.execute(select(Tenant).where(Tenant.org_id == org_id)).scalars().all()
        pays = s.execute(select(Payment).where(Payment.org_id == org_id).order_by(Payment.due_date)).scalars().all()
        tenants = [dict(id=t.id, monthly_rent=t.monthly_rent, income_monthly=t.income_monthly, tenancy_months=t.tenancy_months,
                        mobile_money=t.mobile_money, utility_on_time=t.utility_on_time_ratio, deposit_months=t.deposit_months) for t in ts]
        by_t: dict[str, list[tuple[datetime, Optional[datetime]]]] = {}
        for p in pays:
            by_t.setdefault(p.tenant_id, []).append((_aware(p.due_date), _aware(p.paid_at)))
    return tenants, by_t


def train(org_id: str, actor: str = "system") -> dict[str, Any]:
    tenants, by_t = _load(org_id)
    X, y = [], []
    for t in tenants:
        pays = by_t.get(t["id"], [])
        for i, (d, p) in enumerate(pays):
            if i < 3 or d > utcnow() - timedelta(days=LATE_DAYS):
                continue
            row = feature_row({**t, "tenancy_months": i}, pays, d)
            X.append(row)
            y.append(1 if (p is None or (p - d).days > LATE_DAYS) else 0)
    if len(y) < 150 or sum(y) < 10:
        raise ValueError(f"Not enough payment history to train ({len(y)} snapshots, {sum(y)} defaults). Load at least 6 months of payments.")
    X, y = np.array(X), np.array(y)
    rng = np.random.default_rng(11)
    idx = rng.permutation(len(y))
    cut = int(len(y) * 0.8)
    clf, backend = models.gbm_classifier()
    clf.fit(X[idx[:cut]], y[idx[:cut]])
    p = clf.predict_proba(X[idx[cut:]])[:, 1]
    yt = y[idx[cut:]]
    from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score

    metrics = {"backend": backend, "snapshots": int(len(y)), "default_rate": round(float(y.mean()), 4),
               "auc": round(float(roc_auc_score(yt, p)), 4) if len(set(yt)) > 1 else None,
               "avg_precision": round(float(average_precision_score(yt, p)), 4) if len(set(yt)) > 1 else None,
               "brier": round(float(brier_score_loss(yt, p)), 4)}
    clf.fit(X, y)
    art = models.save(org_id, "rentrisk", {"clf": clf, "medians": np.median(X, axis=0).tolist()}, metrics)
    with session_scope() as s:
        audit(s, org_id, actor, "rentrisk.trained", f"v{art['version']}", metrics)
    return {"version": art["version"], **metrics}


@job_handler("rentrisk.train")
def _train_job(org_id: str, params: dict[str, Any]) -> dict[str, Any]:
    out = train(org_id, params.get("actor", "system"))
    out["scored"] = score_all(org_id)["scored"]
    return out


def _fallback(row: list[float]) -> float:
    rti, on_time, late3, dlate, tenure, mm, util, dep, _ = row
    z = -2.2 + 2.2 * max(0, rti - 0.3) - 2.4 * (on_time - 0.75) + 0.55 * late3 + 0.03 * dlate - 0.01 * min(tenure, 36) - 0.35 * mm - 0.9 * (util - 0.7) - 0.15 * (dep - 1)
    return 1 / (1 + math.exp(-z))


def _thresholds(org_id: str) -> tuple[float, float]:
    with session_scope() as s:
        o = s.get(Org, org_id)
        hi = float((o.settings or {}).get("high_risk_threshold") or 0.25) if o else 0.25
    return hi * 0.4, hi


def predict(org_id: str, row: list[float]) -> tuple[float, list[dict[str, Any]], int]:
    model, ver, _ = models.load(org_id, "rentrisk")
    if model is None:
        p = _fallback(row)
        base = [0.35, 0.8, 0, 3, 18, 1, 0.75, 1, row[-1]]
        f = lambda r: _fallback(r)
    else:
        clf = model["clf"]
        p = float(clf.predict_proba(np.array([row]))[0, 1])
        base = model["medians"]
        f = lambda r: float(clf.predict_proba(np.array([r]))[0, 1])
    factors = []
    for i, name in enumerate(FEATURES[:-1]):
        alt = list(row)
        alt[i] = base[i]
        delta = p - f(alt)
        if abs(delta) >= 0.005:
            factors.append({"factor": LABELS[name], "feature": name, "value": round(row[i], 3), "impact": round(delta, 4),
                            "direction": "raises risk" if delta > 0 else "lowers risk"})
    factors.sort(key=lambda x: -abs(x["impact"]))
    return p, factors[:5], ver


def actions_for(p: float, band: str, row: list[float]) -> list[dict[str, Any]]:
    if band == "high":
        acts = [{"type": "reminder", "detail": "SMS + WhatsApp reminders 7, 3 and 1 days before due"},
                {"type": "call", "detail": "Relationship manager call within 5 days"},
                {"type": "deposit", "detail": "Raise deposit to 2 months at renewal" if row[7] < 2 else "Hold current deposit"},
                {"type": "instalment", "detail": "Offer a monthly or bi-weekly instalment plan"}]
    elif band == "medium":
        acts = [{"type": "reminder", "detail": "Reminders 3 days and 1 day before due"},
                {"type": "instalment", "detail": "Offer monthly instalments if paying annually"}]
    else:
        acts = [{"type": "reminder", "detail": "Standard reminder on the due date"}]
        if p < 0.05 and row[1] > 0.95:
            acts.append({"type": "reward", "detail": "Eligible for reduced deposit or loyalty renewal discount"})
    return acts


def band_for(org_id: str, p: float) -> str:
    med, hi = _thresholds(org_id)
    return "high" if p >= hi else ("medium" if p >= med else "low")


def score_inputs(org_id: str, inp: dict[str, Any]) -> dict[str, Any]:
    """Score an applicant/tenant described directly (no stored history)."""
    n12 = max(0, min(12, int(inp.get("on_time_payments_12m", 10))))
    row = [min((inp["monthly_rent"] / inp["income_monthly"]) if inp.get("income_monthly") else 0.45, 3.0), n12 / 12, int(inp.get("late_3m", max(0, (12 - n12) // 4))),
           float(inp.get("avg_days_late", (12 - n12) * 2)), float(inp.get("tenancy_months", 12)), MM.get(inp.get("mobile_money", "none"), 0),
           float(inp.get("utility_on_time", 0.75)), float(inp.get("deposit_months", 1)), math.log(max(float(inp["monthly_rent"]), 1000))]
    p, factors, ver = predict(org_id, row)
    band = band_for(org_id, p)
    with session_scope() as s:
        meter(s, org_id, "risk_scores")
    return {"probability": round(p, 4), "band": band, "factors": factors, "actions": actions_for(p, band, row), "model_version": ver}


def score_all(org_id: str) -> dict[str, Any]:
    tenants, by_t = _load(org_id)
    now = utcnow()
    counts = {"low": 0, "medium": 0, "high": 0}
    with session_scope() as s:
        for t in tenants:
            row = feature_row(t, by_t.get(t["id"], []), now)
            p, factors, _ = predict(org_id, row)
            band = band_for(org_id, p)
            counts[band] += 1
            obj = s.get(Tenant, t["id"])
            if obj.band != band and band == "high":
                emit("rentrisk.high", {"org_id": org_id, "tenant_ref": obj.ref, "probability": round(p, 3)})
            obj.score, obj.band, obj.factors, obj.scored_at, obj.actions = round(p, 4), band, factors, now, actions_for(p, band, row)
        meter(s, org_id, "risk_scores", len(tenants))
    return {"scored": len(tenants), "bands": counts}


def portfolio(org_id: str) -> dict[str, Any]:
    with session_scope() as s:
        ts = s.execute(select(Tenant).where(Tenant.org_id == org_id).order_by(Tenant.score.desc().nullslast())).scalars().all()
        rows = [to_dict(t) for t in ts]
    rent_at_risk = sum((t["score"] or 0) * t["monthly_rent"] for t in rows)
    total = sum(t["monthly_rent"] for t in rows)
    bands = {b: sum(1 for t in rows if t["band"] == b) for b in ("low", "medium", "high")}
    return {"tenants": rows, "bands": bands, "expected_loss_monthly": round(rent_at_risk), "rent_roll_monthly": round(total),
            "expected_loss_pct": round(rent_at_risk / total * 100, 2) if total else 0}
