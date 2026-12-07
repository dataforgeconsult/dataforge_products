"""Upload a file as a reconciliation source, and preview bank statements with filters and fuzzy search."""
from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool

from ... import uploads
from ...config.models import NAME_RE, StatementOptions
from ...connections import store
from ...connections.catalog import JDBC_TYPES, OBJECT_TYPES
from ...settings import get_settings
from ...store.repository import NotFound
from ..deps import require_api_key

router = APIRouter(prefix="/api/v1", tags=["uploads"])


def _stmt_opts(raw: Optional[str]) -> StatementOptions:
    try:
        return StatementOptions.model_validate(json.loads(raw) if raw else {})
    except Exception as e:
        raise HTTPException(422, f"statement options: {e}")


def _fail(e: Exception):
    if isinstance(e, uploads.UploadError):
        raise HTTPException(e.status, str(e))
    if isinstance(e, NotFound):
        raise HTTPException(404, str(e))
    from ...statements import StatementError

    if isinstance(e, StatementError):
        raise HTTPException(422, str(e))
    from ...connections.drivers import DiscoveryError

    if isinstance(e, DiscoveryError):
        raise HTTPException(400, str(e))
    from ... import licensing

    if isinstance(e, licensing.LicenseError):
        raise e
    raise HTTPException(502, f"upload failed: {type(e).__name__}: {e}")


@router.get("/uploads/options")
def upload_options(_: str = Depends(require_api_key)):
    """Where files can go: the Reconix server (with its size limit) and every saved file store or database."""
    s = get_settings()
    conns = store.list_all()
    return {
        "server": {"label": "Reconix server", "max_mb": s.upload_max_mb_local, "folder": s.upload_dir},
        "max_mb": s.upload_max_mb,
        "file_stores": [{"name": c["name"], "type": c["type"]} for c in conns if c["type"] in OBJECT_TYPES],
        "databases": [{"name": c["name"], "type": c["type"]} for c in conns if c["type"] in JDBC_TYPES],
        "data_formats": sorted(set(uploads.DATA_FORMATS.values())),
        "statement_formats": ["pdf", "docx", "csv", "xlsx", "mt940", "camt053", "ofx"],
    }


@router.post("/uploads")
async def upload_source(
    file: UploadFile = File(..., description="The data file or bank statement"),
    destination: str = Form("server", description="server | connection | database"),
    connection: Optional[str] = Form(None, description="Saved connection for 'connection' or 'database'"),
    bucket: Optional[str] = Form(None),
    folder: Optional[str] = Form(None, description="Folder / key prefix (server and file stores)"),
    table: Optional[str] = Form(None, description="Target table for 'database'"),
    mode: str = Form("create", description="database: create | replace | append"),
    database: Optional[str] = Form(None),
    kind: Optional[str] = Form(None, description="data | statement (detected when empty)"),
    dataset_name: Optional[str] = Form(None),
    sheet: Optional[str] = Form(None, description="Excel sheet"),
    statement: Optional[str] = Form(None, description="JSON StatementOptions (reading options and filters)"),
    _: str = Depends(require_api_key),
):
    """Store the file where the user chose and return a dataset definition for the recon form, with a preview."""
    if destination not in ("server", "connection", "database"):
        raise HTTPException(422, "destination must be server, connection or database")
    if destination != "server" and not connection:
        raise HTTPException(422, "choose a connection")
    st = None
    try:
        st = await uploads.stage(file, destination)
        k = uploads.kind_of(st.name, st.head(), kind)
        sopts = _stmt_opts(statement) if k == "statement" else None
        fmt = "statement" if k == "statement" else uploads.data_format(st.name)
        if k == "statement" and destination == "database":
            raise uploads.UploadError("bank statements are stored as files; choose the server or a file store")
        options = uploads.csv_options(st.head()) if fmt == "csv" else {}

        def work():
            nonlocal st, fmt, options
            pv = uploads.preview(st, k, fmt, options, sopts, sheet)
            if destination == "database":
                stored = uploads.to_database(st, connection, table or "", mode, fmt, options, sheet, database)
            else:
                if fmt == "excel":  # Spark reads CSV natively, not Excel
                    st = uploads.excel_to_csv(st, sheet)
                    fmt, options = "csv", {"header": "true", "delimiter": ","}
                stored = uploads.to_server(st, folder) if destination == "server" else \
                    uploads.to_object_store(st, connection, bucket, folder)
            name = dataset_name or uploads.SAFE.sub("_", st.name.rsplit(".", 1)[0]).strip("_").lower() or "uploaded"
            if not NAME_RE.match(name):
                name = "src_" + name
            ds = uploads.dataset_for(stored, k, fmt, options, name[:60],
                                     sopts.model_dump(exclude_defaults=True) if sopts else None, sheet)
            return {"file": st.name, "size": st.size, "kind": k, "format": fmt, "stored": stored, "dataset": ds,
                    "preview": pv}

        return await run_in_threadpool(work)
    except HTTPException:
        raise
    except Exception as e:
        _fail(e)
    finally:
        if st is not None:
            st.discard()


@router.post("/statements/preview")
async def preview_statement(
    file: UploadFile = File(...),
    statement: Optional[str] = Form(None, description="JSON StatementOptions: format, dates, filters, fuzzy search"),
    _: str = Depends(require_api_key),
):
    """Parse a statement without storing it: transactions after the filters, ranked by the fuzzy search if given."""
    st = None
    try:
        st = await uploads.stage(file, "server")
        sopts = _stmt_opts(statement)
        return await run_in_threadpool(lambda: uploads.preview(st, "statement", "statement", {}, sopts))
    except HTTPException:
        raise
    except Exception as e:
        _fail(e)
    finally:
        if st is not None:
            st.discard()


@router.post("/statements/preview-stored")
def preview_stored_statement(body: dict[str, Any], _: str = Depends(require_api_key)):
    """Re-read a statement already stored (server path or connection + bucket + path) with new filters / search."""
    sopts = StatementOptions.model_validate(body.get("statement") or {})
    try:
        if body.get("connection"):
            from ...connections import drivers

            spec = store.resolve(body["connection"])
            os_ = drivers.object_store(spec, 60)
            b = body.get("bucket") or drivers.default_bucket(spec) or ""
            size = os_.size(b, body["path"])
            if size > uploads.limit_bytes("server"):
                raise uploads.UploadError("statement too large to preview", 413)
            data, name = os_.read(b, body["path"], 0, size - 1), body["path"].rsplit("/", 1)[-1]
        else:
            import os

            p = os.path.realpath(str(body.get("path", "")).removeprefix("file://"))
            base = os.path.realpath(get_settings().upload_dir)
            if not p.startswith(base + os.sep):
                raise uploads.UploadError("only files in the upload folder can be previewed without a connection", 403)
            with open(p, "rb") as f:
                data, name = f.read(), os.path.basename(p)
        from ... import statements

        rows, summary = statements.read_statements([(name, data)], sopts)
        cols = statements.COLUMNS + (["search_score"] if rows and "search_score" in rows[0] else [])
        return {"columns": [{"name": c, "type": "string"} for c in cols],
                "rows": [uploads._json_row(r, cols) for r in rows[:500]], "summary": summary, "total": len(rows)}
    except Exception as e:
        _fail(e)


@router.post("/fuzzy/score")
def fuzzy_score(body: dict[str, Any], _: str = Depends(require_api_key)):
    """Try the fuzzy matcher: similarity of two texts by each method (0..1)."""
    from ... import fuzzy

    a, b = str(body.get("a", "")), str(body.get("b", ""))
    return {m: fuzzy.score(a, b, m) for m in fuzzy.METHODS}
