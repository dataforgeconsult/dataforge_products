"""Realistic sample data for a demo workspace: an integrated operator in the Niger Delta with a fuel marketing arm and a
distribution utility partner. Seeded only for the modules the workspace has, with planted problems so each check has something
real to find:
  optimus    150 days of hourly sensor data for 14 machines; past failures preceded by drift; two machines drifting now
  reservoir  30 months of daily production for 18 wells, three LAS logs, a seismic attribute grid that relates to well quality
  flare      five months of metered flaring and night-time satellite detections; one stack under-reporting for nine days,
             an unregistered flare 3 km from the nearest stack, a gas-to-power project earning credits
  sentinel   a 120 km crude line with minute data: a leak opening between two stations 95 minutes ago, hot-tapping at night,
             two inline inspection runs with a corrosion hot spot
  fuelchain  30 days of tanker trips with GPS: three diversions with valve openings and short deliveries, a tracker gap
  revenue    600 meters on 24 transformers, 90 days of reads; about 40 bypasses, tampering and a few honest tariff changes
All names, numbers and places of business are invented.
"""
from __future__ import annotations

import math
import random
from datetime import timedelta
from typing import Any

import numpy as np
from sqlalchemy import insert, select

from .db import (Agent, Asset, AssetEvent, Bill, CarbonCredit, CarbonProject, DasEvent, Facility, FlareDaily, FlareStack, FlowReading, FuelStation,
                 IliReading, Inspection, Meter, MeterDay, PipeEvent, Pipeline, PipeStation, ProductionDaily, Reading, SatDetection, SeismicCell, Tanker,
                 TamperEvent, Transformer, TransformerDay, Trip, Well, new_id, session_scope, utcnow)

FACILITIES = {
    "OBD": ("Obodo Field", "field", 5.318, 6.472, 2500, 8500), "EKW": ("Ekewe Field", "field", 4.862, 6.918, 2500, 22000),
    "BNT": ("Bonny River Terminal", "terminal", 4.432, 7.161, 1500, None), "APP": ("Apapa Depot", "depot", 6.4480, 3.3640, 450, None),
    "IBD": ("Ibadan Depot", "depot", 7.3540, 3.8710, 400, None), "IKN": ("Ikeja North Network", "network", 6.6050, 3.3490, 6000, None),
}
NEEDS = {"optimus": ["OBD"], "reservoir": ["OBD"], "flare": ["OBD", "EKW"], "sentinel": ["BNT"], "fuelchain": ["APP", "IBD"], "revenue": ["IKN"]}


def _rng(org_id: str, k: str) -> random.Random:
    return random.Random(f"{org_id}:{k}")


def _bulk(s, model, rows: list[dict[str, Any]]):
    for i in range(0, len(rows), 5000):
        chunk = [{"id": new_id(), **x} for x in rows[i:i + 5000]]
        s.execute(insert(model), chunk)


def _facilities(s, org_id: str, modules: list[str]) -> dict[str, Facility]:
    want = sorted({c for m in modules for c in NEEDS.get(m, [])})
    out = {}
    for code in want:
        name, kind, lat, lon, rad, cls = FACILITIES[code]
        f = s.execute(select(Facility).where(Facility.org_id == org_id, Facility.code == code)).scalar_one_or_none()
        if f is None:
            f = Facility(org_id=org_id, code=code, name=name, kind=kind, lat=lat, lon=lon, radius_m=rad, oil_bpd_class=cls)
            s.add(f)
        out[code] = f
    s.flush()
    return out


# ================================================================== Optimus
ASSETS = [("P-101A", "Crude transfer pump A", "pump", 1), ("P-101B", "Crude transfer pump B", "pump", 1), ("P-104A", "Produced water pump A", "pump", 2),
          ("P-104B", "Produced water pump B", "pump", 2), ("K-201", "Gas compressor train 1", "compressor", 1), ("K-202", "Gas compressor train 2", "compressor", 1),
          ("GT-301", "Power turbine", "turbine", 1), ("G-302", "Standby diesel generator", "generator", 3), ("ESP-OB04", "ESP, well OB-04", "esp", 2),
          ("ESP-OB07", "ESP, well OB-07", "esp", 2), ("ESP-OB11", "ESP, well OB-11", "esp", 2), ("ESP-OB15", "ESP, well OB-15", "esp", 3),
          ("P-120", "Injection booster pump", "pump", 2), ("K-210", "Instrument air compressor", "compressor", 3)]
SENSORS = {"pump": {"vibration_mm_s": (2.4, 0.25, 7.1, 11.0), "temperature_c": (62, 1.5, 85, 95), "pressure_bar": (18, 0.4, None, None)},
           "compressor": {"vibration_mm_s": (3.1, 0.3, 7.1, 11.0), "temperature_c": (88, 2.0, 115, 125), "pressure_bar": (42, 0.8, None, None)},
           "turbine": {"vibration_mm_s": (2.0, 0.2, 6.0, 9.5), "temperature_c": (480, 5, 545, 565)},
           "generator": {"temperature_c": (70, 2, 98, 110), "current_a": (410, 12, 560, 620)},
           "esp": {"current_a": (38, 1.0, 52, 58), "temperature_c": (96, 1.5, 125, 135), "pressure_bar": (110, 2.0, None, None)}}
PARTS = {"pump": ["Mechanical seal kit", "Bearing set (DE/NDE)", "Coupling insert"], "compressor": ["Valve plate set", "Bearing set", "Lube oil filter"],
         "turbine": ["Bearing set", "Combustor inspection kit"], "generator": ["AVR module", "Bearing set"], "esp": ["Motor protector", "Pump stage set"]}
MODES = {"pump": "bearing wear", "compressor": "valve failure", "turbine": "bearing wear", "generator": "winding overheating", "esp": "motor overheating"}


