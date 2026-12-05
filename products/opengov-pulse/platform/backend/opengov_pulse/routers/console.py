"""Operator console API (signed-in staff of the workspace). Every route is gated by plan entitlement and role."""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import func, select

from ..db import (Agency, Anomaly, Bill, BoardMember, BudgetLine, Contract, Court, Grievance, Jurisdiction, Member, Org, PublicComment, RecordFlag,
                  ReferencePrice, Survey, Tender, Vendor, VendorPayment, aware, session_scope, to_dict, utcnow)
from ..deps import Ctx, module, org_ctx, role_at_least
from ..engines import citizen, executive, judicial, legislative, opendata, sectors
from ..plans import flag, plan
from ..services import audit, submit_job, usage

router = APIRouter(prefix="/api/c", tags=["console"])


def _rows(content: bytes, name: str) -> list[dict[str, Any]]:
    if len(content) > 25 * 1024 * 1024:
        raise HTTPException(413, "File too large (25 MB max)")
    n = name.lower()
    if n.endswith(".json"):
        d = json.loads(content)
        return d if isinstance(d, list) else d.get("records", [])
    if n.endswith((".xlsx", ".xls")):
        import pandas as pd

        return pd.read_excel(io.BytesIO(content)).where(lambda x: x.notna(), None).to_dict("records")
    return list(csv.DictReader(io.StringIO(content.decode("utf-8-sig", errors="replace"))))


def _dt(v) -> datetime:
    return aware(datetime.fromisoformat(str(v)[:19]))


# ================================================================== overview + structure
@router.get("/overview")
def overview(c: Ctx = Depends(org_ctx)):
    mods = c.org.get("modules") or []
    out: dict[str, Any] = {"modules": mods}
    with session_scope() as s:
        out["agencies"] = s.execute(select(func.count(Agency.id)).where(Agency.org_id == c.org_id)).scalar()
        out["jurisdictions"] = s.execute(select(func.count(Jurisdiction.id)).where(Jurisdiction.org_id == c.org_id)).scalar()
        if "executive" in mods:
            out["anomalies_open"] = s.execute(select(func.count(Anomaly.id)).where(Anomaly.org_id == c.org_id, Anomaly.status.in_(["open", "under_review"]))).scalar()
            out["amount_at_risk"] = s.execute(select(func.coalesce(func.sum(Anomaly.amount_at_risk), 0)).where(Anomaly.org_id == c.org_id,
                                                                                                                Anomaly.status.in_(["open", "under_review", "confirmed"]))).scalar()
            out["contracts"] = s.execute(select(func.count(Contract.id)).where(Contract.org_id == c.org_id)).scalar()
        if "legislative" in mods:
            out["bills_active"] = s.execute(select(func.count(Bill.id)).where(Bill.org_id == c.org_id, Bill.status == "active")).scalar()
            out["comments_pending"] = s.execute(select(func.count(PublicComment.id)).where(PublicComment.org_id == c.org_id, PublicComment.status == "pending")).scalar()
        out["flags_open"] = s.execute(select(func.count(RecordFlag.id)).where(RecordFlag.org_id == c.org_id, RecordFlag.status == "open")).scalar()
        out["usage"] = usage(s, c.org_id)
    if "executive" in mods:
        out["budget"] = executive.budget_summary(c.org_id)["totals"]
        out["pulse"] = executive.pulse(c.org_id, 90)
    if "grievances" in mods:
        g = citizen.grievance_stats(c.org_id)
        out["grievances"] = {k: g[k] for k in ("total", "open", "overdue", "closure_30d", "avg_days_to_fix")}
    if "judicial" in mods:
        p = judicial.performance(c.org_id)
        out["judicial"] = {k: p[k] for k in ("pending", "avg_months_to_resolve", "disposal_rate")}
    if "whistleblower" in mods:
        out["whistle_open"] = sum(1 for r in citizen.list_reports(c.org_id) if r["status"] != "closed")
    out["missing_data"] = len(opendata.missing_data(c.org_id))
    return out


@router.post("/sample-data")
def sample(c: Ctx = Depends(role_at_least("admin"))):
    from ..seed import seed_org

    res = seed_org(c.org_id, c.org.get("modules") or [])
    with session_scope() as s:
        o = s.get(Org, c.org_id)
        o.onboarding = {**(o.onboarding or {}), "data": True}
        audit(s, c.org_id, c.actor, "workspace.sample_data_loaded", "", res)
    return res


