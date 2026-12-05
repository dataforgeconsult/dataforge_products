"""REST API for the nine solutions. Each route is gated by plan entitlement (deps.module) and role."""
from __future__ import annotations

import csv
import io
import json
from datetime import timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from ..db import (Consent, DataDomain, DataRequest, GoldenProperty, LedgerBlock, MatchDecision, Org, Payment, Policy, SourceRecord, Team, Tenant,
                  Ticket, Title, Transaction, Unit, Sensor, Valuation, aware, session_scope, to_dict, utcnow)
from ..deps import Ctx, module, org_ctx, role_at_least
from ..engines import avm, entity, ledger, maintenance, priceindex, privacy, rentrisk, sync, vacancy
from ..engines.geo import ZONES
from ..services import audit, submit_job, usage
from ..plans import plan

router = APIRouter(prefix="/api/m", tags=["solutions"])
MAX_UPLOAD = 25 * 1024 * 1024


def _rows_from_upload(content: bytes, filename: str) -> list[dict[str, Any]]:
    if len(content) > MAX_UPLOAD:
        raise HTTPException(413, "File too large (25 MB max). Use the API in batches or the Spark job for bulk loads.")
    name = filename.lower()
    text = content.decode("utf-8-sig", errors="replace")
    if name.endswith(".json") or name.endswith(".jsonl"):
        if name.endswith(".jsonl"):
            return [json.loads(l) for l in text.splitlines() if l.strip()]
        data = json.loads(text)
        return data if isinstance(data, list) else data.get("records", [])
    if name.endswith((".xlsx", ".xls")):
        import pandas as pd

        return pd.read_excel(io.BytesIO(content)).where(lambda d: d.notna(), None).to_dict("records")
    return list(csv.DictReader(io.StringIO(text)))


def _check_records_quota(c: Ctx, adding: int):
    lim = plan(c.org["plan"]).get("records")
    if not lim:
        return
    with session_scope() as s:
        have = s.execute(select(func.count(SourceRecord.id)).where(SourceRecord.org_id == c.org_id)).scalar() or 0
    if have + adding > lim:
        raise HTTPException(402, f"Your plan holds up to {lim:,} source records ({have:,} used). Upgrade for more capacity.")


# ================================================================== workspace-wide
@router.get("/overview")
def overview(c: Ctx = Depends(org_ctx)):
    mods = c.org.get("modules") or []
    out: dict[str, Any] = {"modules": mods}
    with session_scope() as s:
        if "entity" in mods:
            out["entity"] = entity.stats(c.org_id)
        if "avm" in mods:
            out["avm"] = {"valuations_30d": s.execute(select(func.count(Valuation.id)).where(Valuation.org_id == c.org_id,
                                                                                          Valuation.created_at > utcnow() - timedelta(days=30))).scalar(),
                "transactions": s.execute(select(func.count(Transaction.id)).where(Transaction.org_id == c.org_id)).scalar()}
        if "registry" in mods:
            out["registry"] = {"titles": s.execute(select(func.count(Title.id)).where(Title.org_id == c.org_id)).scalar(),
                               "disputed": s.execute(select(func.count(Title.id)).where(Title.org_id == c.org_id, Title.status == "disputed")).scalar(),
                               "blocks": s.execute(select(func.count(LedgerBlock.id)).where(LedgerBlock.org_id == c.org_id)).scalar()}
        if "maintenance" in mods:
            out["maintenance"] = {"open": s.execute(select(func.count(Ticket.id)).where(Ticket.org_id == c.org_id, Ticket.status.notin_(["resolved", "closed"]))).scalar()}
        if "vacancy" in mods:
            out["vacancy"] = {"vacant": s.execute(select(func.count(Unit.id)).where(Unit.org_id == c.org_id, Unit.occupancy == "vacant")).scalar(),
                              "units": s.execute(select(func.count(Unit.id)).where(Unit.org_id == c.org_id)).scalar()}
        if "privacy" in mods:
            out["privacy"] = {"open_requests": s.execute(select(func.count(DataRequest.id)).where(DataRequest.org_id == c.org_id, DataRequest.status == "open")).scalar()}
        out["usage"] = usage(s, c.org_id)
    if "rentrisk" in mods:
        p = rentrisk.portfolio(c.org_id)
        out["rentrisk"] = {k: p[k] for k in ("bands", "expected_loss_monthly", "rent_roll_monthly", "expected_loss_pct")}
    if "index" in mods:
        pts = priceindex.series(c.org_id, "ALL")
        out["index"] = {"latest": pts[-1] if pts else None, "series": pts[-24:]}
    if "sync" in mods:
        st = sync.status(c.org_id)
        out["sync"] = {"devices": len(st["devices"]), "documents": st["documents"]}
    return out


