"""Template preview / formatting utilities."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ...config.loader import parse_config_text, load_config
from ...config.models import ReconConfig
from ...templating import TemplateRenderError, deep_render, jsonable, mask, render, resolve_variables
from ..deps import require_api_key

router = APIRouter(prefix="/api/v1/tools", tags=["tools"])


def render_preview(cfg: ReconConfig, params: Optional[dict[str, Any]] = None, run_id: str = "preview") -> dict[str, Any]:
    builtins = {"recon_id": cfg.recon_id, "recon_name": cfg.name, "run_id": run_id, "version": 0,
                "run_ts": datetime.utcnow(), "attempt": 1,
                "scheduled_at": None, "schedule_id": None}
    p = resolve_variables({**cfg.parameters, **(params or {})}, builtins)
    base = {**builtins, **p}
    v = resolve_variables(cfg.variables, base)
    ctx = {**base, **v}
    ctx.setdefault("business_date", ctx.get("run_date"))
    datasets = {}
    for d in cfg.datasets:
        r = deep_render(d.model_dump(by_alias=True, exclude_none=True), {**ctx, "this": "__THIS__"})
        datasets[d.name] = mask({k: r.get(k) for k in ("connector", "query", "table", "path", "filter", "options", "transforms") if r.get(k)})
    sinks = {}
    for leg in cfg.legs:
        out = leg.output if any(getattr(leg.output, c) for c in ("exceptions", "forward_unmatched", "backward_unmatched",
                                                                 "mismatched", "duplicates", "matched")) else cfg.default_output
        for cat in ("exceptions", "forward_unmatched", "backward_unmatched", "mismatched", "duplicates", "matched"):
            sk = getattr(out, cat)
            if sk:
                r = deep_render(sk.model_dump(exclude_none=True), {**ctx, "leg": leg.name, "category": cat})
                sinks[f"{leg.name}.{cat}"] = mask(r)
    return {"parameters": jsonable(p), "variables": jsonable(v), "datasets": datasets, "sinks": sinks,
            "stage_order": cfg.stage_order()}


class RenderRequest(BaseModel):
    template: str
    context: dict[str, Any] = Field(default_factory=dict)
    variables: dict[str, Any] = Field(default_factory=dict)


class PreviewRequest(BaseModel):
    config: Optional[str] = Field(None, description="YAML/JSON recon definition")
    params: dict[str, Any] = Field(default_factory=dict)


@router.post("/render")
def render_template(req: RenderRequest, _: str = Depends(require_api_key)):
    """Render any template string (query, date format, concatenation) with optional variables."""
    try:
        ctx = dict(req.context)
        ctx.update(resolve_variables(req.variables, ctx))
        return {"result": render(req.template, ctx), "variables": jsonable({k: ctx[k] for k in req.variables})}
    except TemplateRenderError as e:
        raise HTTPException(422, str(e))


@router.post("/preview")
def preview_config(req: PreviewRequest, _: str = Depends(require_api_key)):
    """Resolve parameters/variables and show the rendered queries, paths and sinks of a recon definition."""
    try:
        return render_preview(load_config(parse_config_text(req.config or "")), req.params)
    except Exception as e:
        raise HTTPException(422, str(e))


@router.get("/ssh-check")
def ssh_check(hosts: Optional[str] = None, user: Optional[str] = None, _: str = Depends(require_api_key)):
    """Verify SSH launch mode: connectivity to each Spark master/edge host and remote reconix/pyspark versions."""
    from ...remote import SSHError, SSHLauncher

    try:
        return {"results": SSHLauncher(overrides={"ssh_hosts": hosts, "ssh_user": user}).check()}
    except SSHError as e:
        raise HTTPException(422, str(e))