@router.get("/structure")
def structure(c: Ctx = Depends(org_ctx)):
    with session_scope() as s:
        return {"jurisdictions": [to_dict(j) for j in s.execute(select(Jurisdiction).where(Jurisdiction.org_id == c.org_id).order_by(Jurisdiction.name)).scalars()],
                "agencies": [to_dict(a) for a in s.execute(select(Agency).where(Agency.org_id == c.org_id).order_by(Agency.name)).scalars()]}


class JurIn(BaseModel):
    code: str
    name: str
    level: str = "state"
    population: Optional[int] = None
    lat: Optional[float] = None
    lon: Optional[float] = None


@router.post("/jurisdictions")
def add_jur(body: JurIn, c: Ctx = Depends(role_at_least("admin"))):
    lim = plan(c.org["plan"]).get("jurisdictions")
    with session_scope() as s:
        n = s.execute(select(func.count(Jurisdiction.id)).where(Jurisdiction.org_id == c.org_id)).scalar()
        if lim and n >= lim:
            raise HTTPException(402, f"Your plan covers {lim} jurisdiction{'s' if lim > 1 else ''}. Upgrade to add more.")
        j = Jurisdiction(org_id=c.org_id, **body.model_dump())
        s.add(j)
        audit(s, c.org_id, c.actor, "structure.jurisdiction_added", body.name)
        s.flush()
        return to_dict(j)


class AgencyIn(BaseModel):
    code: str
    name: str
    arm: str = "executive"
    sector: str = "general"
    jurisdiction_id: Optional[str] = None
    contact_email: str = ""
    grievance_sla_days: int = 30
    expected_datasets: list[dict[str, Any]] = []


@router.post("/agencies")
def add_agency(body: AgencyIn, c: Ctx = Depends(role_at_least("admin"))):
    if body.arm not in ("executive", "legislative", "judicial"):
        raise HTTPException(422, "arm must be executive, legislative or judicial")
    with session_scope() as s:
        a = s.execute(select(Agency).where(Agency.org_id == c.org_id, Agency.code == body.code)).scalar_one_or_none()
        if a is None:
            a = Agency(org_id=c.org_id, code=body.code)
            s.add(a)
        for k, v in body.model_dump().items():
            setattr(a, k, v)
        audit(s, c.org_id, c.actor, "structure.agency_saved", body.name)
        s.flush()
        return to_dict(a)


# ================================================================== executive
@router.get("/executive/budget")
def budget(year: Optional[int] = None, sector: str = "", c: Ctx = Depends(module("executive"))):
    return executive.budget_summary(c.org_id, year, sector)


@router.get("/executive/contracts")
def contracts(sector: str = "", agency_id: str = "", q: str = "", min_score: float = 0, c: Ctx = Depends(module("executive"))):
    return executive.contracts(c.org_id, sector, agency_id, q, min_score)


@router.get("/executive/anomalies")
def anomalies(status: str = "", c: Ctx = Depends(module("executive"))):
    return executive.anomalies(c.org_id, status)


@router.post("/executive/detect")
def detect(c: Ctx = Depends(module("executive", write=True))):
    return executive.detect(c.org_id, c.actor)


class ReviewIn(BaseModel):
    status: str
    note: str = ""
    publish: Optional[bool] = None


@router.post("/executive/anomalies/{aid}")
def review(aid: str, body: ReviewIn, c: Ctx = Depends(module("executive", write=True))):
    try:
        return executive.review(c.org_id, aid, body.status, body.note, body.publish, c.actor)
    except KeyError:
        raise HTTPException(404, "Not found")
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.get("/executive/vendors")
def vendors(c: Ctx = Depends(module("executive"))):
    with session_scope() as s:
        vs = s.execute(select(Vendor).where(Vendor.org_id == c.org_id)).scalars().all()
        won = dict(s.execute(select(Contract.vendor_id, func.sum(Contract.value)).where(Contract.org_id == c.org_id).group_by(Contract.vendor_id)).all())
        n = dict(s.execute(select(Contract.vendor_id, func.count(Contract.id)).where(Contract.org_id == c.org_id).group_by(Contract.vendor_id)).all())
        return sorted([{**to_dict(v, exclude=("phone_token",)), "contracts": n.get(v.id, 0), "value": won.get(v.id, 0)} for v in vs], key=lambda x: -x["value"])


