"""Offline-first field sync with a state-based CRDT.

Documents are last-writer-wins maps: every field carries a hybrid logical clock (HLC) stamp "<ms:13>:<counter:4>:<node>".
Merging keeps, per field, the value with the greatest stamp - commutative, associative and idempotent, so devices can sync
in any order, any number of times, after any period offline, and all converge.  Deletes are tombstones with their own stamp.

Agents' devices (PWA with IndexedDB, or a React Native app with SQLite / WatermelonDB) push their operations and pull
everything newer than their last server clock.  Completed documents are projected into the solution tables:
  listings  -> entity-resolution source records (source "field_agent")
  tickets   -> maintenance tickets
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any, Optional

from sqlalchemy import select

from ..db import SyncDevice, SyncDoc, session_scope, to_dict, utcnow
from ..services import audit, meter

HLC_RE = re.compile(r"^\d{13}:\d{4}:[A-Za-z0-9_\-]{1,40}$")
COLLECTIONS = {"listings", "inspections", "tickets", "photos_meta"}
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


def observe(remote: str):
    """Advance the server clock past a remote stamp (HLC receive rule)."""
    try:
        ms, ctr, _ = remote.split(":", 2)
        ms, ctr = int(ms), int(ctr)
    except ValueError:
        return
    with _lock:
        if ms > _last[0] or (ms == _last[0] and ctr > _last[1]):
            _last[0], _last[1] = ms, ctr


def merge_field(cur: Optional[dict[str, Any]], incoming: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """returns (winner, incoming_won)"""
    if cur is None or incoming["hlc"] > cur["hlc"]:
        return incoming, True
    return cur, False


def push(org_id: str, device_id: str, ops: list[dict[str, Any]], user_email: str = "") -> dict[str, Any]:
    applied = stale = rejected = 0
    max_seen = ""
    touched: set[tuple[str, str]] = set()
    now_ms = int(time.time() * 1000)
    with session_scope() as s:
        dev = s.execute(select(SyncDevice).where(SyncDevice.org_id == org_id, SyncDevice.device_id == device_id)).scalar_one_or_none()
        if dev is None:
            dev = SyncDevice(org_id=org_id, device_id=device_id, user_email=user_email, pushed_ops=0, conflicts_resolved=0)
            s.add(dev)
        for op in ops:
            coll, did, hlc = op.get("collection"), str(op.get("id") or ""), str(op.get("hlc") or "")
            if coll not in COLLECTIONS or not did or not HLC_RE.match(hlc) or int(hlc[:13]) > now_ms + 300_000:
                rejected += 1     # unknown collection, malformed stamp, or clock more than 5 min in the future
                continue
            observe(hlc)
            max_seen = max(max_seen, hlc)
            doc = s.execute(select(SyncDoc).where(SyncDoc.org_id == org_id, SyncDoc.collection == coll, SyncDoc.doc_id == did)).scalar_one_or_none()
            if doc is None:
                doc = SyncDoc(org_id=org_id, collection=coll, doc_id=did, fields={})
                s.add(doc)
            if op.get("delete"):
                if hlc > (doc.deleted_hlc or ""):
                    doc.deleted_hlc = hlc
                    applied += 1
                else:
                    stale += 1
            else:
                fields = dict(doc.fields or {})
                f = str(op.get("field") or "")
                if not f or f.startswith("_"):
                    rejected += 1
                    continue
                win, ok = merge_field(fields.get(f), {"v": op.get("value"), "hlc": hlc})
                if ok:
                    fields[f] = win
                    doc.fields = fields
                    applied += 1
                else:
                    stale += 1
            # server stamp makes the change visible to every other device's next pull
            doc.max_hlc = server_hlc()
            doc.updated_at = utcnow()
            touched.add((coll, did))
        dev.last_push_at, dev.pushed_ops, dev.conflicts_resolved = utcnow(), dev.pushed_ops + applied, dev.conflicts_resolved + stale
        meter(s, org_id, "sync_ops", applied)
    projected = _project(org_id, touched, user_email or device_id)
    return {"applied": applied, "superseded": stale, "rejected": rejected, "server_clock": server_hlc(), "projected": projected}


def pull(org_id: str, device_id: str, since: str = "", limit: int = 1000) -> dict[str, Any]:
    with session_scope() as s:
        q = select(SyncDoc).where(SyncDoc.org_id == org_id)
        if since:
            q = q.where(SyncDoc.max_hlc > since)
        docs = s.execute(q.order_by(SyncDoc.max_hlc).limit(limit)).scalars().all()
        dev = s.execute(select(SyncDevice).where(SyncDevice.org_id == org_id, SyncDevice.device_id == device_id)).scalar_one_or_none()
        if dev:
            dev.last_pull_at = utcnow()
        out = [{"collection": d.collection, "id": d.doc_id, "fields": d.fields, "deleted_hlc": d.deleted_hlc, "max_hlc": d.max_hlc} for d in docs]
    return {"docs": out, "server_clock": out[-1]["max_hlc"] if out else (since or server_hlc()), "more": len(out) == limit}


def materialize(doc: dict[str, Any]) -> Optional[dict[str, Any]]:
    fields = doc.get("fields") or {}
    if doc.get("deleted_hlc") and doc["deleted_hlc"] >= max((v["hlc"] for v in fields.values()), default=""):
        return None
    return {k: v["v"] for k, v in fields.items()}


def _project(org_id: str, touched: set[tuple[str, str]], actor: str) -> int:
    from . import entity, maintenance

    n = 0
    with session_scope() as s:
        docs = [(c, d, s.execute(select(SyncDoc).where(SyncDoc.org_id == org_id, SyncDoc.collection == c, SyncDoc.doc_id == d)).scalar_one())
                for c, d in touched if c in ("listings", "tickets")]
        snap = [(c, d, {"fields": x.fields, "deleted_hlc": x.deleted_hlc}) for c, d, x in docs]
    for coll, did, doc in snap:
        data = materialize(doc)
        if not data or not data.get("complete"):
            continue
        if coll == "listings":
            entity.ingest(org_id, "field_agent", [{**data, "external_id": did}], actor=actor)
            n += 1
        elif coll == "tickets" and not data.get("ticket_number"):
            t = maintenance.create(org_id, data.get("text", ""), "field_agent", data.get("reporter", ""), data.get("unit_code", ""), actor=actor)
            with session_scope() as s:
                d = s.execute(select(SyncDoc).where(SyncDoc.org_id == org_id, SyncDoc.collection == coll, SyncDoc.doc_id == did)).scalar_one()
                f = dict(d.fields)
                f["ticket_number"] = {"v": t["number"], "hlc": server_hlc()}
                d.fields, d.max_hlc = f, server_hlc()
            n += 1
    return n


def status(org_id: str) -> dict[str, Any]:
    from sqlalchemy import func

    with session_scope() as s:
        devs = s.execute(select(SyncDevice).where(SyncDevice.org_id == org_id).order_by(SyncDevice.last_push_at.desc().nullslast())).scalars().all()
        counts = dict(s.execute(select(SyncDoc.collection, func.count(SyncDoc.id)).where(SyncDoc.org_id == org_id).group_by(SyncDoc.collection)).all())
        recent = s.execute(select(SyncDoc).where(SyncDoc.org_id == org_id).order_by(SyncDoc.updated_at.desc()).limit(25)).scalars().all()
        return {"devices": [to_dict(d) for d in devs], "documents": counts,
                "recent": [{"collection": d.collection, "id": d.doc_id, "data": materialize({"fields": d.fields, "deleted_hlc": d.deleted_hlc}),
                            "updated_at": to_dict(d)["updated_at"]} for d in recent]}
