"""Schedules for configured recons: CRUD, enable/disable, next fire times, run-now."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ... import scheduler as sch
from ...store import repository as repo
from ..deps import require_api_key

router = APIRouter(prefix="/api/v1", tags=["schedules"])


class ScheduleIn(BaseModel):
    cron: str = Field(..., description="5-field cron: minute hour day-of-month month day-of-week, e.g. '0 6 * * 1-5'")
    timezone: Optional[str] = Field(None, description="IANA zone, e.g. Africa/Lagos (default RECONIX_SCHEDULER_DEFAULT_TIMEZONE)")
    name: Optional[str] = None
    params: dict[str, Any] = Field(default_factory=dict, description="Runtime params for each fired run")
    version: Optional[int] = Field(None, description="Pin a config version (default: current at fire time)")
    enabled: bool = True
    overlap: str = Field("skip", description="skip: don't queue while a run of this recon is active; queue: always queue")
    catchup: bool = Field(False, description="Fire every missed slot after downtime (default: only the latest)")
    skip_dates: list[str] = Field(default_factory=list, description="Holidays YYYY-MM-DD (schedule time zone)")
    start_at: Optional[datetime] = Field(None, description="UTC; no fires before")
    end_at: Optional[datetime] = Field(None, description="UTC; no fires after")


class ScheduleUpdate(BaseModel):
    cron: Optional[str] = None
    timezone: Optional[str] = None
    name: Optional[str] = None
    params: Optional[dict[str, Any]] = None
    version: Optional[int] = None
    enabled: Optional[bool] = None
    overlap: Optional[str] = None
    catchup: Optional[bool] = None
    skip_dates: Optional[list[str]] = None
    start_at: Optional[datetime] = None
    end_at: Optional[datetime] = None


def _err(e: Exception) -> HTTPException:
    from ... import licensing

    if isinstance(e, licensing.LicenseError):
        raise e  # answered as 403 by the app's licence handler
    if isinstance(e, repo.NotFound):
        return HTTPException(404, str(e))
    return HTTPException(422, str(e))


def _naive(d: Optional[datetime]) -> Optional[datetime]:
    if d is None or d.tzinfo is None:
        return d
    from datetime import timezone

    return d.astimezone(timezone.utc).replace(tzinfo=None)


@router.post("/recons/{recon_id}/schedules", status_code=201)
def create(recon_id: str, body: ScheduleIn, user: str = Depends(require_api_key)):
    try:
        return sch.create_schedule(recon_id, body.cron, body.timezone, body.name, body.params, body.version,
                                   body.enabled, body.overlap, body.catchup, body.skip_dates,
                                   _naive(body.start_at), _naive(body.end_at), created_by=user)
    except (repo.NotFound, ValueError) as e:
        raise _err(e)


@router.get("/recons/{recon_id}/schedules")
def list_for_recon(recon_id: str, _: str = Depends(require_api_key)):
    return sch.list_schedules(recon_id)


@router.get("/schedules")
def list_all(recon_id: Optional[str] = None, enabled: Optional[bool] = None, _: str = Depends(require_api_key)):
    return sch.list_schedules(recon_id, enabled)


@router.get("/schedules/{schedule_id}")
def get(schedule_id: str, _: str = Depends(require_api_key)):
    try:
        return sch.get_schedule(schedule_id)
    except repo.NotFound as e:
        raise _err(e)


@router.put("/schedules/{schedule_id}")
def update(schedule_id: str, body: ScheduleUpdate, _: str = Depends(require_api_key)):
    fields = body.model_dump(exclude_unset=True)
    for k in ("start_at", "end_at"):
        if k in fields:
            fields[k] = _naive(fields[k])
    try:
        return sch.update_schedule(schedule_id, **fields)
    except (repo.NotFound, ValueError) as e:
        raise _err(e)


@router.delete("/schedules/{schedule_id}", status_code=204)
def delete(schedule_id: str, _: str = Depends(require_api_key)):
    try:
        sch.delete_schedule(schedule_id)
    except repo.NotFound as e:
        raise _err(e)


@router.post("/schedules/{schedule_id}/enable")
def enable(schedule_id: str, _: str = Depends(require_api_key)):
    try:
        return sch.update_schedule(schedule_id, enabled=True)
    except (repo.NotFound, ValueError) as e:
        raise _err(e)


@router.post("/schedules/{schedule_id}/disable")
def disable(schedule_id: str, _: str = Depends(require_api_key)):
    try:
        return sch.update_schedule(schedule_id, enabled=False)
    except (repo.NotFound, ValueError) as e:
        raise _err(e)


@router.get("/schedules/{schedule_id}/next")
def next_times(schedule_id: str, n: int = 10, _: str = Depends(require_api_key)):
    """Upcoming fire times (UTC and schedule-local), honouring skip_dates."""
    try:
        return sch.preview(schedule_id, min(n, 100))
    except repo.NotFound as e:
        raise _err(e)


@router.post("/schedules/{schedule_id}/trigger", status_code=202)
def trigger(schedule_id: str, user: str = Depends(require_api_key)):
    """Run now with the schedule's params (does not change the next fire time)."""
    try:
        return sch.trigger_now(schedule_id, user)
    except (repo.NotFound, ValueError) as e:
        raise _err(e)


@router.post("/tools/cron/validate")
def validate_cron(cron: str, timezone: str = "UTC", n: int = 5, _: str = Depends(require_api_key)):
    try:
        sch.validate_cron(cron, timezone)
    except ValueError as e:
        raise _err(e)
    from datetime import timezone as tzmod
    from zoneinfo import ZoneInfo

    times = sch.next_fire_times(cron, timezone, None, min(n, 50))
    return {"valid": True, "next": [t.replace(tzinfo=tzmod.utc).astimezone(ZoneInfo(timezone)).isoformat() for t in times]}
