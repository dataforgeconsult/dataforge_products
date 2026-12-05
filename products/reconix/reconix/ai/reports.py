"""AI run report: narrative analysis of a single run (stored, emailed, exposed via API)."""
from __future__ import annotations

import json
from typing import Any, Optional

from ..store import repository as repo
from .gateway import AIGateway
from .prompts import RUN_REPORT_SYSTEM


def _compact_history(recon_id: str, run_id: str, n: int = 15) -> list[dict[str, Any]]:
    out = []
    for h in repo.run_history(recon_id, n + 1):
        if h["run_id"] == run_id or not h.get("summary"):
            continue
        s = h["summary"]
        out.append({"run_id": h["run_id"], "status": h["status"], "business_date": s.get("business_date"),
                    "duration_seconds": s.get("duration_seconds"),
                    "legs": {k: {x: v.get(x) for x in ("left_count", "right_count", "matched", "mismatched",
                                                       "forward_unmatched", "backward_unmatched", "exceptions",
                                                       "match_rate_forward")}
                             for k, v in (s.get("legs") or {}).items()}})
    return out[:n]


def generate_run_report(run_id: str, model: Optional[str] = None, summary_override: Optional[dict] = None,
                        alerts_override: Optional[list] = None, gateway: Optional[AIGateway] = None) -> dict[str, Any]:
    run = repo.get_run(run_id)
    cfg, _ = repo.get_config(run["recon_id"], run["version"])
    summary = summary_override or run.get("summary") or {}
    alerts = alerts_override if alerts_override is not None else repo.list_alerts(run_id=run_id)
    payload = {
        "recon": {"recon_id": cfg.recon_id, "name": cfg.name, "description": cfg.description,
                  "legs": [{"name": l.name, "left": l.left, "right": l.right, "direction": l.direction,
                            "keys": [k.model_dump(include={"left", "right"}) for k in l.keys],
                            "compare": [c.label for c in l.compare]} for l in cfg.legs]},
        "run": summary,
        "alerts": [{k: a.get(k) for k in ("severity", "rule", "leg", "message")} for a in alerts],
        "history": _compact_history(cfg.recon_id, run_id),
    }
    gw = gateway or AIGateway()
    content, used = gw.chat([{"role": "system", "content": RUN_REPORT_SYSTEM},
                             {"role": "user", "content": json.dumps(payload, default=str)}], model=model)
    return repo.save_ai_report(cfg.recon_id, run_id, "RUN_REPORT", used, content, {"input_runs": len(payload["history"])})
