"""Machine and public endpoints that don't use a staff session:
  POST /api/hooks/money/{slug}/{provider}   Paga / OPay / bank webhooks, HMAC-SHA512 signed with the org's secret
  POST /api/edge/{slug}/observations        shelf counts from in-store edge cameras (X-Device-Code + X-Device-Key)
  GET  /api/public/{slug}/verify?code=      a shopper checks a pack's batch code (rate-limited per IP)
"""
from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..db import Org, Product, session_scope
from ..deps import client_ip
from ..engines import cash, counterfeit, stockout
from ..plans import flag
from ..security import limiter
from ..services import meter
from ..settings import get_settings

router = APIRouter(tags=["inbound"])


def _org(slug: str, mid: str) -> dict[str, Any]:
    with session_scope() as s:
        o = s.execute(select(Org).where(Org.slug == slug)).scalar_one_or_none()
        if not o or o.status in ("cancelled", "suspended") or mid not in (o.modules or []):
            raise HTTPException(404, "Not found")
        return {"id": o.id, "plan": o.plan, "name": o.name}


@router.post("/api/hooks/money/{slug}/{provider}")
async def money_hook(slug: str, provider: str, request: Request):
    if provider not in ("paga", "opay", "bank"):
        raise HTTPException(404, "Unknown provider")
    o = _org(slug, "cash")
    if not flag(o["plan"], "mobile_money"):
        raise HTTPException(403, "Mobile money integrations are part of National and Global")
    raw = await request.body()
    if len(raw) > 256 * 1024:
        raise HTTPException(413, "Payload too large")
    sig = request.headers.get("x-signature") or request.headers.get("x-paga-signature") or request.headers.get("signature") or ""
    if not cash.verify_signature(o["id"], provider, raw, sig):
        raise HTTPException(401, "Bad signature")
    try:
        payload = json.loads(raw)
        events = payload if isinstance(payload, list) else [payload]
        out = [cash.ingest_event(o["id"], provider, e) for e in events[:500]]
    except (ValueError, json.JSONDecodeError) as e:
        raise HTTPException(422, f"Could not read the event: {e}")
    with session_scope() as s:
        meter(s, o["id"], "money_events", len(out))
    return {"received": len(out), "duplicates": sum(1 for x in out if x.get("duplicate"))}


class ObsIn(BaseModel):
    observations: list[dict[str, Any]] = Field(default_factory=list, max_length=2000)


@router.post("/api/edge/{slug}/observations")
def edge_observations(slug: str, body: ObsIn, request: Request):
    o = _org(slug, "stockout")
    dev = stockout.device_auth(o["id"], request.headers.get("x-device-code", ""), request.headers.get("x-device-key", ""))
    if not dev:
        raise HTTPException(401, "Unknown device or key")
    n = stockout.observe(o["id"], dev["store_id"], body.observations, "edge_cam")
    with session_scope() as s:
        meter(s, o["id"], "shelf_counts", n)
    return {"accepted": n}


@router.get("/api/public/{slug}/verify")
def public_verify(slug: str, code: str, request: Request, lat: Optional[float] = None, lon: Optional[float] = None, place: str = ""):
    if not limiter.hit("verify:" + client_ip(request), get_settings().public_rate_per_minute, 60):
        raise HTTPException(429, "Too many checks. Try again in a minute.")
    o = _org(slug, "counterfeit")
    code = code.strip().upper()[:60]
    if not code:
        raise HTTPException(422, "Enter the code printed on the pack")
    res = counterfeit.record_scan(o["id"], code, source="consumer", lat=lat, lon=lon, place=place[:160])   # no IP or device identifiers are stored for shoppers
    v = res["verdict"]
    info = counterfeit.verify_code(o["id"], code)
    name = ""
    if info.get("sku"):
        with session_scope() as s:
            p = s.execute(select(Product).where(Product.org_id == o["id"], Product.sku == info["sku"])).scalar_one_or_none()
            name = p.name if p else ""
    messages = {"genuine": "This code was issued by the manufacturer.", "expired": "This code is genuine but the product is past its expiry date.",
                "unknown": "This code was never issued. The product may be counterfeit.", "conflict": "This code has just been checked far from here. The product may be a copy.",
                "diverted": "This code was issued for another market.", "over_scanned": "This code has been checked more times than packs were made.",
                "tampered": "We can't confirm this code right now."}
    return {"brand": o["name"], "code": code, "verdict": v, "message": messages.get(v, ""), "product": name,
            "expires_at": info.get("expires_at"), "reported": res.get("alert_id") is not None}
