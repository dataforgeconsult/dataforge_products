"""Console API for the signed-in team (and API keys). Every route is gated by plan entitlement and role.
Field inspectors (role "agent") can only reach the inspection app endpoints under /api/c/field."""
from __future__ import annotations

import csv
import io
import json
from typing import Any, Callable, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..db import (Agent, Asset, AssetEvent, Bill, CarbonProject, Device, Facility, FlareDaily, FlareStack, FuelStation, Inspection, Meter, Org, Pipeline,
                  PipeStation, ProductionDaily, SatDetection, SeismicCell, Tanker, Transformer, TransformerDay, Well, session_scope, to_dict, utcnow)
from ..deps import Ctx, module, org_ctx, role_at_least
from ..engines import field, flare, fuelchain, optimus, reservoir, revenue, sentinel
from ..engines.common import parse_dt
from ..plans import plan
from ..security import random_token, sha256
from ..services import audit, meter

router = APIRouter(prefix="/api/c", tags=["console"])
DEVICE_KINDS = {"scada": "optimus", "flow": "sentinel", "das": "sentinel", "tracker": "fuelchain", "meter_headend": "revenue"}


def _rows(content: bytes, name: str) -> list[dict[str, Any]]:
    if len(content) > 40 * 1024 * 1024:
        raise HTTPException(413, "File too large (40 MB max)")
    n = (name or "").lower()
    try:
        if n.endswith(".json"):
            d = json.loads(content)
            rows = d if isinstance(d, list) else d.get("records", d.get("rows", []))
        elif n.endswith((".xlsx", ".xls")):
            import pandas as pd

            rows = pd.read_excel(io.BytesIO(content)).where(lambda x: x.notna(), None).to_dict("records")
        else:
            rows = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig", errors="replace"))))
    except (ValueError, json.JSONDecodeError) as e:
        raise HTTPException(422, f"Could not read the file: {e}")
    return [{str(k).strip().lower(): v for k, v in r.items() if k is not None} for r in rows if isinstance(r, dict)]


def _err(fn: Callable, *a, **k):
    try:
        return fn(*a, **k)
    except KeyError as e:
        raise HTTPException(404, f"Not found: {e.args[0]}" if e.args and isinstance(e.args[0], str) else "Not found")
    except ValueError as e:
        raise HTTPException(422, str(e))


def staff(c: Ctx = Depends(org_ctx)) -> Ctx:
    if c.role == "agent" and not c.is_superadmin:
        raise HTTPException(403, "Field inspectors use the inspection app")
    return c


def mod(mid: str, write: bool = False) -> Callable[..., Ctx]:
    """Module gate that also keeps inspectors out of the office screens."""
    inner = module(mid, write=write)

    def dep(c: Ctx = Depends(inner)) -> Ctx:
        if c.role == "agent" and not c.is_superadmin:
            raise HTTPException(403, "Field inspectors use the inspection app")
        return c
    return dep


def _num(v: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        return float(v) if v not in (None, "") else default
    except (TypeError, ValueError):
        return default


TEMPLATES = {
    "facilities": {"title": "Facilities: fields, flow stations, terminals, depots, plants, networks", "columns": "code,name,kind,lat,lon,radius_m,oil_bpd_class"},
    "assets": {"title": "Optimus: equipment register (limits as sensor:alarm:trip;...)", "columns": "tag,name,kind,facility,criticality,limits,parts"},
    "readings": {"title": "Optimus: sensor readings (historian export)", "columns": "asset,sensor,ts,value"},
    "asset_events": {"title": "Optimus: failure and maintenance history", "columns": "asset,kind,at,mode,note"},
    "production": {"title": "Daily well production", "columns": "well,day,oil_bbl,gas_mscf,water_bbl,hours_on,potential_bbl,downtime_cause"},
    "wells": {"title": "Well headers", "columns": "name,facility,kind,lat,lon,x_km,y_km,status"},
    "seismic": {"title": "Reservoir: seismic attribute grid", "columns": "x_km,y_km,amplitude"},
    "flow": {"title": "Sentinel: station pressure and flow (SCADA)", "columns": "station,ts,pressure_bar,flow_m3h"},
    "das": {"title": "Sentinel: DAS acoustic events", "columns": "pipeline,km,ts,duration_s,energy_db,dominant_hz"},
    "ili": {"title": "Sentinel: inline inspection run", "columns": "km,wall_mm"},
    "gps": {"title": "Fuel-Chain: tracker pings", "columns": "tanker,ts,lat,lon,speed_kmh,valve_open"},
    "stations": {"title": "Fuel-Chain: retail stations", "columns": "code,name,city,lat,lon,radius_m"},
    "tankers": {"title": "Fuel-Chain: tanker fleet", "columns": "code,plate,carrier,capacity_l"},
    "flaring": {"title": "Flare-Guard: daily metered flaring", "columns": "stack,day,flared_mscf,gas_produced_mscf,oil_bbl"},
    "satellite": {"title": "Flare-Guard: satellite detections (VIIRS Nightfire export)", "columns": "day,lat,lon,radiant_heat_mw,source"},
    "meters": {"title": "Revenue-Shield: customer meters", "columns": "meter_no,customer,tariff,zone,transformer,lat,lon,payment"},
    "intervals": {"title": "Revenue-Shield: interval reads (5 or 15 min)", "columns": "meter,ts,kwh,neutral_mismatch"},
    "tamper": {"title": "Revenue-Shield: meter tamper events", "columns": "meter,ts,kind"},
    "transformer_energy": {"title": "Revenue-Shield: transformer daily energy", "columns": "transformer,day,kwh_out"},
    "bills": {"title": "Revenue-Shield: billing and payments (amounts in naira)", "columns": "meter,period,kwh,amount,paid,paid_at"},
    "inspectors": {"title": "Revenue-Shield: field inspectors", "columns": "code,name,phone,email,zone"},
}


# ================================================================== workspace-wide
@router.get("/templates")
def templates(c: Ctx = Depends(staff)):
    return TEMPLATES


@router.get("/templates/{key}.csv", response_class=PlainTextResponse)
def template_csv(key: str, c: Ctx = Depends(staff)):
    if key not in TEMPLATES:
        raise HTTPException(404, "Unknown template")
    return PlainTextResponse(TEMPLATES[key]["columns"] + "\n", headers={"Content-Disposition": f'attachment; filename="{key}.csv"'})


@router.get("/overview")
def overview(c: Ctx = Depends(staff)):
    mods = c.org.get("modules") or []
    out: dict[str, Any] = {"modules": mods}
    with session_scope() as s:
        out["facilities"] = s.scalar(select(func.count()).select_from(Facility).where(Facility.org_id == c.org_id)) or 0
        out["devices"] = s.scalar(select(func.count()).select_from(Device).where(Device.org_id == c.org_id)) or 0
    for mid, fn in (("optimus", optimus.overview), ("sentinel", sentinel.overview), ("fuelchain", fuelchain.overview),
                    ("reservoir", reservoir.overview), ("flare", flare.overview), ("revenue", revenue.overview)):
        if mid in mods:
            out[mid] = fn(c.org_id)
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


# ------------------------------------------------------------------ facilities
class FacilityIn(BaseModel):
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=160)
    kind: str = Field(default="field", pattern="^(field|flow_station|terminal|depot|plant|network)$")
    lat: Optional[float] = Field(default=None, ge=-90, le=90)
    lon: Optional[float] = Field(default=None, ge=-180, le=180)
    radius_m: float = Field(default=500, gt=0, le=20000)
    oil_bpd_class: Optional[float] = Field(default=None, ge=0)


