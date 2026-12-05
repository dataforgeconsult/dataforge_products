"""Citizen-facing portal API (no sign-in) and the open data API.

  /api/public/{workspace}/...        portal data, grievances, whistleblowing, surveys, comments, record flags, USSD/SMS gateways
  /api/v1/{workspace}/...            open data API (National and Sovereign plans). Unkeyed calls are rate-limited per IP;
                                     an X-API-Key from the workspace raises the limit.
Only published, public data leaves through these routes: restricted contracts, unreviewed internal notes, sensitive cases,
unpublished rulings and personal data never do.
"""
from __future__ import annotations

import hmac
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel
from sqlalchemy import select

from ..db import Agency, ApiKey, Bill, BoardMember, Jurisdiction, Org, Survey, session_scope, to_dict
from ..deps import client_ip
from ..engines import citizen, executive, judicial, legislative, opendata, sectors
from ..plans import MODULES, flag
from ..security import limiter, sha256
from ..services import meter
from ..settings import get_settings

router = APIRouter(tags=["public portal & open data"])


class W:
    def __init__(self, o: Org):
        self.id, self.slug, self.name, self.plan = o.id, o.slug, o.name, o.plan
        self.modules = list(o.modules or [])
        self.settings = dict(o.settings or {})


def workspace(slug: str, request: Request) -> W:
    if not limiter.hit("pub:" + client_ip(request), get_settings().public_rate_per_minute, 60):
        raise HTTPException(429, "Too many requests. Please slow down.")
    with session_scope() as s:
        o = s.execute(select(Org).where(Org.slug == slug)).scalar_one_or_none()
        if not o or o.status not in ("trialing", "active"):
            raise HTTPException(404, "No such portal")
        return W(o)


def need(w: W, mid: str):
    if mid not in w.modules:
        raise HTTPException(404, "This portal doesn't publish that module")


# ------------------------------------------------------------------ portal home
@router.get("/api/public/{slug}")
def home(w: W = Depends(workspace)):
    with session_scope() as s:
        juris = [{"id": j.id, "name": j.name, "population": j.population} for j in s.execute(select(Jurisdiction).where(Jurisdiction.org_id == w.id).order_by(Jurisdiction.name)).scalars()]
        ags = [{"id": a.id, "code": a.code, "name": a.name, "arm": a.arm, "sector": a.sector} for a in s.execute(select(Agency).where(Agency.org_id == w.id).order_by(Agency.name)).scalars()]
    out: dict[str, Any] = {"slug": w.slug, "name": w.settings.get("brand_name") or w.name, "intro": w.settings.get("portal_intro", ""),
                           "brand_color": w.settings.get("brand_color", ""), "logo_url": w.settings.get("logo_url", "") if flag(w.plan, "white_label") else "",
                           "modules": [m for m in MODULES if m["id"] in w.modules], "jurisdictions": juris, "agencies": ags,
                           "open_api": flag(w.plan, "public_api"), "ussd": flag(w.plan, "ussd"),
                           "whistleblower_ready": "whistleblower" in w.modules and citizen.active_key(w.id) is not None}
    if "executive" in w.modules:
        b = executive.budget_summary(w.id, public=True)
        out["budget"] = b["totals"] | {"year": b.get("year")}
        out["flags"] = len(executive.anomalies(w.id, public=True))
    if "grievances" in w.modules:
        g = citizen.grievance_stats(w.id)
        out["grievances"] = {k: g[k] for k in ("total", "open", "closure_30d", "avg_days_to_fix")}
    if "judicial" in w.modules:
        p = judicial.performance(w.id)
        out["judicial"] = {k: p[k] for k in ("pending", "avg_months_to_resolve", "disposal_rate")}
    if "legislative" in w.modules:
        out["bills_open_for_comment"] = sum(1 for b in legislative.bills(w.id) if b["comments_open"])
    return out


@router.get("/api/public/{slug}/pulse")
def pulse(days: int = 120, w: W = Depends(workspace)):
    need(w, "executive")
    return executive.pulse(w.id, min(days, 365), public=True)


# ------------------------------------------------------------------ executive
@router.get("/api/public/{slug}/budget")
def budget(year: Optional[int] = None, sector: str = "", w: W = Depends(workspace)):
    need(w, "executive")
    return executive.budget_summary(w.id, year, sector, public=True)