def seed_optimus(s, org_id: str, fac: Facility, now) -> dict[str, Any]:
    if s.execute(select(Asset.id).where(Asset.org_id == org_id)).first():
        return {"skipped": True}
    r = _rng(org_id, "opt")
    rows, events, n_fail = [], [], 0
    start = now - timedelta(days=150)
    hours = 150 * 24
    for tag, name, kind, crit in ASSETS:
        sens = SENSORS[kind]
        a = Asset(org_id=org_id, facility_id=fac.id, tag=tag, name=name, kind=kind, criticality=crit,
                  limits={k: {"alarm": v[2], "trip": v[3]} for k, v in sens.items() if v[2] is not None},
                  parts=[{"part": p, "qty": 1, "lead_days": r.choice([3, 7, 14, 21])} for p in PARTS[kind]])
        s.add(a)
        s.flush()
        # failure history: degradation over 6-12 days, then failure and repair
        fails = []
        t = r.randint(10, 40) * 24
        while t < hours - 24 * 35:
            if r.random() < (0.55 if crit <= 2 else 0.25):
                fails.append(t)
            t += r.randint(25, 55) * 24
        drift_now = {"P-104B": ("vibration_mm_s", 9), "K-201": ("temperature_c", 11)}.get(tag)
        lead = {f: r.randint(6, 12) * 24 for f in fails}
        for sensor, (mu, sd, alarm, trip) in sens.items():
            primary = sensor == ("vibration_mm_s" if "vibration_mm_s" in sens else ("current_a" if kind == "esp" else "temperature_c"))
            for h in range(0, hours, 1 if primary or sensor == "temperature_c" else 2):
                v = mu + r.gauss(0, sd) + sd * 0.8 * math.sin(2 * math.pi * (h % 24) / 24)
                for f in fails:
                    if f - lead[f] <= h < f and primary and trip:
                        v += (trip - mu) * ((h - (f - lead[f])) / lead[f]) ** 1.6 * 0.95
                if drift_now and sensor == drift_now[0] and h >= hours - drift_now[1] * 24 and trip:
                    v += (trip - mu) * ((h - (hours - drift_now[1] * 24)) / (drift_now[1] * 24 + 96)) ** 1.4 * 0.85
                if tag == "GT-301" and sensor == "temperature_c":
                    v += 22                                     # runs hot but steady: no trend, should not alarm
                rows.append({"org_id": org_id, "asset_id": a.id, "sensor": sensor, "ts": start + timedelta(hours=h), "value": round(v, 3)})
        for f in fails:
            n_fail += 1
            events.append({"org_id": org_id, "asset_id": a.id, "kind": "failure", "at": start + timedelta(hours=f), "mode": MODES[kind], "note": "Tripped; repaired and returned to service"})
            events.append({"org_id": org_id, "asset_id": a.id, "kind": "maintenance", "at": start + timedelta(hours=f + 20), "mode": MODES[kind], "note": "Corrective repair"})
    _bulk(s, Reading, rows)
    _bulk(s, AssetEvent, events)
    return {"assets": len(ASSETS), "readings": len(rows), "failures": n_fail}


# ================================================================== wells + production (Optimus and Reservoir)
def seed_wells(s, org_id: str, fac: Facility, now) -> dict[str, Any]:
    if s.execute(select(Well.id).where(Well.org_id == org_id)).first():
        return {"skipped": True}
    r = _rng(org_id, "wells")
    nr = np.random.default_rng(_rng(org_id, "np").randrange(2 ** 32))
    # seismic attribute: a north-east trending sand body plus noise
    cells = []
    for i in range(30):
        for j in range(20):
            x, y = i * 0.4, j * 0.4
            amp = 0.9 * math.exp(-((x - 7.5 - 0.35 * y) ** 2) / 6.0) + 0.35 * math.exp(-((x - 2.5) ** 2 + (y - 6.0) ** 2) / 2.5) + nr.normal(0, 0.05)
            cells.append({"org_id": org_id, "field_id": fac.id, "x_km": round(x, 2), "y_km": round(y, 2), "amplitude": round(float(amp), 4)})
    _bulk(s, SeismicCell, cells)

    def amp_at(x, y):
        return 0.9 * math.exp(-((x - 7.5 - 0.35 * y) ** 2) / 6.0) + 0.35 * math.exp(-((x - 2.5) ** 2 + (y - 6.0) ** 2) / 2.5)

    wells, prod = [], []
    days = 900
    for k in range(18):
        x, y = r.uniform(0.6, 11.0), r.uniform(0.4, 7.4)
        name = f"OB-{k + 1:02d}"
        q0 = 380 + 2600 * amp_at(x, y) + r.gauss(0, 120)
        q0 = max(180.0, q0)
        di, b = r.uniform(0.035, 0.07), r.uniform(0.3, 0.9)
        on = r.randint(0, 120)                        # staggered start
        w = Well(org_id=org_id, facility_id=fac.id, name=name, kind="oil", x_km=round(x, 2), y_km=round(y, 2),
                 lat=fac.lat + (y - 4) / 111, lon=fac.lon + (x - 6) / 111, status="producing")
        s.add(w)
        s.flush()
        wells.append(w)
        wc0 = r.uniform(0.08, 0.3)
        for d in range(on, days):
            t_m = (d - on) / 30.4
            pot = q0 / (1 + b * di * t_m) ** (1 / b)
            hrs, cause = 24.0, ""
            if r.random() < 0.04:
                hrs, cause = r.choice([(6.0, "ESP trip"), (12.0, "facility upset"), (0.0, "flowline repair"), (18.0, "power outage")])
            wc = wc0 + 0.0002 * (d - on)
            pot = pot * (1 - (wc - wc0))                     # the well test already reflects the normal rise in water cut
            actual = pot * hrs / 24 * r.uniform(0.95, 1.02)
            if name == "OB-07" and d > days - 60:               # chronic ESP trips
                if r.random() < 0.35:
                    hrs, cause = r.choice([4.0, 8.0, 12.0]), "ESP trip"
                    actual = pot * hrs / 24
            if name == "OB-11" and d > days - 45:               # water breakthrough
                wc += 0.25 * min(1, (d - (days - 45)) / 30)
                actual *= 0.8
            if name == "OB-15" and d > days - 50:               # good uptime, under potential (choke / lift)
                actual = pot * 0.74 * r.uniform(0.97, 1.02)
            oil = max(0.0, actual)
            day = (now - timedelta(days=days - d)).date().isoformat()
            prod.append({"org_id": org_id, "well_id": w.id, "day": day, "oil_bbl": round(oil, 1), "gas_mscf": round(oil * 0.9, 1),
                         "water_bbl": round(oil * wc / max(0.05, 1 - wc), 1), "hours_on": hrs, "potential_bbl": round(pot, 1), "downtime_cause": cause})
    _bulk(s, ProductionDaily, prod)
    return {"wells": len(wells), "production_days": len(prod), "seismic_cells": len(cells)}