UPLOADS = {
    "budget": ("agency_code,fiscal_year,period,sector,programme,economic_class,appropriated,released,actual", "Budget execution lines"),
    "contracts": ("ref,agency_code,vendor_reg_no,vendor_name,title,sector,category,method,item,unit,quantity,unit_price,value,bidders,awarded_at,classification", "Contracts"),
    "payments": ("contract_ref,amount,paid_at,ref", "Vendor payments"),
    "reference_prices": ("item,unit,price,sector,source,tolerance", "Reference prices"),
}


@router.get("/executive/templates")
def templates(c: Ctx = Depends(module("executive"))):
    return {k: {"columns": v[0], "title": v[1]} for k, v in UPLOADS.items()}


@router.post("/executive/upload")
async def upload(kind: str = Form(...), file: UploadFile = File(...), c: Ctx = Depends(module("executive", write=True))):
    if kind not in UPLOADS:
        raise HTTPException(422, "kind must be one of " + ", ".join(UPLOADS))
    rows = _rows(await file.read(), file.filename or "x.csv")
    ok, errors = 0, []
    with session_scope() as s:
        ag = {a.code: a for a in s.execute(select(Agency).where(Agency.org_id == c.org_id)).scalars()}
        for i, r in enumerate(rows):
            try:
                with s.begin_nested():
                    if kind == "budget":
                        a = ag[str(r["agency_code"])]
                        s.add(BudgetLine(org_id=c.org_id, agency_id=a.id, jurisdiction_id=a.jurisdiction_id, fiscal_year=int(r["fiscal_year"]), period=str(r["period"])[:7],
                                         sector=r.get("sector") or a.sector, programme=r.get("programme", ""), economic_class=r.get("economic_class") or "capital",
                                         appropriated=float(r.get("appropriated") or 0), released=float(r.get("released") or 0), actual=float(r.get("actual") or 0)))
                    elif kind == "contracts":
                        a = ag[str(r["agency_code"])]
                        v = s.execute(select(Vendor).where(Vendor.org_id == c.org_id, Vendor.reg_no == str(r["vendor_reg_no"]))).scalar_one_or_none()
                        if v is None:
                            v = Vendor(org_id=c.org_id, reg_no=str(r["vendor_reg_no"]), name=r.get("vendor_name") or str(r["vendor_reg_no"]))
                            s.add(v)
                            s.flush()
                        s.add(Contract(org_id=c.org_id, agency_id=a.id, vendor_id=v.id, ref=str(r["ref"]), title=r.get("title", ""), sector=r.get("sector") or a.sector,
                                       category=r.get("category") or "goods", method=r.get("method") or "open", item=r.get("item") or "", unit=r.get("unit") or "",
                                       quantity=float(r["quantity"]) if r.get("quantity") else None, unit_price=float(r["unit_price"]) if r.get("unit_price") else None,
                                       value=float(r["value"]), bidders=int(float(r.get("bidders") or 0)), awarded_at=_dt(r["awarded_at"]),
                                       classification=r.get("classification") or "public"))
                    elif kind == "payments":
                        ct = s.execute(select(Contract).where(Contract.org_id == c.org_id, Contract.ref == str(r["contract_ref"]))).scalar_one()
                        s.add(VendorPayment(org_id=c.org_id, contract_id=ct.id, vendor_id=ct.vendor_id, agency_id=ct.agency_id, amount=float(r["amount"]),
                                            paid_at=_dt(r["paid_at"]), ref=str(r.get("ref", ""))))
                    elif kind == "reference_prices":
                        rp = s.execute(select(ReferencePrice).where(ReferencePrice.org_id == c.org_id, ReferencePrice.item == r["item"])).scalar_one_or_none()
                        if rp is None:
                            rp = ReferencePrice(org_id=c.org_id, item=r["item"], unit=r.get("unit", ""), price=0)
                            s.add(rp)
                        rp.price, rp.sector, rp.source, rp.tolerance = float(r["price"]), r.get("sector") or "general", r.get("source", ""), float(r.get("tolerance") or 0.25)
                    s.flush()
                ok += 1
            except Exception as e:
                errors.append({"row": i + 2, "error": f"{type(e).__name__}: {str(e)[:100]}"})
        audit(s, c.org_id, c.actor, f"executive.upload_{kind}", file.filename or "", {"rows": ok, "errors": len(errors)})
    return {"loaded": ok, "errors": errors[:50]}


