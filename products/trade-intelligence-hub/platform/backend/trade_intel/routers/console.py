"""Console API for the signed-in team (and API keys). Every route is gated by plan entitlement and role.
Field agents (role "agent") can only reach the field sync and their own profile."""
from __future__ import annotations

import csv
import io
import json
from datetime import timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..db import (Agent, BomLine, Capture, DataProduct, EdgeDevice, EmissionZone, FxRate, Material, MeshDomain, Org, PosHourly, Product, Region, Store,
                  session_scope, to_dict, utcnow)
from ..deps import Ctx, module, org_ctx, role_at_least
from ..engines import cash, counterfeit, emissions, field, mesh, promotions, retailers, stockout
from ..plans import plan
from ..security import random_token, sha256
from ..services import audit

router = APIRouter(prefix="/api/c", tags=["console"])


def _rows(content: bytes, name: str) -> list[dict[str, Any]]:
    if len(content) > 25 * 1024 * 1024:
        raise HTTPException(413, "File too large (25 MB max)")
    n = (name or "").lower()
    if n.endswith(".json"):
        d = json.loads(content)
        return d if isinstance(d, list) else d.get("records", d.get("rows", []))
    if n.endswith((".xlsx", ".xls")):
        import pandas as pd

        return pd.read_excel(io.BytesIO(content)).where(lambda x: x.notna(), None).to_dict("records")
    return list(csv.DictReader(io.StringIO(content.decode("utf-8-sig", errors="replace"))))


def _err(fn, *a, **k):
    try:
        return fn(*a, **k)
    except KeyError:
        raise HTTPException(404, "Not found")
    except ValueError as e:
        raise HTTPException(422, str(e))


def staff(c: Ctx = Depends(org_ctx)) -> Ctx:
    if c.role == "agent" and not c.is_superadmin:
        raise HTTPException(403, "Field agents use the field app")
    return c


def analyst(c: Ctx = Depends(role_at_least("analyst"))) -> Ctx:
    return c


TEMPLATES = {
    "products": {"title": "Product master", "columns": "sku,name,brand,category,pack,price,cost,weight_kg"},
    "agents": {"title": "Field agents", "columns": "code,name,phone,email,region,paga_account,opay_account"},
    "retailers": {"title": "Distributor customer list", "columns": "ref,name,phone,lat,lon,area,type"},
    "batches": {"title": "Batch codes for a registry", "columns": "code,sku,produced_at,expires_at,units,region"},
    "money": {"title": "Bank / mobile money statement", "columns": "reference,amount,account,received_at,narration"},
    "mesh_sales": {"title": "Data product: sales", "columns": "date,sku,name,market,warehouse,revenue,cost,units,currency"},
    "mesh_inventory": {"title": "Data product: inventory", "columns": "date,sku,name,warehouse,stock_units,daily_demand"},
    "shipments": {"title": "Shipments / bills of lading (route as 'lat lon;lat lon;...')", "columns": "bol,batch_code,sku,leg,mode,origin,destination,weight_kg,units,departed_at,declared_km,route"},
    "pos": {"title": "POS hourly sales", "columns": "store,sku,hour,units"},
}


# ================================================================== workspace-wide
@router.get("/templates")
def templates(c: Ctx = Depends(staff)):
    return TEMPLATES


@router.get("/overview")
def overview(c: Ctx = Depends(staff)):
    mods = c.org.get("modules") or []
    out: dict[str, Any] = {"modules": mods}
    with session_scope() as s:
        out["agents"] = s.scalar(select(func.count()).select_from(Agent).where(Agent.org_id == c.org_id)) or 0
        out["products"] = s.scalar(select(func.count()).select_from(Product).where(Product.org_id == c.org_id)) or 0
        out["regions"] = s.scalar(select(func.count()).select_from(Region).where(Region.org_id == c.org_id)) or 0
    if "field" in mods:
        out["field"] = field.overview(c.org_id)
    if "retailers" in mods:
        out["retailers"] = retailers.stats(c.org_id)
    if "counterfeit" in mods:
        st = counterfeit.stats(c.org_id)
        out["counterfeit"] = {k: st[k] for k in ("alerts_today", "open", "median_detection_minutes", "precision", "codes_registered")}
    if "cash" in mods:
        out["cash"] = cash.summary(c.org_id)
    if "mesh" in mods:
        out["mesh"] = mesh.stats(c.org_id)
    if "promotions" in mods:
        o = promotions.overview(c.org_id)
        out["promotions"] = {"live": sum(1 for p in o["promotions"] if p["status"] == "live"), "models": len(o["models"]),
                             "forecast_accuracy": o["forecast_accuracy"]}
    if "emissions" in mods:
        fp = emissions.footprint(c.org_id)
        out["emissions"] = {"total_tco2e": fp["total_tco2e"], "gps_share": fp["data_quality"].get("gps")}
    if "stockout" in mods:
        o = stockout.overview(c.org_id)
        out["stockout"] = {k: o[k] for k in ("open", "precision", "stores", "devices_silent")}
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


