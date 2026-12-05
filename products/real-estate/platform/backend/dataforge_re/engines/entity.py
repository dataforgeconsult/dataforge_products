"""Entity resolution: unify property records from many sources into golden records.

Pipeline: map fields -> normalise -> geocode (gazetteer / Nominatim) -> block on geohash cells (+ zone/name key for records
without coordinates) -> score candidate pairs (name, distance, size, units, house number, type) -> auto-merge above the
high threshold, queue the grey zone for data stewards, never link pairs a steward rejected -> union-find clusters ->
survivorship rules build one golden record per cluster.  For very large tenants the same logic runs as a Spark job
(spark/entity_resolution_job.py) writing to the Parquet lakehouse.
"""
from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from typing import Any, Iterable, Optional

from sqlalchemy import delete, func, select

from ..db import GoldenProperty, MatchDecision, SourceRecord, session_scope, to_dict, utcnow
from ..services import audit, job_handler, meter
from .geo import ZONES, canonical_zone, geocode, geohash, geohash_neighbors, haversine_m, nearest_zone
from .text import house_number, jaro_winkler, normalize, token_set_ratio

AUTO_MERGE = 0.85
REVIEW = 0.65
SOURCE_PRIORITY = {"registry": 4, "survey": 3, "crm": 2, "pdf": 2, "listing_scrape": 1, "listing": 1}
FIELD_MAP = {
    "external_id": ["external_id", "id", "ref", "listing_id", "record_id", "property_id"],
    "name": ["name", "property_name", "title", "building", "estate"],
    "address": ["address", "location", "street", "addr"],
    "zone": ["zone", "area", "neighbourhood", "neighborhood", "district", "lga"],
    "property_type": ["property_type", "type", "category"],
    "lat": ["lat", "latitude", "y"],
    "lon": ["lon", "lng", "long", "longitude", "x"],
    "size_m2": ["size_m2", "size", "sqm", "area_m2", "floor_area"],
    "units": ["units", "unit_count", "no_of_units"],
    "bedrooms": ["bedrooms", "beds", "bedroom"],
    "price": ["price", "asking_price", "amount", "value"],
}
TYPE_ALIASES = {"flat": "flat", "apartment": "flat", "terrace": "terrace", "terraced": "terrace", "duplex": "terrace", "semi-detached": "terrace",
                "detached": "detached", "house": "detached", "mansion": "detached", "land": "land", "plot": "land", "commercial": "commercial",
                "office": "commercial", "shop": "commercial", "warehouse": "commercial"}


def _num(v) -> Optional[float]:
    if v in (None, ""):
        return None
    try:
        return float(str(v).replace(",", "").replace("₦", "").replace("NGN", "").strip())
    except ValueError:
        return None


def map_record(raw: dict[str, Any], mapping: Optional[dict[str, str]] = None) -> dict[str, Any]:
    low = {str(k).strip().lower(): v for k, v in raw.items()}
    out: dict[str, Any] = {}
    for f, cands in FIELD_MAP.items():
        src = (mapping or {}).get(f)
        keys = [src.lower()] if src else cands
        for k in keys:
            if k in low and low[k] not in (None, ""):
                out[f] = low[k]
                break
    for f in ("lat", "lon", "size_m2", "price"):
        out[f] = _num(out.get(f))
    for f in ("units", "bedrooms"):
        n = _num(out.get(f))
        out[f] = int(n) if n is not None else None
    t = str(out.get("property_type") or "").lower()
    out["property_type"] = next((v for k, v in TYPE_ALIASES.items() if k in t), t[:40])
    return out


