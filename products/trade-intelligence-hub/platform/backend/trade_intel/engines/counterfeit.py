"""F3 Counterfeit watch.

Registry: the factory registers each production release as a sealed set of batch codes. Every code becomes a Merkle leaf
sha256("leaf|code|sku|expiry"); the root is fixed when the registry is sealed. Verifying a code recomputes its leaf from the
stored fields and walks its proof to the sealed root, so a code inserted or edited in the database afterwards fails.

Scans (from agents' apps, retailers, consumers checking a pack) are checked as they arrive:
  geo_conflict   the same code scanned more than `counterfeit_radius_km` apart within `counterfeit_window_minutes`
                 (default 100 km / 60 min): physically impossible for one batch, so one of the two is a copy
  unknown_code   the code was never issued
  expired        scanned after its expiry date (relabelled or old stock)
  diverted       scanned far outside the market the batch was shipped to (grey-market diversion)
  over_scanned   more distinct consumer scans than units produced
  tampered       the registry no longer matches its sealed Merkle root
Each alert is assigned to the nearest active field agent and sent to the organisation's alert webhooks.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional

from sqlalchemy import func, select

from ..db import Agent, Batch, BatchRegistry, CounterfeitAlert, Region, Scan, session_scope, to_dict, utcnow, aware
from ..services import audit
from .common import haversine_km, merkle_leaf, merkle_proof, merkle_root_and_levels, merkle_verify, notify, org_settings, parse_dt

SEVERITY = {"geo_conflict": 90, "tampered": 95, "unknown_code": 70, "over_scanned": 60, "diverted": 50, "expired": 40}


def _exp(b: Batch) -> str:
    e = aware(b.expires_at)
    return e.date().isoformat() if e else ""


def create_registry(org_id: str, name: str, plant: str, rows: list[dict[str, Any]], actor: str) -> dict[str, Any]:
    if not rows:
        raise ValueError("A registry needs at least one batch code")
    with session_scope() as s:
        regions = {r.code.upper(): r.id for r in s.execute(select(Region).where(Region.org_id == org_id)).scalars()}
        seen, batches, errors = set(), [], []
        for i, row in enumerate(rows, start=1):
            row = {str(k).strip().lower(): v for k, v in row.items()}
            code = str(row.get("code") or row.get("batch") or "").strip().upper()
            if not code:
                errors.append({"row": i, "error": "code is required"})
                continue
            if code in seen or s.execute(select(Batch.id).where(Batch.org_id == org_id, Batch.code == code)).first():
                errors.append({"row": i, "error": f"{code} is already registered"})
                continue
            seen.add(code)
            batches.append(Batch(org_id=org_id, code=code, sku=str(row.get("sku") or "")[:60], produced_at=parse_dt(row.get("produced_at")),
                                 expires_at=parse_dt(row.get("expires_at")), units=int(float(row.get("units") or 0)),
                                 destination_region_id=regions.get(str(row.get("region") or row.get("destination") or "").upper())))
        if not batches:
            raise ValueError(errors[0]["error"] if errors else "No valid codes")
        reg = BatchRegistry(org_id=org_id, name=name[:160], plant=plant[:120], count=len(batches))
        s.add(reg)
        s.flush()
        for i, b in enumerate(batches):
            b.registry_id, b.leaf_index = reg.id, i
            b.leaf_hash = merkle_leaf(b.code, b.sku, _exp(b))
            s.add(b)
        reg.merkle_root, _ = merkle_root_and_levels([b.leaf_hash for b in batches])
        reg.sealed_at, reg.sealed_by = utcnow(), actor
        audit(s, org_id, actor, "registry.sealed", reg.name, {"codes": len(batches), "root": reg.merkle_root})
        return {**to_dict(reg), "rejected": errors[:50]}


def _levels(s, org_id: str, registry_id: str):
    leaves = [h for (h,) in s.execute(select(Batch.leaf_hash).where(Batch.org_id == org_id, Batch.registry_id == registry_id).order_by(Batch.leaf_index))]
    return merkle_root_and_levels(leaves)


def verify_code(org_id: str, code: str, session=None) -> dict[str, Any]:
    def run(s):
        b = s.execute(select(Batch).where(Batch.org_id == org_id, Batch.code == code.strip().upper())).scalar_one_or_none()
        if not b:
            return {"code": code, "issued": False, "verdict": "unknown"}
        reg = s.get(BatchRegistry, b.registry_id)
        root, levels = _levels(s, org_id, b.registry_id)
        leaf = merkle_leaf(b.code, b.sku, _exp(b))
        proof = merkle_proof(levels, b.leaf_index)
        ok = leaf == b.leaf_hash and merkle_verify(leaf, proof, reg.merkle_root) and root == reg.merkle_root
        exp = aware(b.expires_at)
        return {"code": b.code, "issued": True, "sku": b.sku, "registry": reg.name, "plant": reg.plant, "sealed_at": to_dict(reg)["sealed_at"],
                "expires_at": exp.isoformat() if exp else None, "units": b.units, "merkle_root": reg.merkle_root,
                "proof": [list(p) for p in proof], "leaf": leaf, "proof_valid": ok,
                "verdict": "tampered" if not ok else ("expired" if exp and exp < utcnow() else "genuine"), "_batch": b}
    if session is not None:
        return run(session)
    with session_scope() as s:
        out = run(s)
        out.pop("_batch", None)
        return out


def _nearest_agent(s, org_id: str, lat: Optional[float], lon: Optional[float]) -> Optional[str]:
    if lat is None or lon is None:
        return None
    best, best_d = None, None
    for a in s.execute(select(Agent).where(Agent.org_id == org_id, Agent.active.is_(True), Agent.last_lat.is_not(None))).scalars():
        d = haversine_km(lat, lon, a.last_lat, a.last_lon)
        if best_d is None or d < best_d:
            best, best_d = a.id, d
    return best


def _alert(s, org_id: str, kind: str, code: str, sku: str, title: str, detail: dict[str, Any], scans: list[Scan], anchor: Scan) -> Optional[CounterfeitAlert]:
    # one open alert per code and kind: later scans are appended to it
    a = s.execute(select(CounterfeitAlert).where(CounterfeitAlert.org_id == org_id, CounterfeitAlert.code == code, CounterfeitAlert.kind == kind,
                                                 CounterfeitAlert.status.in_(["open", "dispatched"]))).scalar_one_or_none()
    if a:
        a.scan_ids = list(dict.fromkeys([*(a.scan_ids or []), *[x.id for x in scans]]))
        return None
    now = utcnow()
    last_scan = max(aware(x.scanned_at) for x in scans)
    a = CounterfeitAlert(org_id=org_id, kind=kind, code=code, sku=sku, title=title, detail=detail, scan_ids=[x.id for x in scans],
                         severity=SEVERITY[kind], detected_at=now, detection_seconds=max(0.0, (now - last_scan).total_seconds()),
                         assigned_agent_id=_nearest_agent(s, org_id, anchor.lat, anchor.lon))
    s.add(a)
    s.flush()
    return a


def record_scan(org_id: str, code: str, source: str = "agent", agent_id: Optional[str] = None, lat: Optional[float] = None,
                lon: Optional[float] = None, place: str = "", scanned_at: Optional[datetime] = None, session=None) -> dict[str, Any]:
    code = (code or "").strip().upper()[:60]
    if not code:
        raise ValueError("code is required")
    created: list[CounterfeitAlert] = []

    def run(s):
        cfg = org_settings(org_id)
        sc = Scan(org_id=org_id, code=code, source=source[:20], agent_id=agent_id, place=place[:160], lat=lat, lon=lon,
                  scanned_at=scanned_at or utcnow(), received_at=utcnow())
        s.add(sc)
        s.flush()
        v = verify_code(org_id, code, session=s)
        b: Optional[Batch] = v.get("_batch")
        verdict = v["verdict"]
        if verdict == "unknown":
            a = _alert(s, org_id, "unknown_code", code, "", f"Code {code} was never issued", {"place": place}, [sc], sc)
        elif verdict == "tampered":
            a = _alert(s, org_id, "tampered", code, b.sku, f"Registry entry for {code} no longer matches its sealed root",
                       {"root": v["merkle_root"]}, [sc], sc)
        else:
            a = None
            exp = aware(b.expires_at)
            if exp and aware(sc.scanned_at) > exp:
                verdict = "expired"
                a = _alert(s, org_id, "expired", code, b.sku, f"{code} scanned {(aware(sc.scanned_at) - exp).days} days after expiry",
                           {"expired": exp.date().isoformat(), "place": place}, [sc], sc)
            if lat is not None and lon is not None:
                win = timedelta(minutes=float(cfg["counterfeit_window_minutes"]))
                others = s.execute(select(Scan).where(Scan.org_id == org_id, Scan.code == code, Scan.id != sc.id, Scan.lat.is_not(None),
                                                      Scan.scanned_at >= aware(sc.scanned_at) - win, Scan.scanned_at <= aware(sc.scanned_at) + win)).scalars().all()
                far = [(o, haversine_km(lat, lon, o.lat, o.lon)) for o in others]
                far = [(o, d) for o, d in far if d > float(cfg["counterfeit_radius_km"])]
                if far:
                    o, d = max(far, key=lambda x: x[1])
                    mins = abs((aware(sc.scanned_at) - aware(o.scanned_at)).total_seconds()) / 60
                    verdict = "conflict"
                    a = _alert(s, org_id, "geo_conflict", code, b.sku,
                               f"Batch {code} scanned in {o.place or 'one place'} and {place or 'another'} {d:.0f} km apart within {mins:.0f} min",
                               {"distance_km": round(d), "minutes": round(mins), "places": [o.place, place],
                                "points": [[o.lat, o.lon], [lat, lon]]}, [o, sc], sc) or a
                if b.destination_region_id and verdict != "conflict":
                    reg = s.get(Region, b.destination_region_id)
                    if reg and reg.lat is not None:
                        dd = haversine_km(reg.lat, reg.lon, lat, lon)
                        if dd > 2 * max(reg.radius_km, 50):
                            verdict = "diverted"
                            a = _alert(s, org_id, "diverted", code, b.sku, f"{code} was shipped to {reg.name} but scanned {dd:.0f} km away",
                                       {"shipped_to": reg.name, "distance_km": round(dd), "place": place}, [sc], sc) or a
            if source == "consumer" and b.units:
                n = s.scalar(select(func.count()).select_from(Scan).where(Scan.org_id == org_id, Scan.code == code, Scan.source == "consumer")) or 0
                if n > b.units:
                    verdict = "over_scanned"
                    a = _alert(s, org_id, "over_scanned", code, b.sku, f"{code} checked {n} times by shoppers but only {b.units} units were made",
                               {"checks": n, "units": b.units}, [sc], sc) or a
        sc.verdict = verdict
        if a:
            created.append(a)
        return {"scan_id": sc.id, "code": code, "verdict": verdict, "alert_id": a.id if a else None}

    if session is not None:
        out = run(session)
    else:
        with session_scope() as s:
            out = run(s)
    for a in created:
        notify(org_id, "counterfeit", f"Counterfeit alert: {a.title}", {"code": a.code, "kind": a.kind, "severity": a.severity})
    return out


def update_alert(org_id: str, aid: str, status: str, note: str, actor: str, agent_id: Optional[str] = None) -> dict[str, Any]:
    if status not in ("open", "dispatched", "confirmed_fake", "false_alarm"):
        raise ValueError("unknown status")
    with session_scope() as s:
        a = s.get(CounterfeitAlert, aid)
        if not a or a.org_id != org_id:
            raise KeyError(aid)
        a.status = status
        if agent_id:
            a.assigned_agent_id = agent_id
        if note:
            a.note = (a.note + "\n" if a.note else "") + note
        a.resolved_at = utcnow() if status in ("confirmed_fake", "false_alarm") else None
        audit(s, org_id, actor, f"counterfeit.{status}", a.code, {"kind": a.kind})
        return to_dict(a)


def alerts(org_id: str, status: str = "") -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(CounterfeitAlert).where(CounterfeitAlert.org_id == org_id)
        if status == "open":
            q = q.where(CounterfeitAlert.status.in_(["open", "dispatched"]))
        elif status:
            q = q.where(CounterfeitAlert.status == status)
        rows = s.execute(q.order_by(CounterfeitAlert.detected_at.desc()).limit(300)).scalars().all()
        agents = {a.id: a.name for a in s.execute(select(Agent).where(Agent.org_id == org_id)).scalars()}
        return [{**to_dict(a), "agent": agents.get(a.assigned_agent_id or "", "")} for a in rows]


def stats(org_id: str) -> dict[str, Any]:
    now = utcnow()
    with session_scope() as s:
        rows = s.execute(select(CounterfeitAlert).where(CounterfeitAlert.org_id == org_id, CounterfeitAlert.detected_at >= now - timedelta(days=30))).scalars().all()
        scans_today = s.scalar(select(func.count()).select_from(Scan).where(Scan.org_id == org_id, Scan.scanned_at >= now.replace(hour=0, minute=0, second=0, microsecond=0))) or 0
        codes = s.scalar(select(func.count()).select_from(Batch).where(Batch.org_id == org_id)) or 0
        regs = s.execute(select(BatchRegistry).where(BatchRegistry.org_id == org_id).order_by(BatchRegistry.sealed_at.desc())).scalars().all()
        recent = s.execute(select(Scan).where(Scan.org_id == org_id).order_by(Scan.scanned_at.desc()).limit(30)).scalars().all()
    today = [a for a in rows if aware(a.detected_at) >= now.replace(hour=0, minute=0, second=0, microsecond=0)]
    decided = [a for a in rows if a.status in ("confirmed_fake", "false_alarm")]
    return {"alerts_today": len(today), "alerts_30d": len(rows), "open": sum(1 for a in rows if a.status in ("open", "dispatched")),
            "dispatched": sum(1 for a in rows if a.status == "dispatched"),
            "median_detection_minutes": round(sorted(a.detection_seconds for a in rows)[len(rows) // 2] / 60, 1) if rows else None,
            "precision": round(sum(1 for a in decided if a.status == "confirmed_fake") / len(decided), 3) if decided else None,
            "by_kind": {k: sum(1 for a in rows if a.kind == k) for k in SEVERITY}, "scans_today": scans_today, "codes_registered": codes,
            "registries": [to_dict(r) for r in regs[:20]], "recent_scans": [to_dict(x) for x in recent]}
