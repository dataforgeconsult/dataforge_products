"""Realistic sample data for a workspace (Nigerian market), so customers can try every solution immediately.

Only the solutions the organisation has are seeded.  Everything is deterministic (seeded RNG) and idempotent per org.
"""
from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, func, select

from .db import (Payment, Reading, Sensor, SourceRecord, Team, Tenant, Ticket, Title, Transaction, Unit, session_scope, utcnow)
from .engines.geo import ZONES, geohash

ESTATES = ["Palm Grove", "Admiralty Court", "Oceanview", "Bourdillon Heights", "Parkview", "Osborne Gardens", "Chevron Drive", "Femi Okunnu",
           "Nicon Town", "Lekki Gardens", "Royal Garden", "Crown Estate", "Banana Heights", "Glover Court", "Awolowo Towers", "Kingsway",
           "Dolphin Estate", "Mabushi Terraces", "Katampe Hills", "Diplomatic Villas", "Cadastral Court", "Orchid Place", "Victoria Crest",
           "Pinnock Beach", "Silverbird Residences", "Eko Atlantic Marina", "Ilasan Court", "Northern Foreshore", "Amen Estate", "Ocean Bay"]
STREETS = ["Bourdillon Road", "Glover Road", "Awolowo Road", "Admiralty Way", "Adeola Odeku Street", "Kofo Abayomi Street", "Ligali Ayorinde Street",
           "Isaac John Street", "Allen Avenue", "Herbert Macaulay Way", "Ademola Adetokunbo Crescent", "Aminu Kano Crescent", "Gana Street",
           "Freedom Way", "Chevron Drive", "Ozumba Mbadiwe Avenue"]
FIRST = ["Adaeze", "Tunde", "Chinedu", "Funmilayo", "Ibrahim", "Ngozi", "Olumide", "Aisha", "Emeka", "Yetunde", "Kelechi", "Bisi", "Musa", "Halima",
         "Segun", "Amaka", "Femi", "Zainab", "Obinna", "Toyin"]
LAST = ["Okafor", "Adeyemi", "Bello", "Eze", "Ogunleye", "Abubakar", "Nwosu", "Balogun", "Okeke", "Lawal", "Obi", "Adebayo", "Danjuma", "Uche"]
LGAS = {"Lagos": ["Eti-Osa", "Ikeja", "Lagos Island", "Surulere", "Kosofe", "Ibeju-Lekki"], "Abuja": ["AMAC", "Bwari"], "Port Harcourt": ["Port Harcourt"],
        "Ibadan": ["Ibadan North"], "Enugu": ["Enugu North"]}
TYPES = [("flat", 0.5), ("terrace", 0.22), ("detached", 0.16), ("land", 0.06), ("commercial", 0.06)]


def _ptype(r):
    x, acc = r.random(), 0
    for t, w in TYPES:
        acc += w
        if x <= acc:
            return t
    return "flat"


def _size(r, t):
    return {"flat": r.uniform(70, 260), "terrace": r.uniform(180, 420), "detached": r.uniform(300, 900), "land": r.uniform(450, 1800),
            "commercial": r.uniform(150, 1500)}[t]


def seed_entity(org_id: str, r: random.Random) -> int:
    zones = list(ZONES)[:14]
    n = 0
    with session_scope() as s:
        s.execute(delete(SourceRecord).where(SourceRecord.org_id == org_id))
        for i in range(180):
            z = r.choice(zones)
            lat0, lon0 = ZONES[z][0] + r.uniform(-0.012, 0.012), ZONES[z][1] + r.uniform(-0.012, 0.012)
            t = _ptype(r)
            name = f"{r.choice(ESTATES)} {r.choice(['', 'Phase 2', 'Block ' + r.choice('ABCDEF'), 'Residences', 'Apartments'])}".strip()
            num = r.randint(1, 60)
            addr = f"{num} {r.choice(STREETS)}, {z}"
            size = round(_size(r, t))
            units = r.choice([1, 1, 2, 4, 6, 8, 12, 24]) if t in ("flat", "commercial") else 1
            beds = r.choice([1, 2, 3, 3, 4, 5]) if t != "land" else 0
            price = round(ZONES[z][3] * size * r.uniform(0.85, 1.2), -5)
            sources = r.sample(["crm", "listing_scrape", "registry", "pdf"], k=r.choice([1, 1, 2, 2, 3]))
            for src in sources:
                nm = name
                if src == "listing_scrape":
                    nm = r.choice([name, name.upper(), name.replace("Residences", "Resd."), name + " " + z, "Luxury " + name])
                elif src == "pdf":
                    nm = name.replace("Court", "Ct").replace("Estate", "Est.")
                jitter = 0.0004 if src != "registry" else 0.0
                lat, lon = (lat0 + r.uniform(-jitter, jitter), lon0 + r.uniform(-jitter, jitter)) if src != "pdf" or r.random() < 0.3 else (None, None)
                sz = size * (1 if src == "registry" else r.uniform(0.95, 1.05))
                s.add(SourceRecord(org_id=org_id, source=src, external_id=f"{src[:3].upper()}-{i:04d}", name=nm, address=addr if src != "listing_scrape" else z,
                                   zone=z, property_type=t, lat=lat, lon=lon, geohash5=geohash(lat, lon, 6) if lat is not None else "", size_m2=round(sz, 1),
                                   units=units, bedrooms=beds, price=price * r.uniform(0.95, 1.08) if src in ("listing_scrape", "crm") else None,
                                   raw={"seeded": True}))
                n += 1
    return n


