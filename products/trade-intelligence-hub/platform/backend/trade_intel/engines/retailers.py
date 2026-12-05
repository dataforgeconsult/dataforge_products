"""F2 Entity resolution for informal retailers.

Every sighting of an outlet (an agent capture, a distributor's customer list, an import) is a RetailerRecord. Records are
blocked by 6-character geohash (about 1.2 x 0.6 km) plus its 8 neighbours, and by normalised phone number, then scored:

  name     symmetric token similarity that ignores outlet words ("stores", "enterprises") and understands initials
  distance 1.0 within 30 m, falling to 0 at 400 m; beyond 1 km a pair only matches on a shared phone number
  phone    the same normalised number is strong evidence; two different numbers count against

Pairs at or above AUTO_MERGE join automatically (union-find); pairs between REVIEW and AUTO_MERGE go to a data steward.
Each cluster becomes one persistent Retailer with a stable code (R-XXXXXX) that survives re-runs, and a trust score.
"""
from __future__ import annotations

import math
import statistics
from collections import Counter
from datetime import timedelta
from typing import Any, Iterable, Optional

from sqlalchemy import func, select

from ..db import Capture, MatchReview, Retailer, RetailerRecord, session_scope, to_dict, utcnow, aware
from ..services import audit
from .common import geohash, geohash_neighbors, haversine_km, mask_phone, name_similarity, normalize, phone_norm, short_code

AUTO_MERGE = 0.82
REVIEW = 0.62
SOURCE_RANK = {"import": 3, "distributor": 2, "agent": 1}