def _facility_limit(s, c: Ctx, adding: int = 1):
    limit = plan(c.org["plan"]).get("facilities")
    if limit is not None:
        n = s.scalar(select(func.count()).select_from(Facility).where(Facility.org_id == c.org_id)) or 0
        if n + adding > limit:
            raise HTTPException(402, f"Your plan includes {limit} facilities. Remove one or upgrade under Settings > Billing.")


@router.get("/facilities")
def facilities(c: Ctx = Depends(staff)):
    with session_scope() as s:
        return [to_dict(f) for f in s.execute(select(Facility).where(Facility.org_id == c.org_id).order_by(Facility.kind, Facility.name)).scalars()]


@router.post("/facilities")
def save_facility(body: FacilityIn, c: Ctx = Depends(role_at_least("admin"))):
    with session_scope() as s:
        f = s.execute(select(Facility).where(Facility.org_id == c.org_id, Facility.code == body.code.upper())).scalar_one_or_none()
        if f is None:
            _facility_limit(s, c)
            f = Facility(org_id=c.org_id, code=body.code.upper())
            s.add(f)
        for k in ("name", "kind", "lat", "lon", "radius_m", "oil_bpd_class"):
            setattr(f, k, getattr(body, k))
        s.flush()
        audit(s, c.org_id, c.actor, "facility.saved", f.code)
        return to_dict(f)


@router.post("/facilities/upload")
async def upload_facilities(file: UploadFile = File(...), c: Ctx = Depends(role_at_least("admin"))):
    rows = _rows(await file.read(), file.filename or "")
    loaded, errors = 0, []
    with session_scope() as s:
        have = {f.code for f in s.execute(select(Facility).where(Facility.org_id == c.org_id)).scalars()}
        _facility_limit(s, c, len({str(r.get("code") or "").upper() for r in rows if r.get("code")} - have))
        for i, r in enumerate(rows, start=1):
            code = str(r.get("code") or "").upper()[:30]
            kind = str(r.get("kind") or "field")
            if not code or not r.get("name") or kind not in ("field", "flow_station", "terminal", "depot", "plant", "network"):
                errors.append({"row": i, "error": "code, name and a valid kind are required"})
                continue
            f = s.execute(select(Facility).where(Facility.org_id == c.org_id, Facility.code == code)).scalar_one_or_none() or Facility(org_id=c.org_id, code=code)
            f.name, f.kind, f.lat, f.lon = str(r["name"])[:160], kind, _num(r.get("lat")), _num(r.get("lon"))
            f.radius_m, f.oil_bpd_class = _num(r.get("radius_m"), 500), _num(r.get("oil_bpd_class"))
            s.add(f)
            loaded += 1
        audit(s, c.org_id, c.actor, "facilities.uploaded", None, {"loaded": loaded})
    return {"loaded": loaded, "errors": errors}


# ------------------------------------------------------------------ devices
class DeviceIn(BaseModel):
    code: str = Field(min_length=2, max_length=60)
    kind: str = Field(pattern="^(scada|flow|das|tracker|meter_headend)$")
    facility_id: Optional[str] = None


@router.get("/devices")
def devices(c: Ctx = Depends(staff)):
    with session_scope() as s:
        return [to_dict(d, exclude=("key_hash",)) for d in s.execute(select(Device).where(Device.org_id == c.org_id).order_by(Device.code)).scalars()]


@router.post("/devices")
def issue_device(body: DeviceIn, c: Ctx = Depends(role_at_least("admin"))):
    if DEVICE_KINDS[body.kind] not in (c.org.get("modules") or []):
        raise HTTPException(403, "That data stream belongs to a module that is not on your plan")
    key = "nxd_" + random_token(24)
    with session_scope() as s:
        d = s.execute(select(Device).where(Device.org_id == c.org_id, Device.code == body.code)).scalar_one_or_none() or Device(org_id=c.org_id, code=body.code)
        d.kind, d.facility_id, d.key_hash = body.kind, body.facility_id, sha256(key)
        s.add(d)
        audit(s, c.org_id, c.actor, "device.key_issued", body.code, {"kind": body.kind})
    return {"code": body.code, "kind": body.kind, "key": key,
            "note": "Shown once. The device sends it as X-Device-Key with X-Device-Code to POST /api/ingest/{workspace}/{stream}."}


@router.delete("/devices/{code}")
def revoke_device(code: str, c: Ctx = Depends(role_at_least("admin"))):
    with session_scope() as s:
        d = s.execute(select(Device).where(Device.org_id == c.org_id, Device.code == code)).scalar_one_or_none()
        if not d:
            raise HTTPException(404, "Unknown device")
        s.delete(d)
        audit(s, c.org_id, c.actor, "device.revoked", code)
    return {"revoked": code}


# ================================================================== Optimus-PROD
@router.get("/optimus")
def opt_overview(c: Ctx = Depends(mod("optimus"))):
    return optimus.overview(c.org_id)