def seed_transactions(org_id: str, r: random.Random) -> int:
    start = utcnow().replace(day=1) - timedelta(days=36 * 30.44)
    zones = list(ZONES)
    growth = {z: r.uniform(0.006, 0.022) for z in zones}       # monthly drift (naira inflation + real growth)
    n = 0
    with session_scope() as s:
        s.execute(delete(Transaction).where(Transaction.org_id == org_id))
        repeat_pool: list[dict[str, Any]] = []
        for i in range(1600):
            m = r.randint(0, 35)
            date = start + timedelta(days=m * 30.44 + r.randint(0, 27))
            if repeat_pool and r.random() < 0.18:
                base = r.choice(repeat_pool)
                if base["m"] >= m:
                    continue
                z, t, size, beds, age, cond, lat, lon, gid = base["z"], base["t"], base["size"], base["beds"], base["age"] + (m - base["m"]) / 12, base["cond"], base["lat"], base["lon"], base["gid"]
            else:
                z = r.choices(zones, weights=[5 if ZONES[x][2] == "Lagos" else 2 for x in zones])[0]
                t = _ptype(r)
                size = _size(r, t)
                beds = r.choice([1, 2, 3, 3, 4, 5]) if t != "land" else 0
                age = r.uniform(0, 30) if t != "land" else 0
                cond = r.choices(["excellent", "good", "fair", "poor"], [0.25, 0.45, 0.22, 0.08])[0]
                lat, lon = ZONES[z][0] + r.uniform(-0.01, 0.01), ZONES[z][1] + r.uniform(-0.01, 0.01)
                gid = f"g{org_id[:6]}{i:05d}"
            from .engines.avm import prior_value

            p = prior_value(z, t, size, age, cond, beds) * math.exp(growth[z] * m) * math.exp(r.gauss(0, 0.11))
            s.add(Transaction(org_id=org_id, golden_id=gid, kind="sale", zone=z, property_type=t, size_m2=round(size, 1), bedrooms=beds, age_years=round(age, 1),
                              condition=cond, lat=lat, lon=lon, price=round(p, -4), date=date, source=r.choice(["agent", "registry", "proptech"])))
            if r.random() < 0.25:
                repeat_pool.append({"z": z, "t": t, "size": size, "beds": beds, "age": age, "cond": cond, "lat": lat, "lon": lon, "gid": gid, "m": m})
            n += 1
    return n