def compare(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    name = name_similarity(a["name"], b["name"])
    pa, pb = phone_norm(a.get("phone") or ""), phone_norm(b.get("phone") or "")
    phone = 1.0 if pa and pa == pb else (0.0 if pa and pb else 0.5)
    if a.get("lat") is not None and b.get("lat") is not None:
        m = haversine_km(a["lat"], a["lon"], b["lat"], b["lon"]) * 1000
        dist = 1.0 if m <= 30 else max(0.0, 1 - (m - 30) / 370)
    else:
        m, dist = None, 0.5
    score = 0.5 * name + 0.3 * dist + 0.2 * phone
    if phone == 1.0 and name >= 0.6:
        score = max(score, 0.9)                         # same phone, similar name: the same owner, even if the GPS drifted
    if phone == 0.0 and pa[-7:] != pb[-7:]:
        score -= 0.12
    if m is not None and m > 1000 and phone < 1.0:
        score *= 0.5
    t1, t2 = a.get("outlet_type") or "", b.get("outlet_type") or ""
    if t1 and t2 and t1 != t2:
        score -= 0.04
    return {"score": round(max(0.0, min(1.0, score)), 4), "name": round(name, 3), "distance_m": None if m is None else round(m), "phone": phone}


def _rec_dict(r: RetailerRecord | Retailer) -> dict[str, Any]:
    return {"name": r.name, "phone": r.phone, "lat": r.lat, "lon": r.lon, "outlet_type": getattr(r, "outlet_type", "")}


def _candidates(s, org_id: str, lat: Optional[float], lon: Optional[float], phone: str) -> list[Retailer]:
    q = []
    if lat is not None and lon is not None:
        cells = geohash_neighbors(geohash(lat, lon, 6))
        q += s.execute(select(Retailer).where(Retailer.org_id == org_id, Retailer.status == "active",
                                              func.substr(Retailer.geohash, 1, 6).in_(cells))).scalars().all()
    p = phone_norm(phone)
    if p:
        q += s.execute(select(Retailer).where(Retailer.org_id == org_id, Retailer.status == "active", Retailer.phone == p)).scalars().all()
    return list({r.id: r for r in q}.values())


def _new_retailer(s, org_id: str, rec: RetailerRecord) -> Retailer:
    while True:
        code = short_code("R")
        if not s.execute(select(Retailer.id).where(Retailer.org_id == org_id, Retailer.code == code)).first():
            break
    r = Retailer(org_id=org_id, code=code, name=rec.name, phone=phone_norm(rec.phone), lat=rec.lat, lon=rec.lon, geohash=rec.geohash,
                 area=rec.area, outlet_type=rec.outlet_type, sources=1, visits=0)
    s.add(r)
    s.flush()
    return r


def _place(s, org_id: str, rec: RetailerRecord) -> str:
    """Attach one record to its best existing retailer, or start a new one; queue doubtful pairs for review."""
    best, best_cmp = None, None
    for r in _candidates(s, org_id, rec.lat, rec.lon, rec.phone):
        c = compare(_rec_dict(rec), _rec_dict(r))
        if best_cmp is None or c["score"] > best_cmp["score"]:
            best, best_cmp = r, c
    if best is not None and best_cmp["score"] >= AUTO_MERGE:
        rec.retailer_id, rec.match_score = best.id, best_cmp["score"]
        return best.id
    r = _new_retailer(s, org_id, rec)
    rec.retailer_id, rec.match_score = r.id, 1.0
    if best is not None and best_cmp["score"] >= REVIEW:
        s.add(MatchReview(org_id=org_id, record_id=rec.id, retailer_id=best.id, score=best_cmp["score"], reasons=best_cmp))
    return r.id


def attach_capture(s, org_id: str, cap: Capture, outlet_type: str = "") -> Optional[str]:
    if not cap.retailer_name.strip():
        return None
    rec = s.execute(select(RetailerRecord).where(RetailerRecord.org_id == org_id, RetailerRecord.source == "agent",
                                                 RetailerRecord.source_ref == cap.client_id)).scalar_one_or_none()
    if rec is None:
        rec = RetailerRecord(org_id=org_id, source="agent", source_ref=cap.client_id, name=cap.retailer_name)
        s.add(rec)
    rec.name, rec.phone, rec.lat, rec.lon, rec.outlet_type = cap.retailer_name, cap.retailer_phone, cap.lat, cap.lon, outlet_type[:40]
    rec.geohash = geohash(cap.lat, cap.lon, 9) if cap.lat is not None and cap.lon is not None else ""
    s.flush()
    rid = rec.retailer_id if rec.retailer_id and s.get(Retailer, rec.retailer_id) and s.get(Retailer, rec.retailer_id).status == "active" else _place(s, org_id, rec)
    _refresh(s, org_id, rid)
    return rid


def ingest(org_id: str, source: str, rows: Iterable[dict[str, Any]], actor: str) -> dict[str, Any]:
    """Distributor customer lists and other imports: name, phone, lat, lon, area, type, ref."""
    if source not in ("distributor", "import"):
        raise ValueError("source must be distributor or import")
    loaded, errors = 0, []
    touched: set[str] = set()
    with session_scope() as s:
        for i, row in enumerate(rows, start=1):
            row = {str(k).strip().lower(): v for k, v in row.items()}
            name = str(row.get("name") or row.get("retailer") or row.get("customer") or "").strip()
            if not name:
                errors.append({"row": i, "error": "name is required"})
                continue
            try:
                lat = float(row["lat"]) if row.get("lat") not in (None, "") else None
                lon = float(row["lon"]) if row.get("lon") not in (None, "") else None
            except (TypeError, ValueError):
                errors.append({"row": i, "error": "lat/lon must be numbers"})
                continue
            ref = str(row.get("ref") or row.get("id") or f"{normalize(name)}|{lat}|{lon}")[:120]
            rec = s.execute(select(RetailerRecord).where(RetailerRecord.org_id == org_id, RetailerRecord.source == source,
                                                         RetailerRecord.source_ref == ref)).scalar_one_or_none()
            if rec is None:
                rec = RetailerRecord(org_id=org_id, source=source, source_ref=ref, name=name)
                s.add(rec)
            rec.name, rec.phone, rec.lat, rec.lon = name[:200], str(row.get("phone") or "")[:40], lat, lon
            rec.area, rec.outlet_type = str(row.get("area") or "")[:120], str(row.get("type") or row.get("outlet_type") or "")[:40]
            rec.geohash = geohash(lat, lon, 9) if lat is not None and lon is not None else ""
            s.flush()
            if not rec.retailer_id:
                touched.add(_place(s, org_id, rec))
            loaded += 1
        for rid in touched:
            _refresh(s, org_id, rid)
        audit(s, org_id, actor, "retailers.ingested", source, {"loaded": loaded, "rejected": len(errors)})
    return {"loaded": loaded, "errors": errors[:50]}


def _refresh(s, org_id: str, rid: Optional[str]):
    """Re-survive the golden record and recompute trust from its member records and captures."""
    if not rid:
        return
    r = s.get(Retailer, rid)
    recs = s.execute(select(RetailerRecord).where(RetailerRecord.org_id == org_id, RetailerRecord.retailer_id == rid)).scalars().all()
    if not r or not recs:
        return
    names = Counter(rec.name.strip() for rec in recs)
    ranked = sorted(recs, key=lambda x: (-names[x.name.strip()], -SOURCE_RANK.get(x.source, 0), len(x.name)))
    r.name = ranked[0].name.strip()
    phones = Counter(p for p in (phone_norm(x.phone) for x in recs) if p)
    r.phone = phones.most_common(1)[0][0] if phones else ""
    pts = [(x.lat, x.lon) for x in recs if x.lat is not None and x.lon is not None]
    if pts:
        r.lat, r.lon = statistics.median(p[0] for p in pts), statistics.median(p[1] for p in pts)
        r.geohash = geohash(r.lat, r.lon, 9)
    r.area = next((x.area for x in recs if x.area), r.area)
    types = Counter(x.outlet_type for x in recs if x.outlet_type)
    r.outlet_type = types.most_common(1)[0][0] if types else r.outlet_type
    srcs = {x.source for x in recs}
    r.sources = len(recs)
    visits = s.scalar(select(func.count()).select_from(Capture).where(Capture.org_id == org_id, Capture.retailer_id == rid,
                                                                       Capture.status != "rejected")) or 0
    r.visits = visits
    r.first_seen = min(aware(x.seen_at) for x in recs)
    r.last_seen = max(aware(x.seen_at) for x in recs)
    spread = max((haversine_km(r.lat, r.lon, p[0], p[1]) * 1000 for p in pts), default=0) if pts and r.lat is not None else None
    age_days = (utcnow() - aware(r.first_seen)).days
    factors = {
        "independent_sources": min(25.0, 12.5 * len(srcs) + (2.5 if len(recs) > len(srcs) else 0)),
        "repeat_visits": round(min(25.0, 8 * math.log2(1 + visits)), 1),
        "phone": 15.0 if len(phones) == 1 else (7.0 if phones else 0.0),
        "stable_location": 0.0 if spread is None else round(max(0.0, 20 - spread / 15), 1),
        "history": round(min(15.0, age_days / 6), 1),
    }
    r.trust_factors, r.trust = factors, round(sum(factors.values()), 1)


class _UF:
    def __init__(self):
        self.p: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a: str, b: str):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


