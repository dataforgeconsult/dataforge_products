"""DataForge staff console: all customer organisations, leads, invoices, plan overrides, platform stats."""
from __future__ import annotations

from datetime import timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func, select

from .. import billing
from ..db import Invoice, Job, Lead, Membership, Org, Subscription, User, UsageCounter, session_scope, to_dict, utcnow
from ..deps import Ctx, superadmin
from ..plans import MODULE_IDS, plan
from ..services import audit

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/stats")
def stats(c: Ctx = Depends(superadmin)):
    with session_scope() as s:
        by_plan = dict(s.execute(select(Org.plan, func.count(Org.id)).group_by(Org.plan)).all())
        by_status = dict(s.execute(select(Org.status, func.count(Org.id)).group_by(Org.status)).all())
        mrr = {}
        for sub in s.execute(select(Subscription).where(Subscription.status == "active")).scalars():
            monthly = sub.amount_minor / (12 if sub.interval == "year" else 1)
            mrr[sub.currency] = mrr.get(sub.currency, 0) + monthly
        return {"orgs": sum(by_plan.values()), "by_plan": by_plan, "by_status": by_status,
                "users": s.execute(select(func.count(User.id))).scalar(),
                "leads_open": s.execute(select(func.count(Lead.id)).where(Lead.status.in_(["new", "contacted"]))).scalar(),
                "invoices_open": s.execute(select(func.count(Invoice.id)).where(Invoice.status == "open")).scalar(),
                "mrr_minor": {k: int(v) for k, v in mrr.items()},
                "jobs_failed_24h": s.execute(select(func.count(Job.id)).where(Job.status == "failed", Job.created_at > utcnow() - timedelta(days=1))).scalar()}


@router.get("/orgs")
def orgs(q: str = "", c: Ctx = Depends(superadmin)):
    with session_scope() as s:
        stmt = select(Org).order_by(Org.created_at.desc()).limit(500)
        if q:
            stmt = stmt.where(Org.name.ilike(f"%{q}%") | Org.slug.ilike(f"%{q}%"))
        out = []
        period = utcnow().strftime("%Y-%m")
        for o in s.execute(stmt).scalars():
            n = s.execute(select(func.count(Membership.id)).where(Membership.org_id == o.id)).scalar()
            calls = s.execute(select(UsageCounter.count).where(UsageCounter.org_id == o.id, UsageCounter.metric == "api_calls",
                                                               UsageCounter.period == period)).scalar() or 0
            out.append({**to_dict(o), "members": n, "api_calls": calls})
        return out


class OrgAdminPatch(BaseModel):
    plan: Optional[str] = None
    modules: Optional[list[str]] = None
    status: Optional[str] = None
    extend_trial_days: Optional[int] = None


@router.patch("/orgs/{oid}")
def patch(oid: str, body: OrgAdminPatch, c: Ctx = Depends(superadmin)):
    with session_scope() as s:
        o = s.get(Org, oid)
        if not o:
            raise HTTPException(404, "Not found")
        if body.plan:
            plan(body.plan)
            o.plan = body.plan
            if body.plan in ("national", "sovereign"):
                o.modules = list(plan(body.plan)["fixed_modules"])
        if body.modules is not None:
            o.modules = [m for m in body.modules if m in MODULE_IDS]
        if body.status:
            if body.status not in ("trialing", "active", "past_due", "cancelled", "pending_sales", "suspended"):
                raise HTTPException(422, "bad status")
            o.status = body.status
            if body.status == "active":
                o.trial_ends_at = None
        if body.extend_trial_days:
            base = o.trial_ends_at if o.trial_ends_at and o.trial_ends_at.replace(tzinfo=None) > utcnow().replace(tzinfo=None) else utcnow()
            o.trial_ends_at = base + timedelta(days=body.extend_trial_days)
            o.status = "trialing"
        audit(s, o.id, c.email, "admin.org_changed", o.slug, body.model_dump(exclude_none=True))
        return to_dict(o)


@router.get("/leads")
def leads(c: Ctx = Depends(superadmin)):
    with session_scope() as s:
        return [to_dict(x) for x in s.execute(select(Lead).order_by(Lead.created_at.desc()).limit(500)).scalars()]


class LeadPatch(BaseModel):
    status: str


@router.patch("/leads/{lid}")
def lead_status(lid: str, body: LeadPatch, c: Ctx = Depends(superadmin)):
    with session_scope() as s:
        l = s.get(Lead, lid)
        if not l:
            raise HTTPException(404, "Not found")
        l.status = body.status
        if body.status == "won" and l.org_id:
            o = s.get(Org, l.org_id)
            o.plan, o.modules, o.status, o.trial_ends_at = "sovereign", list(MODULE_IDS), "active", None
            audit(s, o.id, c.email, "admin.sovereign_activated", o.slug)
        return to_dict(l)


@router.get("/invoices")
def invoices(status: str = "", c: Ctx = Depends(superadmin)):
    with session_scope() as s:
        q = select(Invoice, Org.name).join(Org, Org.id == Invoice.org_id).order_by(Invoice.created_at.desc()).limit(500)
        if status:
            q = q.where(Invoice.status == status)
        return [{**to_dict(i), "org_name": n} for i, n in s.execute(q).all()]


@router.post("/invoices/{iid}/mark-paid")
def mark_paid(iid: str, c: Ctx = Depends(superadmin)):
    with session_scope() as s:
        inv = s.get(Invoice, iid)
        if not inv:
            raise HTTPException(404, "Not found")
        sub = s.execute(select(Subscription).where(Subscription.provider_ref == inv.provider_ref)).scalar_one_or_none()
        org = s.get(Org, inv.org_id)
        meta = (inv.lines[0].get("meta") if inv.lines else None) or {"plan": org.plan, "modules": org.modules, "interval": "month"}
        billing.activate(s, org, meta["plan"], meta["modules"], meta.get("interval", "month"), "manual", inv.provider_ref or inv.number,
                         inv.amount_minor, c.email)
        if sub:
            sub.status = "active"
        return {"ok": True}