def seed_tenants(org_id: str, r: random.Random) -> int:
    from .engines.privacy import tokenize

    now = utcnow()
    with session_scope() as s:
        ids = [t.id for t in s.execute(select(Tenant).where(Tenant.org_id == org_id)).scalars()]
        if ids:
            s.execute(delete(Payment).where(Payment.tenant_id.in_(ids)))
            s.execute(delete(Tenant).where(Tenant.org_id == org_id))
    rows = []
    for i in range(140):
        name = f"{r.choice(FIRST)} {r.choice(LAST)}"
        phone = "+234" + str(r.choice([803, 805, 806, 807, 809, 813, 816, 703, 706, 802, 808, 812])) + f"{r.randint(1000000, 9999999)}"
        z = r.choice(list(ZONES)[:12])
        rent = round(ZONES[z][3] * r.uniform(70, 180) * r.uniform(0.05, 0.08) / 12, -4)
        income = rent * r.uniform(1.6, 6.5)
        risk = r.random()
        mm = "verified" if risk < 0.45 else ("partial" if risk < 0.75 else "none")
        rows.append((tokenize(org_id, "name", name, subject=phone), tokenize(org_id, "phone", phone, subject=phone), z, rent, income, mm, risk))
    with session_scope() as s:
        for i, (name_tok, phone_tok, z, rent, income, mm, risk) in enumerate(rows):
            months = r.randint(8, 30)
            t = Tenant(org_id=org_id, ref=f"TN-{2000 + i}", name_token=name_tok,
                       phone_token=phone_tok, property_name=f"{r.choice(ESTATES)}, {z}", monthly_rent=rent,
                       income_monthly=round(income, -3) if r.random() < 0.85 else None, tenancy_months=months, mobile_money=mm,
                       utility_on_time_ratio=round(max(0.2, min(1, r.gauss(0.85 - risk * 0.4, 0.1))), 2), deposit_months=r.choice([1, 1, 2, 3]))
            s.add(t)
            s.flush()
            stress = (rent / income) * 1.5 + risk * 0.9 + (0.3 if mm == "none" else 0)
            for m in range(months, 0, -1):
                due = (now - timedelta(days=m * 30.44)).replace(hour=9, minute=0, second=0, microsecond=0)
                p_late = min(0.85, max(0.02, 0.05 + (stress - 0.7) * 0.35 + (0.15 if m < 3 and risk > 0.8 else 0)))
                if r.random() < p_late:
                    paid = None if r.random() < 0.25 else due + timedelta(days=r.randint(8, 45))
                else:
                    paid = due + timedelta(days=r.randint(-5, 6))
                if paid and paid > now:
                    paid = None
                s.add(Payment(org_id=org_id, tenant_id=t.id, due_date=due, paid_at=paid, amount=rent, channel=r.choice(["transfer", "card", "mobile_money", "cash"])))
    return len(rows)


def seed_vacancy(org_id: str, r: random.Random) -> int:
    now = utcnow()
    with session_scope() as s:
        s.execute(delete(Unit).where(Unit.org_id == org_id))
    with session_scope() as s:
        n = 0
        for i in range(36):
            z = r.choice(["Victoria Island", "Ikoyi", "Lekki Phase 1", "Ikeja GRA", "Wuse 2", "Maitama"])
            commercial = r.random() < 0.35
            scenario = r.choices(["occupied", "vacant_ended", "left_early", "premarket", "squat"], [0.6, 0.15, 0.08, 0.12, 0.05])[0]
            if scenario == "vacant_ended":
                ls, le = now - timedelta(days=400), now - timedelta(days=r.randint(15, 80))
            elif scenario == "premarket":
                ls, le = now - timedelta(days=330), now + timedelta(days=r.randint(10, 55))
            elif scenario == "squat":
                ls, le = now - timedelta(days=500), now - timedelta(days=120)
            else:
                ls, le = now - timedelta(days=r.randint(60, 300)), now + timedelta(days=r.randint(90, 360))
            u = Unit(org_id=org_id, code=f"{'C' if commercial else 'R'}-{100 + i}", property_name=f"{r.choice(ESTATES)}", zone=z,
                     use="commercial" if commercial else "residential", size_m2=round(r.uniform(60, 400)),
                     asking_rent=round(ZONES[z][3] * r.uniform(80, 260) * r.uniform(0.05, 0.08) / 12, -4), lease_start=ls, lease_end=le)
            s.add(u)
            s.flush()
            for kind in (["electricity_kwh", "water_l"] + (["motion"] if commercial or r.random() < 0.4 else [])):
                sen = Sensor(org_id=org_id, unit_id=u.id, device_id=f"{u.code}-{kind[:4]}-{r.randint(1000, 9999)}", kind=kind, last_seen_at=now)
                s.add(sen)
                s.flush()
                base = {"electricity_kwh": r.uniform(6, 22) * (2.5 if commercial else 1), "water_l": r.uniform(180, 600), "motion": r.uniform(20, 80)}[kind]
                for d in range(60, 0, -1):
                    ts = (now - timedelta(days=d)).replace(hour=12, minute=0, second=0, microsecond=0)
                    occupied = True
                    if scenario == "vacant_ended":
                        occupied = ts < le
                    elif scenario == "left_early":
                        occupied = d > 20
                    elif scenario == "squat":
                        occupied = d < 25 or ts < le
                    standby = {"electricity_kwh": 0.6, "water_l": 4, "motion": 0}[kind]
                    v = base * r.uniform(0.7, 1.3) if occupied else standby * r.uniform(0.5, 1.5)
                    s.add(Reading(org_id=org_id, sensor_id=sen.id, ts=ts, value=round(v, 2)))
                    n += 1
    return 36