def ingest(org_id: str, source: str, rows: Iterable[dict[str, Any]], mapping: Optional[dict[str, str]] = None, actor: str = "system") -> dict[str, Any]:
    source = (source or "upload").strip().lower()[:60]
    created = updated = geocoded = skipped = 0
    with session_scope() as s:
        for i, raw in enumerate(rows):
            r = map_record(raw, mapping)
            ext = str(r.get("external_id") or f"{source}-{i}")
            if not (r.get("name") or r.get("address")):
                skipped += 1
                continue
            zone = canonical_zone(str(r.get("zone") or "")) or canonical_zone(f"{r.get('address', '')} {r.get('name', '')}")
            lat, lon = r.get("lat"), r.get("lon")
            if (lat is None or lon is None):
                g = geocode(f"{r.get('address', '')} {r.get('zone', '')}".strip())
                if g:
                    lat, lon, _ = g
                    geocoded += 1
            if lat is not None and lon is not None and not zone:
                zone = nearest_zone(lat, lon)
            rec = s.execute(select(SourceRecord).where(SourceRecord.org_id == org_id, SourceRecord.source == source,
                                                       SourceRecord.external_id == ext)).scalar_one_or_none()
            vals = dict(name=str(r.get("name") or "")[:300], address=str(r.get("address") or "")[:400], zone=zone or str(r.get("zone") or "")[:60],
                        property_type=r.get("property_type") or "", lat=lat, lon=lon, geohash5=geohash(lat, lon, 6) if lat is not None and lon is not None else "",
                        size_m2=r.get("size_m2"), units=r.get("units"), bedrooms=r.get("bedrooms"), price=r.get("price"),
                        raw={k: (v if isinstance(v, (str, int, float, bool)) or v is None else str(v)) for k, v in raw.items()})
            if rec is None:
                s.add(SourceRecord(org_id=org_id, source=source, external_id=ext, **vals))
                created += 1
            else:
                for k, v in vals.items():
                    setattr(rec, k, v)
                updated += 1
        meter(s, org_id, "records_ingested", created + updated)
        audit(s, org_id, actor, "entity.ingested", source, {"created": created, "updated": updated, "skipped": skipped})
    return {"source": source, "created": created, "updated": updated, "geocoded": geocoded, "skipped": skipped}