def las_text(name: str, rng: random.Random, good: bool) -> str:
    lines = ["~VERSION INFORMATION", " VERS.   2.0 : CWLS LOG ASCII STANDARD - VERSION 2.0", " WRAP.   NO  : ONE LINE PER DEPTH STEP",
             "~WELL INFORMATION", " STRT.M  2400.0 : START DEPTH", " STOP.M  2520.0 : STOP DEPTH", " STEP.M  0.5 : STEP", " NULL.   -999.25 : NULL VALUE",
             f" WELL.   {name} : WELL", " FLD .   OBODO : FIELD", " COMP.   DELTA BASIN ENERGY (DEMO) : COMPANY",
             "~CURVE INFORMATION", " DEPT.M     : Measured depth", " GR  .GAPI  : Gamma ray", " RHOB.G/C3  : Bulk density", " RT  .OHMM  : Deep resistivity",
             "~A  DEPT GR RHOB RT"]
    d = 2400.0
    while d <= 2520.0:
        sand = (2440 <= d <= 2462) or (good and 2480 <= d <= 2496)
        gr = rng.gauss(38, 6) if sand else rng.gauss(105, 10)
        rhob = rng.gauss(2.24, 0.03) if sand else rng.gauss(2.52, 0.03)
        rt = rng.gauss(28 if good else 9, 3) if sand else rng.gauss(2.2, 0.4)
        if rng.random() < 0.01:
            rt = -999.25
        lines.append(f" {d:.1f} {gr:.2f} {rhob:.3f} {max(rt, 0.3) if rt != -999.25 else rt:.3f}")
        d += 0.5
    return "\n".join(lines) + "\n"


# ================================================================== Flare
def seed_flare(s, org_id: str, facs: dict[str, Facility], now) -> dict[str, Any]:
    if s.execute(select(FlareStack.id).where(FlareStack.org_id == org_id)).first():
        return {"skipped": True}
    r = _rng(org_id, "flare")
    stacks = []
    for code, f, dy in (("OBD-FS1", facs["OBD"], -0.008), ("OBD-FS2", facs["OBD"], 0.008), ("EKW-FS1", facs["EKW"], -0.008), ("EKW-FS2", facs["EKW"], 0.008)):
        st = FlareStack(org_id=org_id, facility_id=f.id, code=code, lat=f.lat + dy, lon=f.lon + r.uniform(-0.003, 0.003))      # ~1.8 km apart
        s.add(st)
        stacks.append(st)
    s.flush()
    days = 150
    project_start = now - timedelta(days=120)
    base = {"OBD-FS1": 2900, "OBD-FS2": 2100, "EKW-FS1": 2400, "EKW-FS2": 1800}
    oil = {"OBD": 8300, "EKW": 21000}
    daily, sats = [], []
    for d in range(days):
        day_dt = now - timedelta(days=days - d)
        day = day_dt.date().isoformat()
        for st in stacks:
            fcode = st.code[:3]
            true = base[st.code] * r.uniform(0.85, 1.15)
            if fcode == "EKW" and day_dt >= project_start:
                true *= 0.38                                         # gas-to-power project takes most of the gas
            metered = true
            if st.code == "OBD-FS2" and 12 <= (now - day_dt).days < 21:
                metered = true * 0.38                                # meter under-reading / under-reporting
            n_stacks = 2
            daily.append({"org_id": org_id, "stack_id": st.id, "day": day, "flared_mscf": round(metered, 1),
                          "gas_produced_mscf": round(oil[fcode] / n_stacks * 1.15 + r.uniform(-50, 50), 1),
                          "oil_bbl": round(oil[fcode] / n_stacks * r.uniform(0.95, 1.05), 1)})
            if r.random() < 0.8:                                     # cloud cover hides some nights
                sats.append({"org_id": org_id, "day": day, "lat": st.lat + r.gauss(0, 0.002), "lon": st.lon + r.gauss(0, 0.002),
                             "radiant_heat_mw": round(true / 95 * r.uniform(0.85, 1.15), 2), "source": "VIIRS"})
        if (now - day_dt).days < 20 and (now - day_dt).days % 3 == 0:  # an unregistered flare ~3 km from Obodo
            sats.append({"org_id": org_id, "day": day, "lat": facs["OBD"].lat + 0.024, "lon": facs["OBD"].lon - 0.012,
                         "radiant_heat_mw": round(r.uniform(4, 7), 2), "source": "VIIRS"})
    _bulk(s, FlareDaily, daily)
    _bulk(s, SatDetection, sats)
    p = CarbonProject(org_id=org_id, name="Ekewe associated gas-to-power", facility_id=facs["EKW"].id, methodology="Recovery and utilisation of flared gas (registry-approved methodology to confirm)",
                      registry_name="Verra VCS (planned)", baseline_mscf_day=4200, start_day=project_start.date().isoformat(), status="operating")
    s.add(p)
    return {"stacks": len(stacks), "flare_days": len(daily), "satellite": len(sats)}