def seed_maintenance(org_id: str, r: random.Random) -> int:
    from .engines import maintenance

    with session_scope() as s:
        s.execute(delete(Ticket).where(Ticket.org_id == org_id))
        s.execute(delete(Team).where(Team.org_id == org_id))
        for name, trade in [("AquaFix Plumbing", "plumbing"), ("Brightline Electrical", "electrical"), ("CoolAir HVAC", "hvac"),
                            ("BuildRight Works", "structural"), ("Sentinel Security", "security"), ("PestAway", "pest"),
                            ("Sparkle Facility Cleaning", "cleaning"), ("Facility Generalists", "general")]:
            s.add(Team(org_id=org_id, name=name, trade=trade, contact="+23480" + str(r.randint(10000000, 99999999)), zones=["Lagos"]))
    samples = ["No water since morning, pipe is leaking under the kitchen sink", "Light no dey for flat 3 since yesterday night",
               "AC in the master bedroom is blowing hot air", "There is a crack on the wall in the sitting room getting bigger",
               "Gate remote is not working, we can't get in", "Cockroaches everywhere in the kitchen please help", "Refuse has not been collected for one week",
               "Socket in the kitchen is sparking and smells like burning", "Toilet is blocked and water is overflowing to the corridor",
               "Lift stuck between 4th and 5th floor with people inside", "Roof leaking in the bedroom when it rains", "Generator not starting this morning",
               "Water heater in bathroom leaking", "Intercom not working at the main door", "Rats in the ceiling at night", "Washing machine provided is not spinning",
               "Prepaid meter not accepting token", "Burst pipe flooding the compound", "Window glass shattered by the wind", "Pool water is green and dirty"]
    n = 0
    for i in range(46):
        t = maintenance.create(org_id, r.choice(samples), r.choice(["whatsapp", "whatsapp", "email", "voice", "web"]), "+234803" + str(r.randint(1000000, 9999999)),
                               f"R-{100 + r.randint(0, 35)}", actor="seed")
        age_h = r.uniform(1, 24 * 20)
        created = utcnow() - timedelta(hours=age_h)
        with session_scope() as s:
            tk = s.get(Ticket, t["id"])
            sla = tk.sla_due_at - tk.created_at
            tk.created_at, tk.sla_due_at = created, created + sla
            fate = r.random()
            if age_h > 6 and fate < 0.65:
                res_h = r.uniform(0.5, 1.6) * sla.total_seconds() / 3600
                tk.first_response_at = created + timedelta(hours=min(res_h * 0.3, age_h))
                tk.resolved_at = created + timedelta(hours=min(res_h, age_h - 0.1))
                tk.status = r.choice(["resolved", "closed"])
            elif fate < 0.85:
                tk.status, tk.first_response_at = "in_progress", created + timedelta(hours=min(2, age_h))
        n += 1
    return n


def seed_registry(org_id: str, r: random.Random) -> int:
    from .engines import ledger

    with session_scope() as s:
        if s.execute(select(func.count(Title.id)).where(Title.org_id == org_id)).scalar():
            return 0
    n = 0
    for i in range(24):
        city = r.choice(["Lagos", "Lagos", "Lagos", "Abuja"])
        doc = f"CERTIFICATE OF OCCUPANCY No. {city[:2].upper()}/{r.randint(1000, 9999)}/{2010 + r.randint(0, 14)} plot {r.randint(1, 400)} {r.random()}".encode()
        ledger.register(org_id, {"title_no": f"{'LA' if city == 'Lagos' else 'FCT'}/{r.randint(10, 99)}/{r.randint(1000, 9999)}/{2008 + r.randint(0, 16)}",
                                 "title_type": r.choice(["C of O", "C of O", "Governor's Consent", "Deed of Assignment", "Registered Survey"]),
                                 "lga": r.choice(LGAS[city]), "state": city, "owner_name": f"{r.choice(FIRST)} {r.choice(LAST)}",
                                 "area_m2": round(r.uniform(300, 2400)), "plot_ref": f"Plot {r.randint(1, 400)}, Block {r.choice('ABCDEFGH')}"}, doc, "c_of_o.txt", "seed")
        n += 1
        if i == 11:
            ledger.seal_block(org_id, "seed")
    ledger.seal_block(org_id, "seed")
    with session_scope() as s:
        t = s.execute(select(Title).where(Title.org_id == org_id).limit(1).offset(5)).scalar_one()
        tid = t.id
    ledger.event(org_id, tid, "dispute", {"reason": "Competing claim filed by family members at the High Court"}, "seed")
    return n


