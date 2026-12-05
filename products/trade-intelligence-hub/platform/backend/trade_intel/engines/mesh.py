"""F5 Cross-brand logical data mesh.

Each brand or acquired business is a domain that owns its data products (sales, inventory) and loads them from its own ERP
export (SAP, Oracle, Dynamics, Sage or CSV) or the API. On load, rows are validated, amounts are converted to the reporting
currency, and each local SKU is mapped onto the global product master (existing mapping, else name and pack-size matching;
low-confidence mappings stay "unmapped" for a person). Products can only be certified when they meet the quality bar.

Analysts query every brand at once through a small semantic layer: metrics (revenue, units, cost, margin, margin_pct,
stock_cover_days) by dimensions (brand, market, sku, warehouse, month) with filters, optionally certified products only.
"""
from __future__ import annotations

import re
import time
from collections import Counter
from datetime import timedelta
from typing import Any, Optional

import pandas as pd
from sqlalchemy import delete, select

from ..db import DataProduct, FxRate, MeshDomain, MeshFact, Product, SkuMap, session_scope, to_dict, utcnow, aware
from ..services import audit
from .common import name_similarity, normalize, org_settings, parse_dt

MAP_MIN = 0.8
METRICS = ("revenue", "units", "cost", "margin", "margin_pct", "stock_cover_days")
DIMENSIONS = ("brand", "market", "sku", "warehouse", "month")
CERTIFY_RULES = {"completeness": 0.98, "unmapped_share": 0.02}


def _pack(s: str) -> str:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(kg|g|ml|cl|l|ltr|litre)\b", (s or "").lower())
    if not m:
        return ""
    v, u = float(m.group(1)), m.group(2)
    ml = {"kg": 1000, "g": 1, "ml": 1, "cl": 10, "l": 1000, "ltr": 1000, "litre": 1000}[u] * v
    return f"{'g' if u in ('kg', 'g') else 'ml'}{ml:g}"


def auto_map(s, org_id: str, brand: str, sku_local: str, name_local: str) -> SkuMap:
    m = s.execute(select(SkuMap).where(SkuMap.org_id == org_id, SkuMap.brand == brand, SkuMap.sku_local == sku_local)).scalar_one_or_none()
    if m and m.method in ("manual", "auto") and m.sku_global:
        return m
    best, score = None, 0.0
    pack = _pack(name_local)
    for p in s.execute(select(Product).where(Product.org_id == org_id, Product.active.is_(True))).scalars():
        if p.sku.upper() == sku_local.upper():
            best, score = p, 1.0
            break
        sc = name_similarity(name_local, p.name)
        pp = _pack(p.name + " " + p.pack)
        if pack and pp:
            sc = sc + 0.1 if pack == pp else sc - 0.3          # 900 g and 450 g of the same brand are different products
        if sc > score:
            best, score = p, sc
    if m is None:
        m = SkuMap(org_id=org_id, brand=brand, sku_local=sku_local)
        s.add(m)
    m.name_local = name_local[:200]
    if best and score >= MAP_MIN:
        m.sku_global, m.confidence, m.method = best.sku, round(min(score, 1.0), 3), "auto"
    else:
        m.sku_global, m.confidence, m.method = "", round(max(score, 0), 3), "unmapped"
    return m


