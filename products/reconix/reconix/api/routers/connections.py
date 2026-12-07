"""Connections, connector catalog and live discovery (test / browse / columns / preview) for the UI."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from ...connections import drivers, store
from ...connections.catalog import OBJECT_TYPES, public_catalog
from ...settings import get_settings
from ...store.repository import NotFound
from ...templating import TemplateRenderError, deep_render, resolve_variables
from ..deps import require_api_key

router = APIRouter(prefix="/api/v1", tags=["connections"])


class ConnectionIn(BaseModel):
    name: str
    type: str
    values: dict[str, Any] = Field(default_factory=dict, description="Field values per the catalog (secrets included)")
    description: Optional[str] = None
    tags: list[str] = Field(default_factory=list)


class ConnectionUpdate(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict, description="Masked or empty secret values keep the stored secret")
    description: Optional[str] = None
    tags: Optional[list[str]] = None


class InlineSpec(BaseModel):
    type: str
    values: dict[str, Any] = Field(default_factory=dict)
    name: Optional[str] = Field(None, description="When editing a saved connection: unchanged secrets come from it")


class DiscoverIn(BaseModel):
    action: str = Field(..., description="test | databases | schemas | tables | columns | preview | buckets | list | topics")
    ref: dict[str, Any] = Field(default_factory=dict)
    limit: int = 20
    connection: Optional[Any] = Field(None, description="Saved name or inline spec (only for /connections/discover)")


def _err(e: Exception) -> HTTPException:
    from ... import licensing

    if isinstance(e, licensing.LicenseError):
        raise e  # answered as 403 by the app's licence handler
    if isinstance(e, NotFound):
        return HTTPException(404, str(e))
    if isinstance(e, (store.ConnectionError_, ValueError, drivers.DiscoveryError)):
        return HTTPException(422, str(e))
    return HTTPException(500, str(e))


async def _discover(spec_or_name: Any, action: str, ref: dict, limit: int, record_name: Optional[str] = None) -> dict:
    try:
        spec = store.resolve(spec_or_name)
    except Exception as e:
        raise _err(e)
    timeout = get_settings().discovery_timeout_seconds
    try:
        res = await run_in_threadpool(drivers.run, spec, action, ref, min(limit, 500), timeout)
        if action == "test" and record_name:
            store.record_test(record_name, True, res.get("message", "ok"))
        return res
    except drivers.DiscoveryError as e:
        if action == "test":
            if record_name:
                store.record_test(record_name, False, str(e))
            return {"ok": False, "action": action, "message": str(e)}
        raise HTTPException(422, str(e))


@router.get("/connectors/catalog", tags=["connections"])
def catalog():
    """Connection types with their form fields, dataset/sink connector choices and file formats."""
    return public_catalog()


@router.get("/connections")
def list_connections(type: Optional[str] = None, _: str = Depends(require_api_key)):
    return store.list_all(type)


@router.post("/connections", status_code=201)
def create_connection(body: ConnectionIn, user: str = Depends(require_api_key)):
    try:
        return store.create(body.name, body.type, body.values, body.description, body.tags, user)
    except Exception as e:
        raise _err(e)


@router.get("/connections/{name}")
def get_connection(name: str, _: str = Depends(require_api_key)):
    try:
        return store.get_public(name)
    except Exception as e:
        raise _err(e)


@router.put("/connections/{name}")
def update_connection(name: str, body: ConnectionUpdate, _: str = Depends(require_api_key)):
    try:
        return store.update(name, body.values, body.description, body.tags)
    except Exception as e:
        raise _err(e)


@router.delete("/connections/{name}", status_code=204)
def delete_connection(name: str, _: str = Depends(require_api_key)):
    try:
        store.delete(name)
    except Exception as e:
        raise _err(e)


@router.post("/connections/test")
async def test_inline(body: InlineSpec, _: str = Depends(require_api_key)):
    """Test connection details before saving them."""
    errs = store.validate_required(body.type, body.values) if body.type in store.BY_TYPE else [f"unknown type {body.type}"]
    if errs and not body.name:
        return {"ok": False, "action": "test", "message": "; ".join(errs)}
    return await _discover(body.model_dump(), "test", {}, 1)


@router.post("/connections/discover")
async def discover_inline(body: DiscoverIn, _: str = Depends(require_api_key)):
    if body.connection is None:
        raise HTTPException(422, "connection (name or inline spec) is required")
    return await _discover(body.connection, body.action, body.ref, body.limit)


@router.post("/connections/{name}/test")
async def test_saved(name: str, _: str = Depends(require_api_key)):
    return await _discover(name, "test", {}, 1, record_name=name)


@router.post("/connections/{name}/discover")
async def discover_saved(name: str, body: DiscoverIn, _: str = Depends(require_api_key)):
    return await _discover(name, body.action, body.ref, body.limit)


# ---------------------------------------------------------------------------- dataset columns for the wizard
class DatasetColumnsIn(BaseModel):
    config: dict[str, Any] = Field(..., description="Draft recon config (may be incomplete)")
    dataset: str
    params: dict[str, Any] = Field(default_factory=dict)


def _draft_context(cfg: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    builtins = {"recon_id": cfg.get("recon_id") or "draft", "recon_name": cfg.get("name") or "draft", "run_id": "preview",
                "version": 0, "run_ts": datetime.utcnow(), "attempt": 1, "scheduled_at": None, "schedule_id": None}
    p = resolve_variables({**(cfg.get("parameters") or {}), **params}, builtins)
    ctx = {**builtins, **p}
    ctx.update(resolve_variables(cfg.get("variables") or {}, ctx))
    ctx.setdefault("business_date", ctx.get("run_date"))
    return ctx


_ALIAS = re.compile(r"\s+as\s+`?([A-Za-z_][A-Za-z0-9_]*)`?\s*$", re.I)


def _apply_shape(cols: list[dict], ds: dict[str, Any]) -> list[dict]:
    """Reflect column_formats renames, derived columns and select into the discovered column list."""
    out = [dict(c) for c in cols]
    for cf in ds.get("column_formats") or []:
        for c in out:
            if c["name"] == cf.get("column"):
                if cf.get("type"):
                    c["type"] = cf["type"]
                if cf.get("rename_to"):
                    c["name"] = cf["rename_to"]
    for name in (ds.get("derived_columns") or {}):
        if not any(c["name"] == name for c in out):
            out.append({"name": name, "type": "derived"})
    if ds.get("select"):
        sel = []
        for e in ds["select"]:
            m = _ALIAS.search(e)
            n = m.group(1) if m else e.strip().strip("`").split(".")[-1]
            if n == "*":
                sel += out
            else:
                sel.append(next((c for c in out if c["name"] == n), {"name": n, "type": "expr"}))
        out = sel
    return out


class DraftContextIn(BaseModel):
    config: dict[str, Any]
    params: dict[str, Any] = Field(default_factory=dict)


@router.post("/discovery/context")
def draft_context(body: DraftContextIn, _: str = Depends(require_api_key)):
    """Resolve parameters + variables of a draft recon (wizard live preview). Errors are returned per variable."""
    from ...templating import jsonable

    try:
        return {"ok": True, "values": jsonable(_draft_context(body.config, body.params))}
    except TemplateRenderError as e:
        return {"ok": False, "error": str(e)}


@router.post("/discovery/dataset-columns")
async def dataset_columns(body: DatasetColumnsIn, _: str = Depends(require_api_key)):
    """Columns of one dataset in a draft recon (variables rendered), for leg/compare/output dropdowns."""
    cfg = body.config
    ds = next((d for d in cfg.get("datasets") or [] if d.get("name") == body.dataset), None)
    if ds is None:
        raise HTTPException(404, f"dataset {body.dataset} not in draft")
    try:
        ctx = _draft_context(cfg, body.params)
        r = deep_render({k: v for k, v in ds.items() if k not in ("transforms",)}, {**ctx, "this": "__THIS__"})
    except TemplateRenderError as e:
        raise HTTPException(422, f"cannot render dataset: {e}")
    c = r.get("connector")
    if c == "bank_statement":  # statements always have the same transaction columns
        from ...statements import SPARK_SCHEMA

        cols = [{"name": p.split()[0], "type": p.split()[1].lower()} for p in (x.strip() for x in SPARK_SCHEMA.split(", "))]
        return {"columns": _apply_shape(cols, r), "note": "Bank statement columns (the same for every statement format)"}
    if c in ("tempview", "sql", "table", "spark_format", "custom") or not r.get("connection"):
        # columns of SQL over other datasets are only known at run time: suggest columns of referenced datasets
        refs = [d["name"] for d in cfg.get("datasets") or []
                if d.get("name") != body.dataset and re.search(rf"\b({re.escape(d['name'])}|{re.escape(d.get('tempview') or d['name'])})\b", r.get("query") or "")]
        return {"columns": _apply_shape([], r), "derived_from": refs,
                "note": "Columns for this connector are resolved at run time; suggestions come from referenced datasets"}
    ref: dict[str, Any] = {}
    conn = store.resolve(r["connection"])
    if conn["type"] in OBJECT_TYPES:
        p = r.get("path")
        ref = {"bucket": r.get("bucket"), "path": p[0] if isinstance(p, list) else p, "format": r.get("format"),
               "options": r.get("options") or {}}
    elif c == "jdbc":
        if r.get("query"):
            ref = {"query": r["query"], "database": r.get("database")}
        else:
            t = r.get("table") or ""
            schema, _, table = t.rpartition(".")
            ref = {"table": table, "schema": schema or None, "database": r.get("database")}
    elif c == "kafka":
        ref = {"topic": r.get("topic") or (r.get("options") or {}).get("subscribe")}
    elif c == "mongodb":
        ref = {"database": r.get("database"), "collection": r.get("table")}
    elif c == "http":
        ref = {"path": r.get("path"), "records_path": (r.get("options") or {}).get("records_path")}
    res = await _discover(r["connection"], "columns", ref, 20)
    return {"columns": _apply_shape(res.get("columns") or [], r), "resolved_file": res.get("resolved_file"),
            "format": res.get("format")}
