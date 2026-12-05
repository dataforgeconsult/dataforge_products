"""Recon scheduler: cron schedules (with time zones) on configured recons.

* Every worker process runs `Scheduler.tick()` periodically (RECONIX_SCHEDULER_ENABLED); a schedule
  fires exactly once because the fire is claimed with an atomic compare-and-set on `next_run_at`.
  `reconix scheduler` runs it standalone.
* overlap = skip  : do not queue a new run while a run of the same recon is QUEUED/RUNNING
  overlap = queue : always queue
* catchup = false : after downtime, fire once for the latest missed slot and move on
  catchup = true  : fire every missed slot (one per tick)
* skip_dates      : holiday list (YYYY-MM-DD in the schedule's time zone)
* Each fired run gets params: schedule params + scheduled_at (ISO, schedule tz) + schedule_id.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter
from sqlalchemy import func, select, update

from .settings import Settings, get_settings
from .store import repository as repo
from .store.db import Run, Schedule, new_id, session_scope, to_dict, utcnow

log = logging.getLogger(__name__)
ACTIVE = ("QUEUED", "RUNNING", "CANCEL_REQUESTED")


class ScheduleError(ValueError):
    pass


def validate_cron(cron: str, tz: str) -> None:
    if not croniter.is_valid(cron) or len(cron.split()) != 5:
        raise ScheduleError(f"invalid cron expression '{cron}' (5 fields: minute hour day-of-month month day-of-week)")
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ScheduleError(f"unknown time zone '{tz}'") from e


def _to_utc_naive(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def next_fire_times(cron: str, tz: str, after_utc: Optional[datetime] = None, n: int = 1,
                    skip_dates: Optional[list[str]] = None) -> list[datetime]:
    """Next n fire times (UTC naive) strictly after `after_utc`, honouring tz/DST and skip_dates."""
    zone = ZoneInfo(tz)
    base = (after_utc or utcnow()).replace(tzinfo=timezone.utc).astimezone(zone)
    it = croniter(cron, base)
    out: list[datetime] = []
    guard = 0
    while len(out) < n and guard < 5000:
        guard += 1
        local = it.get_next(datetime)
        if skip_dates and local.strftime("%Y-%m-%d") in skip_dates:
            continue
        out.append(_to_utc_naive(local))
    return out


def _compute_next(sch: Schedule, after: datetime) -> Optional[datetime]:
    after = max(after, sch.start_at) if sch.start_at else after
    nxt = next_fire_times(sch.cron, sch.timezone, after, 1, sch.skip_dates)
    if not nxt or (sch.end_at and nxt[0] > sch.end_at):
        return None
    return nxt[0]


def _view(d: dict[str, Any]) -> dict[str, Any]:
    tz = ZoneInfo(d["timezone"])
    if d.get("next_run_at"):
        d["next_run_local"] = datetime.fromisoformat(d["next_run_at"].rstrip("Z")).replace(
            tzinfo=timezone.utc).astimezone(tz).isoformat()
    return d


# ------------------------------------------------------------------ CRUD
def _enabled_count() -> int:
    with session_scope() as s:
        return s.scalar(select(func.count()).select_from(Schedule).where(Schedule.enabled.is_(True))) or 0


def create_schedule(recon_id: str, cron: str, tz: Optional[str] = None, name: Optional[str] = None,
                    params: Optional[dict] = None, version: Optional[int] = None, enabled: bool = True,
                    overlap: str = "skip", catchup: bool = False, skip_dates: Optional[list[str]] = None,
                    start_at: Optional[datetime] = None, end_at: Optional[datetime] = None,
                    created_by: Optional[str] = None) -> dict[str, Any]:
    repo.get_recon(recon_id)  # must be configured
    if version is not None:
        repo.get_config(recon_id, version)
    tz = tz or get_settings().scheduler_default_timezone
    validate_cron(cron, tz)
    if overlap not in ("skip", "queue"):
        raise ScheduleError("overlap must be 'skip' or 'queue'")
    from . import licensing

    licensing.require_writable()
    if enabled:
        licensing.check_schedules(_enabled_count() + 1)
    with session_scope() as s:
        sch = Schedule(schedule_id=new_id("sch_"), recon_id=recon_id, name=name or f"{recon_id} @ {cron}",
                       cron=cron, timezone=tz, params=params or {}, version=version, enabled=enabled,
                       overlap=overlap, catchup=catchup, skip_dates=skip_dates or [], start_at=start_at,
                       end_at=end_at, created_by=created_by)
        sch.next_run_at = _compute_next(sch, utcnow()) if enabled else None
        s.add(sch)
        s.flush()
        return _view(to_dict(sch))


def get_schedule(schedule_id: str) -> dict[str, Any]:
    with session_scope() as s:
        sch = s.get(Schedule, schedule_id)
        if sch is None:
            raise repo.NotFound(f"schedule '{schedule_id}' not found")
        return _view(to_dict(sch))


def list_schedules(recon_id: Optional[str] = None, enabled: Optional[bool] = None) -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(Schedule).order_by(Schedule.recon_id, Schedule.created_at)
        if recon_id:
            q = q.where(Schedule.recon_id == recon_id)
        if enabled is not None:
            q = q.where(Schedule.enabled.is_(enabled))
        return [_view(to_dict(x)) for x in s.scalars(q)]


UPDATABLE = {"name", "cron", "timezone", "params", "version", "enabled", "overlap", "catchup", "skip_dates",
             "start_at", "end_at"}


def update_schedule(schedule_id: str, **fields: Any) -> dict[str, Any]:
    bad = set(fields) - UPDATABLE
    if bad:
        raise ScheduleError(f"cannot update {sorted(bad)}")
    with session_scope() as s:
        sch = s.get(Schedule, schedule_id)
        if sch is None:
            raise repo.NotFound(f"schedule '{schedule_id}' not found")
        from . import licensing

        if fields != {"enabled": False}:  # switching a schedule off is always allowed
            licensing.require_writable()
        if fields.get("enabled") and not sch.enabled:
            licensing.check_schedules(_enabled_count() + 1)
        for k, v in fields.items():
            setattr(sch, k, v)
        validate_cron(sch.cron, sch.timezone)
        if sch.overlap not in ("skip", "queue"):
            raise ScheduleError("overlap must be 'skip' or 'queue'")
        sch.next_run_at = _compute_next(sch, utcnow()) if sch.enabled else None
        s.flush()
        return _view(to_dict(sch))


def delete_schedule(schedule_id: str) -> None:
    with session_scope() as s:
        sch = s.get(Schedule, schedule_id)
        if sch is None:
            raise repo.NotFound(f"schedule '{schedule_id}' not found")
        s.delete(sch)


def preview(schedule_id: str, n: int = 10) -> list[dict[str, str]]:
    sch = get_schedule(schedule_id)
    times = next_fire_times(sch["cron"], sch["timezone"], utcnow(), n, sch["skip_dates"])
    tz = ZoneInfo(sch["timezone"])
    return [{"utc": t.isoformat() + "Z", "local": t.replace(tzinfo=timezone.utc).astimezone(tz).isoformat()} for t in times]


# ------------------------------------------------------------------ firing
def _queue_run(sch: dict[str, Any], scheduled_utc: datetime, triggered_by: str) -> dict[str, Any]:
    local = scheduled_utc.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(sch["timezone"]))
    params = {**(sch.get("params") or {}), "scheduled_at": local.isoformat(), "schedule_id": sch["schedule_id"]}
    return repo.create_run(sch["recon_id"], params, triggered_by=triggered_by, version=sch.get("version"))


def trigger_now(schedule_id: str, user: str = "api") -> dict[str, Any]:
    sch = get_schedule(schedule_id)
    run = _queue_run(sch, utcnow(), f"schedule:{schedule_id} (manual by {user})")
    with session_scope() as s:
        s.execute(update(Schedule).where(Schedule.schedule_id == schedule_id)
                  .values(last_run_id=run["run_id"], last_outcome="QUEUED (manual)", last_fired_at=utcnow()))
    return run


class Scheduler:
    def __init__(self, settings: Optional[Settings] = None, events=None):
        self.s = settings or get_settings()
        self.events = events
        self._last = 0.0

    def _emit(self, et: str, sch: dict[str, Any], **payload: Any) -> None:
        if self.events is not None:
            self.events.emit(et, sch["recon_id"], payload.pop("run_id", None), status=payload.pop("status", None),
                             schedule_id=sch["schedule_id"], **payload)

    def tick(self, now: Optional[datetime] = None) -> list[dict[str, Any]]:
        """Fire all due schedules once. Returns the outcomes (for logs/tests)."""
        now = now or utcnow()
        outcomes: list[dict[str, Any]] = []
        with session_scope() as s:
            due = [to_dict(x) for x in s.scalars(select(Schedule).where(
                Schedule.enabled.is_(True), Schedule.next_run_at.is_not(None), Schedule.next_run_at <= now))]
        for d in due:
            slot = datetime.fromisoformat(d["next_run_at"].rstrip("Z"))
            with session_scope() as s:
                sch = s.get(Schedule, d["schedule_id"])
                if sch is None:
                    continue
                # catch-up off: jump to the most recent missed slot and fire it once
                fire_slot = slot
                if not sch.catchup:
                    nxt = _compute_next(sch, slot)
                    while nxt is not None and nxt <= now:
                        fire_slot, nxt = nxt, _compute_next(sch, nxt)
                new_next = _compute_next(sch, fire_slot)
                claimed = s.execute(update(Schedule).where(Schedule.schedule_id == sch.schedule_id,
                                                           Schedule.next_run_at == slot)
                                    .values(next_run_at=new_next, last_fired_at=now,
                                            fire_count=Schedule.fire_count + 1)).rowcount
            if claimed != 1:
                continue  # another worker fired it
            outcomes.append(self._fire(d, fire_slot))
        return outcomes

    def _fire(self, sch: dict[str, Any], slot: datetime) -> dict[str, Any]:
        try:
            rec = repo.get_recon(sch["recon_id"])
            reason = None
            if not rec["active"]:
                reason = "recon disabled"
            elif sch["overlap"] == "skip":
                with session_scope() as s:
                    busy = s.scalar(select(Run.run_id).where(Run.recon_id == sch["recon_id"], Run.status.in_(ACTIVE)).limit(1))
                if busy:
                    reason = f"previous run {busy} still active"
            if reason:
                self._set_outcome(sch["schedule_id"], None, f"SKIPPED: {reason}")
                self._emit("SCHEDULE_SKIPPED", sch, status="SKIPPED", reason=reason, slot=slot.isoformat() + "Z")
                log.info("schedule %s skipped: %s", sch["schedule_id"], reason)
                return {"schedule_id": sch["schedule_id"], "skipped": reason}
            run = _queue_run(sch, slot, f"schedule:{sch['schedule_id']}")
            self._set_outcome(sch["schedule_id"], run["run_id"], "QUEUED")
            self._emit("SCHEDULE_FIRED", sch, run_id=run["run_id"], status="QUEUED", slot=slot.isoformat() + "Z")
            log.info("schedule %s fired run %s", sch["schedule_id"], run["run_id"])
            return {"schedule_id": sch["schedule_id"], "run_id": run["run_id"]}
        except Exception as e:  # never crash the worker loop
            log.exception("schedule %s failed to fire", sch["schedule_id"])
            self._set_outcome(sch["schedule_id"], None, f"ERROR: {e}"[:250])
            return {"schedule_id": sch["schedule_id"], "error": str(e)}

    @staticmethod
    def _set_outcome(schedule_id: str, run_id: Optional[str], outcome: str) -> None:
        with session_scope() as s:
            vals: dict[str, Any] = {"last_outcome": outcome}
            if run_id:
                vals["last_run_id"] = run_id
            s.execute(update(Schedule).where(Schedule.schedule_id == schedule_id).values(**vals))

    def maybe_tick(self) -> None:
        import time

        if self.s.scheduler_enabled and time.time() - self._last >= self.s.scheduler_tick_seconds:
            self._last = time.time()
            try:
                self.tick()
            except Exception as e:
                log.error("scheduler tick failed: %s", e)

    def loop(self) -> None:
        import time

        log.info("scheduler started (tick=%ss)", self.s.scheduler_tick_seconds)
        while True:
            self.tick()
            time.sleep(self.s.scheduler_tick_seconds)