@router.get("/optimus/assets")
def opt_assets(c: Ctx = Depends(mod("optimus"))):
    return optimus.assets(c.org_id)


@router.get("/optimus/assets/{aid}")
def opt_asset(aid: str, c: Ctx = Depends(mod("optimus"))):
    return _err(optimus.asset_detail, c.org_id, aid)


@router.post("/optimus/score")
def opt_score(c: Ctx = Depends(mod("optimus", write=True))):
    return optimus.score(c.org_id, c.actor)


@router.post("/optimus/train")
def opt_train(c: Ctx = Depends(mod("optimus", write=True))):
    return optimus.train(c.org_id, c.actor)


@router.get("/optimus/work-orders")
def opt_wos(status: str = "", c: Ctx = Depends(mod("optimus"))):
    return optimus.work_orders(c.org_id, status)


class WoIn(BaseModel):
    status: str
    note: str = Field(default="", max_length=2000)
    failure_found: str = Field(default="", max_length=80)


@router.post("/optimus/work-orders/{wid}")
def opt_wo(wid: str, body: WoIn, c: Ctx = Depends(mod("optimus", write=True))):
    return _err(optimus.update_wo, c.org_id, wid, body.status, body.note, body.failure_found, c.actor)


@router.get("/optimus/production")
def opt_production(days: int = 30, oil_price_usd: float = 75.0, c: Ctx = Depends(mod("optimus"))):
    return optimus.production(c.org_id, max(7, min(days, 365)), oil_price_usd)


def _limits(v: Any) -> dict[str, Any]:
    out = {}
    for part in str(v or "").split(";"):
        bits = part.strip().split(":")
        if len(bits) == 3 and _num(bits[1]) is not None and _num(bits[2]) is not None:
            out[bits[0].strip()] = {"alarm": _num(bits[1]), "trip": _num(bits[2])}
    return out


@router.post("/optimus/assets/upload")
async def opt_assets_upload(file: UploadFile = File(...), c: Ctx = Depends(mod("optimus", write=True))):
    rows = _rows(await file.read(), file.filename or "")
    loaded, errors = 0, []
    with session_scope() as s:
        fac = {f.code: f.id for f in s.execute(select(Facility).where(Facility.org_id == c.org_id)).scalars()}
        for i, r in enumerate(rows, start=1):
            tag = str(r.get("tag") or "").upper()[:40]
            if not tag or not r.get("name") or not r.get("kind"):
                errors.append({"row": i, "error": "tag, name and kind are required"})
                continue
            a = s.execute(select(Asset).where(Asset.org_id == c.org_id, Asset.tag == tag)).scalar_one_or_none() or Asset(org_id=c.org_id, tag=tag)
            a.name, a.kind, a.facility_id = str(r["name"])[:160], str(r["kind"])[:30], fac.get(str(r.get("facility") or "").upper())
            a.criticality = int(_num(r.get("criticality"), 2))
            a.limits = _limits(r.get("limits"))
            a.parts = [{"part": p.strip(), "qty": 1} for p in str(r.get("parts") or "").split(";") if p.strip()]
            s.add(a)
            loaded += 1
        audit(s, c.org_id, c.actor, "assets.uploaded", None, {"loaded": loaded})
    return {"loaded": loaded, "errors": errors}


@router.post("/optimus/readings/upload")
async def opt_readings_upload(file: UploadFile = File(...), c: Ctx = Depends(mod("optimus", write=True))):
    res = optimus.ingest(c.org_id, _rows(await file.read(), file.filename or ""))
    with session_scope() as s:
        meter(s, c.org_id, "readings", res["accepted"])
    return res


@router.post("/optimus/events/upload")
async def opt_events_upload(file: UploadFile = File(...), c: Ctx = Depends(mod("optimus", write=True))):
    rows = _rows(await file.read(), file.filename or "")
    loaded, errors = 0, []
    with session_scope() as s:
        tags = {a.tag: a.id for a in s.execute(select(Asset).where(Asset.org_id == c.org_id)).scalars()}
        for i, r in enumerate(rows, start=1):
            aid, at, kind = tags.get(str(r.get("asset") or "").upper()), parse_dt(r.get("at")), str(r.get("kind") or "")
            if not aid or not at or kind not in ("failure", "trip", "maintenance"):
                errors.append({"row": i, "error": "asset, at and kind (failure, trip, maintenance) are required"})
                continue
            s.add(AssetEvent(org_id=c.org_id, asset_id=aid, kind=kind, at=at, mode=str(r.get("mode") or "")[:80], note=str(r.get("note") or "")[:2000]))
            loaded += 1
    return {"loaded": loaded, "errors": errors}


@router.post("/production/upload")
async def production_upload(file: UploadFile = File(...), c: Ctx = Depends(staff)):
    if not {"optimus", "reservoir"} & set(c.org.get("modules") or []) or c.role == "viewer":
        raise HTTPException(403, "Production data needs Optimus-PROD or Reservoir AI and the analyst role")
    raw = await file.read()
    rows = _rows(raw, file.filename or "")
    loaded, errors = 0, []
    with session_scope() as s:
        wells = {w.name.upper(): w.id for w in s.execute(select(Well).where(Well.org_id == c.org_id)).scalars()}
        for i, r in enumerate(rows, start=1):
            wid, day = wells.get(str(r.get("well") or "").upper()), str(r.get("day") or "")[:10]
            if not wid or len(day) != 10:
                errors.append({"row": i, "error": "a known well and day (YYYY-MM-DD) are required"})
                continue
            p = s.execute(select(ProductionDaily).where(ProductionDaily.org_id == c.org_id, ProductionDaily.well_id == wid, ProductionDaily.day == day)).scalar_one_or_none() \
                or ProductionDaily(org_id=c.org_id, well_id=wid, day=day)
            p.oil_bbl, p.gas_mscf, p.water_bbl = _num(r.get("oil_bbl"), 0), _num(r.get("gas_mscf"), 0), _num(r.get("water_bbl"), 0)
            p.hours_on, p.potential_bbl, p.downtime_cause = _num(r.get("hours_on"), 24), _num(r.get("potential_bbl")), str(r.get("downtime_cause") or "")[:60]
            s.add(p)
            loaded += 1
    reservoir.register(c.org_id, "production", file.filename or "production.csv", loaded, raw, c.email)
    return {"loaded": loaded, "errors": errors}


