"""Machine endpoints that don't use a staff session.

  POST /api/ingest/{workspace}/{stream}     data from field devices. Headers X-Device-Code and X-Device-Key (issued under
                                            Settings > Devices; only its SHA-256 is stored). Body: {"rows": [...]}.
                                            Streams and the device kinds allowed to send them:
                                              readings  scada          sensor readings for Optimus-PROD
                                              flow      flow, scada    station pressure and flow for Sentinel-PIPE
                                              das       das            acoustic events for Sentinel-PIPE
                                              gps       tracker        tanker pings for Fuel-Chain
                                              meter     meter_headend  interval reads for Revenue-Shield
                                              tamper    meter_headend  tamper events for Revenue-Shield
  GET  /api/public/{workspace}/ledger       the Fuel-Chain ledger's public key and chain check, so a carrier or auditor holding an
                                            export can confirm it against the live chain (rate-limited per IP)
"""
from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..db import Device, Org, session_scope, utcnow
from ..deps import client_ip
from ..engines import fuelchain, optimus, revenue, sentinel
from ..security import limiter, sha256
from ..services import meter
from ..settings import get_settings

router = APIRouter(tags=["inbound"])

STREAMS = {
    "readings": ("optimus", {"scada"}, optimus.ingest, "readings"),
    "flow": ("sentinel", {"flow", "scada"}, sentinel.ingest_flow, "flow_readings"),
    "das": ("sentinel", {"das"}, sentinel.ingest_das, "das_events"),
    "gps": ("fuelchain", {"tracker"}, fuelchain.ingest_pings, "gps_pings"),
    "meter": ("revenue", {"meter_headend"}, revenue.ingest_intervals, "meter_reads"),
    "tamper": ("revenue", {"meter_headend"}, revenue.ingest_tamper, "tamper_events"),
}


def _org(slug: str, mid: str) -> dict[str, Any]:
    with session_scope() as s:
        o = s.execute(select(Org).where(Org.slug == slug)).scalar_one_or_none()
        if not o or o.status in ("cancelled", "suspended") or mid not in (o.modules or []):
            raise HTTPException(404, "Not found")
        return {"id": o.id, "plan": o.plan, "name": o.name}


class IngestIn(BaseModel):
    rows: list[dict[str, Any]] = Field(default_factory=list)


@router.post("/api/ingest/{slug}/{stream}")
def ingest(slug: str, stream: str, body: IngestIn, request: Request):
    if stream not in STREAMS:
        raise HTTPException(404, "Unknown stream")
    mid, kinds, fn, metric = STREAMS[stream]
    code, key = request.headers.get("x-device-code", "")[:60], request.headers.get("x-device-key", "")
    if not code or not key:
        raise HTTPException(401, "X-Device-Code and X-Device-Key are required")
    if not limiter.hit(f"ingest:{slug}:{code}", 600, 60):
        raise HTTPException(429, "Too many requests from this device; batch readings into fewer calls")
    if len(body.rows) > get_settings().ingest_max_batch:
        raise HTTPException(413, f"At most {get_settings().ingest_max_batch} rows per request")
    o = _org(slug, mid)
    with session_scope() as s:
        d = s.execute(select(Device).where(Device.org_id == o["id"], Device.code == code)).scalar_one_or_none()
        if not d or not d.key_hash or not hmac.compare_digest(d.key_hash, sha256(key)):
            raise HTTPException(401, "Unknown device or key")
        if d.kind not in kinds:
            raise HTTPException(403, f"A {d.kind} device can't send {stream} data")
        d.last_seen_at = utcnow()
        d.messages += 1
    res = fn(o["id"], body.rows)
    with session_scope() as s:
        meter(s, o["id"], metric, res.get("accepted", 0))
    return res


@router.get("/api/public/{slug}/ledger")
def public_ledger(slug: str, request: Request):
    if not limiter.hit("ledger:" + client_ip(request), get_settings().public_rate_per_minute, 60):
        raise HTTPException(429, "Too many requests. Try again in a minute.")
    o = _org(slug, "fuelchain")
    v = fuelchain.verify(o["id"])
    return {"organisation": o["name"], **{k: v.get(k) for k in ("valid", "entries", "head", "broken_at", "public_key")}}