# ------------------------------------------------------------------ master data
class RegionIn(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=120)
    country: str = "NG"
    lat: Optional[float] = None
    lon: Optional[float] = None
    radius_km: float = 60


@router.get("/regions")
def regions(c: Ctx = Depends(staff)):
    with session_scope() as s:
        return [to_dict(r) for r in s.execute(select(Region).where(Region.org_id == c.org_id).order_by(Region.name)).scalars()]


@router.post("/regions")
def add_region(body: RegionIn, c: Ctx = Depends(role_at_least("admin"))):
    with session_scope() as s:
        r = s.execute(select(Region).where(Region.org_id == c.org_id, Region.code == body.code.upper())).scalar_one_or_none() or Region(org_id=c.org_id, code=body.code.upper())
        for k, v in body.model_dump().items():
            if k != "code":
                setattr(r, k, v)
        s.add(r)
        s.flush()
        audit(s, c.org_id, c.actor, "region.saved", r.code)
        return to_dict(r)


class AgentIn(BaseModel):
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=160)
    phone: str = ""
    email: str = ""
    region_id: Optional[str] = None
    wallets: list[dict[str, str]] = []
    active: bool = True


def _agent_limit(s, c: Ctx, adding: int = 1):
    limit = plan(c.org["plan"]).get("agents")
    if limit is not None:
        n = s.scalar(select(func.count()).select_from(Agent).where(Agent.org_id == c.org_id, Agent.active.is_(True))) or 0
        if n + adding > limit:
            raise HTTPException(402, f"Your plan includes {limit} active field agents. Deactivate one or upgrade under Settings > Billing.")


@router.post("/agents")
def save_agent(body: AgentIn, c: Ctx = Depends(role_at_least("admin"))):
    with session_scope() as s:
        a = s.execute(select(Agent).where(Agent.org_id == c.org_id, Agent.code == body.code.upper())).scalar_one_or_none()
        if (a is None or not a.active) and body.active:
            _agent_limit(s, c)
        a = a or Agent(org_id=c.org_id, code=body.code.upper())
        a.name, a.phone, a.email, a.region_id, a.wallets, a.active = body.name, body.phone, body.email.lower().strip(), body.region_id, body.wallets, body.active
        s.add(a)
        s.flush()
        audit(s, c.org_id, c.actor, "agent.saved", a.code)
        return to_dict(a)


@router.post("/agents/upload")
async def upload_agents(file: UploadFile = File(...), c: Ctx = Depends(role_at_least("admin"))):
    rows = _rows(await file.read(), file.filename or "")
    loaded, errors = 0, []
    with session_scope() as s:
        regs = {r.code.upper(): r.id for r in s.execute(select(Region).where(Region.org_id == c.org_id)).scalars()}
        new = [r for r in rows if r.get("code") and not s.execute(select(Agent.id).where(Agent.org_id == c.org_id, Agent.code == str(r["code"]).upper())).first()]
        _agent_limit(s, c, len(new))
        for i, r in enumerate(rows, start=1):
            if not r.get("code") or not r.get("name"):
                errors.append({"row": i, "error": "code and name are required"})
                continue
            a = s.execute(select(Agent).where(Agent.org_id == c.org_id, Agent.code == str(r["code"]).upper())).scalar_one_or_none() or Agent(org_id=c.org_id, code=str(r["code"]).upper())
            a.name, a.phone, a.email = str(r["name"])[:160], str(r.get("phone") or "")[:40], str(r.get("email") or "").lower().strip()
            a.region_id = regs.get(str(r.get("region") or "").upper())
            a.wallets = [{"provider": p, "account": str(r[f"{p}_account"])} for p in ("paga", "opay") if r.get(f"{p}_account")]
            s.add(a)
            loaded += 1
        audit(s, c.org_id, c.actor, "agents.uploaded", None, {"loaded": loaded})
    return {"loaded": loaded, "errors": errors}