@router.post("/wells/upload")
async def wells_upload(file: UploadFile = File(...), c: Ctx = Depends(staff)):
    if not {"optimus", "reservoir"} & set(c.org.get("modules") or []) or c.role == "viewer":
        raise HTTPException(403, "Well headers need Optimus-PROD or Reservoir AI and the analyst role")
    raw = await file.read()
    rows = _rows(raw, file.filename or "")
    loaded, errors = 0, []
    with session_scope() as s:
        fac = {f.code: f.id for f in s.execute(select(Facility).where(Facility.org_id == c.org_id)).scalars()}
        for i, r in enumerate(rows, start=1):
            name = str(r.get("name") or "").strip()[:60]
            if not name:
                errors.append({"row": i, "error": "name is required"})
                continue
            w = s.execute(select(Well).where(Well.org_id == c.org_id, Well.name == name)).scalar_one_or_none() or Well(org_id=c.org_id, name=name)
            w.facility_id = fac.get(str(r.get("facility") or "").upper(), w.facility_id)
            w.kind, w.status = str(r.get("kind") or w.kind or "oil")[:20], str(r.get("status") or w.status or "producing")[:20]
            w.lat, w.lon, w.x_km, w.y_km = _num(r.get("lat")), _num(r.get("lon")), _num(r.get("x_km")), _num(r.get("y_km"))
            s.add(w)
            loaded += 1
    reservoir.register(c.org_id, "well_header", file.filename or "wells.csv", loaded, raw, c.email)
    return {"loaded": loaded, "errors": errors}


# ================================================================== Reservoir AI
@router.get("/reservoir")
def res_overview(c: Ctx = Depends(mod("reservoir"))):
    return reservoir.overview(c.org_id)


@router.get("/reservoir/catalogue")
def res_catalogue(c: Ctx = Depends(mod("reservoir"))):
    return reservoir.catalogue(c.org_id)


@router.get("/reservoir/wells")
def res_wells(c: Ctx = Depends(mod("reservoir"))):
    return reservoir.wells(c.org_id)


@router.post("/reservoir/las")
async def res_las(file: UploadFile = File(...), c: Ctx = Depends(mod("reservoir", write=True))):
    raw = await file.read()
    if len(raw) > 60 * 1024 * 1024:
        raise HTTPException(413, "File too large (60 MB max)")
    return _err(reservoir.load_las, c.org_id, file.filename or "log.las", raw, c.email)


@router.post("/reservoir/seismic/upload")
async def res_seismic(field_id: str = Form(...), file: UploadFile = File(...), c: Ctx = Depends(mod("reservoir", write=True))):
    raw = await file.read()
    rows = _rows(raw, file.filename or "")
    with session_scope() as s:
        f = s.get(Facility, field_id)
        if not f or f.org_id != c.org_id:
            raise HTTPException(404, "Unknown field")
        s.query(SeismicCell).filter(SeismicCell.org_id == c.org_id, SeismicCell.field_id == field_id).delete()
        cells = [SeismicCell(org_id=c.org_id, field_id=field_id, x_km=_num(r.get("x_km")), y_km=_num(r.get("y_km")), amplitude=_num(r.get("amplitude")))
                 for r in rows if None not in (_num(r.get("x_km")), _num(r.get("y_km")), _num(r.get("amplitude")))]
        s.add_all(cells)
    reservoir.register(c.org_id, "seismic_attribute", file.filename or "seismic.csv", len(cells), raw, c.email, {"field": f.name})
    return {"loaded": len(cells), "errors": len(rows) - len(cells)}


@router.get("/reservoir/declines")
def res_declines(c: Ctx = Depends(mod("reservoir"))):
    return reservoir.field_declines(c.org_id)


@router.get("/reservoir/decline/{well_id}")
def res_decline(well_id: str, months: int = 36, c: Ctx = Depends(mod("reservoir"))):
    out = reservoir.decline(c.org_id, well_id, max(6, min(months, 240)))
    if "error" in out:
        raise HTTPException(422, out["error"])
    return out


@router.get("/reservoir/prospectivity/{field_id}")
def res_prosp(field_id: str, c: Ctx = Depends(mod("reservoir"))):
    out = reservoir.prospectivity(c.org_id, field_id, c.actor)
    if "error" in out:
        raise HTTPException(422, out["error"])
    return out


# ================================================================== Flare-Guard
@router.get("/flare")
def fl_overview(c: Ctx = Depends(mod("flare"))):
    return flare.overview(c.org_id)


@router.get("/flare/trend")
def fl_trend(days: int = 120, c: Ctx = Depends(mod("flare"))):
    return flare.trend(c.org_id, max(14, min(days, 730)))


@router.get("/flare/monthly")
def fl_monthly(period: str, c: Ctx = Depends(mod("flare"))):
    if len(period) != 7:
        raise HTTPException(422, "period is YYYY-MM")
    return flare.monthly(c.org_id, period)


@router.get("/flare/reconcile")
def fl_reconcile(days: int = 90, c: Ctx = Depends(mod("flare"))):
    return flare.reconcile(c.org_id, max(7, min(days, 365)))


@router.get("/flare/options/{facility_id}")
def fl_options(facility_id: str, gas_price_usd_mmbtu: float = 2.5, power_usd_mwh: float = 90.0, c: Ctx = Depends(mod("flare"))):
    return _err(flare.options, c.org_id, facility_id, gas_price_usd_mmbtu, power_usd_mwh)


class ReportIn(BaseModel):
    facility_id: str
    period: str = Field(pattern=r"^\d{4}-\d{2}$")


@router.get("/flare/reports")
def fl_reports(c: Ctx = Depends(mod("flare"))):
    return flare.reports(c.org_id)


@router.post("/flare/reports")
def fl_report(body: ReportIn, c: Ctx = Depends(mod("flare", write=True))):
    return _err(flare.generate_report, c.org_id, body.facility_id, body.period, c.actor)


class StatusIn(BaseModel):
    status: str
    note: str = Field(default="", max_length=2000)


