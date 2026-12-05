"""F7 Scope 3 emissions pipeline.

Purchased goods (category 1): for each SKU, bill-of-materials kg per unit x material factor (kg CO2e per kg). Supplier-specific
factors (from an EPD or supplier disclosure) are marked primary; database averages are secondary.

Transport (category 4 upstream, category 9 downstream): each bill of lading is joined to its batch and route.
  distance   the GPS track length when there is one (quality "gps"); else the carrier's declared km ("declared");
             else the straight line between the first and last waypoint x 1.3 for road ("estimated")
  zones      road kilometres whose segment midpoint falls inside an emission zone are multiplied by the zone factor
             (congestion, terrain), so a Lagos-Apapa crawl costs more than an open highway
  kg CO2e    tonnes x adjusted km x the mode factor (kg CO2e per tonne-km)

The mode factors shipped here are INDICATIVE DEFAULTS of the right order of magnitude. Before reporting, replace them with
the values for your reporting year from GLEC / DEFRA / your carriers (org setting `emission_factors`), and record the source.
Every shipment keeps its full calculation (`calc`), so any figure in the report can be traced back.
"""
from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import select

from ..db import Batch, BomLine, EmissionZone, Material, Product, Shipment, session_scope, to_dict, utcnow
from ..services import audit
from .common import haversine_km, org_settings, parse_dt, path_km

DEFAULT_FACTORS = {"road": 0.105, "rail": 0.028, "sea": 0.016, "air": 0.60}       # kg CO2e per tonne-km, indicative only
DETOUR = {"road": 1.3, "rail": 1.2, "sea": 1.15, "air": 1.05}


def factors(org_id: str) -> dict[str, Any]:
    custom = org_settings(org_id).get("emission_factors") or {}
    f = {**DEFAULT_FACTORS, **{k: float(v) for k, v in custom.items() if k in DEFAULT_FACTORS}}
    return {"factors": f, "source": org_settings(org_id).get("emission_factor_source") or "Indicative defaults - replace before reporting",
            "custom": bool(custom)}


def _in(z: EmissionZone, lat: float, lon: float) -> bool:
    return z.min_lat <= lat <= z.max_lat and z.min_lon <= lon <= z.max_lon


def calculate(s, org_id: str, sh: Shipment, zones: list[EmissionZone], fac: dict[str, float]):
    pts = [tuple(p) for p in (sh.route or []) if isinstance(p, (list, tuple)) and len(p) >= 2]
    zone_km: dict[str, float] = defaultdict(float)
    if len(pts) >= 3:
        km, quality = path_km(pts), "gps"
        adj = 0.0
        for a, b in zip(pts, pts[1:]):
            seg = haversine_km(a[0], a[1], b[0], b[1])
            mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            z = next((z for z in zones if _in(z, *mid)), None) if sh.mode == "road" else None
            if z:
                zone_km[z.name] += seg
                adj += seg * z.multiplier
            else:
                adj += seg
    elif sh.declared_km:
        km, quality, adj = float(sh.declared_km), "declared", float(sh.declared_km)
    elif len(pts) == 2:
        km = haversine_km(pts[0][0], pts[0][1], pts[1][0], pts[1][1]) * DETOUR.get(sh.mode, 1.3)
        quality, adj = "estimated", km
    else:
        km, quality, adj = 0.0, "missing", 0.0
    f = fac.get(sh.mode, fac["road"])
    tonnes = (sh.weight_kg or 0) / 1000
    sh.distance_km, sh.data_quality = round(km, 1), quality
    sh.kgco2e = round(tonnes * adj * f, 2)
    sh.calc = {"tonnes": round(tonnes, 3), "km": round(km, 1), "km_zone_adjusted": round(adj, 1), "factor_kg_per_tkm": f,
               "zones": {k: round(v, 1) for k, v in zone_km.items()}, "method": quality, "at": utcnow().isoformat()}