def resolve(org_id: str, actor: str = "system") -> dict[str, Any]:
    """Full re-clustering of every record. Retailer codes are stable: a cluster keeps the oldest retailer among its members."""
    with session_scope() as s:
        recs = s.execute(select(RetailerRecord).where(RetailerRecord.org_id == org_id)).scalars().all()
        blocks: dict[str, list[RetailerRecord]] = {}
        for r in recs:
            if r.lat is not None and r.lon is not None:
                blocks.setdefault("g:" + geohash(r.lat, r.lon, 6), []).append(r)
            p = phone_norm(r.phone)
            if p:
                blocks.setdefault("p:" + p, []).append(r)
        uf, reviews, compared = _UF(), {}, set()
        decided = {(m.record_id, m.retailer_id): m.status for m in s.execute(select(MatchReview).where(MatchReview.org_id == org_id)).scalars()}
        for r in recs:
            uf.find(r.id)
            keys = (["g:" + c for c in geohash_neighbors(geohash(r.lat, r.lon, 6))] if r.lat is not None and r.lon is not None else [])
            if phone_norm(r.phone):
                keys.append("p:" + phone_norm(r.phone))
            for k in keys:
                for o in blocks.get(k, []):
                    if o.id <= r.id or (r.id, o.id) in compared:
                        continue
                    compared.add((r.id, o.id))
                    c = compare(_rec_dict(r), _rec_dict(o))
                    if c["score"] >= AUTO_MERGE:
                        uf.union(r.id, o.id)
                    elif c["score"] >= REVIEW:
                        reviews[(r.id, o.id)] = c
        # steward decisions override the model
        for (rec_id, ret_id), status in decided.items():
            if status == "merged":
                other = next((x for x in recs if x.retailer_id == ret_id), None)
                if other:
                    uf.union(rec_id, other.id)
        clusters: dict[str, list[RetailerRecord]] = {}
        for r in recs:
            clusters.setdefault(uf.find(r.id), []).append(r)
        existing = {x.id: x for x in s.execute(select(Retailer).where(Retailer.org_id == org_id)).scalars()}
        kept, merged, created = set(), 0, 0
        for members in clusters.values():
            prior = sorted({m.retailer_id for m in members if m.retailer_id in existing and existing[m.retailer_id].status != "closed"},
                           key=lambda i: (aware(existing[i].first_seen), existing[i].code))
            prior = [p for p in prior if p not in kept]
            if prior:
                keep = existing[prior[0]]
                keep.status, keep.merged_into = "active", None
                for other in prior[1:]:
                    existing[other].status, existing[other].merged_into = "merged", keep.id
                    s.execute(Capture.__table__.update().where(Capture.org_id == org_id, Capture.retailer_id == other).values(retailer_id=keep.id))
                    merged += 1
            else:
                keep = _new_retailer(s, org_id, members[0])
                created += 1
            kept.add(keep.id)
            for m in members:
                m.retailer_id = keep.id
        s.flush()
        for rid in kept:
            _refresh(s, org_id, rid)
        recmap = {r.id: r for r in recs}
        pending = 0
        for (a, b), c in reviews.items():
            ra, rb = recmap[a].retailer_id, recmap[b].retailer_id
            if ra == rb or (a, rb) in decided:
                continue
            if not s.execute(select(MatchReview.id).where(MatchReview.org_id == org_id, MatchReview.record_id == a, MatchReview.retailer_id == rb)).first():
                s.add(MatchReview(org_id=org_id, record_id=a, retailer_id=rb, score=c["score"], reasons=c))
                pending += 1
        audit(s, org_id, actor, "retailers.resolved", None, {"records": len(recs), "retailers": len(kept), "merged": merged, "new": created})
    return {"records": len(recs), "retailers": len(kept), "merged": merged, "created": created, "new_reviews": pending}


