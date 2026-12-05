"""Unauthenticated endpoints: catalog/pricing, health, metrics and verified billing webhooks."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select, text

from .. import billing
from ..db import Capture, CashMatch, CounterfeitAlert, Job, Org, StockoutAlert, engine, session_scope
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
            lines.append(f'tih_orgs{{plan="{plan}",status="{status}"}} {n}')
        for kind, status, n in s.execute(select(Job.kind, Job.status, func.count(Job.id)).group_by(Job.kind, Job.status)).all():
            lines.append(f'tih_jobs{{kind="{kind}",status="{status}"}} {n}')
        for name, model in (("captures", Capture), ("cash_matches", CashMatch), ("counterfeit_alerts", CounterfeitAlert), ("stockout_alerts", StockoutAlert)):
            for status, n in s.execute(select(model.status, func.count(model.id)).group_by(model.status)).all():
                lines.append(f'tih_{name}{{status="{status}"}} {n}')
    return ("# TYPE tih_orgs gauge\n# TYPE tih_jobs gauge\n# TYPE tih_captures gauge\n# TYPE tih_cash_matches gauge\n"
            "# TYPE tih_counterfeit_alerts gauge\n# TYPE tih_stockout_alerts gauge\n") + "\n".join(lines) + "\n"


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