# ================================================================== Sentinel
def seed_sentinel(s, org_id: str, term: Facility, now) -> dict[str, Any]:
    if s.execute(select(Pipeline.id).where(Pipeline.org_id == org_id)).first():
        return {"skipped": True}
    from .engines.common import path_km
    from .engines.sentinel import point_at_km

    r = _rng(org_id, "pipe")
    route = [[5.318, 6.472], [5.205, 6.610], [5.060, 6.745], [4.905, 6.870], [4.720, 6.985], [4.560, 7.090], [4.432, 7.161]]
    L = path_km(route)
    p = Pipeline(org_id=org_id, code="TDL-1", name="Trans-Delta crude line", product="crude", diameter_in=24, length_km=round(L, 2), route=route,
                 mop_bar=72, nominal_wall_mm=12.7, min_wall_mm=7.0)
    s.add(p)
    s.flush()
    kms = [0.0, round(L * 0.32, 1), round(L * 0.66, 1), round(L, 1)]
    stations = []
    for i, km in enumerate(kms):
        lat, lon = point_at_km(route, km)
        st = PipeStation(org_id=org_id, pipeline_id=p.id, code=f"TDL-{['OBD', 'MP1', 'MP2', 'BNT'][i]}", km=km, lat=lat, lon=lon)
        s.add(st)
        stations.append(st)
    s.flush()
    # minute data for the last 12 hours; leak between MP1 and MP2 at 47% of the segment, opening 95 minutes ago
    leak_km = kms[1] + (kms[2] - kms[1]) * 0.47
    t0 = now - timedelta(hours=12)
    q_nom, rows = 2400.0, []
    p_nom = [68.0, 51.0, 33.5, 16.0]
    leak_at = now - timedelta(minutes=95)
    for m in range(12 * 60):
        t = t0 + timedelta(minutes=m)
        leak = 0.0
        if t >= leak_at:
            leak = min(1.0, (t - leak_at).total_seconds() / 300) * 0.034 * q_nom    # ~3.4% of throughput
        wave = 12 * math.sin(m / 37)
        for i, st in enumerate(stations):
            q = q_nom + wave + r.gauss(0, 4)
            pr = p_nom[i] + r.gauss(0, 0.05)
            if leak:
                if i <= 1:
                    q += leak * (0.3 if i == 1 else 0.2)
                else:
                    q -= leak * 0.7
                d_up = leak_km - kms[1]
                d_dn = kms[2] - leak_km
                frac_up = d_dn / (d_up + d_dn)      # nearer station loses more pressure
                drop = leak / q_nom * 35
                if i == 1:
                    pr -= drop * frac_up
                elif i == 2:
                    pr -= drop * (1 - frac_up)
                elif i == 0:
                    pr -= drop * 0.25
                else:
                    pr -= drop * 0.2
            rows.append({"org_id": org_id, "station_id": st.id, "ts": t, "pressure_bar": round(pr, 3), "flow_m3h": round(q, 2)})
    _bulk(s, FlowReading, rows)
    # DAS: background, vehicles at a road crossing, night-time hot-tapping at km 22.4, digging near km 71
    das = []
    for _ in range(260):
        das.append({"org_id": org_id, "pipeline_id": p.id, "km": round(r.uniform(0, L), 2), "ts": now - timedelta(minutes=r.randint(10, 3 * 1440)),
                    "duration_s": round(10 ** r.gauss(0.5, 0.4), 1), "energy_db": round(r.gauss(8, 4), 1), "dominant_hz": round(10 ** r.gauss(1.8, 0.5), 1)})
    for _ in range(40):
        das.append({"org_id": org_id, "pipeline_id": p.id, "km": round(12.1 + r.gauss(0, 0.05), 2), "ts": now - timedelta(minutes=r.randint(10, 3 * 1440)),
                    "duration_s": round(10 ** r.gauss(1.4, 0.2), 1), "energy_db": round(r.gauss(28, 3), 1), "dominant_hz": round(10 ** r.gauss(1.4, 0.2), 1)})
    tap0 = (now - timedelta(days=1)).replace(hour=1, minute=40)
    for k in range(4):
        das.append({"org_id": org_id, "pipeline_id": p.id, "km": round(22.4 + r.gauss(0, 0.03), 2), "ts": tap0 + timedelta(minutes=12 * k),
                    "duration_s": round(10 ** r.gauss(0.9, 0.1), 1), "energy_db": round(r.gauss(35, 2), 1), "dominant_hz": round(10 ** r.gauss(2.95, 0.08), 1)})
    dig0 = now - timedelta(hours=7)
    for k in range(3):
        das.append({"org_id": org_id, "pipeline_id": p.id, "km": round(71.2 + r.gauss(0, 0.04), 2), "ts": dig0 + timedelta(minutes=25 * k),
                    "duration_s": round(10 ** r.gauss(2.2, 0.1), 1), "energy_db": round(r.gauss(41, 2), 1), "dominant_hz": round(10 ** r.gauss(2.08, 0.08), 1)})
    from .engines.sentinel import classify

    for d in das:
        d["cls"], d["confidence"] = classify(d["duration_s"], d["energy_db"], d["dominant_hz"])
    _bulk(s, DasEvent, das)
    # ILI: two runs four years apart
    ili = []
    for run, years in (("2021-03-15", 0.0), ("2025-03-10", 3.99)):
        for b in range(int(L * 10)):
            km = b / 10
            rate = 0.02
            if 55.3 <= km <= 55.7:
                rate = 0.62
            elif 83.0 <= km <= 83.2:
                rate = 0.5
            w0 = 12.7 - r.uniform(0.2, 0.6) - (1.2 if 55.3 <= km <= 55.7 else 0) - (0.9 if 83.0 <= km <= 83.2 else 0)
            ili.append({"org_id": org_id, "pipeline_id": p.id, "run_date": run, "km": km, "wall_mm": round(w0 - rate * years + r.gauss(0, 0.03), 3)})
    _bulk(s, IliReading, ili)
    # history: resolved incidents for context
    for days_ago, kind, km, mins, status in ((48, "leak", 18.6, 4.0, "resolved"), (112, "leak", 77.9, 6.0, "resolved"), (21, "interference", 40.2, None, "confirmed"),
                                             (9, "interference", 12.1, None, "false_alarm")):
        lat, lon = point_at_km(route, km)
        st = now - timedelta(days=days_ago)
        s.add(PipeEvent(org_id=org_id, pipeline_id=p.id, kind=kind, km=km, lat=lat, lon=lon, started_at=st, detected_at=st + timedelta(minutes=mins or 15),
                        confidence=0.8, severity=70, status=status, resolved_at=st + timedelta(hours=9),
                        title=f"{'Leak' if kind == 'leak' else 'Third-party activity'} on TDL-1 at km {km}",
                        detail={"detection_minutes": mins} if mins else {"events": 3}, note="Closed after site visit"))
    return {"pipelines": 1, "flow_readings": len(rows), "das_events": len(das), "ili_readings": len(ili)}