def load(org_id: str, product_id: str, rows: list[dict[str, Any]], actor: str) -> dict[str, Any]:
    t0 = time.perf_counter()
    base = org_settings(org_id)["reporting_currency"]
    with session_scope() as s:
        dp = s.get(DataProduct, product_id)
        if not dp or dp.org_id != org_id:
            raise KeyError(product_id)
        dom = s.get(MeshDomain, dp.domain_id)
        fx = {r.currency: r.to_base for r in s.execute(select(FxRate).where(FxRate.org_id == org_id)).scalars()}
        fx[base] = 1.0
        good, errors, maps = [], [], {}
        required = ("date", "sku", "revenue", "units") if dp.kind == "sales" else ("date", "sku", "stock_units")
        for i, raw in enumerate(rows, start=1):
            r = {str(k).strip().lower(): v for k, v in raw.items()}
            missing = [k for k in required if r.get(k) in (None, "")]
            if missing:
                errors.append({"row": i, "error": f"missing {', '.join(missing)}"})
                continue
            d = parse_dt(r.get("date"))
            cur = str(r.get("currency") or dom.currency).upper()
            if d is None:
                errors.append({"row": i, "error": "date not understood"})
                continue
            if cur not in fx:
                errors.append({"row": i, "error": f"no FX rate for {cur}"})
                continue
            try:
                rate = fx[cur]
                rev = float(r.get("revenue") or 0) * rate
                cost = float(r.get("cost") or 0) * rate
                units = float(r.get("units") or 0)
                stock = float(r["stock_units"]) if r.get("stock_units") not in (None, "") else None
                demand = float(r["daily_demand"]) if r.get("daily_demand") not in (None, "") else None
            except (TypeError, ValueError):
                errors.append({"row": i, "error": "numbers expected in revenue/cost/units/stock"})
                continue
            sku = str(r["sku"]).strip()[:80]
            if sku not in maps:
                maps[sku] = auto_map(s, org_id, dom.brand or dom.name, sku, str(r.get("name") or r.get("description") or sku))
            good.append(MeshFact(org_id=org_id, product_id=dp.id, period=d.date().isoformat(), brand=dom.brand or dom.name,
                                 market=str(r.get("market") or r.get("region") or r.get("country") or "")[:60], sku_local=sku,
                                 warehouse=str(r.get("warehouse") or r.get("plant") or "")[:80], revenue=rev, cost=cost, units=units,
                                 stock_units=stock, daily_demand=demand))
        if good:
            periods = {g.period for g in good}
            s.execute(delete(MeshFact).where(MeshFact.org_id == org_id, MeshFact.product_id == dp.id, MeshFact.period.in_(periods)))
            s.add_all(good)
        s.flush()
        unmapped = sum(1 for m in maps.values() if not m.sku_global)
        total = len(rows)
        dp.rows = s.query(MeshFact).filter(MeshFact.org_id == org_id, MeshFact.product_id == dp.id).count()
        dp.last_loaded_at = utcnow()
        dp.quality = {"completeness": round(len(good) / total, 4) if total else 0, "rejected_rows": len(errors), "skus": len(maps),
                      "unmapped_skus": unmapped, "unmapped_share": round(unmapped / len(maps), 4) if maps else 0,
                      "currency": dom.currency, "converted_to": base}
        dp.lineage = [{"step": "extract", "from": dom.source_system, "at": dp.last_loaded_at.isoformat()},
                      {"step": "validate", "rejected": len(errors)}, {"step": "fx", "rate": fx.get(dom.currency), "to": base},
                      {"step": "map_skus", "mapped": len(maps) - unmapped, "unmapped": unmapped}, {"step": "publish", "rows": len(good)}]
        if dp.certified and (dp.quality["completeness"] < CERTIFY_RULES["completeness"] or dp.quality["unmapped_share"] > CERTIFY_RULES["unmapped_share"]):
            dp.certified = False                                 # a bad load revokes certification until someone re-certifies
        audit(s, org_id, actor, "mesh.loaded", dp.slug, {"rows": len(good), "rejected": len(errors)})
        return {"loaded": len(good), "errors": errors[:50], "quality": dp.quality, "certified": dp.certified, "ms": round((time.perf_counter() - t0) * 1000)}


def certify(org_id: str, product_id: str, actor: str) -> dict[str, Any]:
    with session_scope() as s:
        dp = s.get(DataProduct, product_id)
        if not dp or dp.org_id != org_id:
            raise KeyError(product_id)
        q = dp.quality or {}
        problems = []
        if not dp.last_loaded_at:
            problems.append("never loaded")
        elif utcnow() - aware(dp.last_loaded_at) > timedelta(hours=dp.freshness_sla_hours):
            problems.append(f"older than its {dp.freshness_sla_hours} h freshness SLA")
        if q.get("completeness", 0) < CERTIFY_RULES["completeness"]:
            problems.append(f"completeness {q.get('completeness', 0):.0%} is under {CERTIFY_RULES['completeness']:.0%}")
        if q.get("unmapped_share", 1) > CERTIFY_RULES["unmapped_share"]:
            problems.append(f"{q.get('unmapped_skus')} SKUs are not mapped to the product master")
        if problems:
            raise ValueError("Can't certify: " + "; ".join(problems))
        dp.certified, dp.certified_by, dp.certified_at = True, actor, utcnow()
        audit(s, org_id, actor, "mesh.certified", dp.slug)
        return to_dict(dp)


