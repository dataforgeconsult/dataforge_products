"""Recon definitions: create, version, validate, list, enable/disable."""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from pydantic import ValidationError

from ...config.loader import config_json_schema, load_config, parse_config_text, to_yaml
from ...store import repository as repo
from ..deps import require_api_key
from .tools import render_preview

router = APIRouter(prefix="/api/v1/recons", tags=["recons"])


async def _read_config(request: Request) -> dict[str, Any]:
    body = (await request.body()).decode("utf-8")
    if not body.strip():
        raise HTTPException(400, "empty body; send YAML (text/yaml) or JSON")
    try:
        data = parse_config_text(body)
    except Exception as e:
        raise HTTPException(400, f"cannot parse body: {e}")
    if isinstance(data, dict) and "config" in data and isinstance(data["config"], (dict, str)):
        cfg = data["config"]
        return parse_config_text(cfg) if isinstance(cfg, str) else cfg
    return data


def _validate(data: dict[str, Any]):
    try:
        return load_config(data)
    except ValidationError as e:
        raise HTTPException(422, {"message": "invalid recon configuration",
                                  "errors": [{"loc": ".".join(map(str, x["loc"])), "msg": x["msg"]} for x in e.errors()]})
    except ValueError as e:
        raise HTTPException(422, {"message": str(e)})


@router.get("/schema")
def schema():
    """JSON schema of a recon definition (for UI form builders)."""
    return config_json_schema()


@router.post("/validate")
async def validate(request: Request, _: str = Depends(require_api_key)):
    cfg = _validate(await _read_config(request))
    return {"valid": True, "recon_id": cfg.recon_id, "stage_order": cfg.stage_order(), "preview": render_preview(cfg)}


@router.post("", status_code=201)
async def create_or_version(request: Request, comment: Optional[str] = Query(None), user: str = Depends(require_api_key)):
    """Create a recon, or add a new version if recon_id already exists. Body: YAML or JSON."""
    cfg = _validate(await _read_config(request))
    return repo.save_recon(cfg, created_by=user, comment=comment, source="api")


@router.get("")
def list_recons(active_only: bool = False, tag: Optional[str] = None, _: str = Depends(require_api_key)):
    return repo.list_recons(active_only, tag)


@router.get("/{recon_id}")
def get_recon(recon_id: str, version: Optional[int] = None, fmt: str = Query("json", pattern="^(json|yaml)$"),
              _: str = Depends(require_api_key)):
    try:
        cfg, v = repo.get_config(recon_id, version)
        rec = repo.get_recon(recon_id)
    except repo.NotFound as e:
        raise HTTPException(404, str(e))
    return {**rec, "version": v,
            "config": to_yaml(cfg) if fmt == "yaml" else cfg.model_dump(mode="json", by_alias=True, exclude_none=True)}


@router.put("/{recon_id}")
async def update_recon(recon_id: str, request: Request, comment: Optional[str] = Query(None),
                       user: str = Depends(require_api_key)):
    data = await _read_config(request)
    data["recon_id"] = recon_id
    cfg = _validate(data)
    try:
        repo.get_recon(recon_id)
    except repo.NotFound as e:
        raise HTTPException(404, str(e))
    return repo.save_recon(cfg, created_by=user, comment=comment, source="api")


@router.get("/{recon_id}/versions")
def versions(recon_id: str, _: str = Depends(require_api_key)):
    return repo.list_versions(recon_id)


@router.post("/{recon_id}/enable")
def enable(recon_id: str, _: str = Depends(require_api_key)):
    repo.set_recon_active(recon_id, True)
    return {"recon_id": recon_id, "active": True}


@router.post("/{recon_id}/disable")
def disable(recon_id: str, _: str = Depends(require_api_key)):
    repo.set_recon_active(recon_id, False)
    return {"recon_id": recon_id, "active": False}


@router.post("/{recon_id}/preview")
def preview(recon_id: str, params: dict[str, Any] = Body(default_factory=dict), _: str = Depends(require_api_key)):
    """Rendered queries / paths / sinks for given runtime parameters (no data is read)."""
    cfg, _v = repo.get_config(recon_id)
    return render_preview(cfg, params)


@router.get("/{recon_id}/alerts")
def alerts(recon_id: str, unacked_only: bool = False, limit: int = 100, _: str = Depends(require_api_key)):
    return repo.list_alerts(recon_id=recon_id, unacked_only=unacked_only, limit=limit)