@router.get("/products")
def products(c: Ctx = Depends(staff)):
    with session_scope() as s:
        return [to_dict(p) for p in s.execute(select(Product).where(Product.org_id == c.org_id).order_by(Product.brand, Product.name)).scalars()]


@router.post("/products/upload")
async def upload_products(file: UploadFile = File(...), c: Ctx = Depends(role_at_least("admin"))):
    rows = _rows(await file.read(), file.filename or "")
    loaded, errors = 0, []
    with session_scope() as s:
        for i, r in enumerate(rows, start=1):
            r = {str(k).strip().lower(): v for k, v in r.items()}
            if not r.get("sku") or not r.get("name"):
                errors.append({"row": i, "error": "sku and name are required"})
                continue
            try:
                price = int(round(float(r.get("price") or 0) * 100))
                cost = int(round(float(r.get("cost") or 0) * 100))
                w = float(r.get("weight_kg") or 0)
            except (TypeError, ValueError):
                errors.append({"row": i, "error": "price, cost and weight_kg must be numbers"})
                continue
            p = s.execute(select(Product).where(Product.org_id == c.org_id, Product.sku == str(r["sku"]))).scalar_one_or_none() or Product(org_id=c.org_id, sku=str(r["sku"])[:60])
            p.name, p.brand, p.category, p.pack = str(r["name"])[:200], str(r.get("brand") or "")[:120], str(r.get("category") or "")[:80], str(r.get("pack") or "")[:60]
            p.price_minor, p.cost_minor, p.weight_kg = price, cost, w
            s.add(p)
            loaded += 1
        audit(s, c.org_id, c.actor, "products.uploaded", None, {"loaded": loaded})
    return {"loaded": loaded, "errors": errors}


@router.get("/stores")
def stores(c: Ctx = Depends(staff)):
    with session_scope() as s:
        regs = {r.id: r.name for r in s.execute(select(Region).where(Region.org_id == c.org_id)).scalars()}
        return [{**to_dict(x), "region": regs.get(x.region_id or "", "")} for x in s.execute(select(Store).where(Store.org_id == c.org_id).order_by(Store.name)).scalars()]


# ================================================================== F1 field
@router.get("/field/overview")
def field_overview(c: Ctx = Depends(module("field"))):
    return field.overview(c.org_id)


@router.get("/field/captures")
def field_captures(status: str = "", agent_id: str = "", c: Ctx = Depends(module("field"))):
    if c.role == "agent":
        raise HTTPException(403, "Field agents use the field app")
    return field.feed(c.org_id, status, agent_id)


class ReviewIn(BaseModel):
    status: str
    note: str = ""


@router.post("/field/captures/{cid}/review")
def field_review(cid: str, body: ReviewIn, c: Ctx = Depends(module("field", write=True))):
    if c.role == "agent":
        raise HTTPException(403, "Supervisors review captures")
    return _err(field.review, c.org_id, cid, body.status, body.note, c.actor)


@router.get("/field/agents")
def field_agents(c: Ctx = Depends(module("field"))):
    if c.role == "agent":
        raise HTTPException(403, "Field agents use the field app")
    return field.agents(c.org_id)


@router.post("/field/rescore")
def field_rescore(c: Ctx = Depends(analyst)):
    return {"rescored": field.rescore(c.org_id)}


def _me_agent(c: Ctx) -> dict[str, Any]:
    a = field.agent_for(c.org_id, c.email)
    if not a:
        raise HTTPException(403, "This account isn't linked to an active field agent. Ask an admin to add your email to an agent under Field sales > Agents.")
    return a