def load_shipments(org_id: str, rows: list[dict[str, Any]], actor: str) -> dict[str, Any]:
    fac = factors(org_id)["factors"]
    loaded, errors = 0, []
    with session_scope() as s:
        zones = s.execute(select(EmissionZone).where(EmissionZone.org_id == org_id)).scalars().all()
        for i, raw in enumerate(rows, start=1):
            r = {str(k).strip().lower(): v for k, v in raw.items()}
            bol = str(r.get("bol") or r.get("waybill") or "").strip()
            mode = str(r.get("mode") or "road").lower()
            if not bol or mode not in DEFAULT_FACTORS:
                errors.append({"row": i, "error": "bol is required and mode must be road, rail, sea or air"})
                continue
            try:
                weight = float(r.get("weight_kg") or 0)
            except (TypeError, ValueError):
                errors.append({"row": i, "error": "weight_kg must be a number"})
                continue
            route = r.get("route") or []
            try:
                if isinstance(route, str):                         # "lat lon;lat lon;..." (a comma between lat and lon also works when quoted)
                    route = [[float(x) for x in pt.replace(",", " ").split()[:2]] for pt in route.split(";") if pt.strip()]
            except ValueError:
                errors.append({"row": i, "error": "route must be 'lat lon;lat lon;...'"})
                continue
            if not route and r.get("origin_lat") not in (None, "") and r.get("dest_lat") not in (None, ""):
                route = [[float(r["origin_lat"]), float(r["origin_lon"])], [float(r["dest_lat"]), float(r["dest_lon"])]]
            sh = s.execute(select(Shipment).where(Shipment.org_id == org_id, Shipment.bol == bol)).scalar_one_or_none()
            if sh is None:
                sh = Shipment(org_id=org_id, bol=bol[:60])
                s.add(sh)
            sh.batch_code, sh.mode, sh.weight_kg, sh.route = str(r.get("batch_code") or "")[:60].upper(), mode, weight, route
            sh.sku = str(r.get("sku") or "")[:60]
            if not sh.sku and sh.batch_code:
                b = s.execute(select(Batch).where(Batch.org_id == org_id, Batch.code == sh.batch_code)).scalar_one_or_none()
                sh.sku = b.sku if b else ""
            sh.leg = "inbound" if str(r.get("leg") or "").lower() == "inbound" else "outbound"
            sh.origin, sh.destination = str(r.get("origin") or "")[:160], str(r.get("destination") or "")[:160]
            sh.units = int(float(r.get("units") or 0))
            sh.declared_km = float(r["declared_km"]) if r.get("declared_km") not in (None, "") else None
            sh.departed_at = parse_dt(r.get("departed_at"))
            calculate(s, org_id, sh, zones, fac)
            loaded += 1
        audit(s, org_id, actor, "emissions.shipments_loaded", None, {"loaded": loaded, "rejected": len(errors)})
    return {"loaded": loaded, "errors": errors[:50]}


def recalculate(org_id: str) -> int:
    fac = factors(org_id)["factors"]
    with session_scope() as s:
        zones = s.execute(select(EmissionZone).where(EmissionZone.org_id == org_id)).scalars().all()
        rows = s.execute(select(Shipment).where(Shipment.org_id == org_id)).scalars().all()
        for sh in rows:
            calculate(s, org_id, sh, zones, fac)
        return len(rows)