def catalogue(org_id: str) -> list[dict[str, Any]]:
    now = utcnow()
    with session_scope() as s:
        doms = s.execute(select(MeshDomain).where(MeshDomain.org_id == org_id).order_by(MeshDomain.name)).scalars().all()
        prods = s.execute(select(DataProduct).where(DataProduct.org_id == org_id)).scalars().all()
    out = []
    for d in doms:
        ps = []
        for p in [x for x in prods if x.domain_id == d.id]:
            age = (now - aware(p.last_loaded_at)).total_seconds() / 3600 if p.last_loaded_at else None
            ps.append({**to_dict(p), "age_hours": round(age, 1) if age is not None else None,
                       "fresh": age is not None and age <= p.freshness_sla_hours})
        out.append({**to_dict(d), "products": ps})
    return out


def sku_maps(org_id: str, unmapped_only: bool = False) -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(SkuMap).where(SkuMap.org_id == org_id)
        if unmapped_only:
            q = q.where(SkuMap.method == "unmapped")
        return [to_dict(m) for m in s.execute(q.order_by(SkuMap.method.desc(), SkuMap.brand, SkuMap.sku_local)).scalars()]


def set_map(org_id: str, mid: str, sku_global: str, actor: str) -> dict[str, Any]:
    with session_scope() as s:
        m = s.get(SkuMap, mid)
        if not m or m.org_id != org_id:
            raise KeyError(mid)
        if sku_global and not s.execute(select(Product.id).where(Product.org_id == org_id, Product.sku == sku_global)).first():
            raise ValueError(f"{sku_global} is not in the product master")
        m.sku_global, m.method, m.confidence = sku_global, ("manual" if sku_global else "unmapped"), (1.0 if sku_global else 0)
        audit(s, org_id, actor, "mesh.sku_mapped", f"{m.brand}:{m.sku_local}", {"to": sku_global})
        return to_dict(m)


def _frame(org_id: str, certified_only: bool) -> tuple[pd.DataFrame, dict[str, str]]:
    with session_scope() as s:
        prods = {p.id: p for p in s.execute(select(DataProduct).where(DataProduct.org_id == org_id)).scalars()}
        ok_ids = [pid for pid, p in prods.items() if p.certified or not certified_only]
        facts = s.execute(select(MeshFact.product_id, MeshFact.period, MeshFact.brand, MeshFact.market, MeshFact.sku_local, MeshFact.warehouse,
                                 MeshFact.revenue, MeshFact.cost, MeshFact.units, MeshFact.stock_units, MeshFact.daily_demand)
                          .where(MeshFact.org_id == org_id, MeshFact.product_id.in_(ok_ids))).all() if ok_ids else []
        maps = {(m.brand, m.sku_local): m.sku_global for m in s.execute(select(SkuMap).where(SkuMap.org_id == org_id)).scalars()}
        names = {p.sku: p.name for p in s.execute(select(Product).where(Product.org_id == org_id)).scalars()}
    df = pd.DataFrame(facts, columns=["product_id", "period", "brand", "market", "sku_local", "warehouse", "revenue", "cost", "units", "stock_units", "daily_demand"])
    if not df.empty:
        df["sku"] = [maps.get((b, k)) or f"unmapped:{b}:{k}" for b, k in zip(df["brand"], df["sku_local"])]
        df["month"] = df["period"].str[:7]
        df["kind"] = [prods[p].kind for p in df["product_id"]]
    return df, names