@router.get("/field/me")
def field_me(c: Ctx = Depends(module("field"))):
    a = _me_agent(c)
    now = utcnow()
    with session_scope() as s:
        prods = [{"sku": p.sku, "name": p.name, "price_minor": p.price_minor} for p in s.execute(
            select(Product).where(Product.org_id == c.org_id, Product.active.is_(True)).order_by(Product.name)).scalars()]
        today = s.execute(select(Capture).where(Capture.org_id == c.org_id, Capture.agent_id == a["id"],
                                                Capture.captured_at >= now.replace(hour=0, minute=0, second=0, microsecond=0))).scalars().all()
        reg = s.get(Region, a["region_id"]) if a.get("region_id") else None
    return {"agent": a, "region": reg.name if reg else "", "products": prods, "today": {"captures": len(today), "value_minor": sum(x.total_minor for x in today),
            "flagged": sum(1 for x in today if x.status == "flagged")}, "org": c.org.get("name")}


class PushIn(BaseModel):
    device_id: str = Field(min_length=4, max_length=80)
    ops: list[dict[str, Any]] = Field(default_factory=list, max_length=5000)


@router.post("/field/sync/push")
def sync_push(body: PushIn, c: Ctx = Depends(module("field", write=True))):
    a = _me_agent(c)
    return field.push(c.org_id, a["id"], body.device_id, body.ops, c.email)


@router.get("/field/sync/pull")
def sync_pull(device_id: str, since: str = "", c: Ctx = Depends(module("field"))):
    a = _me_agent(c)
    return field.pull(c.org_id, a["id"], device_id, since)


# ================================================================== F2 retailers
@router.get("/retailers/stats")
def ret_stats(c: Ctx = Depends(module("retailers"))):
    return retailers.stats(c.org_id)


@router.get("/retailers")
def ret_list(q: str = "", min_trust: float = 0, c: Ctx = Depends(module("retailers"))):
    return retailers.search(c.org_id, q, min_trust)


@router.get("/retailers/reviews")
def ret_reviews(c: Ctx = Depends(module("retailers"))):
    return retailers.reviews(c.org_id)


class DecideIn(BaseModel):
    decision: str


@router.post("/retailers/reviews/{rid}")
def ret_decide(rid: str, body: DecideIn, c: Ctx = Depends(module("retailers", write=True))):
    return _err(retailers.decide, c.org_id, rid, body.decision, c.actor)


@router.post("/retailers/resolve")
def ret_resolve(c: Ctx = Depends(module("retailers", write=True))):
    return retailers.resolve(c.org_id, c.actor)


@router.post("/retailers/upload")
async def ret_upload(source: str = Form("distributor"), file: UploadFile = File(...), c: Ctx = Depends(module("retailers", write=True))):
    return _err(retailers.ingest, c.org_id, source, _rows(await file.read(), file.filename or ""), c.actor)


@router.get("/retailers/{rid}")
def ret_detail(rid: str, c: Ctx = Depends(module("retailers"))):
    return _err(retailers.detail, c.org_id, rid)


# ================================================================== F3 counterfeit
@router.get("/counterfeit/stats")
def cf_stats(c: Ctx = Depends(module("counterfeit"))):
    return counterfeit.stats(c.org_id)


@router.get("/counterfeit/alerts")
def cf_alerts(status: str = "", c: Ctx = Depends(module("counterfeit"))):
    return counterfeit.alerts(c.org_id, status)


class AlertIn(BaseModel):
    status: str
    note: str = ""
    agent_id: Optional[str] = None


@router.post("/counterfeit/alerts/{aid}")
def cf_update(aid: str, body: AlertIn, c: Ctx = Depends(module("counterfeit", write=True))):
    return _err(counterfeit.update_alert, c.org_id, aid, body.status, body.note, c.actor, body.agent_id)


@router.post("/counterfeit/registries")
async def cf_registry(name: str = Form(...), plant: str = Form(""), file: UploadFile = File(...), c: Ctx = Depends(module("counterfeit", write=True))):
    return _err(counterfeit.create_registry, c.org_id, name, plant, _rows(await file.read(), file.filename or ""), c.actor)