# ================================================================== Fuel-Chain
STATIONS = [("ST-IKJ", "Allen Avenue", "Ikeja", 6.6018, 3.3515), ("ST-MRY", "Maryland", "Lagos", 6.5710, 3.3670), ("ST-LKI", "Lekki Phase 1", "Lagos", 6.4474, 3.4720),
            ("ST-AJH", "Ajah", "Lagos", 6.4690, 3.5850), ("ST-IKD", "Ikorodu Road", "Ikorodu", 6.6194, 3.5105), ("ST-AGG", "Agege Motor Road", "Agege", 6.6180, 3.3209),
            ("ST-FST", "Festac", "Lagos", 6.4660, 3.2830), ("ST-OJO", "Ojo", "Lagos", 6.4580, 3.1850), ("ST-ABK", "Abeokuta Panseke", "Abeokuta", 7.1475, 3.3619),
            ("ST-SGM", "Sagamu Interchange", "Sagamu", 6.8485, 3.6463), ("ST-OTA", "Ota Idiroko Road", "Ota", 6.6804, 3.2356), ("ST-BDJ", "Bodija", "Ibadan", 7.4352, 3.9133),
            ("ST-RNG", "Ring Road", "Ibadan", 7.3680, 3.8600), ("ST-OYO", "Oyo Town", "Oyo", 7.8526, 3.9310), ("ST-OGB", "Ogbomoso", "Ogbomoso", 8.1335, 4.2407),
            ("ST-IWO", "Iwo Road", "Ibadan", 7.4050, 3.9330), ("ST-IJB", "Ijebu-Ode", "Ijebu-Ode", 6.8190, 3.9170), ("ST-OSG", "Osogbo", "Osogbo", 7.7710, 4.5560)]
CARRIERS = ["Rivbank Haulage", "Gold Axle Logistics", "Delta Tankers Ltd"]


def seed_fuel(s, org_id: str, facs: dict[str, Facility], now) -> dict[str, Any]:
    if s.execute(select(Tanker.id).where(Tanker.org_id == org_id)).first():
        return {"skipped": True}
    r = _rng(org_id, "fuel")
    for code, name, city, lat, lon in STATIONS:
        s.add(FuelStation(org_id=org_id, code=code, name=f"{name} station", city=city, lat=lat, lon=lon, radius_m=250))
    for k in range(12):
        s.add(Tanker(org_id=org_id, code=f"TK-{k + 1:02d}", plate=f"LSR {r.randint(100, 999)} {r.choice(['XA', 'KJA', 'EPE', 'AAA'])}",
                     carrier=CARRIERS[k % 3], capacity_l=33000 if k % 4 else 45000))
    s.flush()
    return {"stations": len(STATIONS), "tankers": 12}