class SampleIn(BaseModel):
    train: bool = True


@router.post("/sample-data")
def sample_data(body: SampleIn, c: Ctx = Depends(role_at_least("admin"))):
    from ..seed import seed_org

    res = seed_org(c.org_id, c.org.get("modules") or [], body.train)
    with session_scope() as s:
        o = s.get(Org, c.org_id)
        o.onboarding = {**(o.onboarding or {}), "data": True}
        audit(s, c.org_id, c.actor, "workspace.sample_data_loaded", "", {"modules": list(res)})
    return res


@router.get("/zones")
def zones(c: Ctx = Depends(org_ctx)):
    return [{"zone": z, "city": v[2], "lat": v[0], "lon": v[1]} for z, v in ZONES.items()]


# ================================================================== 1. entity resolution
@router.get("/entity/stats")
def ent_stats(c: Ctx = Depends(module("entity"))):
    return entity.stats(c.org_id)


class IngestIn(BaseModel):
    source: str
    records: list[dict[str, Any]]
    mapping: Optional[dict[str, str]] = None
    resolve: bool = False


@router.post("/entity/ingest")
def ent_ingest(body: IngestIn, c: Ctx = Depends(module("entity", write=True))):
    _check_records_quota(c, len(body.records))
    res = entity.ingest(c.org_id, body.source, body.records, body.mapping, c.actor)
    if body.resolve:
        res["resolution"] = entity.resolve(c.org_id, c.actor)
    return res


@router.post("/entity/upload")
async def ent_upload(source: str = Form(...), resolve: bool = Form(True), mapping: str = Form(""), file: UploadFile = File(...),
                     c: Ctx = Depends(module("entity", write=True))):
    rows = _rows_from_upload(await file.read(), file.filename or "data.csv")
    _check_records_quota(c, len(rows))
    res = entity.ingest(c.org_id, source, rows, json.loads(mapping) if mapping else None, c.actor)
    if resolve:
        res["resolution"] = entity.resolve(c.org_id, c.actor)
    return res


@router.post("/entity/resolve")
def ent_resolve(wait: bool = True, c: Ctx = Depends(module("entity", write=True))):
    if wait:
        return entity.resolve(c.org_id, c.actor)
    return submit_job(c.org_id, "entity.resolve", {"actor": c.actor}, c.actor)


class CompareIn(BaseModel):
    a: dict[str, Any]
    b: dict[str, Any]


@router.post("/entity/compare")
def ent_compare(body: CompareIn, c: Ctx = Depends(module("entity"))):
    from ..engines.geo import canonical_zone, geocode

    def prep(x):
        r = entity.map_record(x)
        if r.get("lat") is None and (r.get("address") or r.get("zone")):
            g = geocode(f"{r.get('address', '')} {r.get('zone', '')}")
            if g:
                r["lat"], r["lon"] = g[0], g[1]
        r["zone"] = canonical_zone(str(r.get("zone") or r.get("address") or ""))
        return r
    return entity.compare(prep(body.a), prep(body.b))


@router.get("/entity/golden")
def ent_golden(q: str = "", zone: str = "", multi: bool = False, page: int = 1, size: int = 50, c: Ctx = Depends(module("entity"))):
    with session_scope() as s:
        stmt = select(GoldenProperty).where(GoldenProperty.org_id == c.org_id)
        if q:
            stmt = stmt.where(or_(GoldenProperty.name.ilike(f"%{q}%"), GoldenProperty.address.ilike(f"%{q}%")))
        if zone:
            stmt = stmt.where(GoldenProperty.zone == zone)
        if multi:
            stmt = stmt.where(GoldenProperty.record_count > 1)
        total = s.execute(select(func.count()).select_from(stmt.subquery())).scalar()
        rows = s.execute(stmt.order_by(GoldenProperty.record_count.desc(), GoldenProperty.name).offset((page - 1) * size).limit(min(size, 200))).scalars().all()
        return {"total": total, "page": page, "items": [to_dict(g) for g in rows]}