class ScanIn(BaseModel):
    code: str = Field(min_length=1, max_length=60)
    source: str = "agent"
    lat: Optional[float] = None
    lon: Optional[float] = None
    place: str = ""
    scanned_at: Optional[str] = None


@router.post("/counterfeit/scans")
def cf_scan(body: ScanIn, c: Ctx = Depends(module("counterfeit", write=True))):
    from ..engines.common import parse_dt

    return _err(counterfeit.record_scan, c.org_id, body.code, body.source, None, body.lat, body.lon, body.place, parse_dt(body.scanned_at))


@router.get("/counterfeit/verify/{code}")
def cf_verify(code: str, c: Ctx = Depends(module("counterfeit"))):
    return counterfeit.verify_code(c.org_id, code)


# ================================================================== F4 cash
@router.get("/cash/summary")
def cash_summary(days: int = 7, c: Ctx = Depends(module("cash"))):
    return cash.summary(c.org_id, max(1, min(90, days)))


@router.get("/cash/ledger")
def cash_ledger(status: str = "", c: Ctx = Depends(module("cash"))):
    return cash.ledger(c.org_id, status)


@router.get("/cash/exceptions")
def cash_exceptions(c: Ctx = Depends(module("cash"))):
    return cash.exceptions(c.org_id)


class ResolveIn(BaseModel):
    resolution: str
    note: str = ""


@router.post("/cash/exceptions/{mid}/resolve")
def cash_resolve(mid: str, body: ResolveIn, c: Ctx = Depends(module("cash", write=True))):
    if c.role not in ("owner", "admin", "analyst") and not c.is_superadmin:
        raise HTTPException(403, "Analysts or admins resolve cash exceptions")
    return _err(cash.resolve_match, c.org_id, mid, body.resolution, body.note, c.actor)


class DeclIn(BaseModel):
    agent_id: str
    amount_minor: int = Field(gt=0)
    channel: str = "paga"
    reference: str = ""
    note: str = ""
    declared_at: Optional[str] = None


@router.post("/cash/declarations")
def cash_declare(body: DeclIn, c: Ctx = Depends(module("cash", write=True))):
    return _err(cash.declare, c.org_id, body.agent_id, body.amount_minor, body.channel, body.reference, body.note, body.declared_at, c.actor)


@router.post("/cash/events/upload")
async def cash_events(provider: str = Form("bank"), file: UploadFile = File(...), c: Ctx = Depends(module("cash", write=True))):
    rows = _rows(await file.read(), file.filename or "")
    ok, errors = 0, []
    for i, r in enumerate(rows, start=1):
        try:
            cash.ingest_event(c.org_id, provider, {str(k).strip().lower(): v for k, v in r.items()})
            ok += 1
        except ValueError as e:
            errors.append({"row": i, "error": str(e)})
    return {"loaded": ok, "errors": errors[:50]}


@router.post("/cash/reconcile")
def cash_reconcile(c: Ctx = Depends(module("cash", write=True))):
    return cash.reconcile(c.org_id, c.actor)


@router.get("/cash/pickups")
def cash_pickups(c: Ctx = Depends(module("cash"))):
    return cash.pickups(c.org_id)


@router.get("/cash/integrations")
def cash_integrations(c: Ctx = Depends(module("cash"))):
    from ..settings import get_settings

    base = get_settings().base_url.rstrip("/")
    slug = c.org.get("slug")
    return [{"provider": p, "webhook_url": f"{base}/api/hooks/money/{slug}/{p}", "secret_set": cash.webhook_secret(c.org_id, p) is not None,
             "signature": "X-Signature: hex HMAC-SHA512 of the raw request body"} for p in ("paga", "opay", "bank")]


@router.post("/cash/integrations/{provider}/secret")
def cash_secret(provider: str, c: Ctx = Depends(role_at_least("admin"))):
    if provider not in ("paga", "opay", "bank"):
        raise HTTPException(404, "Unknown provider")
    if "cash" not in (c.org.get("modules") or []):
        raise HTTPException(403, "Cash reconciliation is not on your plan")
    raw = cash.webhook_secret(c.org_id, provider, rotate=True)
    with session_scope() as s:
        audit(s, c.org_id, c.actor, "cash.webhook_secret_rotated", provider)
    return {"provider": provider, "secret": raw, "note": "Shown once. Paste it into the provider's webhook settings."}