@router.get("/api/public/{slug}/contracts")
def contracts(sector: str = "", q: str = "", flagged: bool = False, w: W = Depends(workspace)):
    need(w, "executive")
    return executive.contracts(w.id, sector, "", q, 60 if flagged else 0, public=True, limit=300)


@router.get("/api/public/{slug}/anomalies")
def anomalies(w: W = Depends(workspace)):
    need(w, "executive")
    return executive.anomalies(w.id, public=True)


# ------------------------------------------------------------------ legislative
@router.get("/api/public/{slug}/bills")
def bills(q: str = "", w: W = Depends(workspace)):
    need(w, "legislative")
    return legislative.bills(w.id, q)


@router.get("/api/public/{slug}/bills/{bid}")
def bill(bid: str, w: W = Depends(workspace)):
    need(w, "legislative")
    try:
        return legislative.bill_detail(w.id, bid, public=True)
    except KeyError:
        raise HTTPException(404, "Not found")


@router.get("/api/public/{slug}/members")
def members(w: W = Depends(workspace)):
    need(w, "legislative")
    return legislative.members(w.id)


class CommentIn(BaseModel):
    text: str
    stance: str = ""
    region: str = ""


@router.post("/api/public/{slug}/bills/{bid}/comments")
def comment(bid: str, body: CommentIn, request: Request, w: W = Depends(workspace)):
    need(w, "legislative")
    if not limiter.hit("cmt:" + client_ip(request), 10, 3600):
        raise HTTPException(429, "You've commented a lot in the last hour. Try again later.")
    try:
        return legislative.add_comment(w.id, bid, body.text, body.stance, body.region)
    except KeyError:
        raise HTTPException(404, "Not found")
    except PermissionError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


# ------------------------------------------------------------------ judicial and sectors
@router.get("/api/public/{slug}/courts")
def courts(w: W = Depends(workspace)):
    need(w, "judicial")
    return {**judicial.performance(w.id), "by_court": judicial.by_court(w.id)}


@router.get("/api/public/{slug}/rulings")
def rulings(q: str = "", judge: str = "", topic: str = "", w: W = Depends(workspace)):
    need(w, "judicial")
    return judicial.search_rulings(w.id, q, judge, topic, public=True)


@router.get("/api/public/{slug}/sector/{name}")
def sector(name: str, w: W = Depends(workspace)):
    need(w, name)
    if name == "health":
        return sectors.health(w.id)
    if name == "education":
        return sectors.education(w.id)
    if name == "infrastructure":
        return sectors.projects(w.id, "infrastructure")
    if name == "defense":
        return {**sectors.projects(w.id, "defense"), "contracts": executive.contracts(w.id, sector="defense", public=True),
                "reports": sectors.documents(w.id, "oversight_report", "defense", public=True)}
    raise HTTPException(404, "Unknown sector")


@router.get("/api/public/{slug}/governance")
def governance(w: W = Depends(workspace)):
    need(w, "governance")
    with session_scope() as s:
        board = [{"name": b.name, "seat": b.seat, "voting": b.voting, "term_end": to_dict(b)["term_end"]} for b in s.execute(select(BoardMember).where(BoardMember.org_id == w.id)).scalars()]
    return {"board": board, "documents": sectors.documents(w.id, "board_decision", public=True) + sectors.documents(w.id, "audit_report", public=True)}


# ------------------------------------------------------------------ grievances
class GrievanceIn(BaseModel):
    agency_id: Optional[str] = None
    jurisdiction_id: Optional[str] = None
    category: str
    description: str
    contact: str = ""


@router.post("/api/public/{slug}/grievances")
def file_grievance(body: GrievanceIn, request: Request, w: W = Depends(workspace)):
    need(w, "grievances")
    if not limiter.hit("griev:" + client_ip(request), 8, 3600):
        raise HTTPException(429, "Too many complaints from this network in the last hour")
    try:
        r = citizen.file_grievance(w.id, body.agency_id, body.category, body.description, "web", body.contact, body.jurisdiction_id)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return r


@router.get("/api/public/{slug}/grievances")
def grievance_board(w: W = Depends(workspace)):
    need(w, "grievances")
    st = citizen.grievance_stats(w.id)
    return {**st, "categories": citizen.CATEGORIES}


class TrackIn(BaseModel):
    code: str
    pin: str = ""


@router.post("/api/public/{slug}/grievances/track")
def track(body: TrackIn, request: Request, w: W = Depends(workspace)):
    need(w, "grievances")
    if not limiter.hit("track:" + client_ip(request), 30, 600):
        raise HTTPException(429, "Too many lookups")
    try:
        return citizen.track(w.id, body.code, body.pin)
    except KeyError:
        raise HTTPException(404, "No complaint with that code")