def decide(org_id: str, review_id: str, decision: str, actor: str) -> dict[str, Any]:
    if decision not in ("merged", "separate"):
        raise ValueError("decision must be merged or separate")
    with session_scope() as s:
        m = s.get(MatchReview, review_id)
        if not m or m.org_id != org_id:
            raise KeyError(review_id)
        m.status, m.decided_by = decision, actor
        if decision == "merged":
            rec = s.get(RetailerRecord, m.record_id)
            old = rec.retailer_id
            rec.retailer_id = m.retailer_id
            s.flush()
            if old and old != m.retailer_id:
                left = s.scalar(select(func.count()).select_from(RetailerRecord).where(RetailerRecord.org_id == org_id, RetailerRecord.retailer_id == old)) or 0
                if not left:
                    o = s.get(Retailer, old)
                    o.status, o.merged_into = "merged", m.retailer_id
                    s.execute(Capture.__table__.update().where(Capture.org_id == org_id, Capture.retailer_id == old).values(retailer_id=m.retailer_id))
                else:
                    _refresh(s, org_id, old)
            _refresh(s, org_id, m.retailer_id)
        audit(s, org_id, actor, f"retailers.review_{decision}", review_id, {"score": m.score})
        return to_dict(m)


def stats(org_id: str) -> dict[str, Any]:
    with session_scope() as s:
        recs = s.scalar(select(func.count()).select_from(RetailerRecord).where(RetailerRecord.org_id == org_id)) or 0
        linked = s.scalar(select(func.count()).select_from(RetailerRecord).where(RetailerRecord.org_id == org_id, RetailerRecord.retailer_id.is_not(None))) or 0
        active = s.execute(select(Retailer).where(Retailer.org_id == org_id, Retailer.status == "active")).scalars().all()
        pending = s.scalar(select(func.count()).select_from(MatchReview).where(MatchReview.org_id == org_id, MatchReview.status == "pending")) or 0
        by_source = dict(s.execute(select(RetailerRecord.source, func.count()).where(RetailerRecord.org_id == org_id).group_by(RetailerRecord.source)).all())
    multi = sum(1 for r in active if r.sources >= 2)
    return {"records": recs, "retailers": len(active), "linked_share": round(linked / recs, 3) if recs else None,
            "multi_source": multi, "dedup_ratio": round(recs / len(active), 2) if active else None, "pending_reviews": pending,
            "avg_trust": round(sum(r.trust for r in active) / len(active), 1) if active else None,
            "trusted": sum(1 for r in active if r.trust >= 60), "by_source": by_source,
            "trust_bands": [{"band": b, "n": sum(1 for r in active if lo <= r.trust < hi)} for b, lo, hi in
                            (("0-20", 0, 20), ("20-40", 20, 40), ("40-60", 40, 60), ("60-80", 60, 80), ("80-100", 80, 101))]}


