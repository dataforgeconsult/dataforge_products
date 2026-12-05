"""Alert rules: static thresholds + statistical anomaly detection against run history."""
from __future__ import annotations

import statistics
from typing import Any

from ..config.models import AlertConfig


def _z(value: float, history: list[float]) -> float | None:
    if len(history) < 2:
        return None
    mu = statistics.fmean(history)
    sd = statistics.pstdev(history)
    if sd == 0:
        return None if value == mu else float("inf")
    return (value - mu) / sd


def evaluate_alerts(cfg: AlertConfig, summary: dict[str, Any], history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """history = previous COMPLETED run summaries (most recent first)."""
    rid, run_id = summary["recon_id"], summary["run_id"]
    out: list[dict[str, Any]] = []

    def add(rule, sev, msg, leg=None, value=None, threshold=None):
        out.append(dict(recon_id=rid, run_id=run_id, leg=leg, rule=rule, severity=sev, message=msg,
                        value=value, threshold=threshold))

    if summary.get("status") == "FAILED":
        add("run_failed", "CRITICAL", f"Run failed at stage {summary.get('failed_stage')}: {summary.get('error')}")

    dur = summary.get("duration_seconds") or 0
    if cfg.max_duration_minutes and dur / 60 > cfg.max_duration_minutes:
        add("max_duration", "WARNING", f"Run took {dur / 60:.1f} min (limit {cfg.max_duration_minutes})",
            value=dur / 60, threshold=cfg.max_duration_minutes)

    for leg, m in (summary.get("legs") or {}).items():
        mr = m.get("match_rate_forward")
        if cfg.min_match_rate is not None and mr is not None and mr < cfg.min_match_rate:
            add("min_match_rate", "CRITICAL", f"Leg {leg}: match rate {mr:.2%} below {cfg.min_match_rate:.2%}",
                leg, mr, cfg.min_match_rate)
        if cfg.max_exceptions is not None and m["exceptions"] > cfg.max_exceptions:
            add("max_exceptions", "WARNING", f"Leg {leg}: {m['exceptions']:,} exceptions (limit {cfg.max_exceptions:,})",
                leg, m["exceptions"], cfg.max_exceptions)
        er = m.get("exception_rate")
        if cfg.max_exception_rate is not None and er is not None and er > cfg.max_exception_rate:
            add("max_exception_rate", "WARNING", f"Leg {leg}: exception rate {er:.2%} above {cfg.max_exception_rate:.2%}",
                leg, er, cfg.max_exception_rate)
        if cfg.anomaly_zscore and len(history) >= cfg.min_history:
            for metric in ("exceptions", "left_count", "right_count", "forward_unmatched", "backward_unmatched"):
                hist = [h["legs"][leg][metric] for h in history if h.get("legs", {}).get(leg, {}).get(metric) is not None]
                if len(hist) < cfg.min_history:
                    continue
                z = _z(float(m[metric]), [float(x) for x in hist])
                if z is not None and abs(z) >= cfg.anomaly_zscore:
                    avg = statistics.fmean(hist)
                    add(f"anomaly_{metric}", "WARNING",
                        f"Leg {leg}: {metric}={m[metric]:,} is anomalous vs last {len(hist)} runs (avg {avg:,.0f}, z={z:.1f})",
                        leg, float(m[metric]), avg)
    if cfg.anomaly_zscore and len(history) >= cfg.min_history and dur:
        hist = [h.get("duration_seconds") for h in history if h.get("duration_seconds")]
        z = _z(dur, hist) if len(hist) >= cfg.min_history else None
        if z is not None and z >= cfg.anomaly_zscore:
            add("anomaly_duration", "INFO", f"Run duration {dur:.0f}s is unusually long (avg {statistics.fmean(hist):.0f}s)",
                value=dur, threshold=statistics.fmean(hist))
    return out