@router.get("/entity/golden/{gid}")
def ent_golden_one(gid: str, c: Ctx = Depends(module("entity"))):
    with session_scope() as s:
        g = s.get(GoldenProperty, gid)
        if not g or g.org_id != c.org_id:
            raise HTTPException(404, "Not found")
        recs = s.execute(select(SourceRecord).where(SourceRecord.golden_id == gid)).scalars().all()
        return {**to_dict(g), "records": [to_dict(r) for r in recs]}


@router.post("/entity/golden/{gid}/lock")
def ent_lock(gid: str, locked: bool = True, c: Ctx = Depends(module("entity", write=True))):
    with session_scope() as s:
        g = s.get(GoldenProperty, gid)
        if not g or g.org_id != c.org_id:
            raise HTTPException(404, "Not found")
        g.manual_lock = locked
        audit(s, c.org_id, c.actor, "entity.golden_locked" if locked else "entity.golden_unlocked", gid)
    return {"ok": True}


@router.get("/entity/review")
def ent_review(c: Ctx = Depends(module("entity"))):
    with session_scope() as s:
        ds = s.execute(select(MatchDecision).where(MatchDecision.org_id == c.org_id, MatchDecision.status == "pending")
                       .order_by(MatchDecision.score.desc()).limit(100)).scalars().all()
        ids = {d.a_id for d in ds} | {d.b_id for d in ds}
        recs = {r.id: to_dict(r) for r in s.execute(select(SourceRecord).where(SourceRecord.id.in_(ids))).scalars()} if ids else {}
        return [{**to_dict(d), "a": recs.get(d.a_id), "b": recs.get(d.b_id)} for d in ds]


class DecideIn(BaseModel):
    status: str


@router.post("/entity/review/{did}")
def ent_decide(did: str, body: DecideIn, c: Ctx = Depends(module("entity", write=True))):
    try:
        return entity.decide(c.org_id, did, body.status, c.actor)
    except KeyError:
        raise HTTPException(404, "Not found")
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.get("/entity/export.csv")
def ent_export(c: Ctx = Depends(module("entity"))):
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = ["id", "name", "address", "zone", "property_type", "lat", "lon", "size_m2", "units", "bedrooms", "list_price", "record_count", "confidence", "sources"]
    w.writerow(cols)
    with session_scope() as s:
        for g in s.execute(select(GoldenProperty).where(GoldenProperty.org_id == c.org_id)).scalars():
            d = to_dict(g)
            d["sources"] = "|".join(d["sources"])
            w.writerow([d.get(k) for k in cols])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=golden_properties.csv"})


# ================================================================== 2. land registry
@router.get("/registry/titles")
def reg_titles(q: str = "", status: str = "", c: Ctx = Depends(module("registry"))):
    with session_scope() as s:
        stmt = select(Title).where(Title.org_id == c.org_id)
        if q:
            stmt = stmt.where(or_(Title.title_no.ilike(f"%{q}%"), Title.lga.ilike(f"%{q}%"), Title.plot_ref.ilike(f"%{q}%")))
        if status:
            stmt = stmt.where(Title.status == status)
        rows = s.execute(stmt.order_by(Title.created_at.desc()).limit(500)).scalars().all()
        return [to_dict(t, exclude=("ocr_text",)) for t in rows]


@router.post("/registry/titles")
async def reg_register(title_no: str = Form(...), owner_name: str = Form(...), title_type: str = Form("C of O"), lga: str = Form(""),
                       state: str = Form("Lagos"), area_m2: Optional[float] = Form(None), plot_ref: str = Form(""), file: Optional[UploadFile] = File(None),
                       c: Ctx = Depends(module("registry", write=True))):
    doc = await file.read() if file else None
    try:
        return ledger.register(c.org_id, {"title_no": title_no, "owner_name": owner_name, "title_type": title_type, "lga": lga, "state": state,
                                          "area_m2": area_m2, "plot_ref": plot_ref}, doc, file.filename if file else "", c.actor)
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.post("/registry/verify")
async def reg_verify(title_no: str = Form(...), doc_hash: str = Form(""), file: Optional[UploadFile] = File(None), c: Ctx = Depends(module("registry", metric="title_verifications"))):
    doc = await file.read() if file else None
    return ledger.verify(c.org_id, title_no.strip(), doc, doc_hash.strip() or None)


class EventIn(BaseModel):
    event: str
    payload: dict[str, Any] = {}