@router.post("/flare/reports/{rid}/status")
def fl_report_status(rid: str, body: StatusIn, c: Ctx = Depends(role_at_least("admin"))):
    if "flare" not in (c.org.get("modules") or []):
        raise HTTPException(403, "Flare-Guard is not on your plan")
    return _err(flare.set_report_status, c.org_id, rid, body.status, c.actor)


@router.get("/flare/reports/{rid}.csv")
def fl_report_csv(rid: str, c: Ctx = Depends(mod("flare"))):
    name, text = _err(flare.report_csv, c.org_id, rid)
    return PlainTextResponse(text, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/flare/credits")
def fl_credits(c: Ctx = Depends(mod("flare"))):
    return flare.credits(c.org_id)


class CreditIn(BaseModel):
    action: str
    serial: str = Field(default="", max_length=120)
    price_usd: Optional[float] = Field(default=None, gt=0)
    buyer: str = Field(default="", max_length=160)


@router.post("/flare/credits/{cid}")
def fl_credit(cid: str, body: CreditIn, c: Ctx = Depends(mod("flare", write=True))):
    return _err(flare.credit_action, c.org_id, cid, body.action, c.actor, body.serial, body.price_usd, body.buyer)


class ProjectIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    facility_id: str
    methodology: str = Field(default="", max_length=120)
    registry_name: str = Field(default="", max_length=80)
    baseline_mscf_day: float = Field(gt=0)
    start_day: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


@router.post("/flare/projects")
def fl_project(body: ProjectIn, c: Ctx = Depends(mod("flare", write=True))):
    with session_scope() as s:
        f = s.get(Facility, body.facility_id)
        if not f or f.org_id != c.org_id:
            raise HTTPException(404, "Unknown facility")
        p = CarbonProject(org_id=c.org_id, **body.model_dump())
        s.add(p)
        s.flush()
        audit(s, c.org_id, c.actor, "carbon_project.created", p.name)
        return to_dict(p)


@router.post("/flare/credits/estimate")
def fl_estimate(period: str, c: Ctx = Depends(mod("flare", write=True))):
    return {"updated": flare.estimate_credits(c.org_id, period, c.actor)}


@router.post("/flare/flaring/upload")
async def fl_upload(file: UploadFile = File(...), c: Ctx = Depends(mod("flare", write=True))):
    rows = _rows(await file.read(), file.filename or "")
    loaded, errors = 0, []
    with session_scope() as s:
        stacks = {x.code: x.id for x in s.execute(select(FlareStack).where(FlareStack.org_id == c.org_id)).scalars()}
        for i, r in enumerate(rows, start=1):
            sid, day = stacks.get(str(r.get("stack") or "").upper()), str(r.get("day") or "")[:10]
            if not sid or len(day) != 10 or _num(r.get("flared_mscf")) is None:
                errors.append({"row": i, "error": "a known stack, day and flared_mscf are required"})
                continue
            d = s.execute(select(FlareDaily).where(FlareDaily.org_id == c.org_id, FlareDaily.stack_id == sid, FlareDaily.day == day)).scalar_one_or_none() \
                or FlareDaily(org_id=c.org_id, stack_id=sid, day=day)
            d.flared_mscf, d.gas_produced_mscf, d.oil_bbl = _num(r.get("flared_mscf"), 0), _num(r.get("gas_produced_mscf"), 0), _num(r.get("oil_bbl"), 0)
            s.add(d)
            loaded += 1
    return {"loaded": loaded, "errors": errors}


@router.post("/flare/satellite/upload")
async def fl_sat(file: UploadFile = File(...), c: Ctx = Depends(mod("flare", write=True))):
    rows = _rows(await file.read(), file.filename or "")
    good = [r for r in rows if len(str(r.get("day") or "")) >= 10 and None not in (_num(r.get("lat")), _num(r.get("lon")), _num(r.get("radiant_heat_mw")))]
    with session_scope() as s:
        s.add_all([SatDetection(org_id=c.org_id, day=str(r["day"])[:10], lat=_num(r["lat"]), lon=_num(r["lon"]), radiant_heat_mw=_num(r["radiant_heat_mw"]),
                                source=str(r.get("source") or "VIIRS")[:40]) for r in good])
    flare.attribute(c.org_id)
    return {"loaded": len(good), "errors": len(rows) - len(good)}


class StackIn(BaseModel):
    facility_id: str
    code: str = Field(min_length=1, max_length=30)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


@router.get("/flare/stacks")
def fl_stacks(c: Ctx = Depends(mod("flare"))):
    with session_scope() as s:
        return [to_dict(x) for x in s.execute(select(FlareStack).where(FlareStack.org_id == c.org_id)).scalars()]


@router.post("/flare/stacks")
def fl_stack(body: StackIn, c: Ctx = Depends(mod("flare", write=True))):
    with session_scope() as s:
        st = s.execute(select(FlareStack).where(FlareStack.org_id == c.org_id, FlareStack.code == body.code.upper())).scalar_one_or_none() \
             or FlareStack(org_id=c.org_id, code=body.code.upper())
        st.facility_id, st.lat, st.lon = body.facility_id, body.lat, body.lon
        s.add(st)
        s.flush()
        return to_dict(st)


# ================================================================== Sentinel-PIPE
@router.get("/sentinel")
def se_overview(c: Ctx = Depends(mod("sentinel"))):
    return sentinel.overview(c.org_id)


@router.get("/sentinel/network")
def se_network(c: Ctx = Depends(mod("sentinel"))):
    return sentinel.network(c.org_id)


@router.get("/sentinel/events")
def se_events(kind: str = "", status: str = "", c: Ctx = Depends(mod("sentinel"))):
    return sentinel.events(c.org_id, kind, status)


@router.post("/sentinel/events/{eid}")
def se_event(eid: str, body: StatusIn, c: Ctx = Depends(mod("sentinel", write=True))):
    return _err(sentinel.update_event, c.org_id, eid, body.status, body.note, c.actor)


@router.get("/sentinel/pipelines/{pid}/trace")
def se_trace(pid: str, hours: int = 6, c: Ctx = Depends(mod("sentinel"))):
    return sentinel.segment_trace(c.org_id, pid, max(1, min(hours, 72)))


@router.get("/sentinel/pipelines/{pid}/corrosion")
def se_corrosion(pid: str, c: Ctx = Depends(mod("sentinel"))):
    return _err(sentinel.corrosion, c.org_id, pid)


@router.post("/sentinel/scan")
def se_scan(c: Ctx = Depends(mod("sentinel", write=True))):
    return {**sentinel.detect_leaks(c.org_id, actor=c.actor), **sentinel.detect_interference(c.org_id), **sentinel.forecast_corrosion(c.org_id)}


@router.post("/sentinel/flow/upload")
async def se_flow(file: UploadFile = File(...), c: Ctx = Depends(mod("sentinel", write=True))):
    return sentinel.ingest_flow(c.org_id, _rows(await file.read(), file.filename or ""))


@router.post("/sentinel/das/upload")
async def se_das(file: UploadFile = File(...), c: Ctx = Depends(mod("sentinel", write=True))):
    return sentinel.ingest_das(c.org_id, _rows(await file.read(), file.filename or ""))


@router.post("/sentinel/ili/upload")
async def se_ili(pipeline: str = Form(...), run_date: str = Form(..., pattern=r"^\d{4}-\d{2}-\d{2}$"), file: UploadFile = File(...),
                 c: Ctx = Depends(mod("sentinel", write=True))):
    return _err(sentinel.ingest_ili, c.org_id, pipeline, run_date, _rows(await file.read(), file.filename or ""))


class PipelineIn(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=160)
    product: str = "crude"
    diameter_in: float = Field(default=24, gt=0, le=60)
    route: list[list[float]] = Field(min_length=2, max_length=5000)
    mop_bar: float = Field(default=70, gt=0)
    nominal_wall_mm: float = Field(default=12.7, gt=0)
    min_wall_mm: float = Field(default=7.0, gt=0)
    stations: list[dict[str, Any]] = Field(default_factory=list, max_length=200)


@router.post("/sentinel/pipelines")
def se_pipeline(body: PipelineIn, c: Ctx = Depends(mod("sentinel", write=True))):
    from ..engines.common import path_km

    with session_scope() as s:
        p = s.execute(select(Pipeline).where(Pipeline.org_id == c.org_id, Pipeline.code == body.code.upper())).scalar_one_or_none() or Pipeline(org_id=c.org_id, code=body.code.upper())
        for k in ("name", "product", "diameter_in", "route", "mop_bar", "nominal_wall_mm", "min_wall_mm"):
            setattr(p, k, getattr(body, k))
        p.length_km = round(path_km(body.route), 2)
        s.add(p)
        s.flush()
        for st in body.stations:
            if not st.get("code") or _num(st.get("km")) is None:
                continue
            x = s.execute(select(PipeStation).where(PipeStation.org_id == c.org_id, PipeStation.code == str(st["code"]).upper())).scalar_one_or_none() \
                or PipeStation(org_id=c.org_id, code=str(st["code"]).upper(), pipeline_id=p.id, km=0)
            x.pipeline_id, x.km = p.id, _num(st["km"])
            x.lat, x.lon = sentinel.point_at_km(body.route, x.km)
            s.add(x)
        audit(s, c.org_id, c.actor, "pipeline.saved", p.code)
        return to_dict(p)


# ================================================================== Fuel-Chain
@router.get("/fuel")
def fu_overview(c: Ctx = Depends(mod("fuelchain"))):
    return fuelchain.overview(c.org_id)


@router.get("/fuel/trips")
def fu_trips(status: str = "", c: Ctx = Depends(mod("fuelchain"))):
    return fuelchain.trips(c.org_id, status)


@router.get("/fuel/trips/{code}")
def fu_trip(code: str, c: Ctx = Depends(mod("fuelchain"))):
    return _err(fuelchain.trip_detail, c.org_id, code)


class LoadIn(BaseModel):
    tanker: str
    depot: str
    station: str
    product: str = "PMS"
    litres: float


@router.post("/fuel/trips")
def fu_load(body: LoadIn, c: Ctx = Depends(mod("fuelchain", write=True))):
    return _err(fuelchain.load, c.org_id, body.tanker, body.depot, body.station, body.product, body.litres, c.actor)


class DeliverIn(BaseModel):
    received_l: float = Field(ge=0)


@router.post("/fuel/trips/{code}/deliver")
def fu_deliver(code: str, body: DeliverIn, c: Ctx = Depends(mod("fuelchain", write=True))):
    return _err(fuelchain.deliver, c.org_id, code, body.received_l, c.actor)


class TripResolveIn(BaseModel):
    outcome: str
    note: str = Field(default="", max_length=500)


@router.post("/fuel/trips/{code}/resolve")
def fu_resolve(code: str, body: TripResolveIn, c: Ctx = Depends(mod("fuelchain", write=True))):
    return _err(fuelchain.resolve, c.org_id, code, body.outcome, body.note, c.actor)


@router.get("/fuel/ledger")
def fu_ledger(c: Ctx = Depends(mod("fuelchain"))):
    return fuelchain.ledger(c.org_id)


@router.get("/fuel/ledger/verify")
def fu_verify(c: Ctx = Depends(mod("fuelchain"))):
    return fuelchain.verify(c.org_id)


@router.get("/fuel/ledger/export.json")
def fu_export(c: Ctx = Depends(mod("fuelchain"))):
    from ..db import LedgerEntry
    from ..engines.common import ledger_public_key

    with session_scope() as s:
        rows = [{k: v for k, v in to_dict(e).items() if k not in ("id", "org_id")} for e in s.execute(select(LedgerEntry).where(LedgerEntry.org_id == c.org_id).order_by(LedgerEntry.seq)).scalars()]
    body = json.dumps({"public_key_ed25519": ledger_public_key(c.org_id), "canonical_form": "json(sort_keys, compact) of {seq, kind, ref, payload, prev, at}", "entries": rows}, default=str)
    return PlainTextResponse(body, media_type="application/json", headers={"Content-Disposition": 'attachment; filename="ledger.json"'})


class OptIn(BaseModel):
    depot: str
    demand: dict[str, float] = Field(min_length=1, max_length=300)
    capacity_l: float = Field(default=33000, gt=1000, le=60000)


@router.post("/fuel/optimise")
def fu_optimise(body: OptIn, c: Ctx = Depends(mod("fuelchain"))):
    return _err(fuelchain.optimise, c.org_id, body.depot, body.demand, body.capacity_l)


@router.get("/fuel/fleet")
def fu_fleet(c: Ctx = Depends(mod("fuelchain"))):
    with session_scope() as s:
        tk = [to_dict(t) for t in s.execute(select(Tanker).where(Tanker.org_id == c.org_id).order_by(Tanker.code)).scalars()]
        st = [to_dict(x) for x in s.execute(select(FuelStation).where(FuelStation.org_id == c.org_id).order_by(FuelStation.name)).scalars()]
        dp = [to_dict(x) for x in s.execute(select(Facility).where(Facility.org_id == c.org_id, Facility.kind == "depot")).scalars()]
    return {"tankers": tk, "stations": st, "depots": dp}


@router.post("/fuel/gps/upload")
async def fu_gps(file: UploadFile = File(...), c: Ctx = Depends(mod("fuelchain", write=True))):
    return fuelchain.ingest_pings(c.org_id, _rows(await file.read(), file.filename or ""))


@router.post("/fuel/stations/upload")
async def fu_stations(file: UploadFile = File(...), c: Ctx = Depends(mod("fuelchain", write=True))):
    rows = _rows(await file.read(), file.filename or "")
    loaded, errors = 0, []
    with session_scope() as s:
        for i, r in enumerate(rows, start=1):
            code = str(r.get("code") or "").upper()[:20]
            if not code or not r.get("name") or _num(r.get("lat")) is None or _num(r.get("lon")) is None:
                errors.append({"row": i, "error": "code, name, lat and lon are required"})
                continue
            x = s.execute(select(FuelStation).where(FuelStation.org_id == c.org_id, FuelStation.code == code)).scalar_one_or_none() or FuelStation(org_id=c.org_id, code=code, lat=0, lon=0)
            x.name, x.city, x.lat, x.lon, x.radius_m = str(r["name"])[:160], str(r.get("city") or "")[:80], _num(r["lat"]), _num(r["lon"]), _num(r.get("radius_m"), 250)
            s.add(x)
            loaded += 1
    return {"loaded": loaded, "errors": errors}


@router.post("/fuel/tankers/upload")
async def fu_tankers(file: UploadFile = File(...), c: Ctx = Depends(mod("fuelchain", write=True))):
    rows = _rows(await file.read(), file.filename or "")
    loaded, errors = 0, []
    with session_scope() as s:
        for i, r in enumerate(rows, start=1):
            code = str(r.get("code") or "").upper()[:20]
            if not code:
                errors.append({"row": i, "error": "code is required"})
                continue
            t = s.execute(select(Tanker).where(Tanker.org_id == c.org_id, Tanker.code == code)).scalar_one_or_none() or Tanker(org_id=c.org_id, code=code)
            t.plate, t.carrier, t.capacity_l = str(r.get("plate") or "")[:20], str(r.get("carrier") or "")[:120], _num(r.get("capacity_l"), 33000)
            s.add(t)
            loaded += 1
    return {"loaded": loaded, "errors": errors}


# ================================================================== Revenue-Shield
@router.get("/revenue")
def rv_overview(c: Ctx = Depends(mod("revenue"))):
    return revenue.overview(c.org_id)


@router.get("/revenue/meters")
def rv_meters(q: str = "", min_score: float = 0, c: Ctx = Depends(mod("revenue"))):
    return revenue.meters(c.org_id, q[:60], min_score)


@router.get("/revenue/meters/{mid}")
def rv_meter(mid: str, c: Ctx = Depends(mod("revenue"))):
    return _err(revenue.meter_detail, c.org_id, mid)


@router.get("/revenue/balance")
def rv_balance(days: int = 30, c: Ctx = Depends(mod("revenue"))):
    return revenue.balance(c.org_id, max(7, min(days, 180)))


@router.get("/revenue/collections")
def rv_collections(c: Ctx = Depends(mod("revenue"))):
    return revenue.collections(c.org_id)


@router.post("/revenue/score")
def rv_score(c: Ctx = Depends(mod("revenue", write=True))):
    out = revenue.score(c.org_id, c.actor)
    out["risk_scored"] = revenue.risk(c.org_id)
    return out


@router.get("/revenue/inspections")
def rv_inspections(status: str = "", c: Ctx = Depends(mod("revenue"))):
    return revenue.inspections(c.org_id, status)


@router.post("/revenue/inspections/build")
def rv_build(c: Ctx = Depends(mod("revenue", write=True))):
    return revenue.build_queue(c.org_id, c.actor)


@router.post("/revenue/inspections/auto-assign")
def rv_autoassign(c: Ctx = Depends(mod("revenue", write=True))):
    return revenue.auto_assign(c.org_id, c.actor)


class AssignIn(BaseModel):
    agent_id: str


@router.post("/revenue/inspections/{iid}/assign")
def rv_assign(iid: str, body: AssignIn, c: Ctx = Depends(mod("revenue", write=True))):
    return _err(revenue.assign, c.org_id, iid, body.agent_id, c.actor)


@router.get("/revenue/inspectors")
def rv_inspectors(c: Ctx = Depends(mod("revenue"))):
    return field.agents(c.org_id)


class InspectorIn(BaseModel):
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=160)
    phone: str = Field(default="", max_length=40)
    email: str = Field(default="", max_length=254)
    zone: str = Field(default="", max_length=80)
    active: bool = True


