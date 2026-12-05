"""Model registry helpers: gradient boosting backend (XGBoost when installed, scikit-learn otherwise) and artifact storage."""
from __future__ import annotations

import io
from typing import Any, Optional

import joblib
from sqlalchemy import func, select

from ..db import ModelArtifact, session_scope, to_dict


def gbm_classifier():
    try:
        from xgboost import XGBClassifier  # type: ignore

        return XGBClassifier(n_estimators=300, max_depth=4, learning_rate=0.06, subsample=0.9, colsample_bytree=0.9, eval_metric="logloss"), "xgboost"
    except ImportError:
        from sklearn.ensemble import HistGradientBoostingClassifier

        return HistGradientBoostingClassifier(max_iter=300, max_depth=4, learning_rate=0.06, l2_regularization=1.0, random_state=7), "sklearn-hgb"


def gbm_regressor(loss: str = "squared_error", quantile: Optional[float] = None):
    if quantile is None:
        try:
            from xgboost import XGBRegressor  # type: ignore

            return XGBRegressor(n_estimators=500, max_depth=5, learning_rate=0.05, subsample=0.9, colsample_bytree=0.9), "xgboost"
        except ImportError:
            pass
    from sklearn.ensemble import HistGradientBoostingRegressor

    if quantile is not None:
        return HistGradientBoostingRegressor(loss="quantile", quantile=quantile, max_iter=300, max_depth=5, learning_rate=0.05, random_state=7), "sklearn-hgb"
    return HistGradientBoostingRegressor(max_iter=500, max_depth=5, learning_rate=0.05, l2_regularization=1.0, random_state=7), "sklearn-hgb"


def save(org_id: str, kind: str, obj: Any, metrics: dict[str, Any]) -> dict[str, Any]:
    buf = io.BytesIO()
    joblib.dump(obj, buf, compress=3)
    with session_scope() as s:
        v = (s.execute(select(func.max(ModelArtifact.version)).where(ModelArtifact.org_id == org_id, ModelArtifact.kind == kind)).scalar() or 0) + 1
        for old in s.execute(select(ModelArtifact).where(ModelArtifact.org_id == org_id, ModelArtifact.kind == kind, ModelArtifact.active.is_(True))).scalars():
            old.active = False
        m = ModelArtifact(org_id=org_id, kind=kind, version=v, metrics=metrics, blob=buf.getvalue(), active=True)
        s.add(m)
        s.flush()
        out = to_dict(m)
    _cache.pop((org_id, kind), None)
    return out


_cache: dict[tuple[str, str], tuple[int, Any]] = {}


def load(org_id: str, kind: str) -> tuple[Optional[Any], int, dict[str, Any]]:
    with session_scope() as s:
        m = s.execute(select(ModelArtifact.id, ModelArtifact.version, ModelArtifact.metrics).where(
            ModelArtifact.org_id == org_id, ModelArtifact.kind == kind, ModelArtifact.active.is_(True))).first()
        if not m:
            return None, 0, {}
        mid, ver, metrics = m
        hit = _cache.get((org_id, kind))
        if hit and hit[0] == ver:
            return hit[1], ver, metrics
        blob = s.get(ModelArtifact, mid).blob
    obj = joblib.load(io.BytesIO(blob))
    _cache[(org_id, kind)] = (ver, obj)
    return obj, ver, metrics


def history(org_id: str, kind: str) -> list[dict[str, Any]]:
    with session_scope() as s:
        rows = s.execute(select(ModelArtifact).where(ModelArtifact.org_id == org_id, ModelArtifact.kind == kind)
                         .order_by(ModelArtifact.version.desc()).limit(20)).scalars().all()
        return [to_dict(r) for r in rows]