# ================================================================== F5 mesh
@router.get("/mesh/stats")
def mesh_stats(c: Ctx = Depends(module("mesh"))):
    return mesh.stats(c.org_id)


@router.get("/mesh/catalogue")
def mesh_catalogue(c: Ctx = Depends(module("mesh"))):
    return mesh.catalogue(c.org_id)


class DomainIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    brand: str = ""
    owner: str = ""
    source_system: str = "CSV"
    currency: str = "NGN"
    description: str = ""


@router.post("/mesh/domains")
def mesh_domain(body: DomainIn, c: Ctx = Depends(role_at_least("admin"))):
    with session_scope() as s:
        d = MeshDomain(org_id=c.org_id, **{**body.model_dump(), "currency": body.currency.upper()})
        s.add(d)
        s.flush()
        audit(s, c.org_id, c.actor, "mesh.domain_created", d.name)
        return to_dict(d)


class ProductIn(BaseModel):
    domain_id: str
    slug: str = Field(min_length=2, max_length=80, pattern=r"^[a-z0-9_\-]+$")
    title: str
    kind: str = Field("sales", pattern="^(sales|inventory)$")
    freshness_sla_hours: int = 24


@router.post("/mesh/products")
def mesh_product(body: ProductIn, c: Ctx = Depends(role_at_least("admin"))):
    with session_scope() as s:
        if not s.get(MeshDomain, body.domain_id):
            raise HTTPException(404, "Unknown domain")
        if s.execute(select(DataProduct.id).where(DataProduct.org_id == c.org_id, DataProduct.slug == body.slug)).first():
            raise HTTPException(409, "A data product with that name exists")
        p = DataProduct(org_id=c.org_id, **body.model_dump())
        s.add(p)
        s.flush()
        return to_dict(p)


@router.post("/mesh/products/{pid}/load")
async def mesh_load(pid: str, file: UploadFile = File(...), c: Ctx = Depends(module("mesh", write=True))):
    return _err(mesh.load, c.org_id, pid, _rows(await file.read(), file.filename or ""), c.actor)


@router.post("/mesh/products/{pid}/certify")
def mesh_certify(pid: str, c: Ctx = Depends(role_at_least("admin"))):
    return _err(mesh.certify, c.org_id, pid, c.actor)


@router.get("/mesh/skus")
def mesh_skus(unmapped: bool = False, c: Ctx = Depends(module("mesh"))):
    return mesh.sku_maps(c.org_id, unmapped)


class MapIn(BaseModel):
    sku_global: str = ""


@router.patch("/mesh/skus/{mid}")
def mesh_map(mid: str, body: MapIn, c: Ctx = Depends(module("mesh", write=True))):
    return _err(mesh.set_map, c.org_id, mid, body.sku_global, c.actor)


class QueryIn(BaseModel):
    metrics: list[str] = ["revenue"]
    group_by: list[str] = []
    filters: dict[str, Any] = {}
    certified_only: bool = False
    order_by: Optional[str] = None
    limit: int = Field(100, ge=1, le=5000)


@router.post("/mesh/query")
def mesh_query(body: QueryIn, c: Ctx = Depends(module("mesh"))):
    return mesh.query(c.org_id, body.metrics, body.group_by, body.filters, body.certified_only, body.order_by, body.limit)


@router.get("/mesh/saved/{key}")
def mesh_saved(key: str, certified_only: bool = False, c: Ctx = Depends(module("mesh"))):
    if key not in mesh.SAVED:
        raise HTTPException(404, "Unknown saved query")
    return mesh.run_saved(c.org_id, key, certified_only)


class FxIn(BaseModel):
    currency: str = Field(min_length=3, max_length=3)
    to_base: float = Field(gt=0)


@router.get("/mesh/fx")
def mesh_fx(c: Ctx = Depends(module("mesh"))):
    with session_scope() as s:
        return [to_dict(f) for f in s.execute(select(FxRate).where(FxRate.org_id == c.org_id)).scalars()]


