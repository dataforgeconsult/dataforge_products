"""F1 Offline-first field pipeline.

Devices hold captures in IndexedDB (or WatermelonDB / SQLite in a native app) for days without signal. Each capture is a
last-writer-wins map whose fields carry hybrid logical clock stamps "<ms:13>:<counter:4>:<node>"; merging keeps the newest
stamp per field, so devices can sync in any order, any number of times, and converge. A capture is projected into the
`captures` table once the agent submits it, then checked for signs of falsification:

  impossible_travel   faster than max_speed_kmh from the same agent's previous capture
  away_from_outlet    further than 4x retailer_radius_m from the outlet's known location
  off_territory       outside the agent's region
  copied_location     identical coordinates already used for a different outlet
  reused_photo        a photo fingerprint already attached to another outlet's capture
  rapid_sequence      two different outlets less than 90 seconds apart
  late_sync           captured more than `offline_days` before it reached the server
  weak_gps            no fix, or accuracy worse than 150 m
  outside_hours       outside the working hours set for the organisation
  order_outlier       order value over 5x the agent's median

Weights add up to a 0-100 risk; 40 or more marks the capture "flagged" for a supervisor.
"""
from __future__ import annotations

import re
import statistics
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import func, select

from ..db import Agent, Capture, Product, Region, Retailer, SyncDevice, SyncDoc, session_scope, to_dict, utcnow, aware
from ..services import audit, meter
from ..settings import get_settings
from .common import haversine_km, mask_phone, org_settings, parse_dt

HLC_RE = re.compile(r"^\d{13}:\d{4}:[A-Za-z0-9_\-]{1,40}$")
COLLECTIONS = {"captures"}
FIELDS = {"kind", "retailer_name", "retailer_phone", "retailer_type", "lat", "lon", "accuracy_m", "captured_at", "lines", "photo_hash",
          "note", "submitted", "scans"}
WEIGHTS = {"impossible_travel": 45, "away_from_outlet": 35, "off_territory": 25, "copied_location": 30, "reused_photo": 40,
           "rapid_sequence": 20, "late_sync": 20, "weak_gps": 15, "outside_hours": 10, "order_outlier": 15}
FLAG_AT = 40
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


def agent_for(org_id: str, email: str) -> Optional[dict[str, Any]]:
    with session_scope() as s:
        a = s.execute(select(Agent).where(Agent.org_id == org_id, Agent.email == email.lower(), Agent.active.is_(True))).scalar_one_or_none()
        return to_dict(a) if a else None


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
                doc = SyncDoc(org_id=org_id, collection=coll, doc_id=did, owner=agent_id, fields={})
                s.add(doc)
            elif doc.owner != agent_id:
                rejected += 1      # one agent can never overwrite another agent's capture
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
        status = {c.client_id: {"status": c.status, "risk": c.risk, "retailer_id": c.retailer_id} for c in s.execute(
            select(Capture).where(Capture.org_id == org_id, Capture.client_id.in_([d["id"] for d in out]))).scalars()} if out else {}
    return {"docs": out, "status": status, "server_clock": out[-1]["max_hlc"] if out else (since or server_hlc()), "more": len(out) == limit}


def _materialize(doc: SyncDoc) -> Optional[dict[str, Any]]:
    fields = doc.fields or {}
    if doc.deleted_hlc and doc.deleted_hlc >= max((v["hlc"] for v in fields.values()), default=""):
        return None
    return {k: v["v"] for k, v in fields.items()}


