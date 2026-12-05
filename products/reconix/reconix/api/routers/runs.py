"""Runs: trigger, status, stages, metrics, events (incl. SSE stream), resume, cancel."""
from __future__ import annotations

import asyncio
import json
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ...events.publisher import EventPublisher
from ...store import repository as repo
from ..deps import require_api_key

router = APIRouter(prefix="/api/v1", tags=["runs"])
_events: Optional[EventPublisher] = None


def events() -> EventPublisher:
    global _events
    if _events is None:
        _events = EventPublisher()
    return _events


class TriggerRequest(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict, description="Runtime parameters, e.g. {'run_date': '2026-11-05'}")
    version: Optional[int] = Field(None, description="Config version (default: current)")


class ResumeRequest(BaseModel):
    from_stage: Optional[str] = Field(None, description="Force re-run from this stage (e.g. 'leg:switch_vs_cbs')")


@router.post("/recons/{recon_id}/runs", status_code=202)
def trigger(recon_id: str, req: TriggerRequest, user: str = Depends(require_api_key)):
    try:
        rec = repo.get_recon(recon_id)
    except repo.NotFound as e:
        raise HTTPException(404, str(e))
    if not rec["active"]:
        raise HTTPException(409, "recon is disabled")
    run = repo.create_run(recon_id, req.params, triggered_by=user, version=req.version)
    events().emit("RUN_QUEUED", recon_id, run["run_id"], status="QUEUED", attempt=1, params=req.params, triggered_by=user)
    return run


@router.get("/runs")
def list_runs(recon_id: Optional[str] = None, status: Optional[str] = None, limit: int = 50, offset: int = 0,
              _: str = Depends(require_api_key)):
    return repo.list_runs(recon_id, status, min(limit, 500), offset)


@router.get("/runs/{run_id}")
def get_run(run_id: str, _: str = Depends(require_api_key)):
    try:
        run = repo.get_run(run_id)
    except repo.NotFound as e:
        raise HTTPException(404, str(e))
    return {**run, "stages": repo.get_stages(run_id)}


@router.get("/runs/{run_id}/stages")
def stages(run_id: str, _: str = Depends(require_api_key)):
    return repo.get_stages(run_id)


@router.get("/runs/{run_id}/metrics")
def metrics(run_id: str, _: str = Depends(require_api_key)):
    run = repo.get_run(run_id)
    return run.get("summary") or {"status": run["status"], "message": "summary available when the run ends"}


@router.get("/runs/{run_id}/alerts")
def run_alerts(run_id: str, _: str = Depends(require_api_key)):
    return repo.list_alerts(run_id=run_id)


@router.get("/runs/{run_id}/events")
def run_events(run_id: str, after_id: int = 0, _: str = Depends(require_api_key)):
    return repo.list_events(run_id, after_id)


@router.get("/runs/{run_id}/events/stream")
async def stream(run_id: str, _: str = Depends(require_api_key)):
    """Server-Sent Events stream of run events (alternative to consuming the Kafka topic)."""
    async def gen():
        last = 0
        while True:
            for e in repo.list_events(run_id, last):
                last = e["id"]
                yield f"event: {e['event_type']}\ndata: {json.dumps(e, default=str)}\n\n"
            if repo.get_run(run_id)["status"] in ("COMPLETED", "FAILED", "CANCELLED"):
                yield "event: END\ndata: {}\n\n"
                return
            await asyncio.sleep(2)

    return StreamingResponse(gen(), media_type="text/event-stream")


@router.post("/runs/{run_id}/resume", status_code=202)
def resume(run_id: str, req: ResumeRequest = ResumeRequest(), user: str = Depends(require_api_key)):
    try:
        run = repo.request_resume(run_id, req.from_stage)
    except repo.NotFound as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(409, str(e))
    events().emit("RUN_QUEUED", run["recon_id"], run_id, status="QUEUED", attempt=run["attempt"], resume=True,
                  from_stage=req.from_stage, triggered_by=user)
    return run


@router.post("/runs/{run_id}/cancel", status_code=202)
def cancel(run_id: str, _: str = Depends(require_api_key)):
    try:
        return repo.request_cancel(run_id)
    except repo.NotFound as e:
        raise HTTPException(404, str(e))


@router.get("/alerts")
def list_alerts(recon_id: Optional[str] = None, unacked_only: bool = False, limit: int = 100,
                _: str = Depends(require_api_key)):
    return repo.list_alerts(recon_id=recon_id, unacked_only=unacked_only, limit=min(limit, 1000))


@router.post("/alerts/{alert_id}/ack")
def ack(alert_id: int, _: str = Depends(require_api_key)):
    repo.ack_alert(alert_id)
    return {"id": alert_id, "acknowledged": True}