@router.post("/mesh/fx")
def mesh_fx_set(body: FxIn, c: Ctx = Depends(role_at_least("admin"))):
    with session_scope() as s:
        f = s.execute(select(FxRate).where(FxRate.org_id == c.org_id, FxRate.currency == body.currency.upper())).scalar_one_or_none() or FxRate(org_id=c.org_id, currency=body.currency.upper())
        f.to_base, f.as_of = body.to_base, utcnow()
        s.add(f)
        audit(s, c.org_id, c.actor, "mesh.fx_set", f.currency, {"to_base": body.to_base})
        return to_dict(f)


# ================================================================== F6 promotions
@router.get("/promotions")
def promo_overview(c: Ctx = Depends(module("promotions"))):
    return promotions.overview(c.org_id)


@router.post("/promotions/train")
def promo_train(c: Ctx = Depends(module("promotions", write=True))):
    return promotions.fit(c.org_id, c.actor)


class SimIn(BaseModel):
    sku: str
    region_id: str
    depth: float = Field(ge=0, le=0.6)
    days: int = Field(7, ge=1, le=60)


@router.post("/promotions/simulate")
def promo_simulate(body: SimIn, c: Ctx = Depends(module("promotions"))):
    return _err(promotions.simulate, c.org_id, body.sku, body.region_id, body.depth, body.days)


class PromoIn(BaseModel):
    sku: str
    region_id: str
    depth: float = Field(gt=0, le=0.6)
    starts: str
    ends: str
    name: str = ""


@router.post("/promotions")
def promo_create(body: PromoIn, c: Ctx = Depends(module("promotions", write=True))):
    if body.ends < body.starts:
        raise HTTPException(422, "The promotion ends before it starts")
    return _err(promotions.create, c.org_id, body.model_dump(), c.actor)


# ================================================================== F7 emissions
@router.get("/emissions/footprint")
def em_footprint(year: Optional[int] = None, c: Ctx = Depends(module("emissions"))):
    return emissions.footprint(c.org_id, year)


@router.get("/emissions/report.csv")
def em_report(year: Optional[int] = None, c: Ctx = Depends(module("emissions"))):
    return PlainTextResponse(emissions.report_csv(c.org_id, year), media_type="text/csv",
                             headers={"Content-Disposition": f"attachment; filename=scope3-{year or utcnow().year}.csv"})


@router.get("/emissions/shipments")
def em_shipments(c: Ctx = Depends(module("emissions"))):
    return emissions.shipments(c.org_id)


@router.get("/emissions/shipments/{sid}")
def em_shipment(sid: str, c: Ctx = Depends(module("emissions"))):
    return _err(emissions.shipment, c.org_id, sid)


@router.post("/emissions/shipments/upload")
async def em_upload(file: UploadFile = File(...), c: Ctx = Depends(module("emissions", write=True))):
    return emissions.load_shipments(c.org_id, _rows(await file.read(), file.filename or ""), c.actor)


@router.get("/emissions/materials")
def em_materials(c: Ctx = Depends(module("emissions"))):
    with session_scope() as s:
        mats = s.execute(select(Material).where(Material.org_id == c.org_id).order_by(Material.name)).scalars().all()
        bom = s.execute(select(BomLine).where(BomLine.org_id == c.org_id)).scalars().all()
        zones = s.execute(select(EmissionZone).where(EmissionZone.org_id == c.org_id)).scalars().all()
        return {"materials": [to_dict(m) for m in mats], "bom": [to_dict(b) for b in bom], "zones": [to_dict(z) for z in zones],
                "factors": emissions.factors(c.org_id)}


class MaterialIn(BaseModel):
    name: str
    supplier: str = ""
    factor_kg: float = Field(ge=0)
    source: str = ""
    primary_data: bool = False


@router.post("/emissions/materials")
def em_material(body: MaterialIn, c: Ctx = Depends(module("emissions", write=True))):
    with session_scope() as s:
        m = s.execute(select(Material).where(Material.org_id == c.org_id, Material.name == body.name)).scalar_one_or_none() or Material(org_id=c.org_id, name=body.name)
        for k, v in body.model_dump().items():
            setattr(m, k, v)
        s.add(m)
        s.flush()
        audit(s, c.org_id, c.actor, "emissions.material_saved", m.name, {"factor_kg": m.factor_kg})
        return to_dict(m)