def _num(v: Any) -> Optional[float]:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def project(org_id: str, doc_ids: set[str], device_id: str = "") -> int:
    """Turn submitted sync documents into captures (idempotent on the document id) and score them."""
    from . import retailers

    n = 0
    with session_scope() as s:
        prices = {p.sku: p.price_minor for p in s.execute(select(Product).where(Product.org_id == org_id)).scalars()}
        for did in doc_ids:
            doc = s.execute(select(SyncDoc).where(SyncDoc.org_id == org_id, SyncDoc.collection == "captures", SyncDoc.doc_id == did)).scalar_one_or_none()
            data = _materialize(doc) if doc else None
            cap = s.execute(select(Capture).where(Capture.org_id == org_id, Capture.client_id == did)).scalar_one_or_none()
            if data is None:
                if cap:
                    cap.status = "rejected"
                    cap.note = (cap.note + " [withdrawn on device]").strip()
                continue
            if not data.get("submitted"):
                continue
            lines = []
            for ln in (data.get("lines") or [])[:100]:
                if isinstance(ln, dict) and ln.get("sku") and (_num(ln.get("qty")) or 0) > 0:
                    price = int(_num(ln.get("price_minor")) or prices.get(ln["sku"], 0))
                    lines.append({"sku": str(ln["sku"])[:60], "qty": _num(ln["qty"]), "price_minor": price})
            values = dict(kind=str(data.get("kind") or "order")[:20], retailer_name=str(data.get("retailer_name") or "")[:200],
                          retailer_phone=str(data.get("retailer_phone") or "")[:40], lat=_num(data.get("lat")), lon=_num(data.get("lon")),
                          accuracy_m=_num(data.get("accuracy_m")), captured_at=parse_dt(data.get("captured_at")) or utcnow(), lines=lines,
                          total_minor=int(sum(l["qty"] * l["price_minor"] for l in lines)), photo_hash=str(data.get("photo_hash") or "")[:64],
                          note=str(data.get("note") or "")[:2000])
            if cap is None:
                cap = Capture(org_id=org_id, client_id=did, agent_id=doc.owner, device_id=device_id, **values)
                s.add(cap)
            else:
                for k, v in values.items():
                    setattr(cap, k, v)
            s.flush()
            n += 1
            rid = retailers.attach_capture(s, org_id, cap, str(data.get("retailer_type") or ""))
            cap.retailer_id = rid
            _score(s, org_id, cap)
            scans = data.get("scans") or []
            if scans:
                from . import counterfeit

                for code in scans[:50]:
                    counterfeit.record_scan(org_id, str(code), source="agent", agent_id=cap.agent_id, lat=cap.lat, lon=cap.lon,
                                            place=cap.retailer_name, scanned_at=cap.captured_at, session=s)
    return n


