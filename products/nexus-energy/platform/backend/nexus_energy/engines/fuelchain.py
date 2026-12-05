"""Fuel-Chain: tanker trips from depot to station, settled automatically and recorded on a signed ledger.

A trip starts when a tanker is loaded at a depot (`trip.loaded` on the ledger) and ends when the station records what it
received. Between the two, GPS pings from the tanker's tracker are checked for:

  route_deviation   pings more than `route_corridor_km` (default 3 km) from the planned route, outside depot and station geofences
  unplanned_stop    stationary for more than `stop_minutes` (default 20) away from the depot, the station and known rest stops
  valve_open        the discharge valve sensor opened outside the station geofence
  short_delivery    received less than loaded by more than `volume_tolerance_pct` (default 0.5%, covering meter accuracy and
                    temperature; set it to your contract tolerance)
  tracker_gap       no ping for more than 45 minutes while in transit

Settlement: within tolerance the trip settles on its own (`trip.settled`). Outside tolerance it is disputed (`trip.disputed`)
with the shortfall, its value, and the evidence above. Every entry is hash-chained and signed (see common.ledger_*), so an
export can be verified by the carrier, the marketer or an auditor without trusting this platform.

Routes: stations needing product are grouped into tanker loads by a sweep around the depot, then each run is ordered by
nearest neighbour and improved with 2-opt. Savings are reported against delivering each station in a separate round trip.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import timedelta
from typing import Any, Optional

from sqlalchemy import func, select

from ..db import Facility, FuelStation, GpsPing, LedgerEntry, Tanker, Trip, session_scope, to_dict, utcnow, aware
from ..services import audit
from .common import haversine_km, ledger_append, ledger_public_key, ledger_verify, notify, org_settings, parse_dt, short_code

PRICES = {"PMS": 0.62, "AGO": 0.85, "DPK": 0.80}      # USD per litre, used only to value shortfalls; set per org in settings
WEIGHTS = {"route_deviation": 30, "unplanned_stop": 25, "valve_open": 45, "short_delivery": 40, "tracker_gap": 15}


def _dist_to_route(lat: float, lon: float, route: list[Any]) -> float:
    """Approximate distance (km) from a point to a polyline, using an equirectangular projection per segment."""
    if not route:
        return 0.0
    best = float("inf")
    k = math.cos(math.radians(lat)) * 111.32
    for a, b in zip(route, route[1:] or route):
        ax, ay = (a[1] - lon) * k, (a[0] - lat) * 110.57
        bx, by = (b[1] - lon) * k, (b[0] - lat) * 110.57
        dx, dy = bx - ax, by - ay
        L = dx * dx + dy * dy
        t = 0 if L == 0 else max(0, min(1, -(ax * dx + ay * dy) / L))
        px, py = ax + t * dx, ay + t * dy
        best = min(best, math.hypot(px, py))
    return best


def plan_route(depot: tuple[float, float], station: tuple[float, float], n: int = 12) -> list[list[float]]:
    """Without a road graph the planned route is the straight line; orgs that have corridor polylines upload them per lane."""
    return [[depot[0] + (station[0] - depot[0]) * i / n, depot[1] + (station[1] - depot[1]) * i / n] for i in range(n + 1)]


# ------------------------------------------------------------------ trips
def load(org_id: str, tanker_code: str, depot_code: str, station_code: str, product: str, litres: float, actor: str,
         route: Optional[list[Any]] = None, loaded_at=None) -> dict[str, Any]:
    if product not in PRICES:
        raise ValueError("product must be PMS, AGO or DPK")
    if not 100 <= litres <= 60000:
        raise ValueError("litres out of range")
    with session_scope() as s:
        t = s.execute(select(Tanker).where(Tanker.org_id == org_id, Tanker.code == tanker_code)).scalar_one_or_none()
        d = s.execute(select(Facility).where(Facility.org_id == org_id, Facility.code == depot_code, Facility.kind == "depot")).scalar_one_or_none()
        st = s.execute(select(FuelStation).where(FuelStation.org_id == org_id, FuelStation.code == station_code)).scalar_one_or_none()
        if not t or not d or not st:
            raise KeyError("tanker, depot or station not found")
        if litres > t.capacity_l * 1.01:
            raise ValueError(f"{litres:.0f} L is more than {t.code}'s capacity of {t.capacity_l:.0f} L")
        if s.execute(select(Trip.id).where(Trip.org_id == org_id, Trip.tanker_id == t.id, Trip.status == "in_transit")).first():
            raise ValueError(f"{t.code} already has a trip in transit")
        r = route or plan_route((d.lat, d.lon), (st.lat, st.lon))
        km = sum(haversine_km(a[0], a[1], b[0], b[1]) for a, b in zip(r, r[1:]))
        at = loaded_at or utcnow()
        trip = Trip(org_id=org_id, code=short_code("TR", 6), tanker_id=t.id, depot_id=d.id, station_id=st.id, product=product, loaded_l=litres,
                    loaded_at=at, planned_km=round(km, 1), planned_route=r, eta_at=at + timedelta(hours=km / 45 + 0.5))
        s.add(trip)
        s.flush()
        ledger_append(s, org_id, "trip.loaded", trip.code, {"tanker": t.code, "depot": d.code, "station": st.code, "product": product, "litres": litres})
        audit(s, org_id, actor, "trip.loaded", trip.code, {"litres": litres})
        return to_dict(trip)


def ingest_pings(org_id: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok = bad = 0
    with session_scope() as s:
        tankers = {t.code.upper(): t for t in s.execute(select(Tanker).where(Tanker.org_id == org_id)).scalars()}
        live = {tr.tanker_id: tr for tr in s.execute(select(Trip).where(Trip.org_id == org_id, Trip.status == "in_transit")).scalars()}
        for r in rows:
            t = tankers.get(str(r.get("tanker") or "").upper())
            ts = parse_dt(r.get("ts"))
            try:
                lat, lon = float(r["lat"]), float(r["lon"])
            except (KeyError, TypeError, ValueError):
                t = None
            if not t or ts is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
                bad += 1
                continue
            trip = live.get(t.id)
            s.add(GpsPing(org_id=org_id, tanker_id=t.id, trip_id=trip.id if trip and aware(ts) >= aware(trip.loaded_at) else None, ts=ts, lat=lat, lon=lon,
                          speed_kmh=float(r.get("speed_kmh") or 0), valve_open=str(r.get("valve_open", "")).lower() in ("1", "true", "yes")))
            if t.last_ping_at is None or aware(ts) >= aware(t.last_ping_at):
                t.last_lat, t.last_lon, t.last_ping_at = lat, lon, ts
            ok += 1
    return {"accepted": ok, "rejected": bad}


def analyse(s, org_id: str, trip: Trip) -> list[dict[str, Any]]:
    cfg = org_settings(org_id)
    depot = s.get(Facility, trip.depot_id)
    st = s.get(FuelStation, trip.station_id)
    pings = s.execute(select(GpsPing).where(GpsPing.org_id == org_id, GpsPing.trip_id == trip.id).order_by(GpsPing.ts)).scalars().all()
    flags: list[dict[str, Any]] = []

    def near(p, lat, lon, m):
        return haversine_km(p.lat, p.lon, lat, lon) * 1000 <= m

    def in_fence(p):
        return near(p, depot.lat, depot.lon, depot.radius_m) or near(p, st.lat, st.lon, st.radius_m)

    corridor = float(cfg["route_corridor_km"])
    off = [p for p in pings if not in_fence(p) and _dist_to_route(p.lat, p.lon, trip.planned_route) > corridor]
    if off:
        worst = max(off, key=lambda p: _dist_to_route(p.lat, p.lon, trip.planned_route))
        flags.append({"code": "route_deviation", "detail": f"{len(off)} pings off the planned route, up to {_dist_to_route(worst.lat, worst.lon, trip.planned_route):.1f} km away",
                      "lat": worst.lat, "lon": worst.lon, "at": aware(worst.ts).isoformat()})
    stop_min = float(cfg["stop_minutes"])
    i = 0
    while i < len(pings):
        if pings[i].speed_kmh < 3 and not in_fence(pings[i]):
            j = i
            while j + 1 < len(pings) and pings[j + 1].speed_kmh < 3 and haversine_km(pings[i].lat, pings[i].lon, pings[j + 1].lat, pings[j + 1].lon) < 0.3:
                j += 1
            mins = (aware(pings[j].ts) - aware(pings[i].ts)).total_seconds() / 60
            if mins >= stop_min:
                valve = any(p.valve_open for p in pings[i:j + 1])
                flags.append({"code": "unplanned_stop", "detail": f"Stopped {mins:.0f} min{' with the valve open' if valve else ''}",
                              "lat": pings[i].lat, "lon": pings[i].lon, "at": aware(pings[i].ts).isoformat(), "minutes": round(mins)})
            i = j + 1
        else:
            i += 1
    vo = [p for p in pings if p.valve_open and not near(p, st.lat, st.lon, st.radius_m)]
    if vo:
        flags.append({"code": "valve_open", "detail": f"Discharge valve opened {len(vo)} times outside {st.name}", "lat": vo[0].lat, "lon": vo[0].lon,
                      "at": aware(vo[0].ts).isoformat()})
    for a, b in zip(pings, pings[1:]):
        if (aware(b.ts) - aware(a.ts)) > timedelta(minutes=45):
            flags.append({"code": "tracker_gap", "detail": f"No signal for {(aware(b.ts) - aware(a.ts)).total_seconds() / 60:.0f} min", "lat": a.lat, "lon": a.lon,
                          "at": aware(a.ts).isoformat()})
            break
    trip.km_driven = round(sum(haversine_km(a.lat, a.lon, b.lat, b.lon) for a, b in zip(pings, pings[1:])), 1)
    return flags


def deliver(org_id: str, trip_code: str, received_l: float, actor: str, delivered_at=None) -> dict[str, Any]:
    cfg = org_settings(org_id)
    tol = float(cfg["volume_tolerance_pct"]) / 100
    prices = {**PRICES, **(cfg.get("fuel_prices_usd") or {})}
    with session_scope() as s:
        trip = s.execute(select(Trip).where(Trip.org_id == org_id, Trip.code == trip_code)).scalar_one_or_none()
        if not trip:
            raise KeyError(trip_code)
        if trip.status not in ("in_transit", "arrived"):
            raise ValueError(f"trip is already {trip.status}")
        if not 0 <= received_l <= trip.loaded_l * 1.05:
            raise ValueError("received volume out of range")
        trip.delivered_l, trip.delivered_at = received_l, delivered_at or utcnow()
        flags = analyse(s, org_id, trip)
        short = trip.loaded_l - received_l
        if short > trip.loaded_l * tol:
            flags.append({"code": "short_delivery", "detail": f"{short:,.0f} L short ({short / trip.loaded_l:.2%}; tolerance {tol:.2%})", "litres": round(short)})
        trip.flags = [{**f, "weight": WEIGHTS[f["code"]]} for f in flags]
        risk = min(100, sum(WEIGHTS[f["code"]] for f in flags))
        value = round(max(0.0, short - trip.loaded_l * tol) * prices[trip.product], 2)
        settled = not any(f["code"] == "short_delivery" for f in flags)
        trip.status = "settled" if settled else "disputed"
        trip.settlement = {"loaded_l": trip.loaded_l, "received_l": received_l, "variance_l": round(-short, 1), "variance_pct": round(-short / trip.loaded_l * 100, 3),
                           "tolerance_pct": tol * 100, "shortfall_value_usd": value, "theft_risk": risk, "auto": settled}
        tk = s.get(Tanker, trip.tanker_id)
        st = s.get(FuelStation, trip.station_id)
        e = ledger_append(s, org_id, "trip.settled" if settled else "trip.disputed", trip.code,
                          {"tanker": tk.code, "station": st.code, "loaded_l": trip.loaded_l, "received_l": received_l, "flags": [f["code"] for f in flags],
                           "shortfall_value_usd": value})
        trip.settlement["ledger_seq"] = e.seq
        audit(s, org_id, actor, f"trip.{trip.status}", trip.code, trip.settlement)
        out = to_dict(trip)
    if not settled or risk >= 50:
        notify(org_id, "fuel", f"Trip {trip_code} {'disputed' if not settled else 'flagged'}: " + "; ".join(f["detail"] for f in flags[:3]), {"trip": trip_code, "risk": risk})
    return out


def resolve(org_id: str, trip_code: str, outcome: str, note: str, actor: str) -> dict[str, Any]:
    if outcome not in ("accepted_shortage", "carrier_liable", "measurement_error"):
        raise ValueError("unknown outcome")
    with session_scope() as s:
        trip = s.execute(select(Trip).where(Trip.org_id == org_id, Trip.code == trip_code)).scalar_one_or_none()
        if not trip or trip.status != "disputed":
            raise KeyError(trip_code)
        trip.status = "settled"
        trip.settlement = {**trip.settlement, "resolution": outcome, "note": note[:500], "resolved_by": actor}
        ledger_append(s, org_id, "trip.resolved", trip.code, {"outcome": outcome, "note": note[:500]})
        audit(s, org_id, actor, "trip.resolved", trip.code, {"outcome": outcome})
        return to_dict(trip)


def trips(org_id: str, status: str = "") -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(Trip).where(Trip.org_id == org_id)
        if status:
            q = q.where(Trip.status == status)
        tk = {t.id: t.code for t in s.execute(select(Tanker).where(Tanker.org_id == org_id)).scalars()}
        st = {x.id: x.name for x in s.execute(select(FuelStation).where(FuelStation.org_id == org_id)).scalars()}
        dp = {x.id: x.name for x in s.execute(select(Facility).where(Facility.org_id == org_id)).scalars()}
        return [{**to_dict(t), "tanker": tk.get(t.tanker_id, ""), "station": st.get(t.station_id, ""), "depot": dp.get(t.depot_id, ""),
                 "risk": (t.settlement or {}).get("theft_risk")} for t in s.execute(q.order_by(Trip.loaded_at.desc()).limit(400)).scalars()]


def trip_detail(org_id: str, code: str) -> dict[str, Any]:
    with session_scope() as s:
        t = s.execute(select(Trip).where(Trip.org_id == org_id, Trip.code == code)).scalar_one_or_none()
        if not t:
            raise KeyError(code)
        pings = s.execute(select(GpsPing).where(GpsPing.org_id == org_id, GpsPing.trip_id == t.id).order_by(GpsPing.ts)).scalars().all()
        d, st = s.get(Facility, t.depot_id), s.get(FuelStation, t.station_id)
        ledger = s.execute(select(LedgerEntry).where(LedgerEntry.org_id == org_id, LedgerEntry.ref == code).order_by(LedgerEntry.seq)).scalars().all()
        tk = s.get(Tanker, t.tanker_id)
        return {**to_dict(t), "tanker": tk.code if tk else "", "tanker_plate": tk.plate if tk else "", "carrier": tk.carrier if tk else "",
                "pings": [[p.lat, p.lon, p.speed_kmh, p.valve_open] for p in pings], "depot": to_dict(d), "station": to_dict(st),
                "ledger": [to_dict(e) for e in ledger]}


def ledger(org_id: str, limit: int = 200) -> dict[str, Any]:
    with session_scope() as s:
        rows = s.execute(select(LedgerEntry).where(LedgerEntry.org_id == org_id).order_by(LedgerEntry.seq.desc()).limit(limit)).scalars().all()
        return {"entries": [to_dict(e) for e in rows], "public_key": ledger_public_key(org_id)}


def verify(org_id: str) -> dict[str, Any]:
    return ledger_verify(org_id)


# ------------------------------------------------------------------ route optimisation
def _tour_km(pts: list[tuple[float, float]]) -> float:
    return sum(haversine_km(a[0], a[1], b[0], b[1]) for a, b in zip(pts, pts[1:]))


def optimise(org_id: str, depot_code: str, demand: dict[str, float], capacity_l: float = 33000) -> dict[str, Any]:
    with session_scope() as s:
        d = s.execute(select(Facility).where(Facility.org_id == org_id, Facility.code == depot_code)).scalar_one_or_none()
        if not d:
            raise KeyError(depot_code)
        st = {x.code: x for x in s.execute(select(FuelStation).where(FuelStation.org_id == org_id, FuelStation.code.in_(list(demand)))).scalars()}
        depot = (d.lat, d.lon)
        stops = [(c, (x.lat, x.lon), float(demand[c])) for c, x in st.items() if demand.get(c, 0) > 0]
        names = {c: x.name for c, x in st.items()}
    if not stops:
        return {"runs": [], "km": 0, "baseline_km": 0}
    # stations larger than a load get whole-tanker runs first
    runs: list[list[tuple[str, tuple[float, float], float]]] = []
    rest = []
    for c, p, q in stops:
        while q > capacity_l:
            runs.append([(c, p, capacity_l)])
            q -= capacity_l
        rest.append((c, p, q))
    rest.sort(key=lambda x: math.atan2(x[1][0] - depot[0], x[1][1] - depot[1]))
    cur, load_l = [], 0.0
    for x in rest:
        if load_l + x[2] > capacity_l and cur:
            runs.append(cur)
            cur, load_l = [], 0.0
        cur.append(x)
        load_l += x[2]
    if cur:
        runs.append(cur)
    out, total = [], 0.0
    for r in runs:
        order, left, here = [], list(r), depot
        while left:
            nxt = min(left, key=lambda x: haversine_km(here[0], here[1], x[1][0], x[1][1]))
            order.append(nxt)
            left.remove(nxt)
            here = nxt[1]
        improved = True
        while improved and len(order) > 2:
            improved = False
            for i in range(len(order) - 1):
                for j in range(i + 1, len(order)):
                    cand = order[:i] + order[i:j + 1][::-1] + order[j + 1:]
                    if _tour_km([depot] + [c[1] for c in cand] + [depot]) < _tour_km([depot] + [c[1] for c in order] + [depot]) - 1e-6:
                        order, improved = cand, True
        km = _tour_km([depot] + [c[1] for c in order] + [depot])
        total += km
        out.append({"stops": [{"code": c, "name": names.get(c, c), "litres": round(q), "lat": p[0], "lon": p[1]} for c, p, q in order],
                    "litres": round(sum(c[2] for c in order)), "km": round(km, 1)})
    base = sum(2 * haversine_km(depot[0], depot[1], p[0], p[1]) * max(1, math.ceil(q / capacity_l)) for _, p, q in stops)
    return {"depot": {"code": depot_code, "lat": depot[0], "lon": depot[1]}, "runs": out, "km": round(total, 1), "baseline_km": round(base, 1),
            "saving_pct": round((1 - total / base) * 100, 1) if base else 0, "tankers_needed": len(out)}


def overview(org_id: str) -> dict[str, Any]:
    now = utcnow()
    with session_scope() as s:
        rows = s.execute(select(Trip).where(Trip.org_id == org_id, Trip.loaded_at >= now - timedelta(days=30))).scalars().all()
        n_tankers = s.scalar(select(func.count()).select_from(Tanker).where(Tanker.org_id == org_id)) or 0
    done = [t for t in rows if t.status in ("settled", "disputed")]
    loaded = sum(t.loaded_l for t in done)
    recv = sum(t.delivered_l or 0 for t in done)
    hours = [((aware(t.delivered_at) - aware(t.loaded_at)).total_seconds() / 3600) for t in done if t.delivered_at]
    auto = [t for t in done if (t.settlement or {}).get("auto")]
    by_code = defaultdict(int)
    for t in done:
        for f in t.flags or []:
            by_code[f["code"]] += 1
    return {"tankers": n_tankers, "in_transit": sum(1 for t in rows if t.status == "in_transit"), "trips_30d": len(rows),
            "disputed": sum(1 for t in rows if t.status == "disputed"), "auto_settled_pct": round(len(auto) / len(done) * 100, 1) if done else None,
            "loss_pct": round((loaded - recv) / loaded * 100, 3) if loaded else None,
            "shortfall_value_usd": round(sum((t.settlement or {}).get("shortfall_value_usd", 0) for t in done), 2),
            "median_trip_hours": round(sorted(hours)[len(hours) // 2], 1) if hours else None, "flags": sorted(by_code.items(), key=lambda x: -x[1])}