# ------------------------------------------------------------------ whistleblower (nothing identifying is stored or logged)
@router.get("/api/public/{slug}/whistle/key")
def whistle_key(w: W = Depends(workspace)):
    need(w, "whistleblower")
    k = citizen.active_key(w.id)
    if not k:
        raise HTTPException(503, "The secure channel is not set up yet")
    return k


class ReportIn(BaseModel):
    key_id: str
    envelope: dict[str, Any]
    category: str = "other"


@router.post("/api/public/{slug}/whistle/reports")
def whistle_submit(body: ReportIn, w: W = Depends(workspace)):
    need(w, "whistleblower")
    try:
        return citizen.submit_report(w.id, body.key_id, body.envelope, body.category)
    except ValueError as e:
        raise HTTPException(422, str(e))


class StatusIn(BaseModel):
    ref: str
    pin: str


@router.post("/api/public/{slug}/whistle/status")
def whistle_status(body: StatusIn, w: W = Depends(workspace)):
    need(w, "whistleblower")
    try:
        return citizen.report_status(w.id, body.ref, body.pin)
    except KeyError:
        raise HTTPException(404, "Reference or PIN not recognised")


# ------------------------------------------------------------------ scorecard
@router.get("/api/public/{slug}/survey")
def survey(w: W = Depends(workspace)):
    need(w, "scorecard")
    with session_scope() as s:
        sv = s.execute(select(Survey).where(Survey.org_id == w.id, Survey.active.is_(True)).order_by(Survey.created_at.desc()).limit(1)).scalar_one_or_none()
        active = {"id": sv.id, "title": sv.title, "questions": sv.questions} if sv else None
    results = citizen.scorecard(w.id)
    return {"active": active, "results": results["surveys"][:3]}


class SurveyIn(BaseModel):
    survey_id: str
    answers: dict[str, int]
    jurisdiction_id: Optional[str] = None


@router.post("/api/public/{slug}/survey")
def survey_submit(body: SurveyIn, request: Request, w: W = Depends(workspace)):
    need(w, "scorecard")
    if not limiter.hit(f"svy:{body.survey_id}:" + client_ip(request), 3, 86400):
        raise HTTPException(429, "Thanks, we already have your response")
    try:
        return citizen.submit_survey(w.id, body.survey_id, body.answers, body.jurisdiction_id)
    except KeyError:
        raise HTTPException(404, "Survey closed")
    except ValueError as e:
        raise HTTPException(422, str(e))


# ------------------------------------------------------------------ USSD and SMS gateways (Sovereign)
def _gateway_auth(request: Request, w: W, secret: str):
    if not flag(w.plan, "ussd"):
        raise HTTPException(404, "USSD and SMS are part of the Sovereign plan")
    if not secret:
        raise HTTPException(503, "Gateway secret not configured")
    given = request.query_params.get("key") or request.headers.get("x-gateway-key", "")
    if not hmac.compare_digest(given, secret):
        raise HTTPException(403, "Bad gateway key")


@router.post("/api/public/{slug}/ussd", response_class=PlainTextResponse)
async def ussd(request: Request, w: W = Depends(workspace)):
    _gateway_auth(request, w, get_settings().ussd_shared_secret)
    form = await request.form()
    return citizen.ussd(w.id, str(form.get("phoneNumber", "")), str(form.get("text", "")))


@router.post("/api/public/{slug}/sms", response_class=PlainTextResponse)
async def sms(request: Request, w: W = Depends(workspace)):
    """Inbound SMS: 'COMPLAIN <agency code> <message>' or 'STATUS <code>'. Reply text is returned for the aggregator to send."""
    _gateway_auth(request, w, get_settings().sms_shared_secret)
    form = await request.form()
    text = str(form.get("text") or form.get("Body") or "").strip()
    phone = str(form.get("from") or form.get("From") or "")
    parts = text.split(maxsplit=2)
    if parts and parts[0].upper() == "STATUS" and len(parts) > 1:
        try:
            t = citizen.track(w.id, parts[1])
            return f"{t['code']}: {t['status'].replace('_', ' ')}, office {t['agency']}. Due {t['due']}."
        except KeyError:
            return "Code not found. Check and try again."
    if parts and parts[0].upper() == "COMPLAIN" and len(parts) == 3:
        with session_scope() as s:
            a = s.execute(select(Agency).where(Agency.org_id == w.id, Agency.code == parts[1].upper())).scalar_one_or_none()
            aid = a.id if a else None
        r = citizen.file_grievance(w.id, aid, "Other", parts[2], "sms", phone)
        return f"Logged {r['code']} (PIN {r['pin']}). Text STATUS {r['code']} to check progress."
    return "To complain: COMPLAIN <OFFICE CODE> <message>. To check: STATUS <code>."