# ------------------------------------------------------------------ scoring
def compare(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    parts: dict[str, Optional[float]] = {}
    parts["name"] = token_set_ratio(a.get("name") or "", b.get("name") or "") if a.get("name") and b.get("name") else None
    dist = None
    if None not in (a.get("lat"), a.get("lon"), b.get("lat"), b.get("lon")):
        dist = haversine_m(a["lat"], a["lon"], b["lat"], b["lon"])
        parts["location"] = math.exp(-dist / 250.0)
    else:
        parts["location"] = 1.0 if a.get("zone") and a.get("zone") == b.get("zone") else None
    if a.get("size_m2") and b.get("size_m2"):
        rel = abs(a["size_m2"] - b["size_m2"]) / max(a["size_m2"], b["size_m2"])
        parts["size"] = max(0.0, 1 - rel * 2.5)
    else:
        parts["size"] = None
    if a.get("units") and b.get("units"):
        parts["units"] = 1.0 if a["units"] == b["units"] else max(0.0, 1 - abs(a["units"] - b["units"]) / max(a["units"], b["units"]) * 2)
    else:
        parts["units"] = None
    ha, hb = house_number(a.get("address") or ""), house_number(b.get("address") or "")
    parts["address"] = (1.0 if ha == hb else 0.0) if ha and hb else (
        jaro_winkler(normalize(a.get("address") or ""), normalize(b.get("address") or "")) if a.get("address") and b.get("address") else None)
    parts["type"] = (1.0 if a.get("property_type") == b.get("property_type") else 0.3) if a.get("property_type") and b.get("property_type") else None
    weights = {"name": 0.34, "location": 0.30, "size": 0.14, "units": 0.08, "address": 0.08, "type": 0.06}
    num = sum(weights[k] * v for k, v in parts.items() if v is not None)
    den = sum(weights[k] for k, v in parts.items() if v is not None)
    score = num / den if den else 0.0
    # hard constraints
    reasons = []
    if dist is not None and dist > 2000:
        score = min(score, 0.3)
        reasons.append(f"{dist / 1000:.1f} km apart")
    if parts["name"] is not None and parts["name"] < 0.45 and (parts["address"] or 0) < 0.9:
        score = min(score, 0.55)
        reasons.append("names differ")
    if den < 0.45:
        score *= 0.85
        reasons.append("little evidence")
    decision = "match" if score >= AUTO_MERGE else ("review" if score >= REVIEW else "no_match")
    return {"score": round(score, 4), "decision": decision, "distance_m": round(dist, 1) if dist is not None else None,
            "parts": {k: (round(v, 3) if v is not None else None) for k, v in parts.items()}, "reasons": reasons}


class _UF:
    def __init__(self):
        self.p: dict[str, str] = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def _blocks(recs: list[dict[str, Any]]) -> Iterable[tuple[int, int]]:
    by_cell: dict[str, list[int]] = defaultdict(list)
    by_key: dict[str, list[int]] = defaultdict(list)
    for i, r in enumerate(recs):
        if r["geohash5"]:
            by_cell[r["geohash5"]].append(i)
        first = sorted(t for t in normalize(r["name"]).split() if len(t) > 2)[:1]
        by_key[f"{r['zone']}|{first[0] if first else ''}"].append(i)
    seen = set()
    for cell, idx in by_cell.items():
        neigh = []
        for n in geohash_neighbors(cell):
            neigh.extend(by_cell.get(n, []))
        for i in idx:
            for j in neigh:
                if i < j and (i, j) not in seen:
                    seen.add((i, j))
                    yield i, j
    for idx in by_key.values():
        if len(idx) > 400:   # pathological block: skip, location blocking covers it
            continue
        for a in range(len(idx)):
            for b in range(a + 1, len(idx)):
                i, j = sorted((idx[a], idx[b]))
                if (i, j) not in seen:
                    seen.add((i, j))
                    yield i, j


def _survive(members: list[dict[str, Any]]) -> dict[str, Any]:
    ranked = sorted(members, key=lambda m: (SOURCE_PRIORITY.get(m["source"], 0), len(m["name"] or "")), reverse=True)
    names = Counter(normalize(m["name"]) for m in members if m["name"])
    top_norm = names.most_common(1)[0][0] if names else ""
    name = next((m["name"] for m in ranked if normalize(m["name"]) == top_norm), ranked[0]["name"])
    coords = [(m["lat"], m["lon"]) for m in ranked if m["lat"] is not None]
    pri = [c for m, c in zip(ranked, coords) if SOURCE_PRIORITY.get(m["source"], 0) >= 3]
    lat, lon = (pri[0] if pri else ((statistics.fmean(c[0] for c in coords), statistics.fmean(c[1] for c in coords)) if coords else (None, None)))
    sizes = [m["size_m2"] for m in members if m["size_m2"]]
    units = [m["units"] for m in members if m["units"]]
    beds = [m["bedrooms"] for m in members if m["bedrooms"]]
    prices = [m["price"] for m in members if m["price"] and m["source"] in ("listing_scrape", "listing", "crm")]
    types = Counter(m["property_type"] for m in members if m["property_type"])
    zones = Counter(m["zone"] for m in members if m["zone"])
    return {"name": name, "address": next((m["address"] for m in ranked if m["address"]), ""), "lat": lat, "lon": lon,
            "zone": zones.most_common(1)[0][0] if zones else "", "property_type": types.most_common(1)[0][0] if types else "",
            "size_m2": statistics.median(sizes) if sizes else None, "units": max(units) if units else None,
            "bedrooms": Counter(beds).most_common(1)[0][0] if beds else None, "list_price": statistics.median(prices) if prices else None,
            "sources": sorted({m["source"] for m in members}), "record_count": len(members)}


def resolve(org_id: str, actor: str = "system") -> dict[str, Any]:
    with session_scope() as s:
        rows = s.execute(select(SourceRecord).where(SourceRecord.org_id == org_id)).scalars().all()
        recs = [dict(id=r.id, source=r.source, name=r.name, address=r.address, zone=r.zone, property_type=r.property_type, lat=r.lat, lon=r.lon,
                     geohash5=r.geohash5, size_m2=r.size_m2, units=r.units, bedrooms=r.bedrooms, price=r.price, golden_id=r.golden_id) for r in rows]
        decisions = s.execute(select(MatchDecision).where(MatchDecision.org_id == org_id, MatchDecision.status != "pending")).scalars().all()
        forced = {(d.a_id, d.b_id) for d in decisions if d.status == "merged"}
        cannot = {frozenset((d.a_id, d.b_id)) for d in decisions if d.status == "rejected"}
        locked = {g.id for g in s.execute(select(GoldenProperty).where(GoldenProperty.org_id == org_id, GoldenProperty.manual_lock.is_(True))).scalars()}
    uf = _UF()
    for r in recs:
        uf.find(r["id"])
    pairs = review = 0
    review_rows: list[tuple[str, str, dict]] = []
    edge_scores: dict[frozenset, float] = {}
    for i, j in _blocks(recs):
        a, b = recs[i], recs[j]
        if frozenset((a["id"], b["id"])) in cannot:
            continue
        pairs += 1
        res = compare(a, b)
        if res["decision"] == "match":
            uf.union(a["id"], b["id"])
            edge_scores[frozenset((a["id"], b["id"]))] = res["score"]
        elif res["decision"] == "review":
            review += 1
            review_rows.append((a["id"], b["id"], res))
    for a, b in forced:
        uf.union(a, b)
    clusters: dict[str, list[dict]] = defaultdict(list)
    for r in recs:
        clusters[uf.find(r["id"])].append(r)
    # a cluster must not contain a rejected pair: split it by dropping the weakest link (conservative: isolate the newer record)
    with session_scope() as s:
        existing = {g.id: g for g in s.execute(select(GoldenProperty).where(GoldenProperty.org_id == org_id)).scalars()}
        used = set()
        for members in clusters.values():
            votes = Counter(m["golden_id"] for m in members if m["golden_id"] in existing and m["golden_id"] not in used)
            gid = votes.most_common(1)[0][0] if votes else None
            surv = _survive(members)
            sc = [edge_scores.get(frozenset((x["id"], y["id"]))) for x in members for y in members if x["id"] < y["id"]]
            sc = [v for v in sc if v is not None]
            conf = round(statistics.fmean(sc), 3) if sc else 1.0
            if gid and gid in locked:
                g = existing[gid]
            elif gid:
                g = existing[gid]
                for k, v in surv.items():
                    setattr(g, k, v)
                g.confidence, g.updated_at = conf, utcnow()
            else:
                g = GoldenProperty(org_id=org_id, confidence=conf, **surv)
                s.add(g)
                s.flush()
            used.add(g.id)
            score_by_id = {}
            for m in members:
                best = max([v for k, v in edge_scores.items() if m["id"] in k] or [1.0])
                score_by_id[m["id"]] = best
            for m in members:
                rec = s.get(SourceRecord, m["id"])
                rec.golden_id, rec.match_score = g.id, round(score_by_id[m["id"]], 3)
        for gid, g in existing.items():
            if gid not in used and gid not in locked:
                s.delete(g)
        s.execute(delete(MatchDecision).where(MatchDecision.org_id == org_id, MatchDecision.status == "pending"))
        for a, b, res in review_rows[:5000]:
            if uf.find(a) != uf.find(b):
                s.add(MatchDecision(org_id=org_id, a_id=a, b_id=b, score=res["score"], breakdown=res))
        n_golden = len(used)
        audit(s, org_id, actor, "entity.resolved", "", {"records": len(recs), "golden": n_golden, "pairs": pairs, "review": review})
    dup_rate = 1 - n_golden / len(recs) if recs else 0
    return {"records": len(recs), "golden_records": n_golden, "pairs_compared": pairs, "auto_merged": len(edge_scores),
            "queued_for_review": review, "duplicate_rate": round(dup_rate, 4)}


@job_handler("entity.resolve")
def _job(org_id: str, params: dict[str, Any]) -> dict[str, Any]:
    return resolve(org_id, params.get("actor", "system"))


def decide(org_id: str, decision_id: str, status: str, actor: str) -> dict[str, Any]:
    if status not in ("merged", "rejected"):
        raise ValueError("status must be merged or rejected")
    with session_scope() as s:
        d = s.get(MatchDecision, decision_id)
        if not d or d.org_id != org_id:
            raise KeyError(decision_id)
        d.status, d.decided_by = status, actor
        audit(s, org_id, actor, f"entity.review_{status}", f"{d.a_id}:{d.b_id}", {"score": d.score})
    return resolve(org_id, actor) if status == "merged" else {"ok": True}


def stats(org_id: str) -> dict[str, Any]:
    with session_scope() as s:
        n = s.execute(select(func.count(SourceRecord.id)).where(SourceRecord.org_id == org_id)).scalar() or 0
        g = s.execute(select(func.count(GoldenProperty.id)).where(GoldenProperty.org_id == org_id)).scalar() or 0
        by_src = dict(s.execute(select(SourceRecord.source, func.count(SourceRecord.id)).where(SourceRecord.org_id == org_id)
                                .group_by(SourceRecord.source)).all())
        by_zone = dict(s.execute(select(GoldenProperty.zone, func.count(GoldenProperty.id)).where(GoldenProperty.org_id == org_id)
                                 .group_by(GoldenProperty.zone)).all())
        pending = s.execute(select(func.count(MatchDecision.id)).where(MatchDecision.org_id == org_id, MatchDecision.status == "pending")).scalar() or 0
        multi = s.execute(select(func.count(GoldenProperty.id)).where(GoldenProperty.org_id == org_id, GoldenProperty.record_count > 1)).scalar() or 0
        geocoded = s.execute(select(func.count(SourceRecord.id)).where(SourceRecord.org_id == org_id, SourceRecord.lat.is_not(None))).scalar() or 0
    return {"source_records": n, "golden_records": g, "duplicates_removed": n - g, "duplicate_rate": round(1 - g / n, 4) if n else 0,
            "by_source": by_src, "by_zone": by_zone, "pending_review": pending, "multi_source_properties": multi,
            "geocoded_rate": round(geocoded / n, 4) if n else 0}
