"""Data-access helpers used by the API, worker and engine."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional

from sqlalchemy import func, select, update

from ..config.loader import load_config, to_yaml
from ..config.models import ReconConfig
from .db import (AIReport, Alert, ConfigDraft, Recon, ReconVersion, Run, RunEvent, RunStage, new_id, session_scope,
                 to_dict, utcnow)


class NotFound(LookupError):
    pass


# ------------------------------------------------------------------ recons
def save_recon(cfg: ReconConfig, created_by: Optional[str] = None, comment: Optional[str] = None,
               source: str = "manual") -> dict[str, Any]:
    from .. import licensing

    with session_scope() as s:
        others = s.scalar(select(func.count()).select_from(Recon).where(Recon.active.is_(True), Recon.recon_id != cfg.recon_id))
        licensing.check_recon(cfg, active_after_save=(others or 0) + 1)
        rec = s.get(Recon, cfg.recon_id)
        if rec is None:
            rec = Recon(recon_id=cfg.recon_id, name=cfg.name, current_version=0)
            s.add(rec)
        rec.name, rec.description, rec.owner, rec.tags, rec.active = cfg.name, cfg.description, cfg.owner, cfg.tags, True
        rec.current_version = (rec.current_version or 0) + 1
        s.add(ReconVersion(recon_id=cfg.recon_id, version=rec.current_version,
                           config=cfg.model_dump(mode="json", by_alias=True), config_yaml=to_yaml(cfg),
                           comment=comment or cfg.version_comment, created_by=created_by, source=source))
        s.flush()
        return to_dict(rec)


def get_recon(recon_id: str) -> dict[str, Any]:
    with session_scope() as s:
        rec = s.get(Recon, recon_id)
        if rec is None:
            raise NotFound(f"recon '{recon_id}' not found")
        return to_dict(rec)


def list_recons(active_only: bool = False, tag: Optional[str] = None) -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(Recon).order_by(Recon.recon_id)
        if active_only:
            q = q.where(Recon.active.is_(True))
        rows = [to_dict(r) for r in s.scalars(q)]
    return [r for r in rows if not tag or tag in (r.get("tags") or [])]


def set_recon_active(recon_id: str, active: bool) -> None:
    with session_scope() as s:
        rec = s.get(Recon, recon_id)
        if rec is None:
            raise NotFound(recon_id)
        if active and not rec.active:
            from .. import licensing

            licensing.require_writable()
            n = s.scalar(select(func.count()).select_from(Recon).where(Recon.active.is_(True))) or 0
            licensing._over(licensing.current(), "active_recons", n + 1)
        rec.active = active


def get_config(recon_id: str, version: Optional[int] = None) -> tuple[ReconConfig, int]:
    with session_scope() as s:
        rec = s.get(Recon, recon_id)
        if rec is None:
            raise NotFound(f"recon '{recon_id}' not found")
        v = version or rec.current_version
        row = s.scalar(select(ReconVersion).where(ReconVersion.recon_id == recon_id, ReconVersion.version == v))
        if row is None:
            raise NotFound(f"recon '{recon_id}' version {v} not found")
        return load_config(row.config), v


def list_versions(recon_id: str) -> list[dict[str, Any]]:
    with session_scope() as s:
        rows = s.scalars(select(ReconVersion).where(ReconVersion.recon_id == recon_id).order_by(ReconVersion.version.desc()))
        return [{k: v for k, v in to_dict(r).items() if k != "config"} for r in rows]


# ------------------------------------------------------------------ runs
def create_run(recon_id: str, params: dict[str, Any], triggered_by: Optional[str] = None,
               version: Optional[int] = None, business_date: Optional[str] = None) -> dict[str, Any]:
    _, v = get_config(recon_id, version)
    run_id = f"{recon_id[:40]}-{datetime.utcnow():%Y%m%d%H%M%S}-{new_id()[:8]}"
    with session_scope() as s:
        run = Run(run_id=run_id, recon_id=recon_id, version=v, status="QUEUED", params=params or {},
                  triggered_by=triggered_by, business_date=business_date or (params or {}).get("business_date"))
        s.add(run)
        s.flush()
        return to_dict(run)


def get_run(run_id: str) -> dict[str, Any]:
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise NotFound(f"run '{run_id}' not found")
        return to_dict(run)


def list_runs(recon_id: Optional[str] = None, status: Optional[str] = None, limit: int = 50,
              offset: int = 0) -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(Run).order_by(Run.created_at.desc()).limit(limit).offset(offset)
        if recon_id:
            q = q.where(Run.recon_id == recon_id)
        if status:
            q = q.where(Run.status == status)
        return [to_dict(r) for r in s.scalars(q)]


def update_run(run_id: str, **fields: Any) -> None:
    with session_scope() as s:
        s.execute(update(Run).where(Run.run_id == run_id).values(**fields))


def request_resume(run_id: str, from_stage: Optional[str] = None) -> dict[str, Any]:
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise NotFound(run_id)
        if run.status not in ("FAILED", "CANCELLED", "COMPLETED"):
            raise ValueError(f"run is {run.status}; only FAILED/CANCELLED/COMPLETED runs can be resumed")
        if from_stage:
            stages = {st.name: st for st in s.scalars(select(RunStage).where(RunStage.run_id == run_id))}
            if from_stage not in stages:
                raise ValueError(f"unknown stage '{from_stage}' (have {sorted(stages)})")
            seq = stages[from_stage].seq
            for st in stages.values():
                if st.seq >= seq:
                    st.status = "PENDING"
        run.status, run.resume, run.resume_from_stage = "QUEUED", True, from_stage
        run.attempt += 1
        run.error = None
        s.flush()
        return to_dict(run)


def request_cancel(run_id: str) -> dict[str, Any]:
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise NotFound(run_id)
        if run.status == "QUEUED":
            run.status = "CANCELLED"
            run.ended_at = utcnow()
        elif run.status == "RUNNING":
            run.status = "CANCEL_REQUESTED"
        s.flush()
        return to_dict(run)


def claim_next_run(worker: str) -> Optional[str]:
    """Atomically move one QUEUED run to RUNNING for this worker (works on Postgres & SQLite)."""
    from .. import licensing

    with session_scope() as s:
        running = s.scalar(select(func.count()).select_from(Run).where(Run.status.in_(["RUNNING", "CANCEL_REQUESTED"]))) or 0
        if not licensing.run_slots_free(running):
            return None  # edition limit on runs at once: the run stays QUEUED until a slot frees
        candidates = s.scalars(select(Run.run_id).where(Run.status == "QUEUED").order_by(Run.created_at).limit(5)).all()
        for rid in candidates:
            res = s.execute(update(Run).where(Run.run_id == rid, Run.status == "QUEUED")
                            .values(status="RUNNING", worker=worker, heartbeat_at=utcnow()))
            if res.rowcount == 1:
                return rid
    return None


def heartbeat(run_id: str) -> Optional[str]:
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            return None
        run.heartbeat_at = utcnow()
        return run.status


def fail_stale_runs(stale_seconds: int) -> list[str]:
    cutoff = utcnow() - timedelta(seconds=stale_seconds)
    with session_scope() as s:
        rows = s.scalars(select(Run).where(Run.status.in_(["RUNNING", "CANCEL_REQUESTED"]), Run.heartbeat_at < cutoff)).all()
        for r in rows:
            r.status, r.error, r.ended_at = "FAILED", "orphaned: no heartbeat from executor (resumable)", utcnow()
        return [r.run_id for r in rows]


# ------------------------------------------------------------------ stages
def get_stages(run_id: str) -> list[dict[str, Any]]:
    with session_scope() as s:
        return [to_dict(x) for x in s.scalars(select(RunStage).where(RunStage.run_id == run_id).order_by(RunStage.seq))]


def ensure_stages(run_id: str, plan: list[tuple[str, str]]) -> dict[str, dict[str, Any]]:
    with session_scope() as s:
        existing = {x.name: x for x in s.scalars(select(RunStage).where(RunStage.run_id == run_id))}
        for seq, (name, kind) in enumerate(plan):
            if name in existing:
                existing[name].seq = seq
            else:
                st = RunStage(run_id=run_id, name=name, kind=kind, seq=seq, status="PENDING")
                s.add(st)
                existing[name] = st
        s.flush()
        return {k: to_dict(v) for k, v in existing.items()}


def update_stage(run_id: str, name: str, **fields: Any) -> None:
    with session_scope() as s:
        s.execute(update(RunStage).where(RunStage.run_id == run_id, RunStage.name == name).values(**fields))


# ------------------------------------------------------------------ events / alerts / ai
def add_event(evt: dict[str, Any]) -> None:
    with session_scope() as s:
        s.add(RunEvent(event_id=evt["event_id"], run_id=evt.get("run_id"), recon_id=evt["recon_id"],
                       event_type=evt["event_type"], stage=evt.get("stage"), payload=evt.get("payload") or {}))


def list_events(run_id: str, after_id: int = 0) -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(RunEvent).where(RunEvent.run_id == run_id, RunEvent.id > after_id).order_by(RunEvent.id)
        return [to_dict(e) for e in s.scalars(q)]


def add_alerts(alerts: list[dict[str, Any]]) -> None:
    with session_scope() as s:
        for a in alerts:
            s.add(Alert(**a))


def list_alerts(recon_id: Optional[str] = None, run_id: Optional[str] = None, unacked_only: bool = False,
                limit: int = 100) -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(Alert).order_by(Alert.created_at.desc()).limit(limit)
        if recon_id:
            q = q.where(Alert.recon_id == recon_id)
        if run_id:
            q = q.where(Alert.run_id == run_id)
        if unacked_only:
            q = q.where(Alert.acknowledged.is_(False))
        return [to_dict(a) for a in s.scalars(q)]


def ack_alert(alert_id: int) -> None:
    with session_scope() as s:
        a = s.get(Alert, alert_id)
        if a is None:
            raise NotFound(str(alert_id))
        a.acknowledged = True


def run_history(recon_id: str, limit: int = 30, before: Optional[datetime] = None) -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(Run).where(Run.recon_id == recon_id).order_by(Run.created_at.desc()).limit(limit)
        if before:
            q = q.where(Run.created_at < before)
        return [to_dict(r) for r in s.scalars(q)]


def run_status_counts() -> dict[str, int]:
    with session_scope() as s:
        return {k: v for k, v in s.execute(select(Run.status, func.count()).group_by(Run.status)).all()}


def save_ai_report(recon_id: str, run_id: Optional[str], kind: str, model: str, content: str,
                   data: Optional[dict] = None) -> dict[str, Any]:
    with session_scope() as s:
        r = AIReport(recon_id=recon_id, run_id=run_id, kind=kind, model=model, content=content, data=data)
        s.add(r)
        s.flush()
        return to_dict(r)


def latest_ai_report(run_id: Optional[str] = None, recon_id: Optional[str] = None, kind: str = "RUN_REPORT"):
    with session_scope() as s:
        q = select(AIReport).where(AIReport.kind == kind).order_by(AIReport.created_at.desc()).limit(1)
        if run_id:
            q = q.where(AIReport.run_id == run_id)
        if recon_id:
            q = q.where(AIReport.recon_id == recon_id)
        r = s.scalar(q)
        return to_dict(r) if r else None


def save_draft(**fields: Any) -> dict[str, Any]:
    with session_scope() as s:
        d = ConfigDraft(draft_id=fields.pop("draft_id", new_id("drf_")), **fields)
        s.add(d)
        s.flush()
        return to_dict(d)


def get_draft(draft_id: str, include_source: bool = False) -> dict[str, Any]:
    with session_scope() as s:
        d = s.get(ConfigDraft, draft_id)
        if d is None:
            raise NotFound(draft_id)
        out = to_dict(d)
        if not include_source:
            out["source_text"] = (out.get("source_text") or "")[:500]
        return out


def list_drafts(status: Optional[str] = None) -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(ConfigDraft).order_by(ConfigDraft.created_at.desc())
        if status:
            q = q.where(ConfigDraft.status == status)
        return [{k: v for k, v in to_dict(d).items() if k != "source_text"} for d in s.scalars(q)]


def update_draft(draft_id: str, **fields: Any) -> dict[str, Any]:
    with session_scope() as s:
        d = s.get(ConfigDraft, draft_id)
        if d is None:
            raise NotFound(draft_id)
        for k, v in fields.items():
            setattr(d, k, v)
        s.flush()
        return to_dict(d)
