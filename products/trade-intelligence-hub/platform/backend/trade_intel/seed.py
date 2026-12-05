"""Realistic sample data for a demo workspace: a Nigerian consumer-goods manufacturer with two acquired brands.
Seeded for every module the workspace has, with planted problems so each check has something real to find:
  field       an agent capturing from a desk (copied coordinates, reused photo, a 70 km jump in 20 minutes), one off territory
  retailers   the same outlets spelled differently by agents and the distributor list
  counterfeit one batch scanned in Lagos and Kano 38 minutes apart, never-issued codes, an expired and a diverted batch
  cash        a short remittance, a missing settlement, a split payment, a duplicate reference, an unexpected receipt
  mesh        three ERPs in three currencies, one SKU that can't be mapped automatically (different pack size)
  promotions  18 months of store sales with real price sensitivity; a finished promotion to measure against
  emissions   raw materials by sea and road, distribution by GPS-tracked trucks, a congested zone around Apapa
  stockout    four-hourly shelf counts and hourly POS for 21 days, with a few shelves about to run empty
All names, numbers and places of business are invented.
"""
from __future__ import annotations

import math
import random
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select

from .db import (Agent, Batch, BatchRegistry, BomLine, Capture, CashDeclaration, CashMatch, CounterfeitAlert, DataProduct, EdgeDevice, EmissionZone,
                 FxRate, Material, MatchReview, MeshDomain, MeshFact, MoneyEvent, PosHourly, Product, Promotion, Region, Retailer, RetailerRecord,
                 SalesDaily, Scan, ShelfObservation, Shipment, SkuMap, StockoutAlert, Store, session_scope, utcnow)
from .security import sha256

REGIONS = [("LAGM", "Lagos Mainland", 6.5550, 3.3500, 25), ("LAGI", "Lagos Island", 6.4550, 3.4000, 15), ("ABJ", "Abuja", 9.0600, 7.4900, 35),
           ("KAN", "Kano", 12.0000, 8.5200, 35), ("PHC", "Port Harcourt", 4.8200, 7.0300, 30), ("IBD", "Ibadan", 7.3800, 3.9300, 30),
           ("ONT", "Onitsha", 6.1400, 6.7900, 25)]
PRODUCTS = [("CW-DET-900", "Clearwave Detergent 900g", "Clearwave", "Home care", "900g", 2_350_00, 1_520_00, 0.95),
            ("KF-50CL-12", "Kola Fizz 50cl x12", "Kola Fizz", "Beverages", "12 x 50cl", 4_200_00, 2_900_00, 6.6),
            ("GP-OIL-5L", "Golden Palm Cooking Oil 5L", "Golden Palm", "Foods", "5L", 11_800_00, 9_150_00, 4.7),
            ("BS-BAR-6", "Bright Soap Bar x6", "Bright", "Personal care", "6 x 110g", 1_650_00, 980_00, 0.7),
            ("MN-70G-40", "Mama's Noodles 70g x40", "Mama's", "Foods", "40 x 70g", 9_400_00, 7_200_00, 2.9),
            ("RR-TP-70G-50", "RedRipe Tomato Paste 70g x50", "RedRipe", "Foods", "50 x 70g", 12_500_00, 9_800_00, 3.8),
            ("SV-CUBE-100", "Savora Seasoning Cubes x100", "Savora", "Foods", "100 x 4g", 1_900_00, 1_150_00, 0.42),
            ("CV-MILK-400", "Cream Valley Milk Powder 400g", "Cream Valley", "Dairy", "400g", 3_600_00, 2_650_00, 0.43)]
FIRST = ["Iya Basira", "Mama Chidi", "Alhaji Musa", "Chukwuemeka", "Blessed", "God's Time", "Mama Nkechi", "Baba Tunde", "Hajiya Amina", "Emeka & Sons",
         "Oluwaseun", "Iya Ronke", "Divine Favour", "Ngozi", "Aminu", "Mallam Sani", "Ebube", "Mama Grace", "Adebayo", "Christ Glory", "Iya Eleja",
         "Chinedu", "Bose", "Yusuf", "Ifeoma", "Mama Joy", "Kehinde", "Hassan", "Obinna", "Funmi", "Uche", "Tolu", "Abdullahi", "Eze", "Mama Ada"]
LAST = ["Stores", "Provisions", "Supermarket", "Ventures", "Enterprises", "Kiosk", "Mini Mart", "Wholesale", "Trading", "Shop"]
AREAS = {"LAGM": ["Oshodi", "Mushin", "Ikeja", "Yaba", "Surulere", "Agege"], "LAGI": ["Idumota", "Balogun", "Obalende", "Lafiaji"],
         "ABJ": ["Wuse Market", "Garki", "Kubwa", "Nyanya"], "KAN": ["Kurmi", "Sabon Gari", "Kofar Wambai"], "PHC": ["Mile 1", "Rumuokoro", "Oil Mill"],
         "IBD": ["Bodija", "Dugbe", "Oje"], "ONT": ["Main Market", "Ochanja", "Bridgehead"]}


def _rng(org_id: str) -> random.Random:
    return random.Random(org_id)


def _jit(r: random.Random, lat: float, lon: float, m: float) -> tuple[float, float]:
    return lat + r.gauss(0, m) / 111_000, lon + r.gauss(0, m) / (111_000 * math.cos(math.radians(lat)))