def search(org_id: str, q: str = "", min_trust: float = 0, limit: int = 200) -> list[dict[str, Any]]:
    with session_scope() as s:
        stmt = select(Retailer).where(Retailer.org_id == org_id, Retailer.status == "active", Retailer.trust >= min_trust)
        if q:
            like = f"%{q.strip()}%"
            stmt = stmt.where((Retailer.name.ilike(like)) | (Retailer.code.ilike(like)) | (Retailer.area.ilike(like)))
        rows = s.execute(stmt.order_by(Retailer.trust.desc(), Retailer.name).limit(limit)).scalars().all()
        return [{**to_dict(r), "phone": mask_phone(r.phone)} for r in rows]


def detail(org_id: str, rid: str) -> dict[str, Any]:
    with session_scope() as s:
        r = s.get(Retailer, rid)
        if not r or r.org_id != org_id:
            raise KeyError(rid)
        recs = s.execute(select(RetailerRecord).where(RetailerRecord.org_id == org_id, RetailerRecord.retailer_id == rid)).scalars().all()
        caps = s.execute(select(Capture).where(Capture.org_id == org_id, Capture.retailer_id == rid).order_by(Capture.captured_at.desc()).limit(30)).scalars().all()
        out = {**to_dict(r), "phone": mask_phone(r.phone),
               "records": [{**to_dict(x), "phone": mask_phone(x.phone),
                            "distance_m": round(haversine_km(r.lat, r.lon, x.lat, x.lon) * 1000) if None not in (r.lat, x.lat) else None} for x in recs],
               "captures": [{"id": c.id, "kind": c.kind, "captured_at": to_dict(c)["captured_at"], "total_minor": c.total_minor, "risk": c.risk,
                             "status": c.status} for c in caps],
               "order_value_90d": sum(c.total_minor for c in caps if aware(c.captured_at) >= utcnow() - timedelta(days=90))}
        return out


def reviews(org_id: str) -> list[dict[str, Any]]:
    with session_scope() as s:
        rows = s.execute(select(MatchReview).where(MatchReview.org_id == org_id, MatchReview.status == "pending")
                         .order_by(MatchReview.score.desc()).limit(200)).scalars().all()
        out = []
        for m in rows:
            rec, ret = s.get(RetailerRecord, m.record_id), s.get(Retailer, m.retailer_id)
            if not rec or not ret:
                continue
            out.append({**to_dict(m), "record": {**_rec_dict(rec), "source": rec.source, "phone": mask_phone(rec.phone), "area": rec.area},
                        "retailer": {**_rec_dict(ret), "code": ret.code, "phone": mask_phone(ret.phone), "sources": ret.sources, "trust": ret.trust}})
        return out