@router.post("/registry/titles/{tid}/events")
def reg_event(tid: str, body: EventIn, c: Ctx = Depends(module("registry", write=True))):
    try:
        return ledger.event(c.org_id, tid, body.event, body.payload, c.actor)
    except KeyError:
        raise HTTPException(404, "Not found")
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.post("/registry/seal")
def reg_seal(c: Ctx = Depends(module("registry", write=True))):
    return ledger.seal_block(c.org_id, c.actor) or {"sealed": False, "detail": "No pending entries"}


@router.get("/registry/chain")
def reg_chain(c: Ctx = Depends(module("registry"))):
    with session_scope() as s:
        blocks = s.execute(select(LedgerBlock).where(LedgerBlock.org_id == c.org_id).order_by(LedgerBlock.height.desc()).limit(50)).scalars().all()
        return {"integrity": ledger.verify_chain(c.org_id), "blocks": [to_dict(b) for b in blocks], "public_key_pem": ledger.public_key_pem(),
                "key_id": ledger.key_id()}


# ================================================================== 3. rent default
@router.get("/rentrisk/portfolio")
def rr_portfolio(c: Ctx = Depends(module("rentrisk"))):
    return rentrisk.portfolio(c.org_id)


class ScoreIn(BaseModel):
    monthly_rent: float = Field(gt=0)
    income_monthly: Optional[float] = None
    on_time_payments_12m: int = 10
    tenancy_months: float = 12
    mobile_money: str = "partial"
    utility_on_time: float = 0.8
    deposit_months: float = 1


@router.post("/rentrisk/score")
def rr_score(body: ScoreIn, c: Ctx = Depends(module("rentrisk", write=True))):
    return rentrisk.score_inputs(c.org_id, body.model_dump())


@router.post("/rentrisk/train")
def rr_train(wait: bool = True, c: Ctx = Depends(module("rentrisk", write=True))):
    if not wait:
        return submit_job(c.org_id, "rentrisk.train", {"actor": c.actor}, c.actor)
    try:
        out = rentrisk.train(c.org_id, c.actor)
        out["scored"] = rentrisk.score_all(c.org_id)
        return out
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.post("/rentrisk/rescore")
def rr_rescore(c: Ctx = Depends(module("rentrisk", write=True))):
    return rentrisk.score_all(c.org_id)


@router.get("/rentrisk/model")
def rr_model(c: Ctx = Depends(module("rentrisk"))):
    from ..engines import models

    return models.history(c.org_id, "rentrisk")


class TenantIn(BaseModel):
    ref: str
    name: str = ""
    phone: str = ""
    property_name: str = ""
    monthly_rent: float
    income_monthly: Optional[float] = None
    tenancy_months: int = 0
    mobile_money: str = "none"
    utility_on_time_ratio: Optional[float] = None
    deposit_months: float = 1
    payments: list[dict[str, Any]] = []     # [{due_date, paid_at|null, amount}]


@router.post("/rentrisk/tenants")
def rr_tenants(body: list[TenantIn], c: Ctx = Depends(module("rentrisk", write=True))):
    from datetime import datetime

    n = p = 0
    for t in body:
        nt = privacy.tokenize(c.org_id, "name", t.name, subject=t.phone or t.name) if t.name else ""
        pt = privacy.tokenize(c.org_id, "phone", t.phone, subject=t.phone) if t.phone else ""
        with session_scope() as s:
            row = s.execute(select(Tenant).where(Tenant.org_id == c.org_id, Tenant.ref == t.ref)).scalar_one_or_none()
            vals = dict(name_token=nt, phone_token=pt, property_name=t.property_name, monthly_rent=t.monthly_rent, income_monthly=t.income_monthly,
                        tenancy_months=t.tenancy_months, mobile_money=t.mobile_money, utility_on_time_ratio=t.utility_on_time_ratio, deposit_months=t.deposit_months)
            if row is None:
                row = Tenant(org_id=c.org_id, ref=t.ref, **vals)
                s.add(row)
                s.flush()
            else:
                for k, v in vals.items():
                    setattr(row, k, v)
            for pay in t.payments:
                due = datetime.fromisoformat(str(pay["due_date"]))
                paid = datetime.fromisoformat(str(pay["paid_at"])) if pay.get("paid_at") else None
                s.add(Payment(org_id=c.org_id, tenant_id=row.id, due_date=aware(due), paid_at=aware(paid), amount=float(pay.get("amount") or t.monthly_rent),
                              channel=pay.get("channel", "transfer")))
                p += 1
        n += 1
    with session_scope() as s:
        audit(s, c.org_id, c.actor, "rentrisk.tenants_loaded", "", {"tenants": n, "payments": p})
    return {"tenants": n, "payments": p}