def _variant(r: random.Random, name: str) -> str:
    """How another person would write the same outlet's name."""
    first, last = name.rsplit(" ", 1)
    roll = r.random()
    if roll < 0.25:
        return f"{first} {last[:-1] if last.endswith('s') else last + 's'}"
    if roll < 0.4:
        parts = first.split()
        return (f"{parts[0]} {parts[1][0]}. {last}" if len(parts) > 1 else f"{first} {last}").strip()
    if roll < 0.55:
        return name.upper()
    if roll < 0.65:
        return name.replace("&", "and")
    return name


def seed_org(org_id: str, modules: list[str]) -> dict[str, Any]:
    r = _rng(org_id)
    now = utcnow().replace(second=0, microsecond=0)
    out: dict[str, Any] = {}
    with session_scope() as s:
        # ------------------------------------------------------------ master data (idempotent)
        regions = {}
        for code, name, lat, lon, rad in REGIONS:
            x = s.execute(select(Region).where(Region.org_id == org_id, Region.code == code)).scalar_one_or_none() or Region(org_id=org_id, code=code, name=name)
            x.lat, x.lon, x.radius_km = lat, lon, rad + 25
            s.add(x)
            regions[code] = x
        for sku, name, brand, cat, pack, price, cost, w in PRODUCTS:
            p = s.execute(select(Product).where(Product.org_id == org_id, Product.sku == sku)).scalar_one_or_none() or Product(org_id=org_id, sku=sku)
            p.name, p.brand, p.category, p.pack, p.price_minor, p.cost_minor, p.weight_kg = name, brand, cat, pack, price, cost, w
            s.add(p)
        s.flush()
        agents = []
        if not s.execute(select(Agent.id).where(Agent.org_id == org_id)).first():
            names = ["Tunde Bakare", "Chiamaka Obi", "Musa Danladi", "Kemi Adeyemi", "Ifeanyi Okafor", "Aisha Bello", "Segun Ajayi", "Ngozi Eze",
                     "Yakubu Garba", "Bisi Ogunleye", "Emeka Nwosu", "Halima Sule", "Dayo Olatunji", "Rukayat Lawal", "Peter Udoh", "Fatima Abubakar",
                     "Kola Adebisi", "Joy Ekanem", "Sani Umar", "Tope Akinwale"]
            plan = ["LAGM"] * 5 + ["LAGI"] * 3 + ["ABJ"] * 3 + ["KAN"] * 3 + ["PHC"] * 2 + ["IBD"] * 2 + ["ONT"] * 2
            for i, (nm, rc) in enumerate(zip(names, plan), start=1):
                phone = f"23480{r.randint(30000000, 99999999)}"
                a = Agent(org_id=org_id, code=f"AG-{i:03d}", name=nm, phone=phone, region_id=regions[rc].id, email=f"agent{i}@tradehub.example" if i > 1 else "agent@tradehub.example",
                          wallets=[{"provider": "paga", "account": phone}, {"provider": "opay", "account": f"81{r.randint(10000000, 99999999)}"}])
                s.add(a)
                agents.append((a, rc))
            s.flush()
        else:
            reg_by_id = {v.id: k for k, v in regions.items()}
            agents = [(a, reg_by_id.get(a.region_id, "LAGM")) for a in s.execute(select(Agent).where(Agent.org_id == org_id).order_by(Agent.code)).scalars()]
        out["agents"] = len(agents)

        # ------------------------------------------------------------ F1 + F2: outlets, captures, distributor list
        outlets = []
        if ("field" in modules or "retailers" in modules) and not s.execute(select(Capture.id).where(Capture.org_id == org_id)).first():
            for code, _, lat, lon, rad in REGIONS:
                for k in range(26 if code.startswith("LAG") else 20):
                    area = r.choice(AREAS[code])
                    alat, alon = _jit(r, lat, lon, rad * 250)
                    nm = f"{FIRST[r.randrange(len(FIRST))]} {r.choice(LAST)}"
                    olat, olon = _jit(r, alat, alon, 600)
                    outlets.append({"name": nm, "region": code, "area": area, "lat": olat, "lon": olon,
                                    "phone": f"2348{r.choice([0, 1, 0, 0])}{r.randint(10000000, 99999999)}" if r.random() < 0.7 else "",
                                    "type": r.choice(["kiosk", "kiosk", "table", "shop", "shop", "supermarket", "wholesaler"])})
            by_region: dict[str, list[dict[str, Any]]] = {}
            for o in outlets:
                by_region.setdefault(o["region"], []).append(o)
            caps = []
            for a, rc in agents:
                route = r.sample(by_region[rc], min(12, len(by_region[rc])))
                for d in range(13, -1, -1):
                    if (now - timedelta(days=d)).weekday() == 6:
                        continue
                    day0 = (now - timedelta(days=d)).replace(hour=7, minute=30) - timedelta(hours=1)        # 08:30 Lagos time
                    t = day0 + timedelta(minutes=r.randint(0, 40))
                    for o in r.sample(route, r.randint(4, 7)):
                        t += timedelta(minutes=r.randint(18, 55))
                        if t > now:
                            break
                        lines = [{"sku": p[0], "qty": r.randint(1, 6), "price_minor": p[5]} for p in r.sample(PRODUCTS, r.randint(1, 4))]
                        clat, clon = _jit(r, o["lat"], o["lon"], 12)
                        caps.append(dict(agent=a, outlet=o, t=t, lat=clat, lon=clon, acc=r.choice([5, 8, 12, 15, 20, 30]), lines=lines,
                                         photo=sha256(uuid.uuid4().hex), name=_variant(r, o["name"]), phone=o["phone"] if r.random() < 0.6 else ""))
            # planted: AG-007 captured three outlets from one spot with one photo, then "visited" Ibadan 20 min later
            desk = [c for c in caps if c["agent"].code == "AG-007"][-6:]
            if len(desk) >= 4:
                for c in desk[1:4]:
                    c["lat"], c["lon"], c["photo"] = desk[0]["lat"], desk[0]["lon"], desk[0]["photo"]
                desk[4]["t"] = desk[3]["t"] + timedelta(minutes=20)
                desk[4]["lat"], desk[4]["lon"] = 7.3850, 3.9400
            # planted: AG-013 recording Kano outlets from Abuja
            for c in [c for c in caps if c["agent"].code == "AG-013"][-3:]:
                c["lat"], c["lon"] = _jit(r, 9.07, 7.48, 300)
            for c in caps:
                cid = uuid.uuid4().hex
                total = sum(l["qty"] * l["price_minor"] for l in c["lines"])
                cap = Capture(org_id=org_id, client_id=cid, agent_id=c["agent"].id, device_id=f"dev-{c['agent'].code}", kind="order", retailer_name=c["name"],
                              retailer_phone=c["phone"], lat=c["lat"], lon=c["lon"], accuracy_m=c["acc"], captured_at=c["t"],
                              received_at=c["t"] + timedelta(minutes=r.choice([1, 2, 5, 30, 90, 240])), lines=c["lines"], total_minor=total, photo_hash=c["photo"])
                s.add(cap)
                s.add(RetailerRecord(org_id=org_id, source="agent", source_ref=cid, name=c["name"], phone=c["phone"], lat=c["lat"], lon=c["lon"],
                                     outlet_type=c["outlet"]["type"], area=c["outlet"]["area"], seen_at=c["t"]))
            for i, o in enumerate(outlets):
                if r.random() < 0.65:
                    dl, dn = _jit(r, o["lat"], o["lon"], 35)
                    s.add(RetailerRecord(org_id=org_id, source="distributor", source_ref=f"DST-{i:05d}", name=f"{_variant(r, o['name'])} ({o['area']})",
                                         phone=o["phone"], lat=dl, lon=dn, area=o["area"], outlet_type=o["type"], seen_at=now - timedelta(days=60)))
            # the "Iya Basira" example from the brief, three sources
            ib = {"lat": 6.6018, "lon": 3.3515}
            s.add(RetailerRecord(org_id=org_id, source="distributor", source_ref="DST-IB", name="Iya B. Stores (Oshodi)", lat=6.6015, lon=3.3519, area="Oshodi", outlet_type="shop"))
            for j, (nm, lt, ln) in enumerate([("Iya Basira Stores", 6.6018, 3.3515), ("Iya Basira Store", 6.6020, 3.3512)]):
                a = agents[j][0]
                for v in range(3 + j * 2):
                    cid = uuid.uuid4().hex
                    t = now - timedelta(days=v * 2 + 1, hours=3)
                    s.add(Capture(org_id=org_id, client_id=cid, agent_id=a.id, kind="order", retailer_name=nm, retailer_phone="2348031232211",
                                  lat=lt, lon=ln, accuracy_m=8, captured_at=t, received_at=t + timedelta(minutes=3),
                                  lines=[{"sku": "CW-DET-900", "qty": 4, "price_minor": 2_350_00}], total_minor=4 * 2_350_00, photo_hash=sha256(cid)))
                    s.add(RetailerRecord(org_id=org_id, source="agent", source_ref=cid, name=nm, phone="2348031232211", lat=lt, lon=ln, area="Oshodi", outlet_type="shop", seen_at=t))
            out["captures"] = len(caps)

        # ------------------------------------------------------------ F3 registry and batches
        registry_rows = []
        if "counterfeit" in modules and not s.execute(select(BatchRegistry.id).where(BatchRegistry.org_id == org_id)).first():
            for i in range(240):
                code = "NG-88231-X" if i == 17 else f"NG-{r.randint(10000, 99999)}-{r.choice('ABCDEFGHJKX')}"
                p = r.choice(PRODUCTS)
                prod = now - timedelta(days=r.randint(20, 200))
                registry_rows.append({"code": code, "sku": p[0], "produced_at": prod.isoformat(), "expires_at": (prod + timedelta(days=365 if i != 33 else 40)).isoformat(),
                                      "units": 2400, "region": r.choice([x[0] for x in REGIONS]) if i != 51 else "ABJ"})

        # ------------------------------------------------------------ F4 cash (declarations and events)
        if "cash" in modules and not s.execute(select(CashDeclaration.id).where(CashDeclaration.org_id == org_id)).first():
            n_ev = 0
            for a, rc in agents:
                for d in range(6, -1, -1):
                    t = (now - timedelta(days=d)).replace(hour=17, minute=r.randint(0, 50)) - timedelta(hours=1)
                    if t > now - timedelta(minutes=30):
                        continue
                    amt = r.randint(150, 900) * 1000_00
                    prov = r.choice(["paga", "paga", "opay"])
                    ref = f"RM{r.randint(10**7, 10**8 - 1)}"
                    s.add(CashDeclaration(org_id=org_id, agent_id=a.id, amount_minor=amt, channel=prov, reference="", declared_at=t))
                    acct = next(w["account"] for w in a.wallets if w["provider"] == prov)
                    plant = (a.code, d)
                    if plant == ("AG-004", 1):
                        continue                                                   # missing settlement
                    if plant == ("AG-009", 2):
                        for k, part in enumerate((amt // 2 - 37_000_00, amt - amt // 2 + 37_000_00), start=1):     # split across two transfers
                            s.add(MoneyEvent(org_id=org_id, provider=prov, provider_ref=f"{ref}-{k}", account=acct, agent_id=a.id, amount_minor=part,
                                             received_at=t + timedelta(minutes=r.randint(5, 50)), narration=f"Remit {a.code}"))
                            n_ev += 1
                        continue
                    got = amt - 12_500_00 if plant == ("AG-011", 1) else amt + r.choice([0, 0, 0, -50_00, 100_00])
                    s.add(MoneyEvent(org_id=org_id, provider=prov, provider_ref=ref, account=acct, agent_id=a.id, amount_minor=got,
                                     received_at=t + timedelta(minutes=r.randint(3, 140)), narration=f"Remit {a.code}"))
                    n_ev += 1
            a0 = agents[2][0]
            t = now - timedelta(days=2, hours=5)
            s.add(MoneyEvent(org_id=org_id, provider="opay", provider_ref="OP77120044", account=next(w["account"] for w in a0.wallets if w["provider"] == "opay"),
                             agent_id=a0.id, amount_minor=85_000_00, received_at=t, narration="transfer"))                     # unexpected receipt
            s.add(MoneyEvent(org_id=org_id, provider="paga", provider_ref="PG55100931", account="2348099990000", agent_id=None, amount_minor=240_000_00,
                             received_at=now - timedelta(hours=7), narration="payment", status="unassigned"))                   # unknown payer
            for k in range(2):
                s.add(CashDeclaration(org_id=org_id, agent_id=agents[5][0].id, amount_minor=310_000_00, channel="bank", reference="TRF-20931",
                                      declared_at=now - timedelta(days=1, hours=2 - k)))                                       # duplicate reference
            s.add(MoneyEvent(org_id=org_id, provider="bank", provider_ref="NIP-000213-TRF-20931", account="0123456789", agent_id=agents[5][0].id,
                             amount_minor=310_000_00, received_at=now - timedelta(days=1, hours=1), narration="TRF-20931 deposit"))
            out["money_events"] = n_ev + 4

        # ------------------------------------------------------------ F5 mesh
        if "mesh" in modules and not s.execute(select(MeshDomain.id).where(MeshDomain.org_id == org_id)).first():
            for cur, rate in (("EUR", 1_720.0), ("GHS", 112.0), ("USD", 1_540.0)):
                s.add(FxRate(org_id=org_id, currency=cur, to_base=rate))
            doms = [MeshDomain(org_id=org_id, name="Sales - Nigeria", brand="Sahel Consumer Goods", owner="Commercial NG", source_system="SAP S/4HANA", currency="NGN",
                               description="Sell-in by SKU, state and depot from SAP SD."),
                    MeshDomain(org_id=org_id, name="Sales - Ghana", brand="Accra Pantry (acquired 2025)", owner="Ghana MD office", source_system="Oracle EBS", currency="GHS",
                               description="Monthly close extract from Oracle receivables."),
                    MeshDomain(org_id=org_id, name="Supply - Europe", brand="Nordlys Foods (acquired 2026)", owner="Ops Europe", source_system="Dynamics 365", currency="EUR",
                               description="Inventory and sales for the EU snack business.")]
            s.add_all(doms)
            s.flush()
            s.add_all([DataProduct(org_id=org_id, domain_id=doms[0].id, slug="ng_daily_sales", title="Nigeria daily sales", kind="sales", freshness_sla_hours=24),
                       DataProduct(org_id=org_id, domain_id=doms[0].id, slug="ng_depot_stock", title="Nigeria depot stock", kind="inventory", freshness_sla_hours=12),
                       DataProduct(org_id=org_id, domain_id=doms[1].id, slug="gh_sales", title="Ghana sales", kind="sales", freshness_sla_hours=48),
                       DataProduct(org_id=org_id, domain_id=doms[2].id, slug="eu_sales", title="Europe sales", kind="sales", freshness_sla_hours=24),
                       DataProduct(org_id=org_id, domain_id=doms[2].id, slug="eu_inventory", title="Europe inventory", kind="inventory", freshness_sla_hours=24)])

        # ------------------------------------------------------------ F6 stores + daily sales
        stores = s.execute(select(Store).where(Store.org_id == org_id)).scalars().all()
        if ("promotions" in modules or "stockout" in modules) and not stores:
            chains = ["ShopRite", "Spar", "Ebeano", "Justrite", "Market Square", "Prince Ebeano"]
            spots = [("LAGM", "Ikeja City Mall"), ("LAGM", "Surulere"), ("LAGI", "Lekki"), ("LAGI", "Victoria Island"), ("ABJ", "Wuse 2"), ("ABJ", "Gwarinpa"),
                     ("PHC", "GRA"), ("PHC", "Trans Amadi"), ("IBD", "Ring Road"), ("KAN", "Ado Bayero Mall"), ("ONT", "Upper Iweka"), ("LAGM", "Ogba")]
            for i, (rc, place) in enumerate(spots):
                lat, lon = _jit(r, regions[rc].lat, regions[rc].lon, 3000)
                s.add(Store(org_id=org_id, code=f"ST-{i + 1:02d}", name=f"{chains[i % len(chains)]} {place}", region_id=regions[rc].id, lat=lat, lon=lon,
                            alert_contact=f"store{i + 1:02d}@retail.example"))
            s.flush()
            stores = s.execute(select(Store).where(Store.org_id == org_id).order_by(Store.code)).scalars().all()
        if "promotions" in modules and not s.execute(select(SalesDaily.id).where(SalesDaily.org_id == org_id)).first():
            elast = {"CW-DET-900": -1.9, "KF-50CL-12": -2.4, "GP-OIL-5L": -1.2, "BS-BAR-6": -1.6, "MN-70G-40": -1.4, "SV-CUBE-100": -0.9}
            base = {"CW-DET-900": 14, "KF-50CL-12": 22, "GP-OIL-5L": 6, "BS-BAR-6": 18, "MN-70G-40": 9, "SV-CUBE-100": 30}
            lists = {p[0]: p[5] for p in PRODUCTS}
            rows = []
            first_region = stores[0].region_id
            for st in stores:
                size = r.uniform(0.6, 1.6)
                store_price = r.uniform(0.94, 1.07)                       # each chain prices a little differently
                promo_windows = [(r.randint(25, 160), r.choice([0.1, 0.15, 0.2, 0.25])) for _ in range(3)]
                for sku, e in elast.items():
                    for d in range(180, 0, -1):
                        day = (now - timedelta(days=d)).date()
                        depth = next((dp for start, dp in promo_windows if start - 7 < d <= start), 0.0) if sku in ("CW-DET-900", "KF-50CL-12", "BS-BAR-6") else 0.0
                        if sku == "CW-DET-900" and st.region_id == first_region and 10 <= d <= 16:
                            depth = 0.15                                     # the promotion the demo shows as completed
                        list_then = lists[sku] * (0.9 if d > 110 else 0.96 if d > 50 else 1.0)    # two list-price increases
                        price = list_then * store_price * (1 - depth) * r.uniform(0.99, 1.01)
                        comp = lists[sku] * r.uniform(0.92, 1.08)
                        rain = max(0.0, r.gauss(4 if day.month in (5, 6, 7, 9, 10) else 1, 6))
                        lam = base[sku] * size * (price / lists[sku]) ** e * (comp / lists[sku]) ** 0.6 * (1.25 if depth else 1.0) \
                            * (1.25 if day.weekday() == 5 else 0.9 if day.weekday() == 6 else 1.0) * (0.92 if rain > 10 else 1.0)
                        units = max(0, round(r.gauss(lam, math.sqrt(lam))))
                        rows.append(SalesDaily(org_id=org_id, store_id=st.id, sku=sku, day=day.isoformat(), units=units, price_minor=round(price),
                                               competitor_price_minor=round(comp), rain_mm=round(rain, 1), promo_depth=depth))
            s.add_all(rows)
            out["sales_days"] = len(rows)

        # ------------------------------------------------------------ F7 emissions
        if "emissions" in modules and not s.execute(select(Material.id).where(Material.org_id == org_id)).first():
            mats = {nm: Material(org_id=org_id, name=nm, supplier=sup, factor_kg=f, source=src, primary_data=prim) for nm, sup, f, src, prim in [
                ("Palm olein", "Okomu-area mill (sample)", 3.2, "Illustrative value - replace with supplier data", False),
                ("LDPE film", "Polymer supplier (sample)", 2.1, "Illustrative value - replace with EPD", False),
                ("PET resin", "Resin importer (sample)", 2.7, "Supplier disclosure (sample)", True),
                ("Corrugated board", "Ikeja Packaging (sample)", 0.9, "Illustrative value", False),
                ("Sugar", "Refinery (sample)", 0.6, "Illustrative value", False),
                ("Wheat flour", "Flour mill (sample)", 0.55, "Illustrative value", False),
                ("Tomato concentrate", "Importer (sample)", 1.4, "Illustrative value", False),
                ("Surfactant blend", "Chemical supplier (sample)", 2.4, "Supplier disclosure (sample)", True),
                ("Milk powder", "Dairy importer (sample)", 9.5, "Illustrative value", False)]}
            s.add_all(mats.values())
            s.flush()
            bom = {"CW-DET-900": [("Surfactant blend", 0.32), ("LDPE film", 0.02), ("Corrugated board", 0.04)],
                   "KF-50CL-12": [("PET resin", 0.28), ("Sugar", 0.6), ("Corrugated board", 0.12)],
                   "GP-OIL-5L": [("Palm olein", 4.5), ("PET resin", 0.12)],
                   "BS-BAR-6": [("Palm olein", 0.45), ("Corrugated board", 0.03)],
                   "MN-70G-40": [("Wheat flour", 2.2), ("Palm olein", 0.5), ("LDPE film", 0.08), ("Corrugated board", 0.15)],
                   "RR-TP-70G-50": [("Tomato concentrate", 3.0), ("Corrugated board", 0.15)],
                   "SV-CUBE-100": [("Palm olein", 0.06), ("LDPE film", 0.02)],
                   "CV-MILK-400": [("Milk powder", 0.4), ("LDPE film", 0.015)]}
            for sku, lines in bom.items():
                for m, kg in lines:
                    s.add(BomLine(org_id=org_id, sku=sku, material_id=mats[m].id, kg_per_unit=kg))
            s.add(EmissionZone(org_id=org_id, name="Apapa-Oshodi congestion corridor", min_lat=6.43, min_lon=3.32, max_lat=6.56, max_lon=3.38, multiplier=1.35,
                               source="Sample: replace with your fleet telematics idle-time factor"))
            s.add(EmissionZone(org_id=org_id, name="Kano city approach", min_lat=11.95, min_lon=8.45, max_lat=12.08, max_lon=8.60, multiplier=1.1, source="Sample"))

        # ------------------------------------------------------------ F8 stockout telemetry
        if "stockout" in modules and not s.execute(select(ShelfObservation.id).where(ShelfObservation.org_id == org_id)).first():
            skus = ["CW-DET-900", "KF-50CL-12", "BS-BAR-6", "MN-70G-40", "SV-CUBE-100", "CV-MILK-400"]
            prof = [0, 0, 0, 0, 0, 0, 0.2, 0.5, 0.8, 1.0, 1.1, 1.2, 1.4, 1.3, 1.2, 1.2, 1.4, 1.7, 1.9, 1.6, 1.0, 0.5, 0.1, 0]
            pos_rows, obs_rows = [], []
            hot = {(stores[1].id, "KF-50CL-12"), (stores[4].id, "CW-DET-900"), (stores[6].id, "SV-CUBE-100")}
            for st in stores:
                s.add(EdgeDevice(org_id=org_id, store_id=st.id, code=f"CAM-{st.code}", key_hash=sha256(f"demo-{st.code}"), last_seen_at=now - timedelta(minutes=r.randint(5, 200))))
                for sku in skus:
                    cap = r.choice([24, 36, 48])
                    rate = r.uniform(0.5, 1.6)
                    units = float(cap)
                    t = (now - timedelta(days=21)).replace(minute=0)
                    notice = r.uniform(0.08, 0.3)                     # how quickly this store's staff spot a low shelf
                    while t <= now:
                        local = (t.hour + 1) % 24
                        lam = rate * prof[local]
                        sold = min(units, max(0, round(r.gauss(lam, math.sqrt(lam))) if lam > 0 else 0))
                        units -= sold
                        if sold:
                            pos_rows.append(PosHourly(org_id=org_id, store_id=st.id, sku=sku, hour=t, units=sold))
                        if local in (8, 12, 16, 20):
                            obs_rows.append(ShelfObservation(org_id=org_id, store_id=st.id, sku=sku, observed_at=t + timedelta(minutes=5), units_visible=max(0, units + r.choice([0, 0, -1, 1])),
                                                             capacity=cap, confidence=round(r.uniform(0.85, 0.99), 2)))
                        quiet = (st.id, sku) in hot and now - t < timedelta(hours=10)
                        if not quiet and ((local == 7 and units < cap * 0.6 and r.random() < 0.9) or (8 <= local <= 20 and units < cap * 0.3 and r.random() < notice)):
                            units = float(cap)                           # a morning fill, then whenever someone notices
                        t += timedelta(hours=1)
                    if (st.id, sku) in hot:
                        last = max((o for o in obs_rows if o.store_id == st.id and o.sku == sku), key=lambda o: o.observed_at)
                        last.units_visible = 2.0
            s.add_all(pos_rows)
            s.add_all(obs_rows)
            out["shelf_counts"], out["pos_rows"] = len(obs_rows), len(pos_rows)

    # ---------------------------------------------------------------- engines (outside the bulk transaction)
    from .engines import cash, counterfeit, emissions, field, mesh, promotions, retailers, stockout

    if "retailers" in modules or "field" in modules:
        res = retailers.resolve(org_id, "sample-data")
        out["retailers"] = res["retailers"]
        with session_scope() as s:
            recs = {x.source_ref: x.retailer_id for x in s.execute(select(RetailerRecord).where(RetailerRecord.org_id == org_id, RetailerRecord.source == "agent")).scalars()}
            for c in s.execute(select(Capture).where(Capture.org_id == org_id, Capture.retailer_id.is_(None))).scalars():
                c.retailer_id = recs.get(c.client_id)
        retailers.resolve(org_id, "sample-data")
        field.rescore(org_id)
    if registry_rows:
        counterfeit.create_registry(org_id, "Agbara plant - Q4 2026 release", "Agbara, Ogun State", registry_rows, "sample-data")
        with session_scope() as s:
            codes = [b.code for b in s.execute(select(Batch).where(Batch.org_id == org_id)).scalars()]
            agent_ids = [a.id for a in s.execute(select(Agent).where(Agent.org_id == org_id)).scalars()]
        t0 = now - timedelta(days=6)
        scans = []
        dest = {rw["code"]: rw["region"] for rw in registry_rows}
        reg_by_code = {x[0]: x for x in REGIONS}
        normal = [c for c in codes if c != "NG-88231-X" and c != registry_rows[51]["code"]]
        for i in range(380):
            code = r.choice(normal)
            rc = reg_by_code[dest[code]] if r.random() < 0.99 else r.choice(REGIONS)      # batches are sold where they were shipped
            lat, lon = _jit(r, rc[2], rc[3], 4000)
            scans.append((t0 + timedelta(minutes=r.randint(0, 6 * 24 * 60)), code, lat, lon, rc[1], r.choice(["agent", "agent", "consumer", "retailer"])))
        hit = now - timedelta(hours=3)
        scans += [(hit, "NG-88231-X", 6.4541, 3.3947, "Idumota market, Lagos Island", "agent"),
                  (hit + timedelta(minutes=38), "NG-88231-X", 12.0022, 8.5920, "Kurmi market, Kano", "consumer"),
                  (now - timedelta(days=2, hours=4), "NG-40404-Z", 6.52, 3.37, "Mushin, Lagos", "consumer"),
                  (now - timedelta(days=1, hours=8), "NG-11111-Q", 4.80, 7.02, "Mile 1, Port Harcourt", "agent"),
                  (now - timedelta(hours=20), "NG-90001-Z", 9.07, 7.47, "Wuse Market, Abuja", "retailer")]
        exp = next((rw["code"] for rw in registry_rows if (datetime.fromisoformat(rw["expires_at"]) < now)), None)
        if exp:
            scans.append((now - timedelta(hours=30), exp, 7.38, 3.93, "Dugbe, Ibadan", "agent"))
        div = registry_rows[51]["code"]
        scans.append((now - timedelta(hours=11), div, 4.83, 7.01, "Rumuokoro, Port Harcourt", "agent"))
        for t, code, lat, lon, place, src in sorted(scans):
            counterfeit.record_scan(org_id, code, source=src, agent_id=r.choice(agent_ids) if src == "agent" else None, lat=lat, lon=lon, place=place, scanned_at=t)
        with session_scope() as s:
            al = s.execute(select(CounterfeitAlert).where(CounterfeitAlert.org_id == org_id).order_by(CounterfeitAlert.detected_at)).scalars().all()
            for a in al:
                a.detection_seconds = float(r.randint(40, 900)) if a.kind == "geo_conflict" else float(r.randint(30, 400))
            for a in al[:-3]:
                if a.kind in ("unknown_code",):
                    a.status, a.resolved_at, a.note = "confirmed_fake", now - timedelta(hours=10), "Field rep bought a sample; printing differs from genuine stock."
                elif a.kind == "expired":
                    a.status = "dispatched"
            out["counterfeit_alerts"] = len(al)
    if "cash" in modules:
        out["cash"] = cash.reconcile(org_id, "sample-data")
    if "mesh" in modules:
        with session_scope() as s:
            prods = {p.slug: p.id for p in s.execute(select(DataProduct).where(DataProduct.org_id == org_id)).scalars()}
        if prods and not out.get("mesh_loaded"):
            ng_names = {p[0]: p[1] for p in PRODUCTS}
            ng, gh, eu, ng_inv, eu_inv = [], [], [], [], []
            gh_map = {"CW-DET-900": ("APX-DET-0900", "Clearwave Det. 900g"), "MN-70G-40": ("APX-NDL-40", "Mamas Noodles 70g carton 40"),
                      "RR-TP-70G-50": ("APX-TP-050", "Redripe tomato paste 70g x50"), "KF-50CL-12": ("APX-KF-035", "Kola Fizz 35cl x12")}   # last one: different pack
            eu_map = {"SV-CUBE-100": ("NL-55120", "Savora stock cubes 100 pcs"), "CV-MILK-400": ("NL-71004", "Cream Valley milk powder 400 g")}
            for d in range(90, 0, -1):
                day = (now - timedelta(days=d)).date().isoformat()
                for sku, name, *_rest in PRODUCTS:
                    price = _rest[3] / 100
                    for mk in ("Lagos", "Abuja", "Kano", "Port Harcourt"):
                        u = max(0, round(r.gauss(120, 30) * (1.4 if mk == "Lagos" else 1.0)))
                        ng.append({"date": day, "sku": sku, "name": name, "market": f"Nigeria - {mk}", "warehouse": f"{mk} depot", "revenue": u * price * 0.92,
                                   "cost": u * _rest[4] / 100 * 0.97, "units": u})
                pn = {p[0]: (p[5] / 100, p[6] / 100) for p in PRODUCTS}
                for nsku, (lsku, lname) in gh_map.items():
                    u = max(0, round(r.gauss(60, 15)))
                    gh.append({"date": day, "sku": lsku, "name": lname, "market": "Ghana", "warehouse": "Tema DC", "revenue": round(u * pn[nsku][0] / 112 * 1.08, 2),
                               "cost": round(u * pn[nsku][1] / 112 * 1.05, 2), "units": u, "currency": "GHS"})
                for nsku, (lsku, lname) in eu_map.items():
                    u = max(0, round(r.gauss(40, 10)))
                    eu.append({"date": day, "sku": lsku, "name": lname, "market": "Netherlands", "warehouse": "Rotterdam DC", "revenue": round(u * pn[nsku][0] / 1720 * 2.4, 2),
                               "cost": round(u * pn[nsku][1] / 1720 * 1.9, 2), "units": u, "currency": "EUR"})
            for sku, *_x in PRODUCTS:
                for wh in ("Lagos depot", "Abuja depot", "Kano depot", "Port Harcourt depot"):
                    dd = r.uniform(60, 180)
                    ng_inv.append({"date": (now - timedelta(days=1)).date().isoformat(), "sku": sku, "warehouse": wh, "stock_units": round(dd * r.choice([2, 4, 6, 9, 14, 21])),
                                   "daily_demand": round(dd, 1)})
            for lsku, lname in eu_map.values():
                eu_inv.append({"date": (now - timedelta(days=1)).date().isoformat(), "sku": lsku, "name": lname, "warehouse": "Rotterdam DC", "stock_units": round(r.uniform(200, 900)),
                               "daily_demand": round(r.uniform(35, 45), 1)})
            for slug, rows in (("ng_daily_sales", ng), ("gh_sales", gh), ("eu_sales", eu), ("ng_depot_stock", ng_inv), ("eu_inventory", eu_inv)):
                mesh.load(org_id, prods[slug], rows, "sample-data")
            for slug in ("ng_daily_sales", "ng_depot_stock", "eu_sales"):
                try:
                    mesh.certify(org_id, prods[slug], "sample-data")
                except ValueError:
                    pass
    if "promotions" in modules:
        promotions.fit(org_id, "sample-data")
        with session_scope() as s:
            st = s.execute(select(Store).where(Store.org_id == org_id).order_by(Store.code)).scalars().first()
            reg = st.region_id if st else None
        with session_scope() as s:
            has_promos = s.execute(select(Promotion.id).where(Promotion.org_id == org_id)).first() is not None
        if reg and not has_promos:
            today = now.date()
            for sku, depth, a, b in (("CW-DET-900", 0.15, -16, -10), ("KF-50CL-12", 0.2, -2, 4), ("BS-BAR-6", 0.1, 5, 11)):
                try:
                    promotions.create(org_id, {"sku": sku, "region_id": reg, "depth": depth, "starts": (today + timedelta(days=a)).isoformat(),
                                               "ends": (today + timedelta(days=b)).isoformat()}, "sample-data")
                except ValueError:
                    pass
            promotions.evaluate(org_id)
    if "emissions" in modules:
        with session_scope() as s:
            has = s.execute(select(Shipment.id).where(Shipment.org_id == org_id)).first()
            codes = [b.code for b in s.execute(select(Batch).where(Batch.org_id == org_id)).scalars()][:80]
        if not has:
            rows = []
            plant = (6.6380, 3.0870)                     # Agbara
            apapa = (6.4400, 3.3650)
            for i in range(40):                          # inbound: sea to Apapa, then road to the plant through the congested corridor
                mat = r.choice(["Surfactant blend", "PET resin", "Milk powder", "Wheat flour", "Tomato concentrate"])
                w = r.randint(18, 26) * 1000
                dep = now - timedelta(days=r.randint(5, 300))
                rows.append({"bol": f"MSCU{r.randint(10**6, 10**7 - 1)}", "leg": "inbound", "mode": "sea", "origin": "Rotterdam", "destination": "Apapa", "weight_kg": w,
                             "declared_km": 7900, "departed_at": dep.isoformat(), "sku": ""})
                pts = [apapa]
                for k in range(1, 25):
                    f = k / 24
                    pts.append((apapa[0] + (plant[0] - apapa[0]) * f + r.gauss(0, 0.004), apapa[1] + (plant[1] - apapa[1]) * f + r.gauss(0, 0.004)))
                rows.append({"bol": f"TRK-IN-{i:04d}", "leg": "inbound", "mode": "road", "origin": "Apapa port", "destination": "Agbara plant", "weight_kg": w,
                             "departed_at": (dep + timedelta(days=24)).isoformat(), "route": pts})
            for i in range(90):                          # outbound: plant to regional depots
                code, name, lat, lon, _rad = r.choice(REGIONS[1:] + REGIONS[:1])
                sku = r.choice(PRODUCTS)
                units = r.randint(600, 1800)
                dep = now - timedelta(days=r.randint(1, 300))
                row = {"bol": f"WB-{i:05d}", "leg": "outbound", "mode": "road", "origin": "Agbara plant", "destination": f"{name} depot", "sku": sku[0],
                       "batch_code": r.choice(codes) if codes else "", "units": units, "weight_kg": round(units * sku[7]), "departed_at": dep.isoformat()}
                if i % 4 == 0:
                    row["origin_lat"], row["origin_lon"], row["dest_lat"], row["dest_lon"] = plant[0], plant[1], lat, lon         # estimated
                else:
                    pts = [plant]
                    for k in range(1, 40):
                        f = k / 39
                        pts.append((plant[0] + (lat - plant[0]) * f + r.gauss(0, 0.02) * math.sin(f * math.pi), plant[1] + (lon - plant[1]) * f + r.gauss(0, 0.02) * math.sin(f * math.pi)))
                    row["route"] = pts
                rows.append(row)
            emissions.load_shipments(org_id, rows, "sample-data")
    if "stockout" in modules:
        out["stockout_model"] = stockout.train(org_id, "sample-data")
        out["stockout"] = stockout.predict(org_id, "sample-data")
        out["stockout_backtest"] = stockout.backtest(org_id)
    return out