# ------------------------------------------------------------------ open data (catalogue on every plan; API v1 on National+)
@router.get("/api/public/{slug}/data")
def catalogue(w: W = Depends(workspace)):
    return {"datasets": opendata.catalogue(w.id, w.modules), "chain": opendata.verify_chain(w.id), "missing": opendata.missing_data(w.id),
            "api": flag(w.plan, "public_api")}


class FlagIn(BaseModel):
    dataset: str
    record_id: str
    reason: str


@router.post("/api/public/{slug}/data/flags")
def flag_record(body: FlagIn, request: Request, w: W = Depends(workspace)):
    if not limiter.hit("flag:" + client_ip(request), 20, 3600):
        raise HTTPException(429, "Too many flags")
    try:
        return opendata.flag_record(w.id, body.dataset, body.record_id, body.reason)
    except ValueError as e:
        raise HTTPException(422, str(e))


def api_workspace(slug: str, request: Request) -> W:
    key = request.headers.get("x-api-key")
    with session_scope() as s:
        o = s.execute(select(Org).where(Org.slug == slug)).scalar_one_or_none()
        if not o or o.status not in ("trialing", "active"):
            raise HTTPException(404, "No such workspace")
        if not flag(o.plan, "public_api"):
            raise HTTPException(404, "This workspace does not offer the open data API")
        limit, bucket = get_settings().public_rate_per_minute, "api:" + client_ip(request)
        if key:
            k = s.execute(select(ApiKey).where(ApiKey.key_hash == sha256(key), ApiKey.revoked_at.is_(None))).scalar_one_or_none()
            if k:
                limit, bucket = 6000, "apik:" + k.prefix
        meter(s, o.id, "open_api_calls")
        w = W(o)
    if not limiter.hit(bucket, limit, 60):
        raise HTTPException(429, "Rate limit exceeded. Request an API key for higher limits.")
    return w


@router.get("/api/v1/{slug}/datasets")
def v1_datasets(w: W = Depends(api_workspace)):
    return {"workspace": w.slug, "datasets": opendata.catalogue(w.id, w.modules)}


@router.get("/api/v1/{slug}/datasets/{dataset}")
def v1_dataset(dataset: str, format: str = "json", w: W = Depends(api_workspace)):
    if dataset not in opendata.available(w.id, w.modules):
        raise HTTPException(404, "Unknown dataset")
    pub = opendata.published_rows(w.id, dataset)
    if not pub:
        raise HTTPException(404, "This dataset has not been published yet")
    ver, data = pub
    if format == "csv":
        return PlainTextResponse(opendata.to_csv(data), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename={dataset}-v{ver['version']}.csv",
                                                                                       "X-Content-Hash": ver["content_hash"]})
    cat = next((c for c in opendata.catalogue(w.id, w.modules) if c["slug"] == dataset), {})
    return JSONResponse({"dataset": dataset, "version": ver["version"], "published_at": ver["published_at"], "content_hash": ver["content_hash"],
                         "chain_hash": ver["chain_hash"], "freshness": cat.get("freshness"), "reliability": cat.get("reliability"),
                         "license": "CC BY 4.0", "rows": data})


@router.get("/api/v1/{slug}/executive/spending")
def v1_spending(department: str = "", year: Optional[int] = None, w: W = Depends(api_workspace)):
    """PRD Appendix A: /v1/executive/spending?department=health&year=2025 -> budget vs actual breakdown."""
    need(w, "executive")
    b = executive.budget_summary(w.id, year, department if department in ("health", "education", "infrastructure", "defense", "general") else "")
    if department and department not in ("health", "education", "infrastructure", "defense", "general"):
        b["by_agency"] = [a for a in b["by_agency"] if department.lower() in a["agency"].lower()]
    return {"department": department or "all", **b}


@router.get("/api/v1/{slug}/verify/{dataset}")
def v1_verify(dataset: str, w: W = Depends(api_workspace)):
    return {**opendata.verify_current(w.id, dataset), "chain": opendata.verify_chain(w.id)}