def footprint(org_id: str, year: Optional[int] = None) -> dict[str, Any]:
    year = year or utcnow().year
    with session_scope() as s:
        mats = {m.id: m for m in s.execute(select(Material).where(Material.org_id == org_id)).scalars()}
        bom = s.execute(select(BomLine).where(BomLine.org_id == org_id)).scalars().all()
        prods = {p.sku: p for p in s.execute(select(Product).where(Product.org_id == org_id)).scalars()}
        ships = [x for x in s.execute(select(Shipment).where(Shipment.org_id == org_id)).scalars() if not x.departed_at or x.departed_at.year == year]
    per_unit_material: dict[str, float] = defaultdict(float)
    primary_mat: dict[str, list[bool]] = defaultdict(list)
    for b in bom:
        m = mats.get(b.material_id)
        if m:
            per_unit_material[b.sku] += b.kg_per_unit * m.factor_kg
            primary_mat[b.sku].append(m.primary_data)
    out_units: dict[str, int] = defaultdict(int)
    transport: dict[str, dict[str, float]] = defaultdict(lambda: {"inbound": 0.0, "outbound": 0.0})
    for sh in ships:
        transport[sh.sku][sh.leg] += sh.kgco2e
        if sh.leg == "outbound":
            out_units[sh.sku] += sh.units
    skus = []
    for sku in sorted(set(per_unit_material) | set(transport)):
        units = out_units.get(sku) or 0
        mat = per_unit_material.get(sku, 0.0)
        t = transport.get(sku, {"inbound": 0.0, "outbound": 0.0})
        per_unit_transport = (t["inbound"] + t["outbound"]) / units if units else None
        skus.append({"sku": sku, "product": prods[sku].name if sku in prods else sku, "units_shipped": units,
                     "materials_kg_per_unit": round(mat, 4), "transport_kg_per_unit": None if per_unit_transport is None else round(per_unit_transport, 4),
                     "total_kg_per_unit": round(mat + (per_unit_transport or 0), 4), "cat1_t": round(mat * units / 1000, 3),
                     "cat4_t": round(t["inbound"] / 1000, 3), "cat9_t": round(t["outbound"] / 1000, 3),
                     "primary_material_share": round(sum(primary_mat[sku]) / len(primary_mat[sku]), 2) if primary_mat.get(sku) else 0})
    tkm = defaultdict(float)
    for sh in ships:
        tkm[sh.data_quality] += (sh.weight_kg / 1000) * sh.distance_km
    total_tkm = sum(tkm.values()) or 1
    cats = {"1": sum(x["cat1_t"] for x in skus), "4": sum(x["cat4_t"] for x in skus), "9": sum(x["cat9_t"] for x in skus)}
    return {"year": year, "skus": skus, "categories": [
        {"category": "1", "name": "Purchased goods and services", "tco2e": round(cats["1"], 2), "method": "Average-data: bill of materials x material factors"},
        {"category": "4", "name": "Upstream transportation and distribution", "tco2e": round(cats["4"], 2), "method": "Distance-based: tonne-km x mode factor"},
        {"category": "9", "name": "Downstream transportation and distribution", "tco2e": round(cats["9"], 2), "method": "Distance-based: tonne-km x mode factor"}],
        "total_tco2e": round(sum(cats.values()), 2),
        "data_quality": {k: round(v / total_tkm, 3) for k, v in tkm.items()}, "shipments": len(ships), "factors": factors(org_id)}


def report_csv(org_id: str, year: Optional[int] = None) -> str:
    fp = footprint(org_id, year)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["# Scope 3 emissions report", fp["year"], "generated", utcnow().isoformat(), "factor source", fp["factors"]["source"]])
    w.writerow(["category", "name", "tCO2e", "method"])
    for c in fp["categories"]:
        w.writerow([c["category"], c["name"], c["tco2e"], c["method"]])
    w.writerow([])
    w.writerow(["sku", "product", "units shipped", "materials kgCO2e/unit", "transport kgCO2e/unit", "total kgCO2e/unit", "cat1 t", "cat4 t", "cat9 t", "primary material data share"])
    for x in fp["skus"]:
        w.writerow([x["sku"], x["product"], x["units_shipped"], x["materials_kg_per_unit"], x["transport_kg_per_unit"], x["total_kg_per_unit"],
                    x["cat1_t"], x["cat4_t"], x["cat9_t"], x["primary_material_share"]])
    w.writerow([])
    w.writerow(["transport tonne-km by data quality"] + [f"{k}: {v:.0%}" for k, v in fp["data_quality"].items()])
    return buf.getvalue()


def shipments(org_id: str, limit: int = 300) -> list[dict[str, Any]]:
    with session_scope() as s:
        rows = s.execute(select(Shipment).where(Shipment.org_id == org_id).order_by(Shipment.departed_at.desc()).limit(limit)).scalars().all()
        return [{**to_dict(x, exclude=("route",)), "route_points": len(x.route or [])} for x in rows]


def shipment(org_id: str, sid: str) -> dict[str, Any]:
    with session_scope() as s:
        x = s.get(Shipment, sid)
        if not x or x.org_id != org_id:
            raise KeyError(sid)
        zones = [to_dict(z) for z in s.execute(select(EmissionZone).where(EmissionZone.org_id == org_id)).scalars()]
        return {**to_dict(x), "zones": zones}