# ================================================================== legislative
@router.get("/legislative/bills")
def bills(q: str = "", status: str = "", c: Ctx = Depends(module("legislative"))):
    return legislative.bills(c.org_id, q, status)


@router.get("/legislative/bills/{bid}")
def bill(bid: str, c: Ctx = Depends(module("legislative"))):
    try:
        return legislative.bill_detail(c.org_id, bid)
    except KeyError:
        raise HTTPException(404, "Not found")


class StageIn(BaseModel):
    stage: str
    note: str = ""
    kind: str = "stage"


@router.post("/legislative/bills/{bid}/stage")
def stage(bid: str, body: StageIn, c: Ctx = Depends(module("legislative", write=True))):
    try:
        return legislative.advance(c.org_id, bid, body.stage, body.note, c.actor, body.kind)
    except KeyError:
        raise HTTPException(404, "Not found")
    except ValueError as e:
        raise HTTPException(422, str(e))


class VoteIn(BaseModel):
    stage: str
    casts: dict[str, str]


@router.post("/legislative/bills/{bid}/votes")
def vote(bid: str, body: VoteIn, c: Ctx = Depends(module("legislative", write=True))):
    try:
        return legislative.record_vote(c.org_id, bid, body.stage, body.casts, c.actor)
    except ValueError as e:
        raise HTTPException(422, str(e))


class BillIn(BaseModel):
    number: str
    title: str
    summary: str = ""
    sponsor_id: Optional[str] = None
    chamber: str = "house"
    topics: list[str] = []
    comments_open: bool = False
    comment_deadline: Optional[str] = None


@router.post("/legislative/bills")
def new_bill(body: BillIn, c: Ctx = Depends(module("legislative", write=True))):
    with session_scope() as s:
        now = utcnow()
        b = Bill(org_id=c.org_id, **{**body.model_dump(), "comment_deadline": _dt(body.comment_deadline) if body.comment_deadline else None},
                 introduced_at=now, last_action_at=now)
        s.add(b)
        audit(s, c.org_id, c.actor, "bill.created", body.number)
        s.flush()
        return to_dict(b)


@router.patch("/legislative/bills/{bid}/comments")
def toggle_comments(bid: str, open: bool, c: Ctx = Depends(module("legislative", write=True))):
    with session_scope() as s:
        b = s.get(Bill, bid)
        if not b or b.org_id != c.org_id:
            raise HTTPException(404, "Not found")
        b.comments_open = open
        audit(s, c.org_id, c.actor, "bill.comments_" + ("opened" if open else "closed"), b.number)
    return {"ok": True}


@router.get("/legislative/members")
def members(c: Ctx = Depends(module("legislative"))):
    return legislative.members(c.org_id)


@router.get("/legislative/comments")
def pending_comments(c: Ctx = Depends(module("legislative"))):
    with session_scope() as s:
        bills_ = {b.id: b.number + " " + b.title for b in s.execute(select(Bill).where(Bill.org_id == c.org_id)).scalars()}
        return [{**to_dict(x), "bill": bills_.get(x.bill_id, "")} for x in s.execute(select(PublicComment).where(
            PublicComment.org_id == c.org_id, PublicComment.status == "pending").order_by(PublicComment.created_at)).scalars()]


class ModIn(BaseModel):
    status: str


@router.post("/legislative/comments/{cid}")
def moderate(cid: str, body: ModIn, c: Ctx = Depends(module("legislative", write=True))):
    if body.status not in ("published", "rejected"):
        raise HTTPException(422, "status must be published or rejected")
    legislative.moderate(c.org_id, cid, body.status, c.actor)
    return {"ok": True}


# ================================================================== judicial
@router.get("/judicial/performance")
def perf(c: Ctx = Depends(module("judicial"))):
    return {**judicial.performance(c.org_id), "by_court": judicial.by_court(c.org_id)}


@router.get("/judicial/rulings")
def rulings(q: str = "", judge: str = "", topic: str = "", c: Ctx = Depends(module("judicial"))):
    return judicial.search_rulings(c.org_id, q, judge, topic)


