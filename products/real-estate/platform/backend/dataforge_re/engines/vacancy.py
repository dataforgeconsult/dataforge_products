"""Vacancy intelligence from IoT utility / motion sensors.

For each unit, recent daily consumption is compared with the unit's own occupied baseline and with an absolute floor;
motion and door events add evidence.  The resulting vacancy probability is combined with the lease schedule:
* lease ended + vacant           -> re-list now (holding cost accrues daily)
* lease active + vacant signals  -> tenant may have left: check occupancy
* no lease + consumption         -> possible unauthorised occupation or a leak
* lease ending within 60 days    -> pre-market the unit
Readings arrive over HTTP (batch) or MQTT (topic dfre/<org>/<device_id>) when DFRE_MQTT_URL is set.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import select

from ..db import Reading, Sensor, Unit, aware, session_scope, to_dict, utcnow
from ..services import audit, emit, job_handler, meter

FLOOR = {"electricity_kwh": 1.2, "water_l": 25.0}     # daily usage below this is "nobody home" (fridge / standby only)


def ingest(org_id: str, readings: list[dict[str, Any]], actor: str = "iot") -> dict[str, Any]:
    ok = unknown = 0
    with session_scope() as s:
        sensors = {x.device_id: x for x in s.execute(select(Sensor).where(Sensor.org_id == org_id)).scalars()}
        for r in readings:
            sen = sensors.get(str(r.get("device_id")))
            if not sen:
                unknown += 1
                continue
            ts = r.get("ts")
            ts = datetime.fromisoformat(ts.replace("Z", "+00:00")) if isinstance(ts, str) else (ts or utcnow())
            s.add(Reading(org_id=org_id, sensor_id=sen.id, ts=aware(ts), value=float(r["value"])))
            sen.last_seen_at = aware(ts)
            ok += 1
        meter(s, org_id, "sensor_readings", ok)
    return {"accepted": ok, "unknown_devices": unknown}


def _daily(rows: list[tuple[datetime, float]]) -> dict[str, float]:
    d: dict[str, float] = defaultdict(float)
    for ts, v in rows:
        d[aware(ts).date().isoformat()] += v
    return d


def assess(org_id: str, actor: str = "system") -> dict[str, Any]:
    now = utcnow()
    since = now - timedelta(days=90)
    out = {"units": 0, "vacant": 0, "suspected_vacant": 0, "occupied": 0, "alerts": []}
    with session_scope() as s:
        units = s.execute(select(Unit).where(Unit.org_id == org_id)).scalars().all()
        sensors = s.execute(select(Sensor).where(Sensor.org_id == org_id)).scalars().all()
        by_unit: dict[str, list[Sensor]] = defaultdict(list)
        for x in sensors:
            by_unit[x.unit_id].append(x)
        for u in units:
            evid, weight = [], []
            for sen in by_unit.get(u.id, []):
                rows = s.execute(select(Reading.ts, Reading.value).where(Reading.sensor_id == sen.id, Reading.ts >= since)).all()
                if not rows:
                    continue
                daily = _daily(rows)
                days = sorted(daily)
                recent = [daily[d] for d in days if d >= (now - timedelta(days=14)).date().isoformat()]
                base = [daily[d] for d in days if d < (now - timedelta(days=14)).date().isoformat()]
                if not recent:
                    continue
                r_med = statistics.median(recent)
                if sen.kind in FLOOR:
                    b_med = statistics.median(base) if base else None
                    p = 0.0
                    if r_med <= FLOOR[sen.kind]:
                        p = 0.9
                    elif b_med and r_med < 0.3 * b_med:
                        p = 0.7
                    elif b_med and r_med < 0.6 * b_med:
                        p = 0.4
                    else:
                        p = 0.08
                    evid.append({"sensor": sen.kind, "recent_daily": round(r_med, 2), "baseline_daily": round(b_med, 2) if b_med else None, "p_vacant": p})
                    weight.append((p, 1.0))
                elif sen.kind in ("motion", "door"):
                    events = sum(recent)
                    p = 0.85 if events == 0 else (0.45 if events < 5 else 0.05)
                    evid.append({"sensor": sen.kind, "events_14d": int(events), "p_vacant": p})
                    weight.append((p, 1.3))
            if not weight:
                state, conf = "unknown", 0.0
            else:
                pv = sum(p * w for p, w in weight) / sum(w for _, w in weight)
                state = "vacant" if pv >= 0.75 else ("suspected_vacant" if pv >= 0.5 else "occupied")
                conf = round(pv if state != "occupied" else 1 - pv, 3)
            le = aware(u.lease_end)
            lease_active = bool(le and le > now and (not u.lease_start or aware(u.lease_start) <= now))
            rec, alert = "", None
            if state == "vacant" and not lease_active:
                days_vac = (now - le).days if le else None
                cost = round((u.asking_rent or 0) / 30 * (days_vac or 14))
                rec = f"Re-list now. Vacant{f' {days_vac} days since lease end' if days_vac else ''}; holding cost about NGN {cost:,} so far."
                alert = "relist"
            elif state in ("vacant", "suspected_vacant") and lease_active:
                rec = f"Lease runs to {le.date()} but the unit looks empty. Check occupancy and contact the tenant."
                alert = "check_occupancy"
            elif state == "occupied" and not lease_active and u.lease_end is not None:
                rec = "Consumption with no active lease: possible unauthorised occupation or a leak. Inspect."
                alert = "unauthorised_use"
            elif lease_active and le and (le - now).days <= 60:
                rec = f"Lease ends {le.date()}. Start pre-marketing to avoid a void period."
                alert = "premarket"
            elif state == "occupied":
                rec = "Occupied, consistent with the lease."
            if state != u.occupancy:
                u.occupancy_since = now
                emit("vacancy.state_changed", {"org_id": org_id, "unit": u.code, "state": state})
            u.occupancy, u.occupancy_confidence, u.recommendation = state, conf, rec
            out["units"] += 1
            if state in out:
                out[state] += 1
            if alert:
                out["alerts"].append({"unit": u.code, "property": u.property_name, "type": alert, "message": rec, "evidence": evid})
        audit(s, org_id, actor, "vacancy.assessed", "", {k: v for k, v in out.items() if k != "alerts"})
    return out


@job_handler("vacancy.assess")
def _job(org_id: str, params: dict[str, Any]) -> dict[str, Any]:
    r = assess(org_id, params.get("actor", "scheduler"))
    r["alerts"] = len(r["alerts"])
    return r


def overview(org_id: str) -> dict[str, Any]:
    now = utcnow()
    with session_scope() as s:
        units = s.execute(select(Unit).where(Unit.org_id == org_id).order_by(Unit.property_name, Unit.code)).scalars().all()
        rows = []
        for u in units:
            d = to_dict(u)
            d["sensors"] = [to_dict(x) for x in s.execute(select(Sensor).where(Sensor.unit_id == u.id)).scalars()]
            le = aware(u.lease_end)
            d["lease_active"] = bool(le and le > now)
            vac_days = (now - aware(u.occupancy_since)).days if u.occupancy in ("vacant", "suspected_vacant") and u.occupancy_since else 0
            d["holding_cost_to_date"] = round((u.asking_rent or 0) / 30 * vac_days) if u.occupancy == "vacant" else 0
            rows.append(d)
    vacant = [r for r in rows if r["occupancy"] == "vacant"]
    return {"units": rows, "total": len(rows), "vacant": len(vacant), "suspected": sum(1 for r in rows if r["occupancy"] == "suspected_vacant"),
            "occupancy_rate": round(1 - len(vacant) / len(rows), 4) if rows else None,
            "monthly_rent_at_risk": round(sum(r["asking_rent"] or 0 for r in vacant))}


def unit_series(org_id: str, unit_id: str, days: int = 60) -> dict[str, Any]:
    with session_scope() as s:
        u = s.get(Unit, unit_id)
        if not u or u.org_id != org_id:
            raise KeyError(unit_id)
        out = {}
        for sen in s.execute(select(Sensor).where(Sensor.unit_id == unit_id)).scalars():
            rows = s.execute(select(Reading.ts, Reading.value).where(Reading.sensor_id == sen.id, Reading.ts >= utcnow() - timedelta(days=days))).all()
            d = _daily(rows)
            out[sen.kind] = [{"date": k, "value": round(v, 2)} for k, v in sorted(d.items())]
        return {"unit": to_dict(u), "series": out}


def start_mqtt():
    """Subscribe to dfre/<org_id>/<device_id> when DFRE_MQTT_URL is set and paho-mqtt is installed."""
    from urllib.parse import urlparse

    from ..settings import get_settings

    url = get_settings().mqtt_url
    if not url:
        return None
    try:
        import paho.mqtt.client as mqtt  # type: ignore
    except ImportError:
        import logging

        logging.getLogger(__name__).warning("DFRE_MQTT_URL set but paho-mqtt is not installed; HTTP ingest only")
        return None
    import json

    u = urlparse(url)
    cli = mqtt.Client()
    if u.username:
        cli.username_pw_set(u.username, u.password)

    def on_msg(_c, _u, msg):
        try:
            _, org_id, device = msg.topic.split("/", 2)
            body = json.loads(msg.payload)
            ingest(org_id, [{"device_id": device, "value": body["value"], "ts": body.get("ts")}])
        except Exception:
            pass

    cli.on_message = on_msg
    cli.connect(u.hostname, u.port or 1883)
    cli.subscribe("dfre/+/+")
    cli.loop_start()
    return cli