@router.post("/revenue/inspectors")
def rv_inspector(body: InspectorIn, c: Ctx = Depends(role_at_least("admin"))):
    if "revenue" not in (c.org.get("modules") or []):
        raise HTTPException(403, "Revenue-Shield is not on your plan")
    with session_scope() as s:
        a = s.execute(select(Agent).where(Agent.org_id == c.org_id, Agent.code == body.code.upper())).scalar_one_or_none() or Agent(org_id=c.org_id, code=body.code.upper())
        a.name, a.phone, a.email, a.zone, a.active = body.name, body.phone, body.email.lower().strip(), body.zone, body.active
        s.add(a)
        s.flush()
        audit(s, c.org_id, c.actor, "inspector.saved", a.code)
        return to_dict(a)


@router.post("/revenue/meters/upload")
async def rv_meters_upload(file: UploadFile = File(...), c: Ctx = Depends(mod("revenue", write=True))):
    rows = _rows(await file.read(), file.filename or "")
    loaded, errors = 0, []
    with session_scope() as s:
        tx = {t.code: t.id for t in s.execute(select(Transformer).where(Transformer.org_id == c.org_id)).scalars()}
        for i, r in enumerate(rows, start=1):
            no = str(r.get("meter_no") or "").strip().upper()[:30]
            if not no:
                errors.append({"row": i, "error": "meter_no is required"})
                continue
            tcode = str(r.get("transformer") or "").upper()
            if tcode and tcode not in tx:
                t = Transformer(org_id=c.org_id, code=tcode[:30], zone=str(r.get("zone") or "")[:80])
                s.add(t)
                s.flush()
                tx[tcode] = t.id
            m = s.execute(select(Meter).where(Meter.org_id == c.org_id, Meter.meter_no == no)).scalar_one_or_none() or Meter(org_id=c.org_id, meter_no=no)
            new_tariff = str(r.get("tariff") or m.tariff or "A")[:20]
            if m.id and m.tariff and m.tariff != new_tariff:
                m.tariff_changed_on = utcnow().date().isoformat()
            m.customer, m.tariff, m.zone = str(r.get("customer") or "")[:160], new_tariff, str(r.get("zone") or "")[:80]
            m.transformer_id, m.lat, m.lon = tx.get(tcode), _num(r.get("lat")), _num(r.get("lon"))
            m.payment = "prepaid" if str(r.get("payment") or "").lower() == "prepaid" else "postpaid"
            s.add(m)
            loaded += 1
    return {"loaded": loaded, "errors": errors}