class RulingIn(BaseModel):
    court_id: str
    title: str
    text: str
    judge: str = ""
    topic: str = ""
    category: str = "civil"
    delivered_at: Optional[str] = None
    withhold: bool = False


@router.post("/judicial/rulings")
def add_ruling(body: RulingIn, c: Ctx = Depends(module("judicial", write=True))):
    d = body.model_dump()
    if d["delivered_at"]:
        d["delivered_at"] = _dt(d["delivered_at"])
    return judicial.add_ruling(c.org_id, d, c.actor)


@router.post("/judicial/cases/upload")
async def cases_upload(file: UploadFile = File(...), c: Ctx = Depends(module("judicial", write=True))):
    from ..db import Case

    rows = _rows(await file.read(), file.filename or "x.csv")
    ok, errors = 0, []
    with session_scope() as s:
        courts = {x.name: x.id for x in s.execute(select(Court).where(Court.org_id == c.org_id)).scalars()}
        for i, r in enumerate(rows):
            try:
                if r["court"] not in courts:
                    ct = Court(org_id=c.org_id, name=r["court"], court_type=r.get("court_type") or "High Court")
                    s.add(ct)
                    s.flush()
                    courts[r["court"]] = ct.id
                s.add(Case(org_id=c.org_id, court_id=courts[r["court"]], case_ref=str(r.get("case_ref", f"row{i}")), category=r.get("category") or "civil",
                           topic=r.get("topic", ""), judge=r.get("judge", ""), filed_at=_dt(r["filed_at"]), disposed_at=_dt(r["disposed_at"]) if r.get("disposed_at") else None,
                           status="disposed" if r.get("disposed_at") else "pending", adjournments=int(float(r.get("adjournments") or 0)),
                           sensitive=(r.get("category") or "") in judicial.SENSITIVE))
                ok += 1
            except Exception as e:
                errors.append({"row": i + 2, "error": str(e)[:100]})
        audit(s, c.org_id, c.actor, "judicial.cases_uploaded", file.filename or "", {"rows": ok})
    return {"loaded": ok, "errors": errors[:50]}


# ================================================================== sectors
@router.get("/health")
def health(c: Ctx = Depends(module("health"))):
    return sectors.health(c.org_id)


@router.get("/education")
def education(c: Ctx = Depends(module("education"))):
    return sectors.education(c.org_id)


@router.get("/infrastructure")
def infrastructure(c: Ctx = Depends(module("infrastructure"))):
    return sectors.projects(c.org_id, "infrastructure")


@router.get("/defense")
def defense(c: Ctx = Depends(module("defense"))):
    return {**sectors.projects(c.org_id, "defense"), "contracts": executive.contracts(c.org_id, sector="defense"),
            "reports": sectors.documents(c.org_id, "oversight_report", "defense")}


class DocIn(BaseModel):
    kind: str
    title: str
    body: str
    sector: str = "general"
    publish: bool = False


@router.post("/documents")
def add_doc(body: DocIn, c: Ctx = Depends(role_at_least("analyst"))):
    if body.kind not in ("oversight_report", "audit_report", "board_decision", "policy"):
        raise HTTPException(422, "Unknown document kind")
    need = {"oversight_report": "defense", "audit_report": "governance", "board_decision": "governance"}.get(body.kind)
    if need and need not in (c.org.get("modules") or []) and body.kind != "oversight_report":
        raise HTTPException(403, "Governance is part of the Sovereign plan")
    return sectors.add_document(c.org_id, body.kind, body.title, body.body, body.sector, body.publish, c.actor)


@router.get("/documents")
def docs(kind: str = "", c: Ctx = Depends(org_ctx)):
    return sectors.documents(c.org_id, kind)


@router.post("/documents/{did}/publish")
def pub_doc(did: str, publish: bool = True, c: Ctx = Depends(role_at_least("admin"))):
    from ..db import Document

    with session_scope() as s:
        d = s.get(Document, did)
        if not d or d.org_id != c.org_id:
            raise HTTPException(404, "Not found")
        d.published, d.published_at = publish, utcnow() if publish else None
        audit(s, c.org_id, c.actor, "document." + ("published" if publish else "unpublished"), d.title[:100])
    return {"ok": True}