def _score(s, org_id: str, cap: Capture):
    cfg = org_settings(org_id)
    flags: list[dict[str, Any]] = []
    at = aware(cap.captured_at)

    def add(code: str, detail: str):
        flags.append({"code": code, "detail": detail, "weight": WEIGHTS[code]})

    if cap.lat is None or cap.lon is None:
        add("weak_gps", "No GPS fix recorded")
    elif (cap.accuracy_m or 0) > 150:
        add("weak_gps", f"GPS accuracy {cap.accuracy_m:.0f} m")
    received = aware(cap.received_at) or utcnow()
    if at and received - at > timedelta(days=get_settings().offline_days):
        add("late_sync", f"Captured {(received - at).days} days before it synced")
    lo, hi = (cfg.get("working_hours") or [6, 21])[:2]
    local_hour = (at + timedelta(hours=1)).hour if at else 12            # West Africa Time; per-org timezones are a settings option
    if not (lo <= local_hour < hi):
        add("outside_hours", f"Recorded at {local_hour:02d}:00 local time")

    agent = s.get(Agent, cap.agent_id)
    prev = s.execute(select(Capture).where(Capture.org_id == org_id, Capture.agent_id == cap.agent_id, Capture.id != cap.id,
                                           Capture.captured_at < cap.captured_at, Capture.status != "rejected")
                     .order_by(Capture.captured_at.desc()).limit(1)).scalar_one_or_none()
    if prev and cap.lat is not None and prev.lat is not None:
        km = haversine_km(prev.lat, prev.lon, cap.lat, cap.lon)
        hours = max((at - aware(prev.captured_at)).total_seconds() / 3600, 1 / 3600)
        if km > 1 and km / hours > cfg["max_speed_kmh"]:
            add("impossible_travel", f"{km:.1f} km from the previous visit in {hours * 60:.0f} min ({km / hours:.0f} km/h)")
        if hours * 3600 < 90 and (prev.retailer_id != cap.retailer_id or prev.retailer_name != cap.retailer_name):
            add("rapid_sequence", f"{hours * 3600:.0f} s after a capture at {prev.retailer_name or 'another outlet'}")
    if agent and agent.region_id and cap.lat is not None:
        reg = s.get(Region, agent.region_id)
        if reg and reg.lat is not None:
            d = haversine_km(reg.lat, reg.lon, cap.lat, cap.lon)
            if d > reg.radius_km:
                add("off_territory", f"{d:.0f} km from the centre of {reg.name} (territory radius {reg.radius_km:.0f} km)")
    if cap.retailer_id and cap.lat is not None:
        r = s.get(Retailer, cap.retailer_id)
        if r and r.lat is not None and r.sources >= 2:
            m = haversine_km(r.lat, r.lon, cap.lat, cap.lon) * 1000
            if m > 4 * cfg["retailer_radius_m"]:
                add("away_from_outlet", f"{m / 1000:.1f} km from {r.name}'s known location")
    def other_outlet(c: Capture) -> bool:
        if c.retailer_id and cap.retailer_id:
            return c.retailer_id != cap.retailer_id
        return (c.retailer_name or "").strip().lower() != (cap.retailer_name or "").strip().lower()

    if cap.lat is not None and cap.lon is not None:
        eps = 5e-7                                        # ~5 cm: only a copied coordinate lands this close
        same = [c for c in s.execute(select(Capture).where(Capture.org_id == org_id, Capture.id != cap.id, Capture.lat.between(cap.lat - eps, cap.lat + eps),
                                                           Capture.lon.between(cap.lon - eps, cap.lon + eps)).limit(20)).scalars() if other_outlet(c)]
        if same:
            add("copied_location", f"Exact coordinates already used for {same[0].retailer_name}")
    if cap.photo_hash:
        dup = [c for c in s.execute(select(Capture).where(Capture.org_id == org_id, Capture.id != cap.id, Capture.photo_hash == cap.photo_hash).limit(20)).scalars()
               if other_outlet(c)]
        if dup:
            add("reused_photo", f"Same photo as a capture at {dup[0].retailer_name}")
    if cap.total_minor:
        hist = [t for (t,) in s.execute(select(Capture.total_minor).where(Capture.org_id == org_id, Capture.agent_id == cap.agent_id,
                                                                          Capture.id != cap.id, Capture.total_minor > 0).limit(200))]
        if len(hist) >= 8 and cap.total_minor > 5 * statistics.median(hist):
            add("order_outlier", f"Order is {cap.total_minor / statistics.median(hist):.1f}x this agent's median")
    cap.flags = flags
    cap.risk = float(min(100, sum(f["weight"] for f in flags)))
    if cap.status in ("ok", "flagged"):
        cap.status = "flagged" if cap.risk >= FLAG_AT else "ok"
    if agent and cap.lat is not None and (agent.last_seen_at is None or aware(cap.captured_at) >= (aware(agent.last_seen_at) - timedelta(days=30))):
        agent.last_lat, agent.last_lon = cap.lat, cap.lon


def rescore(org_id: str) -> int:
    with session_scope() as s:
        caps = s.execute(select(Capture).where(Capture.org_id == org_id, Capture.status.in_(["ok", "flagged"])).order_by(Capture.captured_at)).scalars().all()
        for c in caps:
            _score(s, org_id, c)
        return len(caps)


def review(org_id: str, cid: str, status: str, note: str, actor: str) -> dict[str, Any]:
    if status not in ("cleared", "rejected", "flagged"):
        raise ValueError("status must be cleared, rejected or flagged")
    with session_scope() as s:
        c = s.get(Capture, cid)
        if not c or c.org_id != org_id:
            raise KeyError(cid)
        c.status, c.reviewed_by = status, actor
        if note:
            c.note = (c.note + "\n" if c.note else "") + f"[review] {note}"
        audit(s, org_id, actor, f"capture.{status}", c.client_id, {"risk": c.risk})
        return to_dict(c)


