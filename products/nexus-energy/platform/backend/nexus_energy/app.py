"""FastAPI application: API, security headers, request logging, SPA hosting."""
from __future__ import annotations

import logging
import time
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .db import init_db
from .routers import admin, auth, console, inbound, org, public
from .settings import get_settings, is_production

log = logging.getLogger("nxe")


def create_app() -> FastAPI:
    st = get_settings()
    logging.basicConfig(level=st.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if is_production() and not st.secret_key:
        raise RuntimeError("NXE_SECRET_KEY is required when NXE_ENV_NAME=production")
    from contextlib import asynccontextmanager

    def _startup():
        init_db()
        if st.superadmin_emails:
            from sqlalchemy import func, select

            from .db import User, session_scope

            with session_scope() as s:
                for u in s.execute(select(User).where(func.lower(User.email).in_([e.lower() for e in st.superadmin_emails]))).scalars():
                    u.is_superadmin = True


    @asynccontextmanager
    async def lifespan(_app):
        _startup()
        yield

    app = FastAPI(lifespan=lifespan, title=f"{st.product_name} API", version=__version__,
                  description="Energy operations intelligence across the value chain: predictive maintenance and production (Optimus-PROD), reservoir "
                              "forecasting and prospectivity (Reservoir AI), flaring compliance and carbon (Flare-Guard), pipeline leak, interference and "
                              "corrosion monitoring (Sentinel-PIPE), tanker distribution on a signed ledger (Fuel-Chain) and distribution revenue "
                              "assurance (Revenue-Shield).\n\nConsole endpoints (`/api/c`) need a session or `X-API-Key: nxe_...`. Field devices post to "
                              "`/api/ingest/{workspace}/{stream}` with `X-Device-Code` and `X-Device-Key`.",
                  docs_url="/api/docs", redoc_url="/api/redoc", openapi_url="/api/openapi.json")
    if st.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=st.cors_origins, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

    @app.middleware("http")
    async def headers(request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        t0 = time.perf_counter()
        resp = await call_next(request)
        ms = (time.perf_counter() - t0) * 1000
        resp.headers["X-Request-ID"] = rid
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        resp.headers["Permissions-Policy"] = "camera=(self), microphone=(), geolocation=(self)"
        if st.cookie_secure:
            resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if not request.url.path.startswith("/api/docs"):
            resp.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
                                                       "script-src 'self'; connect-src 'self'; frame-ancestors 'none'")
        if request.url.path.startswith("/api/"):
            log.info("%s %s %s %.0fms rid=%s", request.method, request.url.path, resp.status_code, ms, rid)
        return resp

    @app.exception_handler(StarletteHTTPException)
    async def http_err(request: Request, exc: StarletteHTTPException):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        log.exception("unhandled error on %s", request.url.path)
        return JSONResponse({"detail": "Something went wrong on our side. The error has been logged."}, status_code=500)

    for r in (public.router, inbound.router, auth.router, org.router, console.router, admin.router):
        app.include_router(r)

    web = st.resolved_web_dir()

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found")
        if web is None:
            return JSONResponse({"detail": "Web app not built. Run `npm run build` in web/ or use the API at /api/docs."}, status_code=404)
        f = (web / path).resolve()
        if path and f.is_file() and str(f).startswith(str(web.resolve())):
            cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            return FileResponse(f, headers={"Cache-Control": cache})
        return FileResponse(web / "index.html", headers={"Cache-Control": "no-cache"})

    return app


app = create_app()