# ================================================================== grievances
@router.get("/grievances")
def grievances(status: str = "", agency_id: str = "", c: Ctx = Depends(org_ctx)):
    _need(c, "grievances")
    with session_scope() as s:
        q = select(Grievance).where(Grievance.org_id == c.org_id)
        if status == "open":
            q = q.where(Grievance.status.notin_(["resolved", "closed", "rejected"]))
        elif status:
            q = q.where(Grievance.status == status)
        if agency_id:
            q = q.where(Grievance.agency_id == agency_id)
        ag = {a.id: a.name for a in s.execute(select(Agency).where(Agency.org_id == c.org_id)).scalars()}
        rows = [{**to_dict(g, exclude=("pin_hash", "contact_token")), "agency": ag.get(g.agency_id or "", "Unassigned"),
                 "overdue": g.status not in ("resolved", "closed", "rejected") and aware(g.due_at) < utcnow()}
                for g in s.execute(q.order_by(Grievance.created_at.desc()).limit(500)).scalars()]
    return {"items": rows, "stats": citizen.grievance_stats(c.org_id)}


def _need(c: Ctx, mid: str):
    if mid not in (c.org.get("modules") or []) and not c.is_superadmin:
        raise HTTPException(403, "This module is not included in your plan")


class GUpd(BaseModel):
    status: str = ""
    note: str = ""
    public_note: str = ""
    agency_id: Optional[str] = None


@router.patch("/grievances/{gid}")
def upd_grievance(gid: str, body: GUpd, c: Ctx = Depends(role_at_least("analyst"))):
    _need(c, "grievances")
    try:
        return citizen.update_grievance(c.org_id, gid, body.status, body.note, body.public_note, body.agency_id, c.actor)
    except KeyError:
        raise HTTPException(404, "Not found")
    except ValueError as e:
        raise HTTPException(422, str(e))


# ================================================================== whistleblower (investigators decrypt in the browser)
class KeyIn(BaseModel):
    public_key: dict[str, Any]
    wrapped_private_key: dict[str, Any]


@router.post("/whistle/key")
def whistle_key(body: KeyIn, c: Ctx = Depends(module("whistleblower"))):
    if c.role not in ("owner", "admin") and not c.is_superadmin:
        raise HTTPException(403, "Only owners and admins can create the channel key")
    try:
        return citizen.set_key(c.org_id, body.public_key, body.wrapped_private_key, c.actor)
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.get("/whistle/key")
def get_whistle_key(c: Ctx = Depends(module("whistleblower"))):
    if c.role not in ("owner", "admin", "investigator") and not c.is_superadmin:
        raise HTTPException(403, "Only investigators can open reports")
    return citizen.active_key(c.org_id, include_private=True) or {}


@router.get("/whistle/reports")
def whistle_reports(c: Ctx = Depends(module("whistleblower"))):
    if c.role not in ("owner", "admin", "investigator") and not c.is_superadmin:
        raise HTTPException(403, "Only investigators can open reports")
    with session_scope() as s:
        audit(s, c.org_id, c.actor, "whistle.reports_listed")
    return citizen.list_reports(c.org_id)


class WUpd(BaseModel):
    status: str
    message: str = ""


@router.post("/whistle/reports/{rid}")
def whistle_update(rid: str, body: WUpd, c: Ctx = Depends(module("whistleblower"))):
    if c.role not in ("owner", "admin", "investigator") and not c.is_superadmin:
        raise HTTPException(403, "Only investigators can update reports")
    try:
        return citizen.update_report(c.org_id, rid, body.status, body.message, c.actor)
    except (KeyError, ValueError) as e:
        raise HTTPException(422, str(e))


# ================================================================== scorecard
@router.get("/scorecard")
def scorecard(c: Ctx = Depends(module("scorecard"))):
    return citizen.scorecard(c.org_id)


class SurveyIn(BaseModel):
    title: str
    questions: list[str]
    period: str
    agency_id: Optional[str] = None
    min_responses: int = 10


@router.post("/scorecard/surveys")
def new_survey(body: SurveyIn, c: Ctx = Depends(module("scorecard", write=True))):
    if not 1 <= len(body.questions) <= 8:
        raise HTTPException(422, "Use 1 to 8 questions (keeps USSD sessions short)")
    with session_scope() as s:
        for old in s.execute(select(Survey).where(Survey.org_id == c.org_id, Survey.active.is_(True))).scalars():
            old.active = False
        sv = Survey(org_id=c.org_id, title=body.title, period=body.period, agency_id=body.agency_id, min_responses=max(5, body.min_responses),
                    questions=[{"id": f"q{i + 1}", "text": q[:160]} for i, q in enumerate(body.questions)])
        s.add(sv)
        audit(s, c.org_id, c.actor, "scorecard.survey_created", body.title)
        s.flush()
        return to_dict(sv)