# ================================================================== 4. AVM
class ValueIn(BaseModel):
    zone: str
    property_type: str = "flat"
    size_m2: float = Field(gt=0)
    bedrooms: int = 0
    age_years: float = 0
    condition: str = "good"
    lat: Optional[float] = None
    lon: Optional[float] = None
    reference: str = ""


@router.post("/avm/value")
def avm_value(body: ValueIn, c: Ctx = Depends(module("avm", write=True))):
    try:
        return avm.value(c.org_id, body.model_dump(exclude={"reference"}), c.actor, body.reference)
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.post("/avm/batch")
async def avm_batch(file: UploadFile = File(...), c: Ctx = Depends(module("avm", write=True))):
    rows = _rows_from_upload(await file.read(), file.filename or "x.csv")
    if len(rows) > 5000:
        raise HTTPException(413, "Batch valuation accepts up to 5,000 properties per file")
    out = []
    for r in rows:
        try:
            v = avm.value(c.org_id, {k: (float(r[k]) if k in ("size_m2", "age_years", "lat", "lon") and r.get(k) not in (None, "") else r.get(k))
                                     for k in ("zone", "property_type", "size_m2", "bedrooms", "age_years", "condition", "lat", "lon") if r.get(k) not in (None, "")},
                          c.actor, str(r.get("reference", "")))
            out.append({**r, "value": v["value"], "low": v["low"], "high": v["high"], "confidence": v["confidence"], "error": ""})
        except (ValueError, KeyError) as e:
            out.append({**r, "error": str(e)})
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(out[0].keys()) if out else ["error"])
    w.writeheader()
    w.writerows(out)
    return PlainTextResponse(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=valuations.csv"})


@router.get("/avm/valuations")
def avm_list(c: Ctx = Depends(module("avm"))):
    return avm.recent(c.org_id)


@router.post("/avm/train")
def avm_train(wait: bool = True, c: Ctx = Depends(module("avm", write=True))):
    if not wait:
        return submit_job(c.org_id, "avm.train", {"actor": c.actor}, c.actor)
    try:
        return avm.train(c.org_id, c.actor)
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.get("/avm/model")
def avm_model(c: Ctx = Depends(module("avm"))):
    from ..engines import models

    with session_scope() as s:
        n = s.execute(select(func.count(Transaction.id)).where(Transaction.org_id == c.org_id, Transaction.kind == "sale")).scalar()
    return {"versions": models.history(c.org_id, "avm"), "transactions": n, "min_train": avm.MIN_TRAIN}


@router.post("/transactions/upload")
async def tx_upload(kind: str = Form("sale"), file: UploadFile = File(...), c: Ctx = Depends(role_at_least("analyst"))):
    if not ({"avm", "index"} & set(c.org.get("modules") or [])):
        raise HTTPException(403, "Transactions are used by the AVM and price index, which are not in your plan")
    from datetime import datetime

    from ..engines.geo import canonical_zone

    rows = _rows_from_upload(await file.read(), file.filename or "x.csv")
    ok, bad = 0, []
    with session_scope() as s:
        for i, r in enumerate(rows):
            try:
                z = canonical_zone(str(r.get("zone", ""))) or str(r.get("zone", ""))
                s.add(Transaction(org_id=c.org_id, kind=kind, zone=z, property_type=str(r.get("property_type") or "flat"), size_m2=float(r["size_m2"]),
                                  bedrooms=int(float(r.get("bedrooms") or 0)), age_years=float(r.get("age_years") or 0), condition=str(r.get("condition") or "good"),
                                  lat=float(r["lat"]) if r.get("lat") not in (None, "") else None, lon=float(r["lon"]) if r.get("lon") not in (None, "") else None,
                                  price=float(str(r["price"]).replace(",", "")), date=aware(datetime.fromisoformat(str(r["date"])[:10])),
                                  golden_id=r.get("golden_id") or None, source=str(r.get("source") or "upload")))
                ok += 1
            except Exception as e:
                bad.append({"row": i + 2, "error": str(e)[:120]})
        audit(s, c.org_id, c.actor, "transactions.uploaded", kind, {"rows": ok, "errors": len(bad)})
    return {"loaded": ok, "errors": bad[:50]}


# ================================================================== 5. vacancy
@router.get("/vacancy/overview")
def vac_overview(c: Ctx = Depends(module("vacancy"))):
    return vacancy.overview(c.org_id)


@router.post("/vacancy/assess")
def vac_assess(c: Ctx = Depends(module("vacancy", write=True))):
    return vacancy.assess(c.org_id, c.actor)


class ReadingsIn(BaseModel):
    readings: list[dict[str, Any]]


@router.post("/vacancy/readings")
def vac_readings(body: ReadingsIn, c: Ctx = Depends(module("vacancy", write=True))):
    if len(body.readings) > 50_000:
        raise HTTPException(413, "Send at most 50,000 readings per request")
    return vacancy.ingest(c.org_id, body.readings, c.actor)


@router.get("/vacancy/units/{uid}/series")
def vac_series(uid: str, days: int = 60, c: Ctx = Depends(module("vacancy"))):
    try:
        return vacancy.unit_series(c.org_id, uid, days)
    except KeyError:
        raise HTTPException(404, "Not found")


class UnitIn(BaseModel):
    code: str
    property_name: str = ""
    zone: str = ""
    use: str = "residential"
    size_m2: Optional[float] = None
    asking_rent: Optional[float] = None
    lease_start: Optional[str] = None
    lease_end: Optional[str] = None
    sensors: list[dict[str, str]] = []      # [{device_id, kind}]


@router.post("/vacancy/units")
def vac_units(body: list[UnitIn], c: Ctx = Depends(module("vacancy", write=True))):
    from datetime import datetime

    n = 0
    with session_scope() as s:
        for u in body:
            row = s.execute(select(Unit).where(Unit.org_id == c.org_id, Unit.code == u.code)).scalar_one_or_none()
            vals = dict(property_name=u.property_name, zone=u.zone, use=u.use, size_m2=u.size_m2, asking_rent=u.asking_rent,
                        lease_start=aware(datetime.fromisoformat(u.lease_start)) if u.lease_start else None,
                        lease_end=aware(datetime.fromisoformat(u.lease_end)) if u.lease_end else None)
            if row is None:
                row = Unit(org_id=c.org_id, code=u.code, **vals)
                s.add(row)
                s.flush()
            else:
                for k, v in vals.items():
                    setattr(row, k, v)
            for sen in u.sensors:
                if sen.get("kind") not in ("electricity_kwh", "water_l", "motion", "door"):
                    raise HTTPException(422, "sensor kind must be electricity_kwh, water_l, motion or door")
                if not s.execute(select(Sensor.id).where(Sensor.org_id == c.org_id, Sensor.device_id == sen["device_id"])).first():
                    s.add(Sensor(org_id=c.org_id, unit_id=row.id, device_id=sen["device_id"], kind=sen["kind"]))
            n += 1
        audit(s, c.org_id, c.actor, "vacancy.units_saved", "", {"units": n})
    return {"units": n}


# ================================================================== 6. maintenance
@router.get("/maintenance/board")
def mt_board(c: Ctx = Depends(module("maintenance"))):
    return maintenance.board(c.org_id)


class ClassifyIn(BaseModel):
    text: str


@router.post("/maintenance/classify")
def mt_classify(body: ClassifyIn, c: Ctx = Depends(module("maintenance"))):
    return maintenance.classify(c.org_id, body.text)


class TicketIn(BaseModel):
    text: str
    channel: str = "web"
    reporter: str = ""
    unit_code: str = ""
    zone: str = ""


@router.post("/maintenance/tickets")
def mt_create(body: TicketIn, c: Ctx = Depends(module("maintenance", write=True))):
    try:
        return maintenance.create(c.org_id, body.text, body.channel, body.reporter, body.unit_code, body.zone, c.actor)
    except ValueError as e:
        raise HTTPException(422, str(e))


class TicketPatch(BaseModel):
    status: Optional[str] = None
    category: Optional[str] = None
    priority: Optional[str] = None
    team_id: Optional[str] = None
    note: str = ""


@router.patch("/maintenance/tickets/{tid}")
def mt_update(tid: str, body: TicketPatch, c: Ctx = Depends(module("maintenance", write=True))):
    try:
        return maintenance.update(c.org_id, tid, body.model_dump(exclude_none=True), c.actor)
    except KeyError:
        raise HTTPException(404, "Not found")
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.post("/maintenance/retrain")
def mt_retrain(c: Ctx = Depends(module("maintenance", write=True))):
    return maintenance.train(c.org_id)


class TeamIn(BaseModel):
    name: str
    trade: str
    contact: str = ""
    zones: list[str] = []


@router.post("/maintenance/teams")
def mt_team(body: TeamIn, c: Ctx = Depends(module("maintenance", write=True))):
    if body.trade not in maintenance.CATEGORIES + ["general"]:
        raise HTTPException(422, "trade must be one of " + ", ".join(maintenance.CATEGORIES + ["general"]))
    with session_scope() as s:
        t = Team(org_id=c.org_id, **body.model_dump())
        s.add(t)
        s.flush()
        return to_dict(t)


@router.get("/maintenance/channels")
def mt_channels(request: Request, c: Ctx = Depends(module("maintenance"))):
    from ..security import random_token
    from ..settings import get_settings

    with session_scope() as s:
        o = s.get(Org, c.org_id)
        tok = (o.settings or {}).get("inbound_token")
        if not tok:
            tok = random_token(18)
            o.settings = {**(o.settings or {}), "inbound_token": tok}
    base = get_settings().base_url
    return {"whatsapp_sms_webhook": f"{base}/api/hooks/maintenance/{tok}/twilio", "email_webhook": f"{base}/api/hooks/maintenance/{tok}/email",
            "voice_transcript_webhook": f"{base}/api/hooks/maintenance/{tok}/voice",
            "notes": "Point your Twilio WhatsApp sender's incoming-message webhook at the first URL. Set DFRE_TWILIO_AUTH_TOKEN so signatures are verified."}


# ================================================================== 7. price index
@router.post("/index/compute")
def ix_compute(kind: str = "sale", wait: bool = True, c: Ctx = Depends(module("index", write=True))):
    if not wait:
        return submit_job(c.org_id, "index.compute", {"kind": kind, "actor": c.actor}, c.actor)
    try:
        return priceindex.compute(c.org_id, kind, c.actor)
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.get("/index/series")
def ix_series(zone: str = "ALL", method: str = "hedonic", kind: str = "sale", c: Ctx = Depends(module("index"))):
    return {"zone": zone, "method": method, "points": priceindex.series(c.org_id, zone, method, kind)}


@router.get("/index/available")
def ix_available(c: Ctx = Depends(module("index"))):
    return priceindex.available(c.org_id)


class PublishIn(BaseModel):
    through_period: str


@router.post("/index/publish")
def ix_publish(body: PublishIn, c: Ctx = Depends(module("index", write=True))):
    return priceindex.publish(c.org_id, body.through_period, c.actor)


# ================================================================== 8. privacy
@router.get("/privacy/catalog")
def pv_catalog(c: Ctx = Depends(module("privacy"))):
    privacy.ensure_defaults(c.org_id)
    with session_scope() as s:
        doms = [to_dict(d) for d in s.execute(select(DataDomain).where(DataDomain.org_id == c.org_id)).scalars()]
        pols = [to_dict(p) for p in s.execute(select(Policy).where(Policy.org_id == c.org_id).order_by(Policy.priority)).scalars()]
        reqs = [to_dict(r) for r in s.execute(select(DataRequest).where(DataRequest.org_id == c.org_id).order_by(DataRequest.created_at.desc()).limit(100)).scalars()]
        cons = [to_dict(x) for x in s.execute(select(Consent).where(Consent.org_id == c.org_id).order_by(Consent.at.desc()).limit(100)).scalars()]
        from ..db import VaultToken

        vault = {"tokens": s.execute(select(func.count(VaultToken.id)).where(VaultToken.org_id == c.org_id)).scalar(),
                 "erased": s.execute(select(func.count(VaultToken.id)).where(VaultToken.org_id == c.org_id, VaultToken.erased_at.is_not(None))).scalar()}
    for r in reqs:
        r["overdue"] = r["status"] == "open" and r["due_at"] < utcnow().isoformat()
    return {"domains": doms, "policies": pols, "requests": reqs, "consents": cons, "vault": vault, "classifications": privacy.CLASSIFICATIONS}


class DomainIn(BaseModel):
    name: str
    owner_email: str = ""
    description: str = ""
    products: list[dict[str, Any]] = []


@router.put("/privacy/domains")
def pv_domain(body: DomainIn, c: Ctx = Depends(module("privacy", write=True))):
    with session_scope() as s:
        d = s.execute(select(DataDomain).where(DataDomain.org_id == c.org_id, DataDomain.name == body.name)).scalar_one_or_none()
        if d is None:
            d = DataDomain(org_id=c.org_id, name=body.name)
            s.add(d)
        d.owner_email, d.description, d.products = body.owner_email, body.description, body.products
        audit(s, c.org_id, c.actor, "privacy.domain_saved", body.name)
        s.flush()
        return to_dict(d)


class PolicyIn(BaseModel):
    name: str
    effect: str
    rule: dict[str, Any]
    priority: int = 100
    enabled: bool = True


@router.post("/privacy/policies")
def pv_policy(body: PolicyIn, c: Ctx = Depends(role_at_least("admin"))):
    if body.effect not in ("allow", "deny", "mask"):
        raise HTTPException(422, "effect must be allow, deny or mask")
    if "privacy" not in (c.org.get("modules") or []):
        raise HTTPException(403, "Privacy Data Mesh is not in your plan")
    with session_scope() as s:
        p = Policy(org_id=c.org_id, **body.model_dump())
        s.add(p)
        audit(s, c.org_id, c.actor, "privacy.policy_created", body.name, body.model_dump())
        s.flush()
        return to_dict(p)


@router.patch("/privacy/policies/{pid}")
def pv_policy_patch(pid: str, body: PolicyIn, c: Ctx = Depends(role_at_least("admin"))):
    with session_scope() as s:
        p = s.get(Policy, pid)
        if not p or p.org_id != c.org_id:
            raise HTTPException(404, "Not found")
        for k, v in body.model_dump().items():
            setattr(p, k, v)
        audit(s, c.org_id, c.actor, "privacy.policy_updated", body.name, body.model_dump())
        return to_dict(p)


class DecideReq(BaseModel):
    role: str
    purpose: str
    classification: str
    domain: str = ""
    subject: str = ""


@router.post("/privacy/decide")
def pv_decide(body: DecideReq, c: Ctx = Depends(module("privacy"))):
    subj = privacy.subject_token(c.org_id, body.subject) if body.subject and not body.subject.startswith("subj_") else body.subject
    return privacy.decide(c.org_id, body.role, body.purpose, body.classification, body.domain, subj)


class TokenizeIn(BaseModel):
    field: str
    values: list[str]
    subject: str = ""


@router.post("/privacy/tokenize")
def pv_tokenize(body: TokenizeIn, c: Ctx = Depends(module("privacy", write=True, metric="tokenizations"))):
    return {"tokens": [privacy.tokenize(c.org_id, body.field, v, body.subject or v) for v in body.values[:1000]]}


class RevealIn(BaseModel):
    token: str
    purpose: str
    classification: str = "pii"


@router.post("/privacy/reveal")
def pv_reveal(body: RevealIn, c: Ctx = Depends(module("privacy"))):
    return privacy.reveal(c.org_id, body.token, c.role if c.via == "session" else "analyst", body.purpose, c.actor, body.classification)


class ConsentIn(BaseModel):
    identity: str
    purpose: str
    granted: bool
    source: str = "api"
    lawful_basis: str = "consent"


@router.post("/privacy/consents")
def pv_consent(body: ConsentIn, c: Ctx = Depends(module("privacy", write=True))):
    return privacy.record_consent(c.org_id, body.identity, body.purpose, body.granted, body.source, c.actor, body.lawful_basis)


class RequestIn(BaseModel):
    kind: str
    identity: str


@router.post("/privacy/requests")
def pv_request(body: RequestIn, c: Ctx = Depends(module("privacy", write=True))):
    try:
        return privacy.open_request(c.org_id, body.kind, body.identity, c.actor)
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.post("/privacy/requests/{rid}/fulfil")
def pv_fulfil(rid: str, c: Ctx = Depends(role_at_least("admin"))):
    if "privacy" not in (c.org.get("modules") or []):
        raise HTTPException(403, "Privacy Data Mesh is not in your plan")
    try:
        return privacy.fulfil_request(c.org_id, rid, c.actor)
    except KeyError:
        raise HTTPException(404, "Not found")


# ================================================================== 9. offline sync
class PushIn(BaseModel):
    device_id: str
    ops: list[dict[str, Any]]


@router.post("/sync/push")
def sy_push(body: PushIn, c: Ctx = Depends(module("sync", write=True))):
    if len(body.ops) > 5000:
        raise HTTPException(413, "Push at most 5,000 operations per request")
    return sync.push(c.org_id, body.device_id[:80], body.ops, c.email)


@router.get("/sync/pull")
def sy_pull(device_id: str, since: str = "", c: Ctx = Depends(module("sync"))):
    return sync.pull(c.org_id, device_id[:80], since)


@router.get("/sync/status")
def sy_status(c: Ctx = Depends(module("sync"))):
    return sync.status(c.org_id)