@router.post("/revenue/intervals/upload")
async def rv_intervals(file: UploadFile = File(...), c: Ctx = Depends(mod("revenue", write=True))):
    res = revenue.ingest_intervals(c.org_id, _rows(await file.read(), file.filename or ""))
    with session_scope() as s:
        meter(s, c.org_id, "meter_reads", res["accepted"])
    return res


@router.post("/revenue/tamper/upload")
async def rv_tamper(file: UploadFile = File(...), c: Ctx = Depends(mod("revenue", write=True))):
    return revenue.ingest_tamper(c.org_id, _rows(await file.read(), file.filename or ""))


@router.post("/revenue/transformer-energy/upload")
async def rv_tx(file: UploadFile = File(...), c: Ctx = Depends(mod("revenue", write=True))):
    rows = _rows(await file.read(), file.filename or "")
    loaded, errors = 0, []
    with session_scope() as s:
        tx = {t.code: t.id for t in s.execute(select(Transformer).where(Transformer.org_id == c.org_id)).scalars()}
        for i, r in enumerate(rows, start=1):
            tid, day, kwh = tx.get(str(r.get("transformer") or "").upper()), str(r.get("day") or "")[:10], _num(r.get("kwh_out"))
            if not tid or len(day) != 10 or kwh is None:
                errors.append({"row": i, "error": "a known transformer, day and kwh_out are required"})
                continue
            d = s.execute(select(TransformerDay).where(TransformerDay.org_id == c.org_id, TransformerDay.transformer_id == tid, TransformerDay.day == day)).scalar_one_or_none() \
                or TransformerDay(org_id=c.org_id, transformer_id=tid, day=day, kwh_out=0)
            d.kwh_out = kwh
            s.add(d)
            loaded += 1
    return {"loaded": loaded, "errors": errors}