# ================================================================== open data
@router.get("/opendata")
def od(c: Ctx = Depends(org_ctx)):
    mods = c.org.get("modules") or []
    with session_scope() as s:
        flags = [to_dict(f) for f in s.execute(select(RecordFlag).where(RecordFlag.org_id == c.org_id).order_by(RecordFlag.created_at.desc()).limit(200)).scalars()]
    return {"catalogue": opendata.catalogue(c.org_id, mods), "chain": opendata.verify_chain(c.org_id), "missing": opendata.missing_data(c.org_id),
            "flags": flags, "public_api": flag(c.org["plan"], "public_api")}


@router.post("/opendata/{slug}/publish")
def od_publish(slug: str, c: Ctx = Depends(role_at_least("admin"))):
    if slug not in opendata.available(c.org_id, c.org.get("modules") or []):
        raise HTTPException(404, "Unknown dataset for your plan")
    return opendata.publish(c.org_id, slug, c.actor)


@router.get("/opendata/{slug}/verify")
def od_verify(slug: str, c: Ctx = Depends(org_ctx)):
    return opendata.verify_current(c.org_id, slug)


class FlagRes(BaseModel):
    status: str
    resolution: str = ""


@router.post("/opendata/flags/{fid}")
def od_flag(fid: str, body: FlagRes, c: Ctx = Depends(role_at_least("analyst"))):
    if body.status not in ("upheld", "rejected"):
        raise HTTPException(422, "status must be upheld or rejected")
    opendata.resolve_flag(c.org_id, fid, body.status, body.resolution, c.actor)
    return {"ok": True}


# ================================================================== governance (Sovereign)
@router.get("/governance")
def governance(c: Ctx = Depends(module("governance"))):
    with session_scope() as s:
        board = [to_dict(b) for b in s.execute(select(BoardMember).where(BoardMember.org_id == c.org_id)).scalars()]
    return {"board": board, "documents": sectors.documents(c.org_id, "board_decision") + sectors.documents(c.org_id, "audit_report")}


class BoardIn(BaseModel):
    name: str
    seat: str
    voting: bool = True
    term_start: str
    term_end: str


@router.post("/governance/board")
def add_board(body: BoardIn, c: Ctx = Depends(module("governance", write=True))):
    if body.seat not in ("civil_society", "media", "academia", "retired_judge", "tech", "government_liaison"):
        raise HTTPException(422, "Unknown seat")
    with session_scope() as s:
        b = BoardMember(org_id=c.org_id, name=body.name, seat=body.seat, voting=body.voting and body.seat != "government_liaison",
                        term_start=_dt(body.term_start), term_end=_dt(body.term_end))
        s.add(b)
        audit(s, c.org_id, c.actor, "governance.board_member_added", body.name)
        s.flush()
        return to_dict(b)


class BrandIn(BaseModel):
    brand_name: str = ""
    brand_color: str = ""
    logo_url: str = ""
    custom_domain: str = ""
    portal_intro: str = ""


@router.patch("/branding")
def branding(body: BrandIn, c: Ctx = Depends(role_at_least("admin"))):
    import re

    d = {k: v.strip() for k, v in body.model_dump().items() if v is not None}
    if (d.get("logo_url") or d.get("custom_domain")) and not flag(c.org["plan"], "white_label"):
        raise HTTPException(403, "Custom logo and domain are part of the Sovereign plan")
    if d.get("brand_color") and not re.fullmatch(r"#[0-9a-fA-F]{6}", d["brand_color"]):
        raise HTTPException(422, "brand_color must look like #5B2A86")
    if d.get("logo_url") and not d["logo_url"].startswith("https://"):
        raise HTTPException(422, "logo_url must be an https URL")
    with session_scope() as s:
        o = s.get(Org, c.org_id)
        o.settings = {**(o.settings or {}), **d}
        audit(s, c.org_id, c.actor, "workspace.branding_updated", "", d)
    return {"ok": True}