class FactorsIn(BaseModel):
    factors: dict[str, float]
    source: str = Field(min_length=3)


@router.post("/emissions/factors")
def em_factors(body: FactorsIn, c: Ctx = Depends(role_at_least("admin"))):
    bad = [k for k in body.factors if k not in emissions.DEFAULT_FACTORS]
    if bad:
        raise HTTPException(422, f"Unknown mode: {', '.join(bad)}")
    with session_scope() as s:
        o = s.get(Org, c.org_id)
        o.settings = {**(o.settings or {}), "emission_factors": body.factors, "emission_factor_source": body.source}
        audit(s, c.org_id, c.actor, "emissions.factors_set", body.source, body.factors)
    return {"recalculated": emissions.recalculate(c.org_id), **emissions.factors(c.org_id)}


# ================================================================== F8 stockouts
@router.get("/stockout")
def so_overview(c: Ctx = Depends(module("stockout"))):
    return stockout.overview(c.org_id)


@router.post("/stockout/predict")
def so_predict(c: Ctx = Depends(module("stockout", write=True))):
    stockout.score_outcomes(c.org_id)
    return stockout.predict(c.org_id, c.actor)


@router.get("/stockout/backtest")
def so_backtest(days: int = 14, c: Ctx = Depends(module("stockout"))):
    return stockout.backtest(c.org_id, max(1, min(30, days)))


@router.post("/stockout/train")
def so_train(c: Ctx = Depends(module("stockout", write=True))):
    return stockout.train(c.org_id, c.actor)


class SoIn(BaseModel):
    status: str


@router.post("/stockout/alerts/{aid}")
def so_update(aid: str, body: SoIn, c: Ctx = Depends(module("stockout", write=True))):
    return _err(stockout.update, c.org_id, aid, body.status, c.actor)


@router.get("/stockout/shelf")
def so_shelf(store_id: str, sku: str, c: Ctx = Depends(module("stockout"))):
    return stockout.shelf(c.org_id, store_id, sku)


@router.post("/stockout/pos/upload")
async def so_pos(file: UploadFile = File(...), c: Ctx = Depends(module("stockout", write=True))):
    rows = _rows(await file.read(), file.filename or "")
    with session_scope() as s:
        codes = {x.code.upper(): x.id for x in s.execute(select(Store).where(Store.org_id == c.org_id)).scalars()}
    by_store: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        sid = codes.get(str(r.get("store") or "").upper())
        if sid:
            by_store.setdefault(sid, []).append(r)
    return {"loaded": sum(stockout.pos(c.org_id, sid, rs) for sid, rs in by_store.items()), "unknown_store_rows": len(rows) - sum(len(v) for v in by_store.values())}


@router.get("/stockout/devices")
def so_devices(c: Ctx = Depends(module("stockout"))):
    with session_scope() as s:
        names = {x.id: x.name for x in s.execute(select(Store).where(Store.org_id == c.org_id)).scalars()}
        return [{**to_dict(d, exclude=("key_hash",)), "store": names.get(d.store_id, "")} for d in s.execute(select(EdgeDevice).where(EdgeDevice.org_id == c.org_id)).scalars()]


class DeviceIn(BaseModel):
    store_id: str
    code: str = Field(min_length=2, max_length=40)


@router.post("/stockout/devices")
def so_device(body: DeviceIn, c: Ctx = Depends(role_at_least("admin"))):
    if "stockout" not in (c.org.get("modules") or []):
        raise HTTPException(403, "Stockout prediction is not on your plan")
    key = random_token(24)
    with session_scope() as s:
        if not s.get(Store, body.store_id):
            raise HTTPException(404, "Unknown store")
        d = s.execute(select(EdgeDevice).where(EdgeDevice.org_id == c.org_id, EdgeDevice.code == body.code)).scalar_one_or_none() or EdgeDevice(org_id=c.org_id, code=body.code)
        d.store_id, d.key_hash = body.store_id, sha256(key)
        s.add(d)
        audit(s, c.org_id, c.actor, "stockout.device_key_issued", body.code)
    return {"code": body.code, "key": key, "note": "Shown once. Configure it on the device as X-Device-Key."}
