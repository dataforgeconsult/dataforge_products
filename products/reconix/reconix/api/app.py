"""FastAPI application. Interactive docs at /docs (Swagger) and /redoc; OpenAPI at /openapi.json."""
from __future__ import annotations

import logging

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, Gauge, generate_latest
from sqlalchemy import text

from .. import __version__, licensing
from ..settings import get_settings
from ..store import repository as repo
from ..store.db import get_engine, init_db
from .deps import require_api_key
from .routers import ai, connections, recons, runs, schedules, tools, uploads

log = logging.getLogger(__name__)
RUNS_GAUGE = Gauge("reconix_runs", "Runs by status", ["status"])

app = FastAPI(
    title="Reconix API",
    version=__version__,
    description="Configurable multi-leg reconciliation platform on Apache Spark, with AI assistance.",
)
_s = get_settings()
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in _s.cors_origins.split(",")],
                   allow_methods=["*"], allow_headers=["*"])
for r in (recons.router, runs.router, schedules.router, connections.router, ai.router, tools.router, uploads.router):
    app.include_router(r)


@app.on_event("startup")
def _startup() -> None:
    init_db()
    licensing.current()  # verify the licence once at start-up and log its status


@app.exception_handler(licensing.LicenseError)
def _licence_error(_request, exc: licensing.LicenseError):
    lic = licensing.current()
    return JSONResponse(status_code=403, content={"detail": str(exc), "code": exc.code, "feature": exc.feature,
                                                  "edition": lic.edition, "edition_name": lic.name})


@app.get("/api/v1/license", tags=["ops"])
def license_info(_: str = Depends(require_api_key)):
    """Installed edition, its limits with current usage, included features and licence status."""
    from .. import scheduler

    active = repo.list_recons(active_only=True)
    legs = [len(repo.get_config(r["recon_id"])[0].legs) for r in active]
    usage = {"active_recons": len(active), "legs_per_recon": max(legs) if legs else 0,
             "schedules": len(scheduler.list_schedules(enabled=True)),
             "concurrent_runs": repo.run_status_counts().get("RUNNING", 0)}
    return licensing.summary(usage=usage)


@app.get("/health", tags=["ops"])
def health():
    return {"status": "ok", "version": __version__}


@app.get("/ready", tags=["ops"])
def ready():
    with get_engine().connect() as c:
        c.execute(text("SELECT 1"))
    return {"status": "ready"}


@app.get("/metrics", tags=["ops"], response_class=PlainTextResponse)
def metrics():
    for status, n in repo.run_status_counts().items():
        RUNS_GAUGE.labels(status=status).set(n)
    return PlainTextResponse(generate_latest().decode(), media_type=CONTENT_TYPE_LATEST)


# ---------------------------------------------------------------- web UI (single image: API + console)
import os as _os
from pathlib import Path as _Path

from fastapi import Request as _Request
from fastapi.responses import FileResponse as _FileResponse, JSONResponse as _JSONResponse


def _ui_dir() -> _Path | None:
    cands = [_s.ui_dir, _os.environ.get("RECONIX_UI_DIR", ""), str(_Path(__file__).resolve().parents[2] / "ui" / "dist"),
             "/opt/reconix/ui"]
    for c in cands:
        if c and (_Path(c) / "index.html").is_file():
            return _Path(c)
    return None


@app.get("/api/v1/ui/config", tags=["ops"])
def ui_config():
    """Public branding/config for the console (no auth: needed by the login screen)."""
    s = get_settings()
    return {"brand_name": s.ui_brand_name, "product_name": s.ui_product_name, "logo_url": s.ui_logo_url,
            "version": __version__, "auth_required": bool(s.api_key_list), "env": s.env_name,
            "edition": {"id": licensing.current().edition, "name": licensing.current().name,
                        "status": licensing.current().status, "message": licensing.current().message}}


@app.get("/{full_path:path}", include_in_schema=False)
def _spa(full_path: str, request: _Request):
    if full_path.startswith(("api/", "docs", "redoc", "openapi.json", "health", "ready", "metrics")):
        return _JSONResponse({"detail": "Not Found"}, status_code=404)
    root = _ui_dir()
    if root is None:
        return _JSONResponse({"detail": "UI not built. Run `npm ci && npm run build` in ui/ (the Docker image does this)."},
                             status_code=404)
    brand_dir = _os.environ.get("RECONIX_UI_BRAND_DIR")  # mount a logo here (e.g. k8s ConfigMap)
    if brand_dir and full_path.startswith("brand/"):
        p = (_Path(brand_dir) / full_path[len("brand/"):]).resolve()
        if str(p).startswith(str(_Path(brand_dir).resolve())) and p.is_file():
            return _FileResponse(p)
    p = (root / full_path).resolve()
    if full_path and str(p).startswith(str(root.resolve())) and p.is_file():
        headers = {"Cache-Control": "public, max-age=31536000, immutable"} if full_path.startswith("assets/") else {}
        return _FileResponse(p, headers=headers)
    return _FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})
