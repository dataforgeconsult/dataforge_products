"""AI features: run reports, FRD -> config drafts (review workflow), historical insights."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from ...ai import config_gen
from ...ai.gateway import AIGateway, AIGatewayError
from ...ai.insights import history_stats, recon_insights
from ...ai.reports import generate_run_report
from ...store import repository as repo
from ... import licensing
from ..deps import require_api_key

router = APIRouter(prefix="/api/v1/ai", tags=["ai"])
MAX_UPLOAD = 25 * 1024 * 1024


def _gw_error(e: Exception) -> HTTPException:
    return HTTPException(502, f"AI gateway error: {e}")


@router.get("/models")
def models(_: str = Depends(require_api_key)):
    """Models available on the gateway (falls back to the configured list)."""
    from ...settings import get_settings

    try:
        return {"available": AIGateway().list_models(), "configured": get_settings().ai_models}
    except Exception as e:
        return {"available": None, "configured": get_settings().ai_models, "error": str(e)}


@router.post("/runs/{run_id}/report")
async def create_run_report(run_id: str, model: Optional[str] = None, _: str = Depends(require_api_key)):
    licensing.require_feature("ai_reports")
    try:
        return await run_in_threadpool(generate_run_report, run_id, model)
    except repo.NotFound as e:
        raise HTTPException(404, str(e))
    except AIGatewayError as e:
        raise _gw_error(e)


@router.get("/runs/{run_id}/report")
def get_run_report(run_id: str, _: str = Depends(require_api_key)):
    r = repo.latest_ai_report(run_id=run_id)
    if not r:
        raise HTTPException(404, "no AI report for this run yet (POST to generate)")
    return r


@router.get("/recons/{recon_id}/insights")
async def insights(recon_id: str, days: int = 30, model: Optional[str] = None, narrative: bool = True,
                   _: str = Depends(require_api_key)):
    """Historical statistics, anomalies, recurring issues and alerts + AI narrative."""
    if not licensing.current().has("ai_insights"):
        try:
            return {"stats": history_stats(recon_id, days), "narrative": None,
                    "error": f"AI insights are not included in the {licensing.current().name} edition"}
        except repo.NotFound as e:
            raise HTTPException(404, str(e))
    try:
        return await run_in_threadpool(recon_insights, recon_id, days, model, narrative)
    except repo.NotFound as e:
        raise HTTPException(404, str(e))
    except AIGatewayError as e:
        return {"stats": history_stats(recon_id, days), "narrative": None, "error": str(e)}


@router.post("/drafts", status_code=201)
async def create_draft(file: UploadFile = File(..., description="FRD/PRD: pdf, docx, md, txt, xlsx"),
                       model: Optional[str] = Form(None), hint: Optional[str] = Form(None),
                       recon_id: Optional[str] = Form(None), user: str = Depends(require_api_key)):
    licensing.require_feature("ai_drafts")
    data = await file.read()
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "document too large (25 MB max)")
    try:
        return await run_in_threadpool(config_gen.generate_config_draft, file.filename or "document.txt", data,
                                       model, hint, user, recon_id)
    except AIGatewayError as e:
        raise _gw_error(e)
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.get("/drafts")
def list_drafts(status: Optional[str] = None, _: str = Depends(require_api_key)):
    return repo.list_drafts(status)


@router.get("/drafts/{draft_id}")
def get_draft(draft_id: str, include_source: bool = False, _: str = Depends(require_api_key)):
    try:
        return repo.get_draft(draft_id, include_source)
    except repo.NotFound:
        raise HTTPException(404, "draft not found")


class DraftEdit(BaseModel):
    config_yaml: str


class Review(BaseModel):
    comment: Optional[str] = None


@router.put("/drafts/{draft_id}")
def edit_draft(draft_id: str, body: DraftEdit, user: str = Depends(require_api_key)):
    """Reviewer edits the generated YAML; it is re-validated and errors returned in validation_errors."""
    try:
        return config_gen.edit_draft(draft_id, body.config_yaml, user)
    except repo.NotFound:
        raise HTTPException(404, "draft not found")
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.post("/drafts/{draft_id}/approve", status_code=201)
def approve(draft_id: str, body: Review = Body(default=Review()), user: str = Depends(require_api_key)):
    """Creates the recon (or a new version) from the reviewed draft."""
    try:
        return config_gen.approve_draft(draft_id, user, body.comment)
    except repo.NotFound:
        raise HTTPException(404, "draft not found")
    except licensing.LicenseError:
        raise
    except Exception as e:
        raise HTTPException(422, f"draft cannot be approved: {e}")


@router.post("/drafts/{draft_id}/reject")
def reject(draft_id: str, body: Review = Body(default=Review()), user: str = Depends(require_api_key)):
    return config_gen.reject_draft(draft_id, user, body.comment)