@router.post("/revenue/bills/upload")
async def rv_bills(file: UploadFile = File(...), c: Ctx = Depends(mod("revenue", write=True))):
    rows = _rows(await file.read(), file.filename or "")
    loaded, errors = 0, []
    with session_scope() as s:
        mm = {m.meter_no: m.id for m in s.execute(select(Meter).where(Meter.org_id == c.org_id)).scalars()}
        for i, r in enumerate(rows, start=1):
            mid, period = mm.get(str(r.get("meter") or "").upper()), str(r.get("period") or "")[:7]
            amt = _num(r.get("amount"))
            if not mid or len(period) != 7 or amt is None:
                errors.append({"row": i, "error": "a known meter, period (YYYY-MM) and amount are required"})
                continue
            b = s.execute(select(Bill).where(Bill.org_id == c.org_id, Bill.meter_id == mid, Bill.period == period)).scalar_one_or_none() \
                or Bill(org_id=c.org_id, meter_id=mid, period=period, kwh=0, amount_minor=0)
            b.kwh, b.amount_minor = _num(r.get("kwh"), 0), int(round(amt * 100))
            b.paid_minor, b.paid_at = int(round((_num(r.get("paid"), 0)) * 100)), parse_dt(r.get("paid_at"))
            s.add(b)
            loaded += 1
    return {"loaded": loaded, "errors": errors}


# ================================================================== inspection app (role agent)
def _me_agent(c: Ctx) -> dict[str, Any]:
    a = field.agent_for(c.org_id, c.email)
    if not a:
        raise HTTPException(403, "This account isn't linked to an active inspector. Ask an admin to add your email under Revenue-Shield > Inspectors.")
    return a


@router.get("/field/me")
def field_me(c: Ctx = Depends(module("revenue"))):
    a = _me_agent(c)
    with session_scope() as s:
        open_n = s.scalar(select(func.count()).select_from(Inspection).where(Inspection.org_id == c.org_id, Inspection.agent_id == a["id"], Inspection.status == "assigned")) or 0
        day0 = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        done = s.execute(select(Inspection).where(Inspection.org_id == c.org_id, Inspection.agent_id == a["id"], Inspection.status == "done",
                                                  Inspection.done_at >= day0)).scalars().all()
    return {"agent": a, "org": c.org.get("name"), "today": {"open": open_n, "done": len(done), "recovered_minor": sum(i.recovered_minor for i in done)}}


class PushIn(BaseModel):
    device_id: str = Field(min_length=4, max_length=80)
    ops: list[dict[str, Any]] = Field(default_factory=list, max_length=5000)


@router.post("/field/sync/push")
def sync_push(body: PushIn, c: Ctx = Depends(module("revenue", write=True))):
    a = _me_agent(c)
    return field.push(c.org_id, a["id"], body.device_id, body.ops, c.email)


@router.get("/field/sync/pull")
def sync_pull(device_id: str, since: str = "", c: Ctx = Depends(module("revenue"))):
    a = _me_agent(c)
    return field.pull(c.org_id, a["id"], device_id, since)