def seed_privacy(org_id: str, r: random.Random) -> int:
    from .engines import privacy

    privacy.ensure_defaults(org_id)
    for i in range(12):
        phone = "+23480" + str(30000000 + i)
        privacy.record_consent(org_id, phone, r.choice(["credit_scoring", "marketing", "analytics"]), r.random() < 0.8, r.choice(["tenancy_form", "app", "whatsapp"]), "seed")
    return 12


def seed_sync(org_id: str, r: random.Random) -> int:
    from .engines import sync

    t0 = int(datetime.now(timezone.utc).timestamp() * 1000) - 3_600_000
    ops = []
    for i in range(6):
        did = f"insp-{i:03d}"
        z = r.choice(["Lekki Phase 1", "Ikoyi", "Yaba"])
        for j, (f, v) in enumerate([("property", f"{r.choice(ESTATES)}, {z}"), ("condition", r.choice(["good", "fair", "excellent"])),
                                    ("occupied", r.random() < 0.7), ("notes", "Captured offline during site visit")]):
            ops.append({"collection": "inspections", "id": did, "field": f, "value": v, "hlc": f"{t0 + i * 60000 + j:013d}:0000:agent-ada"})
    for i in range(3):
        did = f"lst-{i:03d}"
        z = r.choice(["Lekki Phase 1", "Ikeja GRA"])
        base = {"name": f"{r.choice(ESTATES)} Annex", "address": f"{r.randint(1, 40)} {r.choice(STREETS)}, {z}", "zone": z, "property_type": "flat",
                "size_m2": r.randint(90, 200), "bedrooms": r.choice([2, 3]), "price": r.randint(90, 250) * 1_000_000, "complete": True}
        for j, (f, v) in enumerate(base.items()):
            ops.append({"collection": "listings", "id": did, "field": f, "value": v, "hlc": f"{t0 + 900000 + i * 60000 + j:013d}:0000:agent-tunde"})
    sync.push(org_id, "agent-ada-phone", [o for o in ops if "agent-ada" in o["hlc"]], "ada@field")
    sync.push(org_id, "agent-tunde-tablet", [o for o in ops if "agent-tunde" in o["hlc"]], "tunde@field")
    return len(ops)


SEEDERS = {"entity": seed_entity, "avm": seed_transactions, "index": seed_transactions, "rentrisk": seed_tenants, "vacancy": seed_vacancy,
           "maintenance": seed_maintenance, "registry": seed_registry, "privacy": seed_privacy, "sync": seed_sync}


def seed_org(org_id: str, modules: list[str], train: bool = True) -> dict[str, Any]:
    from .engines import avm, entity, priceindex, rentrisk, vacancy

    r = random.Random(hash(org_id) % 10_000)
    out: dict[str, Any] = {}
    done = set()
    for m in modules:
        fn = SEEDERS.get(m)
        if fn and fn not in done:
            out[m] = fn(org_id, random.Random(r.random()))
            done.add(fn)
    if "entity" in modules:
        out["entity_resolution"] = entity.resolve(org_id, "seed")
    if train:
        if "avm" in modules:
            out["avm_model"] = avm.train(org_id, "seed")
        if "index" in modules:
            out["index"] = priceindex.compute(org_id, "sale", "seed")["series"][:3]
        if "rentrisk" in modules:
            out["rentrisk_model"] = rentrisk.train(org_id, "seed")
            out["rentrisk_scores"] = rentrisk.score_all(org_id)
        if "vacancy" in modules:
            v = vacancy.assess(org_id, "seed")
            out["vacancy"] = {k: v[k] for k in ("units", "vacant", "suspected_vacant", "occupied")}
    return out