def fuel_trips(org_id: str, now) -> dict[str, Any]:
    """Trips go through the real load / deliver path so the ledger and checks are exactly what production would produce."""
    from .engines import fuelchain
    from .engines.common import haversine_km

    r = _rng(org_id, "trips")
    with session_scope() as s:
        if s.execute(select(Trip.id).where(Trip.org_id == org_id)).first():
            return {"skipped": True}
        tankers = [(t.code, t.capacity_l) for t in s.execute(select(Tanker).where(Tanker.org_id == org_id).order_by(Tanker.code)).scalars()]
        st = {x.code: (x.lat, x.lon) for x in s.execute(select(FuelStation).where(FuelStation.org_id == org_id)).scalars()}
        dep = {f.code: (f.lat, f.lon) for f in s.execute(select(Facility).where(Facility.org_id == org_id, Facility.kind == "depot")).scalars()}
    plant = {9: "divert", 23: "divert", 41: "divert", 30: "gap", 55: "minor"}
    n = 0
    trip_no = 0
    for day in range(30, 0, -1):
        for tcode, cap in tankers:
            live = day == 1 and tcode in ("TK-03", "TK-08")       # two still on the road
            if r.random() < 0.6 and not live:
                continue
            trip_no += 1
            scode = r.choice(list(st))
            dcode = "IBD" if st[scode][0] > 7.2 else "APP"
            t0 = (now - timedelta(days=day)).replace(hour=r.randint(5, 11), minute=r.randint(0, 59), second=0, microsecond=0)
            litres = cap * r.uniform(0.97, 1.0)
            trip = fuelchain.load(org_id, tcode, dcode, scode, r.choice(["PMS", "PMS", "PMS", "AGO"]), round(litres), "seed", loaded_at=t0)
            route = trip["planned_route"]
            kind = plant.get(trip_no)
            pings = []
            t = t0 + timedelta(minutes=20)
            for (a, b) in zip(route, route[1:]):
                seg = haversine_km(a[0], a[1], b[0], b[1])
                steps = max(1, int(seg / 4))
                for k in range(steps):
                    f = k / steps
                    lat, lon = a[0] + (b[0] - a[0]) * f + r.gauss(0, 0.0015), a[1] + (b[1] - a[1]) * f + r.gauss(0, 0.0015)
                    pings.append({"tanker": tcode, "ts": t.isoformat(), "lat": lat, "lon": lon, "speed_kmh": r.uniform(35, 62), "valve_open": False})
                    t += timedelta(minutes=5)
            if kind == "divert":
                mid = route[len(route) // 2]
                dl, dn = route[-1][0] - route[0][0], route[-1][1] - route[0][1]
                norm = math.hypot(dl, dn) or 1.0
                off = (mid[0] - dn / norm * 0.06, mid[1] + dl / norm * 0.06)   # ~6.5 km to the side of the corridor
                insert_at = len(pings) // 2
                stop = []
                base_t = t0 + timedelta(minutes=20 + 5 * insert_at)
                for k in range(10):
                    stop.append({"tanker": tcode, "ts": (base_t + timedelta(minutes=5 * k)).isoformat(), "lat": off[0] + r.gauss(0, 0.0002), "lon": off[1] + r.gauss(0, 0.0002),
                                 "speed_kmh": r.uniform(0, 1.5), "valve_open": 3 <= k <= 6})
                for p in pings[insert_at:]:
                    from datetime import datetime

                    p["ts"] = (datetime.fromisoformat(p["ts"]) + timedelta(minutes=50)).isoformat()
                pings = pings[:insert_at] + stop + pings[insert_at:]
                t += timedelta(minutes=50)
            if kind == "gap" and len(pings) > 6:
                from datetime import datetime

                cut = len(pings) // 2
                for p in pings[cut:]:
                    p["ts"] = (datetime.fromisoformat(p["ts"]) + timedelta(minutes=55)).isoformat()
                pings = pings[:cut] + pings[cut + 2:]
                t += timedelta(minutes=55)
            end = st[scode]
            for k in range(6):                                          # discharge at the station
                pings.append({"tanker": tcode, "ts": (t + timedelta(minutes=5 * k)).isoformat(), "lat": end[0] + r.gauss(0, 0.0003), "lon": end[1] + r.gauss(0, 0.0003),
                              "speed_kmh": 0, "valve_open": k >= 1})
            fuelchain.ingest_pings(org_id, pings)
            if live:
                n += 1
                continue                                                # still on the road
            if kind == "divert":
                recv = trip["loaded_l"] * r.uniform(0.91, 0.95)
            elif kind == "minor":
                recv = trip["loaded_l"] * 0.9975
            else:
                recv = trip["loaded_l"] * (1 - abs(r.gauss(0.0012, 0.001)))
            fuelchain.deliver(org_id, trip["code"], round(recv), "seed", delivered_at=t + timedelta(minutes=30))
            n += 1
    return {"trips": n}


# ================================================================== Revenue-Shield
ZONES = ["Ikeja GRA", "Opebi", "Alausa", "Ogba", "Agidingbi", "Oregun"]
NAMES = ["Adewale", "Chinonso", "Fatimah", "Olumide", "Ngozi", "Ibrahim", "Kehinde", "Chidinma", "Babatunde", "Halima", "Emeka", "Yetunde", "Sadiq", "Ifunanya",
         "Oluwaseun", "Zainab", "Tochukwu", "Bolanle", "Musa", "Adaeze", "Rotimi", "Hauwa", "Obinna", "Funke"]
SUR = ["Okafor", "Adeyemi", "Bello", "Eze", "Ogunleye", "Nwachukwu", "Abubakar", "Afolabi", "Okonkwo", "Lawal", "Balogun", "Ibe", "Akande", "Umar"]
BIZ = ["Pharmacy", "Cold Room", "Bakery", "Hotel", "Supermarket", "Cyber Cafe", "Welding Works", "Water Factory", "Barbing Salon", "Restaurant"]


def seed_revenue(s, org_id: str, net: Facility, now) -> dict[str, Any]:
    if s.execute(select(Meter.id).where(Meter.org_id == org_id)).first():
        return {"skipped": True}
    r = _rng(org_id, "rev")
    txs = []
    for k in range(24):
        z = ZONES[k % len(ZONES)]
        t = Transformer(org_id=org_id, code=f"IKN-T{k + 1:02d}", zone=z, feeder=f"11kV {z.split()[0]} F{1 + k % 3}", capacity_kva=r.choice([300, 500, 500, 750]),
                        lat=net.lat + r.uniform(-0.03, 0.03), lon=net.lon + r.uniform(-0.03, 0.03))
        s.add(t)
        txs.append(t)
    s.flush()
    meters, plans = [], {}
    days = 90
    for k in range(600):
        t = txs[k % 24]
        biz = r.random() < 0.22
        band = r.choices(["A", "B", "C"], [0.45, 0.35, 0.2])[0]
        tariff = f"{band}-{'C' if biz else 'R'}"
        name = f"{r.choice(NAMES)} {r.choice(SUR)}" + (f" {r.choice(BIZ)}" if biz else "")
        m = Meter(org_id=org_id, meter_no=f"0142{r.randint(10000000, 99999999)}", customer=name, tariff=tariff, zone=t.zone, transformer_id=t.id,
                  lat=t.lat + r.gauss(0, 0.002), lon=t.lon + r.gauss(0, 0.002), payment="prepaid" if r.random() < 0.55 else "postpaid")
        s.add(m)
        meters.append(m)
        base = r.uniform(40, 160) if biz else r.uniform(6, 22)
        kind = "ok"
        roll = r.random()
        if roll < 0.045:
            kind = "bypass"          # partial bypass: neutral mismatch, use falls
        elif roll < 0.065:
            kind = "zero"            # meter bridged out most of the day
        elif roll < 0.075:
            kind = "tamper"          # magnet / cover open, flat profile
        elif roll < 0.085:
            kind = "tariff_change"   # honest: moved to a lower band, use fell
        elif roll < 0.095:
            kind = "vacant"          # honest: premises empty (no neutral mismatch, no tamper)
        plans[k] = (kind, base, biz)
    s.flush()
    md, td = [], {}
    shapes_res = [0.5, 0.4, 0.35, 0.35, 0.4, 0.6, 1.0, 1.3, 1.1, 0.8, 0.7, 0.7, 0.8, 0.8, 0.8, 0.9, 1.0, 1.3, 1.7, 1.9, 1.8, 1.5, 1.1, 0.7]
    shapes_biz = [0.3, 0.3, 0.3, 0.3, 0.3, 0.4, 0.7, 1.1, 1.5, 1.7, 1.8, 1.8, 1.7, 1.7, 1.7, 1.6, 1.5, 1.3, 1.0, 0.8, 0.6, 0.5, 0.4, 0.3]
    start_change = 26
    tamper_rows = []
    for k, m in enumerate(meters):
        kind, base, biz = plans[k]
        shape = np.array(shapes_biz if biz else shapes_res)
        shape = shape / shape.sum()
        for d in range(days):
            day = (now - timedelta(days=days - d)).date().isoformat()
            true_kwh = base * r.uniform(0.8, 1.2) * (0.92 if (now - timedelta(days=days - d)).weekday() == 6 else 1)
            recorded = true_kwh
            nm, zero = 0, 0
            changed = d >= days - start_change
            hourly = (shape * np.array([r.uniform(0.85, 1.15) for _ in range(24)]))
            hourly = hourly / hourly.sum()
            if changed and kind == "bypass":
                recorded = true_kwh * 0.35
                nm = r.randint(60, 150)
            elif changed and kind == "zero":
                recorded = true_kwh * 0.3
                zero = r.randint(150, 220)
            elif changed and kind == "tamper":
                recorded = true_kwh * 0.45
                hourly = shape                                  # flat, perfectly repeating profile
            elif changed and kind in ("tariff_change", "vacant"):
                recorded = true_kwh * 0.4
                true_kwh = recorded                             # honest: they really use less
            md.append({"org_id": org_id, "meter_id": m.id, "day": day, "kwh": round(recorded, 3), "night_kwh": round(recorded * float(hourly[:5].sum()), 3),
                       "max_kw": round(recorded * float(hourly.max()) * 1.4, 3), "intervals": 288, "zero_intervals": zero, "neutral_mismatch": nm,
                       "hourly": [round(float(x) * recorded, 4) for x in hourly]})
            key = (m.transformer_id, day)
            td[key] = td.get(key, 0.0) + true_kwh
        if kind == "tariff_change":
            m.tariff_changed_on = (now - timedelta(days=start_change)).date().isoformat()
        if kind == "tamper":
            for _ in range(r.randint(2, 5)):
                tamper_rows.append({"org_id": org_id, "meter_id": m.id, "ts": now - timedelta(days=r.randint(1, start_change), hours=r.randint(0, 23)),
                                    "kind": r.choice(["magnet", "cover_open", "cover_open"])})
        if kind == "bypass" and r.random() < 0.4:
            tamper_rows.append({"org_id": org_id, "meter_id": m.id, "ts": now - timedelta(days=r.randint(1, start_change)), "kind": "neutral_missing"})
    _bulk(s, MeterDay, md)
    _bulk(s, TamperEvent, tamper_rows)
    _bulk(s, TransformerDay, [{"org_id": org_id, "transformer_id": tid, "day": day, "kwh_out": round(v * r.uniform(1.06, 1.09), 1)} for (tid, day), v in td.items()])
    # six months of bills and payments
    from .engines.revenue import TARIFF_NGN_KWH

    bills = []
    for k, m in enumerate(meters):
        kind, base, biz = plans[k]
        payer = r.choices(["good", "late", "poor"], [0.7, 0.2, 0.1])[0]
        for mm in range(6, 0, -1):
            first = (now.replace(day=1) - timedelta(days=30 * mm)).replace(day=1)
            period = first.strftime("%Y-%m")
            kwh = base * 30 * r.uniform(0.9, 1.1) * (0.4 if kind != "ok" and mm == 1 else 1)
            amt = int(kwh * TARIFF_NGN_KWH[m.tariff[0]] * 100)
            paid = amt if payer == "good" else (amt if payer == "late" and r.random() < 0.8 else int(amt * r.uniform(0, 0.5)))
            paid_at = first + timedelta(days=r.randint(5, 20) if payer == "good" else r.randint(35, 60))
            bills.append({"org_id": org_id, "meter_id": m.id, "period": period, "kwh": round(kwh, 1), "amount_minor": amt, "paid_minor": paid, "paid_at": paid_at if paid else None})
    _bulk(s, Bill, bills)
    # inspectors
    insp = [("IN-001", "Ifeoma Nwosu", "inspector@nexus.example", "Ikeja GRA"), ("IN-002", "Kunle Ajibade", "kunle@nexus.example", "Opebi"),
            ("IN-003", "Aminat Yusuf", "aminat@nexus.example", "Alausa"), ("IN-004", "Chuka Obi", "chuka@nexus.example", "Ogba"),
            ("IN-005", "Rasheed Lawal", "rasheed@nexus.example", "Agidingbi"), ("IN-006", "Grace Udoh", "grace@nexus.example", "Oregun")]
    for code, name, email, zone in insp:
        if not s.execute(select(Agent.id).where(Agent.org_id == org_id, Agent.code == code)).first():
            s.add(Agent(org_id=org_id, code=code, name=name, email=email, zone=zone, phone=f"23480{r.randint(30000000, 99999999)}"))
    s.flush()
    # past inspections (done two to three months ago) so hit rate and recovery have history
    agents = s.execute(select(Agent).where(Agent.org_id == org_id)).scalars().all()
    past = r.sample(meters, 36)
    for i, m in enumerate(past):
        res = r.choices(["theft_confirmed", "no_issue", "faulty_meter", "no_access"], [0.42, 0.33, 0.1, 0.15])[0]
        done = now - timedelta(days=r.randint(65, 85))
        s.add(Inspection(org_id=org_id, code=f"IN-H{i:04d}", meter_id=m.id, reason="Earlier campaign", status="done", agent_id=r.choice(agents).id, result=res,
                         recovered_minor=r.randint(80_000, 950_000) * 100 if res == "theft_confirmed" else 0, findings="Historic record", created_at=done - timedelta(days=3),
                         done_at=done, lat=m.lat, lon=m.lon))
    return {"transformers": len(txs), "meters": len(meters), "meter_days": len(md), "bills": len(bills), "planted": sum(1 for v in plans.values() if v[0] in ("bypass", "zero", "tamper"))}


# ================================================================== entry point
def seed_org(org_id: str, modules: list[str]) -> dict[str, Any]:
    now = utcnow().replace(second=0, microsecond=0)
    out: dict[str, Any] = {}
    with session_scope() as s:
        facs = _facilities(s, org_id, modules)
        if "optimus" in modules:
            out["optimus"] = seed_optimus(s, org_id, facs["OBD"], now)
        if {"optimus", "reservoir"} & set(modules):
            out["wells"] = seed_wells(s, org_id, facs["OBD"], now)
        if "flare" in modules:
            out["flare"] = seed_flare(s, org_id, facs, now)
        if "sentinel" in modules:
            out["sentinel"] = seed_sentinel(s, org_id, facs["BNT"], now)
        if "fuelchain" in modules:
            out["fuelchain"] = seed_fuel(s, org_id, facs, now)
        if "revenue" in modules:
            out["revenue"] = seed_revenue(s, org_id, facs["IKN"], now)
    # engines run outside the seeding transaction, exactly as the worker would run them
    if "reservoir" in modules:
        from .engines import reservoir

        with session_scope() as s:
            has_logs = s.execute(select(Well.id).where(Well.org_id == org_id, Well.net_pay_m.is_not(None))).first()
        if not has_logs:
            for name, good in (("OB-04", True), ("OB-09", False), ("OB-12", True)):
                reservoir.load_las(org_id, f"{name}_composite.las", las_text(name, _rng(org_id, name), good).encode(), "seed")
    if "optimus" in modules:
        from .engines import optimus

        out["optimus_model"] = optimus.train(org_id, "seed")
        out["optimus_score"] = optimus.score(org_id, "seed")
    if "sentinel" in modules:
        from .engines import sentinel

        out["sentinel_scan"] = {**sentinel.detect_leaks(org_id, actor="seed"), **sentinel.detect_interference(org_id), **sentinel.forecast_corrosion(org_id)}
    if "fuelchain" in modules:
        out["fuel_trips"] = fuel_trips(org_id, now)
    if "flare" in modules:
        from .engines import flare

        flare.attribute(org_id)
        periods = sorted({(now - timedelta(days=30 * k)).strftime("%Y-%m") for k in range(0, 5)})
        for per in periods:
            flare.estimate_credits(org_id, per, "seed")
        with session_scope() as s:
            cr = s.execute(select(CarbonCredit).where(CarbonCredit.org_id == org_id).order_by(CarbonCredit.vintage)).scalars().all()
            ids = [c.id for c in cr]
        if len(ids) >= 3:
            flare.credit_action(org_id, ids[0], "verify", "seed")
            flare.credit_action(org_id, ids[0], "issue", "seed", serial=f"VCS-DEMO-{now:%Y}-000001-{int(1000)}")
            flare.credit_action(org_id, ids[0], "sell", "seed", price_usd=11.5, buyer="Harbourline Shipping (demo)")
            flare.credit_action(org_id, ids[1], "verify", "seed")
        last = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        with session_scope() as s:
            fids = [f.id for f in s.execute(select(Facility).where(Facility.org_id == org_id, Facility.kind == "field")).scalars()]
        for fid in fids:
            try:
                flare.generate_report(org_id, fid, last, "seed")
            except (KeyError, ValueError):
                pass
    if "revenue" in modules:
        from .engines import revenue

        out["revenue_score"] = revenue.score(org_id, "seed")
        revenue.risk(org_id)
        out["revenue_queue"] = revenue.build_queue(org_id, "seed")
        out["revenue_assign"] = revenue.auto_assign(org_id, "seed")
    return out