# ------------------------------------------------------------------ dashboards
def overview(org_id: str) -> dict[str, Any]:
    now = utcnow()
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    with session_scope() as s:
        agents = s.execute(select(Agent).where(Agent.org_id == org_id)).scalars().all()
        regions = {r.id: r.name for r in s.execute(select(Region).where(Region.org_id == org_id)).scalars()}
        caps = s.execute(select(Capture).where(Capture.org_id == org_id, Capture.captured_at >= now - timedelta(days=14))).scalars().all()
        drafts = s.scalar(select(func.count()).select_from(SyncDoc).where(SyncDoc.org_id == org_id)) or 0
        devices = s.execute(select(SyncDevice).where(SyncDevice.org_id == org_id)).scalars().all()
        open_flags = s.scalar(select(func.count()).select_from(Capture).where(Capture.org_id == org_id, Capture.status == "flagged")) or 0
    by_agent_region = {a.id: regions.get(a.region_id, "Unassigned") for a in agents}
    week = [c for c in caps if aware(c.captured_at) >= now - timedelta(days=7)]
    days = [(now - timedelta(days=i)).date().isoformat() for i in range(6, -1, -1)]
    coverage: dict[str, dict[str, int]] = {}
    for c in week:
        reg = by_agent_region.get(c.agent_id, "Unassigned")
        coverage.setdefault(reg, {d: 0 for d in days})
        d = aware(c.captured_at).date().isoformat()
        if d in coverage[reg]:
            coverage[reg][d] += 1
    projected = len({c.client_id for c in caps})
    silent = [d for d in devices if d.last_push_at and now - aware(d.last_push_at) > timedelta(hours=24)]
    codes: dict[str, int] = {}
    for c in week:
        for f in c.flags or []:
            codes[f["code"]] = codes.get(f["code"], 0) + 1
    return {
        "agents_active": len({c.agent_id for c in week}), "agents_total": sum(1 for a in agents if a.active),
        "synced_today": sum(1 for c in caps if aware(c.received_at) >= day0), "captured_today": sum(1 for c in caps if aware(c.captured_at) >= day0),
        "awaiting": max(0, drafts - projected) if drafts else 0, "devices_silent_24h": len(silent), "open_flags": open_flags,
        "flag_rate_7d": round(sum(1 for c in week if c.risk >= FLAG_AT) / len(week), 3) if week else None,
        "order_value_7d": sum(c.total_minor for c in week), "flag_codes": sorted(codes.items(), key=lambda x: -x[1]),
        "coverage": [{"region": r, "days": [{"day": d, "n": n} for d, n in v.items()]} for r, v in sorted(coverage.items())],
    }


def feed(org_id: str, status: str = "", agent_id: str = "", limit: int = 200) -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(Capture).where(Capture.org_id == org_id)
        if status:
            q = q.where(Capture.status == status)
        if agent_id:
            q = q.where(Capture.agent_id == agent_id)
        rows = s.execute(q.order_by(Capture.received_at.desc()).limit(limit)).scalars().all()
        names = {a.id: a.name for a in s.execute(select(Agent).where(Agent.org_id == org_id)).scalars()}
        codes = {r.id: r.code for r in s.execute(select(Retailer).where(Retailer.org_id == org_id, Retailer.id.in_([c.retailer_id for c in rows if c.retailer_id]))).scalars()} if rows else {}
        return [{**to_dict(c), "retailer_phone": mask_phone(c.retailer_phone), "agent": names.get(c.agent_id, ""), "retailer_code": codes.get(c.retailer_id or "", "")} for c in rows]


def agents(org_id: str) -> list[dict[str, Any]]:
    now = utcnow()
    with session_scope() as s:
        rows = s.execute(select(Agent).where(Agent.org_id == org_id).order_by(Agent.name)).scalars().all()
        regions = {r.id: r.name for r in s.execute(select(Region).where(Region.org_id == org_id)).scalars()}
        caps = s.execute(select(Capture.agent_id, Capture.risk, Capture.total_minor, Capture.captured_at)
                         .where(Capture.org_id == org_id, Capture.captured_at >= now - timedelta(days=30))).all()
        devs = {d.agent_id: d for d in s.execute(select(SyncDevice).where(SyncDevice.org_id == org_id)).scalars()}
    out = []
    for a in rows:
        mine = [c for c in caps if c.agent_id == a.id]
        d = devs.get(a.id)
        out.append({**to_dict(a), "region": regions.get(a.region_id, ""), "captures_30d": len(mine),
                    "flagged_30d": sum(1 for c in mine if c.risk >= FLAG_AT), "value_30d": sum(c.total_minor for c in mine),
                    "flag_rate": round(sum(1 for c in mine if c.risk >= FLAG_AT) / len(mine), 3) if mine else None,
                    "last_sync": to_dict(d)["last_push_at"] if d else None, "conflicts_resolved": d.conflicts_resolved if d else 0})
    return out