def query(org_id: str, metrics: list[str], group_by: list[str], filters: Optional[dict[str, Any]] = None, certified_only: bool = False,
          order_by: Optional[str] = None, limit: int = 100) -> dict[str, Any]:
    t0 = time.perf_counter()
    metrics = [m for m in metrics if m in METRICS] or ["revenue"]
    group_by = [g for g in group_by if g in DIMENSIONS]
    f = filters or {}
    df, names = _frame(org_id, certified_only)
    if df.empty:
        return {"rows": [], "columns": group_by + metrics, "ms": round((time.perf_counter() - t0) * 1000, 1), "facts": 0}
    for dim in ("brand", "market", "sku", "warehouse"):
        if f.get(dim):
            vals = f[dim] if isinstance(f[dim], list) else [f[dim]]
            df = df[df[dim].isin(vals)]
    if f.get("from"):
        df = df[df["period"] >= str(f["from"])]
    if f.get("to"):
        df = df[df["period"] <= str(f["to"])]
    if f.get("days"):
        df = df[df["period"] >= (utcnow() - timedelta(days=int(f["days"]))).date().isoformat()]
    sales, inv = df[df["kind"] == "sales"], df[df["kind"] == "inventory"]
    keys = group_by or ["_all"]
    if not group_by:
        sales = sales.assign(_all="All")
        inv = inv.assign(_all="All")
    out = sales.groupby(keys, dropna=False)[["revenue", "cost", "units"]].sum() if not sales.empty else pd.DataFrame(columns=["revenue", "cost", "units"])
    out["margin"] = out["revenue"] - out["cost"]
    out["margin_pct"] = (out["margin"] / out["revenue"].where(out["revenue"] != 0)).round(4)
    if "stock_cover_days" in metrics and not inv.empty:
        latest = inv.sort_values("period").groupby(["brand", "sku_local", "warehouse"]).tail(1)
        latest = latest.assign(cover=latest["stock_units"] / latest["daily_demand"].where(latest["daily_demand"] > 0))
        cover = latest.groupby([k for k in keys if k in latest.columns] or ["brand"])["cover"].min()
        out = out.join(cover.rename("stock_cover_days"), how="outer") if not out.empty else cover.rename("stock_cover_days").to_frame()
    out = out.reset_index()
    sort = order_by if order_by in metrics else metrics[0]
    if sort in out.columns:
        out = out.sort_values(sort, ascending=sort == "stock_cover_days", na_position="last")
    cols = [k for k in keys if k != "_all"] + [m for m in metrics if m in out.columns]
    rows = []
    for _, r in out.head(limit).iterrows():
        row = {c: (None if pd.isna(r[c]) else (round(float(r[c]), 4) if c in METRICS else r[c])) for c in cols}
        if "sku" in row:
            row["product"] = names.get(row["sku"], row["sku"])
        rows.append(row)
    return {"rows": rows, "columns": cols, "facts": int(len(df)), "brands": sorted(df["brand"].unique().tolist()),
            "ms": round((time.perf_counter() - t0) * 1000, 1)}


SAVED = {
    "top_skus": {"title": "Top SKUs by revenue, every brand, last 30 days", "metrics": ["revenue", "units", "margin_pct"], "group_by": ["sku"], "filters": {"days": 30}},
    "margin_by_brand": {"title": "Margin by brand and market, last 90 days", "metrics": ["revenue", "margin", "margin_pct"], "group_by": ["brand", "market"], "filters": {"days": 90}},
    "stock_cover": {"title": "Days of stock cover by warehouse (lowest first)", "metrics": ["stock_cover_days"], "group_by": ["warehouse", "sku"], "filters": {}},
    "monthly_trend": {"title": "Revenue by brand and month", "metrics": ["revenue"], "group_by": ["month", "brand"], "filters": {"days": 365}},
}


def run_saved(org_id: str, key: str, certified_only: bool = False) -> dict[str, Any]:
    q = SAVED[key]
    res = query(org_id, q["metrics"], q["group_by"], q["filters"], certified_only, order_by="stock_cover_days" if key == "stock_cover" else None, limit=50)
    if key == "monthly_trend":
        res["rows"] = sorted(res["rows"], key=lambda r: (r.get("month") or "", r.get("brand") or ""))
    return {"key": key, "title": q["title"], **res}


def stats(org_id: str) -> dict[str, Any]:
    cat = catalogue(org_id)
    prods = [p for d in cat for p in d["products"]]
    with session_scope() as s:
        unmapped = s.query(SkuMap).filter(SkuMap.org_id == org_id, SkuMap.method == "unmapped").count()
        mapped = s.query(SkuMap).filter(SkuMap.org_id == org_id, SkuMap.method != "unmapped").count()
    return {"domains": len(cat), "products": len(prods), "certified": sum(1 for p in prods if p["certified"]),
            "stale": sum(1 for p in prods if not p["fresh"]), "rows": sum(p["rows"] for p in prods),
            "brands": sorted({d["brand"] or d["name"] for d in cat}), "unmapped_skus": unmapped, "mapped_skus": mapped,
            "systems": dict(Counter(d["source_system"] for d in cat))}
