"""Historical insights / alerts for an onboarded recon: deterministic statistics + AI narrative."""
from __future__ import annotations

import json
import statistics
from collections import Counter
from datetime import datetime, timedelta
from typing import Any, Optional

from ..store import repository as repo
from .gateway import AIGateway
from .prompts import INSIGHTS_SYSTEM


def history_stats(recon_id: str, days: int = 30) -> dict[str, Any]:
    since = datetime.utcnow() - timedelta(days=days)
    runs = [r for r in repo.run_history(recon_id, 1000)
            if datetime.fromisoformat(r["created_at"].rstrip("Z")) >= since]
    runs.sort(key=lambda r: r["created_at"])
    status = Counter(r["status"] for r in runs)
    completed = [r for r in runs if r["status"] == "COMPLETED" and r.get("summary")]
    durations = [r["summary"].get("duration_seconds") or 0 for r in completed]
    legs: dict[str, dict[str, Any]] = {}
    for r in completed:
        for leg, m in (r["summary"].get("legs") or {}).items():
            L = legs.setdefault(leg, {"series": [], "mismatch_fields": Counter()})
            L["series"].append({"business_date": r["summary"].get("business_date"), "run_id": r["run_id"],
                                "match_rate": m.get("match_rate_forward"), "exceptions": m.get("exceptions"),
                                "forward_unmatched": m.get("forward_unmatched"),
                                "backward_unmatched": m.get("backward_unmatched"), "left_count": m.get("left_count")})
            L["mismatch_fields"].update(m.get("top_mismatch_fields") or {})
    leg_stats = {}
    for leg, L in legs.items():
        ser = L["series"]
        rates = [x["match_rate"] for x in ser if x["match_rate"] is not None]
        exc = [x["exceptions"] for x in ser if x["exceptions"] is not None]
        anomalies = []
        if len(exc) >= 5:  # leave-one-out z-score so an outlier does not mask itself
            for i, x in enumerate(ser):
                others = [e for j, e in enumerate(exc) if j != i]
                mu, sd = statistics.fmean(others), statistics.pstdev(others)
                z = (x["exceptions"] - mu) / sd if sd else (0.0 if x["exceptions"] == mu else float("inf"))
                if abs(z) >= 3:
                    anomalies.append({"business_date": x["business_date"], "exceptions": x["exceptions"],
                                      "z": round(z, 2) if z != float("inf") else None})
        trend = None
        if len(rates) >= 4:
            half = len(rates) // 2
            trend = round(statistics.fmean(rates[half:]) - statistics.fmean(rates[:half]), 6)
        leg_stats[leg] = {
            "runs": len(ser),
            "avg_match_rate": round(statistics.fmean(rates), 6) if rates else None,
            "min_match_rate": min(rates) if rates else None,
            "latest_match_rate": rates[-1] if rates else None,
            "match_rate_trend": trend,  # >0 improving, <0 degrading (second half vs first half)
            "avg_exceptions": round(statistics.fmean(exc), 1) if exc else None,
            "max_exceptions": max(exc) if exc else None,
            "recurring_mismatch_fields": dict(L["mismatch_fields"].most_common(10)),
            "anomalies": anomalies,
            "series": ser[-60:],
        }
    alerts = repo.list_alerts(recon_id=recon_id, limit=500)
    alerts = [a for a in alerts if datetime.fromisoformat(a["created_at"].rstrip("Z")) >= since]
    return {
        "recon_id": recon_id, "window_days": days, "total_runs": len(runs), "status_counts": dict(status),
        "failure_rate": round(status.get("FAILED", 0) / len(runs), 4) if runs else None,
        "avg_duration_seconds": round(statistics.fmean(durations), 1) if durations else None,
        "p95_duration_seconds": round(sorted(durations)[int(0.95 * (len(durations) - 1))], 1) if durations else None,
        "legs": leg_stats,
        "alerts_by_rule": dict(Counter(a["rule"] for a in alerts)),
        "unacknowledged_alerts": sum(1 for a in alerts if not a["acknowledged"]),
        "recent_alerts": [{k: a[k] for k in ("created_at", "severity", "rule", "leg", "message")} for a in alerts[:20]],
    }


def recon_insights(recon_id: str, days: int = 30, model: Optional[str] = None, narrative: bool = True,
                   gateway: Optional[AIGateway] = None) -> dict[str, Any]:
    repo.get_recon(recon_id)
    stats = history_stats(recon_id, days)
    out: dict[str, Any] = {"stats": stats, "narrative": None, "model": None}
    if narrative and stats["total_runs"]:
        slim = {**stats, "legs": {k: {x: y for x, y in v.items() if x != "series"} | {"last_10": v["series"][-10:]}
                                  for k, v in stats["legs"].items()}}
        gw = gateway or AIGateway()
        content, used = gw.chat([{"role": "system", "content": INSIGHTS_SYSTEM},
                                 {"role": "user", "content": json.dumps(slim, default=str)}], model=model)
        repo.save_ai_report(recon_id, None, "INSIGHTS", used, content, {"window_days": days})
        out.update(narrative=content, model=used)
    return out
