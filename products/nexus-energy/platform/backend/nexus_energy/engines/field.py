"""Offline-first inspection app sync.

Inspectors work where there is no signal. Each assignment is a last-writer-wins document whose fields carry hybrid logical
clock stamps "<ms:13>:<counter:4>:<node>"; merging keeps the newest stamp per field, so a phone can sync in any order, any
number of times, and converge. The server writes the assignment fields (meter, customer, reason); the phone writes the
result fields. When the inspector submits, the result is applied to the inspection (see revenue.apply_result).
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any, Optional

from sqlalchemy import select

from ..db import Agent, Inspection, SyncDevice, SyncDoc, session_scope, to_dict, utcnow
from ..services import meter
from ..settings import get_settings

HLC_RE = re.compile(r"^\d{13}:\d{4}:[A-Za-z0-9_\-]{1,40}$")
COLLECTIONS = {"inspections"}
FIELDS = {"result", "findings", "recovered_minor", "lat", "lon", "accuracy_m", "photo_hash", "done_at", "submitted", "note"}   # what a phone may write
_lock = threading.Lock()
_last = [0, 0]


def server_hlc(node: str = "server") -> str:
    with _lock:
        ms = int(time.time() * 1000)
        if ms > _last[0]:
            _last[0], _last[1] = ms, 0
        else:
            _last[1] += 1
        return f"{_last[0]:013d}:{_last[1]:04d}:{node}"


def _observe(remote: str):
    try:
        ms, ctr, _ = remote.split(":", 2)
        ms, ctr = int(ms), int(ctr)
    except ValueError:
        return
    with _lock:
        if ms > _last[0] or (ms == _last[0] and ctr > _last[1]):
            _last[0], _last[1] = ms, ctr


# ------------------------------------------------------------------ sync
def push(org_id: str, agent_id: str, device_id: str, ops: list[dict[str, Any]], user_email: str = "") -> dict[str, Any]:
    """Apply a batch of operations. Two pushes from one phone can race (reconnect + a tap on Send); if the second loses a
    uniqueness race it is simply retried, which is safe because applying the same operation twice changes nothing."""
    from sqlalchemy.exc import IntegrityError

    for attempt in range(3):
        try:
            return _push(org_id, agent_id, device_id, ops, user_email)
        except IntegrityError:
            if attempt == 2:
                raise
            time.sleep(0.05 * (attempt + 1))
    raise RuntimeError("unreachable")


def _push(org_id: str, agent_id: str, device_id: str, ops: list[dict[str, Any]], user_email: str = "") -> dict[str, Any]:
    applied = stale = rejected = 0
    touched: set[str] = set()
    now_ms = int(time.time() * 1000)
    skew_ms = get_settings().max_future_skew_minutes * 60_000
    with session_scope() as s:
        dev = s.execute(select(SyncDevice).where(SyncDevice.org_id == org_id, SyncDevice.device_id == device_id)).scalar_one_or_none()
        if dev is None:
            dev = SyncDevice(org_id=org_id, device_id=device_id, agent_id=agent_id, user_email=user_email, pushed_ops=0, conflicts_resolved=0)
            s.add(dev)
        for op in ops[:5000]:
            coll, did, hlc, f = op.get("collection"), str(op.get("id") or "")[:80], str(op.get("hlc") or ""), str(op.get("field") or "")
            if coll not in COLLECTIONS or not did or not HLC_RE.match(hlc) or int(hlc[:13]) > now_ms + skew_ms or (f and f not in FIELDS):
                rejected += 1      # unknown collection or field, malformed stamp, or a device clock set in the future
                continue
            _observe(hlc)
            doc = s.execute(select(SyncDoc).where(SyncDoc.org_id == org_id, SyncDoc.collection == coll, SyncDoc.doc_id == did)).scalar_one_or_none()
            if doc is None:
                rejected += 1      # jobs are created by the office; a phone cannot invent one
                continue
            elif doc.owner != agent_id:
                rejected += 1      # an inspector can only write to jobs assigned to them
                continue
            if op.get("delete"):
                if hlc > (doc.deleted_hlc or ""):
                    doc.deleted_hlc, applied = hlc, applied + 1
                else:
                    stale += 1
            else:
                if not f:
                    rejected += 1
                    continue
                fields = dict(doc.fields or {})
                cur = fields.get(f)
                if cur is None or hlc > cur["hlc"]:
                    fields[f] = {"v": op.get("value"), "hlc": hlc}
                    doc.fields = fields
                    applied += 1
                else:
                    stale += 1
            doc.max_hlc = server_hlc()
            doc.updated_at = utcnow()
            touched.add(did)
        dev.agent_id = agent_id
        dev.last_push_at, dev.pushed_ops, dev.conflicts_resolved = utcnow(), dev.pushed_ops + applied, dev.conflicts_resolved + stale
        a = s.get(Agent, agent_id)
        if a:
            a.last_seen_at = utcnow()
        meter(s, org_id, "sync_ops", applied)
    projected = project(org_id, touched, device_id)
    return {"applied": applied, "superseded": stale, "rejected": rejected, "server_clock": server_hlc(), "projected": projected}


def pull(org_id: str, agent_id: str, device_id: str, since: str = "", limit: int = 1000) -> dict[str, Any]:
    with session_scope() as s:
        q = select(SyncDoc).where(SyncDoc.org_id == org_id, SyncDoc.owner == agent_id)
        if since:
            q = q.where(SyncDoc.max_hlc > since)
        docs = s.execute(q.order_by(SyncDoc.max_hlc).limit(limit)).scalars().all()
        dev = s.execute(select(SyncDevice).where(SyncDevice.org_id == org_id, SyncDevice.device_id == device_id)).scalar_one_or_none()
        if dev:
            dev.last_pull_at = utcnow()
        out = [{"collection": d.collection, "id": d.doc_id, "fields": d.fields, "deleted_hlc": d.deleted_hlc, "max_hlc": d.max_hlc} for d in docs]
        status = {i.code: {"status": i.status, "result": i.result} for i in s.execute(
            select(Inspection).where(Inspection.org_id == org_id, Inspection.code.in_([d["id"] for d in out]))).scalars()} if out else {}
    return {"docs": out, "status": status, "server_clock": out[-1]["max_hlc"] if out else (since or server_hlc()), "more": len(out) == limit}


def _materialize(doc: SyncDoc) -> Optional[dict[str, Any]]:
    fields = doc.fields or {}
    if doc.deleted_hlc and doc.deleted_hlc >= max((v["hlc"] for v in fields.values()), default=""):
        return None
    return {k: v["v"] for k, v in fields.items()}


def project(org_id: str, doc_ids: set[str], device_id: str = "") -> int:
    from . import revenue

    n = 0
    with session_scope() as s:
        for did in doc_ids:
            doc = s.execute(select(SyncDoc).where(SyncDoc.org_id == org_id, SyncDoc.collection == "inspections", SyncDoc.doc_id == did)).scalar_one_or_none()
            data = _materialize(doc) if doc else None
            if data and revenue.apply_result(s, org_id, did, data, doc.owner):
                n += 1
    return n


def agent_for(org_id: str, email: str) -> Optional[dict[str, Any]]:
    with session_scope() as s:
        a = s.execute(select(Agent).where(Agent.org_id == org_id, Agent.email == email.lower(), Agent.active.is_(True))).scalar_one_or_none()
        return to_dict(a) if a else None


def agents(org_id: str) -> list[dict[str, Any]]:
    from sqlalchemy import func

    with session_scope() as s:
        rows = s.execute(select(Agent).where(Agent.org_id == org_id).order_by(Agent.name)).scalars().all()
        devs = {d.agent_id: d for d in s.execute(select(SyncDevice).where(SyncDevice.org_id == org_id)).scalars()}
        out = []
        for a in rows:
            done = s.execute(select(Inspection).where(Inspection.org_id == org_id, Inspection.agent_id == a.id, Inspection.status == "done")).scalars().all()
            open_n = s.scalar(select(func.count()).select_from(Inspection).where(Inspection.org_id == org_id, Inspection.agent_id == a.id, Inspection.status == "assigned")) or 0
            visited = [i for i in done if i.result != "no_access"]
            d = devs.get(a.id)
            out.append({**to_dict(a), "assigned": open_n, "done": len(done), "hit_rate": round(sum(1 for i in visited if i.result in ("theft_confirmed", "faulty_meter")) / len(visited), 3) if visited else None,
                        "recovered_minor": sum(i.recovered_minor for i in done), "last_sync": to_dict(d)["last_push_at"] if d else None,
                        "conflicts_resolved": d.conflicts_resolved if d else 0})
        return out
