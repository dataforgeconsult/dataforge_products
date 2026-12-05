"""Unauthenticated endpoints: catalog/pricing, health, metrics, published price indices, and verified inbound webhooks."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select, text

from .. import billing
from ..db import Job, Org, Ticket, engine, session_scope
from ..engines import maintenance, priceindex
from ..plans import public_catalog
from ..settings import get_settings

router = APIRouter(tags=["public"])


@router.get("/api/public/catalog")
def catalog(currency: str = ""):
    st = get_settings()
    return {**public_catalog(currency or None), "product": st.product_name, "company": st.company_name, "support_email": st.support_email,
            "trial_days": st.trial_days, "billing_provider": st.billing_provider}


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/ready")
def ready():
    try:
        with engine().connect() as c:
            c.execute(text("select 1"))
    except Exception as e:
        raise HTTPException(503, f"database unavailable: {e}")
    return {"status": "ready"}


@router.get("/metrics", response_class=PlainTextResponse)
def metrics():
    lines = []
    with session_scope() as s:
        for plan, status, n in s.execute(select(Org.plan, Org.status, func.count(Org.id)).group_by(Org.plan, Org.status)).all():
            lines.append(f'dfre_orgs{{plan="{plan}",status="{status}"}} {n}')
        for kind, status, n in s.execute(select(Job.kind, Job.status, func.count(Job.id)).group_by(Job.kind, Job.status)).all():
            lines.append(f'dfre_jobs{{kind="{kind}",status="{status}"}} {n}')
        for status, n in s.execute(select(Ticket.status, func.count(Ticket.id)).group_by(Ticket.status)).all():
            lines.append(f'dfre_tickets{{status="{status}"}} {n}')
    return "# TYPE dfre_orgs gauge\n# TYPE dfre_jobs gauge\n# TYPE dfre_tickets gauge\n" + "\n".join(lines) + "\n"


@router.get("/api/public/index/{org_slug}")
def public_index(org_slug: str, zone: str = "ALL", method: str = "hedonic", kind: str = "sale"):
    """Published index points only - for benchmark consumers (pension funds, press, partners)."""
    with session_scope() as s:
        o = s.execute(select(Org).where(Org.slug == org_slug)).scalar_one_or_none()
        if not o or "index" not in (o.modules or []):
            raise HTTPException(404, "No published index")
        oid, name = o.id, o.name
    pts = priceindex.series(oid, zone, method, kind, published_only=True)
    if not pts:
        raise HTTPException(404, "No published index for this zone")
    return {"publisher": name, "zone": zone, "method": method, "kind": kind, "base": f"{pts[0]['period']} = 100", "points": pts}


# ------------------------------------------------------------------ billing webhooks
@router.post("/api/hooks/billing/paystack")
async def paystack(request: Request):
    raw = await request.body()
    try:
        return billing.paystack_webhook(raw, request.headers.get("x-paystack-signature", ""))
    except billing.BillingError as e:
        raise HTTPException(400, str(e))


@router.post("/api/hooks/billing/stripe")
async def stripe(request: Request):
    raw = await request.body()
    try:
        return billing.stripe_webhook(raw, request.headers.get("stripe-signature", ""))
    except billing.BillingError as e:
        raise HTTPException(400, str(e))


# ------------------------------------------------------------------ maintenance intake (WhatsApp/SMS via Twilio, e-mail, voice transcripts)
def _org_by_token(token: str) -> str:
    with session_scope() as s:
        for o in s.execute(select(Org).where(Org.status.in_(["trialing", "active"]))).scalars():
            if (o.settings or {}).get("inbound_token") == token and "maintenance" in (o.modules or []):
                return o.id
    raise HTTPException(404, "Unknown channel")


@router.post("/api/hooks/maintenance/{token}/twilio")
async def twilio(token: str, request: Request):
    org_id = _org_by_token(token)
    form = dict((await request.form()).items())
    url = get_settings().base_url + request.url.path
    if not maintenance.verify_twilio(url, {k: str(v) for k, v in form.items()}, request.headers.get("x-twilio-signature", "")):
        raise HTTPException(403, "Invalid Twilio signature")
    t = maintenance.create(org_id, str(form.get("Body", "")), "whatsapp" if str(form.get("From", "")).startswith("whatsapp:") else "sms",
                           str(form.get("From", "")).replace("whatsapp:", ""), actor="twilio")
    reply = (f"Thanks, we've logged ticket #{t['number']} ({t['category']}, {t['priority']}). "
             f"A {t['team'] or 'technician'} will respond within {t['classification']['sla_hours']} hours.")
    return PlainTextResponse(f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{reply}</Message></Response>', media_type="application/xml")


@router.post("/api/hooks/maintenance/{token}/email")
async def email_in(token: str, request: Request):
    org_id = _org_by_token(token)
    body: dict[str, Any] = await request.json()
    text_ = f"{body.get('subject', '')}\n{body.get('text', '')}".strip()
    t = maintenance.create(org_id, text_, "email", str(body.get("from", "")), str(body.get("unit_code", "")), actor="email")
    return {"ticket": t["number"], "category": t["category"], "priority": t["priority"]}


@router.post("/api/hooks/maintenance/{token}/voice")
async def voice_in(token: str, request: Request):
    org_id = _org_by_token(token)
    body: dict[str, Any] = await request.json()
    t = maintenance.create(org_id, str(body.get("transcript", "")), "voice", str(body.get("caller", "")), str(body.get("unit_code", "")), actor="voice")
    return {"ticket": t["number"], "category": t["category"], "priority": t["priority"]}
