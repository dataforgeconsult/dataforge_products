"""Realistic sample data for an OpenGov Pulse workspace (Nigerian federal + state context). Deterministic per org."""
from __future__ import annotations

import random
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, select

from .db import (Agency, Anomaly, BillEvent, Bill, BoardMember, BudgetLine, Case, Contract, Court, Document, Facility, FacilityStat, Grievance, Jurisdiction,
                 Member, Org, Outbreak, Project, PublicComment, ReferencePrice, Ruling, Sitting, Survey, SurveyResponse, Tender, Vendor, VendorPayment, Vote,
                 session_scope, utcnow)

STATES = [("LA", "Lagos", 15_400_000, 6.52, 3.37), ("KN", "Kano", 15_000_000, 12.0, 8.52), ("RI", "Rivers", 7_300_000, 4.82, 7.03),
          ("EN", "Enugu", 4_400_000, 6.45, 7.5), ("KD", "Kaduna", 8_300_000, 10.52, 7.44), ("FC", "FCT Abuja", 3_600_000, 9.07, 7.49)]
AGENCIES = [("MOH", "Ministry of Health", "executive", "health"), ("MOE", "Ministry of Education", "executive", "education"),
            ("MWI", "Ministry of Works and Infrastructure", "executive", "infrastructure"), ("MOD", "Ministry of Defence", "executive", "defense"),
            ("PWR", "Power Distribution Authority", "executive", "infrastructure"), ("WTR", "Water Corporation", "executive", "infrastructure"),
            ("LGA", "Local Government Service Commission", "executive", "general"), ("RDA", "Roads Maintenance Agency", "executive", "infrastructure"),
            ("NASS", "National Assembly", "legislative", "general"), ("JUD", "Judiciary", "judicial", "general")]
FIRST = ["Adaeze", "Tunde", "Chinedu", "Funmilayo", "Ibrahim", "Ngozi", "Olumide", "Aisha", "Emeka", "Yetunde", "Kelechi", "Bisi", "Musa", "Halima",
         "Segun", "Amaka", "Femi", "Zainab", "Obinna", "Toyin", "Garba", "Uche", "Bola", "Hauwa"]
LAST = ["Okafor", "Adeyemi", "Bello", "Eze", "Ogunleye", "Abubakar", "Nwosu", "Balogun", "Okeke", "Lawal", "Obi", "Adebayo", "Danjuma", "Uche", "Sani", "Yusuf"]
DRUGS = [("Paracetamol 500mg (100 tabs)", "pack", 1420, "MSH International Price Guide (adjusted)"), ("Amoxicillin 250mg (100 caps)", "pack", 9800, "MSH International Price Guide (adjusted)"),
         ("Insulin soluble 100IU/ml 10ml", "vial", 14200, "NAFDAC / BPP reference list"), ("Artemether-lumefantrine 20/120 (24)", "pack", 2600, "Global Fund PPM"),
         ("Oral rehydration salts sachet", "sachet", 120, "UNICEF supply catalogue"), ("Surgical gloves (box of 100)", "box", 6500, "BPP reference list")]
MATERIALS = [("Cement 50kg", "bag", 9500, "BPP price list"), ("Reinforcement bar 12mm", "tonne", 1_150_000, "BPP price list"),
             ("Laterite fill", "m3", 8500, "State works schedule of rates"), ("Asphalt wearing course", "m3", 185_000, "State works schedule of rates")]
PARTIES = ["APC", "PDP", "LP", "NNPP", "APGA"]
BILLS = ["Freedom of Information (Amendment) Bill", "Whistleblower Protection Bill", "Public Procurement (Amendment) Bill", "Primary Healthcare Funding Bill",
         "Electricity Act (Amendment) Bill", "Basic Education Financing Bill", "Data Protection (Amendment) Bill", "Fiscal Responsibility (Amendment) Bill",
         "Climate Change Fund Bill", "Out-of-School Children Bill", "Road Safety Corps (Amendment) Bill", "Local Government Autonomy Bill",
         "Police Trust Fund (Amendment) Bill", "Startup (Amendment) Bill", "Mental Health Services Bill", "Gender Equality Bill",
         "Tax Administration Reform Bill", "Open Contracting Bill"]
TOPICS = ["land", "contract", "employment", "election", "criminal", "family", "commercial", "tenancy", "human rights", "tax"]
COURTS = [("High Court of Lagos State, Ikeja", "High Court", 24), ("Magistrate Court, Yaba", "Magistrate Court", 9), ("Federal High Court, Lagos", "Federal High Court", 12),
          ("Customary Court, Enugu", "Customary Court", 6), ("Sharia Court of Appeal, Kano", "Sharia Court", 5), ("High Court of Rivers State", "High Court", 15),
          ("National Industrial Court, Abuja", "National Industrial Court", 8), ("Court of Appeal, Abuja Division", "Court of Appeal", 10)]


def seed_org(org_id: str, modules: list[str]) -> dict[str, Any]:
    r = random.Random(hash(org_id) % 100_000)
    now = utcnow()
    out: dict[str, Any] = {}
    with session_scope() as s:
        for M in (Vote, BillEvent, PublicComment, Bill, Sitting, Member, VendorPayment, Contract, Tender, Vendor, BudgetLine, ReferencePrice, Project,
                  FacilityStat, Facility, Outbreak, Ruling, Case, Court, Grievance, SurveyResponse, Survey, Document, BoardMember, Anomaly, Agency, Jurisdiction):
            s.execute(delete(M).where(M.org_id == org_id))
        o = s.get(Org, org_id)
        js = []
        for code, name, pop, lat, lon in STATES[: 1 if o.plan == "pilot" else 6]:
            j = Jurisdiction(org_id=org_id, code=code, name=name, level="state", population=pop, lat=lat, lon=lon)
            s.add(j)
            js.append(j)
        s.flush()
        ags = []
        for code, name, arm, sector in AGENCIES:
            exp = [{"dataset": "budget-execution", "cadence_days": 31}, {"dataset": "contracts", "cadence_days": 31}] if arm == "executive" else []
            if code == "JUD":
                exp = [{"dataset": "court-cases", "cadence_days": 92}]
            if code == "NASS":
                exp = [{"dataset": "bills", "cadence_days": 14}]
            a = Agency(org_id=org_id, jurisdiction_id=js[0].id, code=code, name=name, arm=arm, sector=sector, contact_email=f"{code.lower()}@gov.example.ng",
                       grievance_sla_days=30 if code != "PWR" else 14, expected_datasets=exp)
            s.add(a)
            ags.append(a)
        s.flush()
        exec_ags = [a for a in ags if a.arm == "executive"]
        by_sector = {a.sector: a for a in exec_ags}

        # ---------------- executive
        if "executive" in modules:
            for fy in (now.year - 1, now.year):
                for a in exec_ags:
                    approp = r.uniform(8e9, 60e9)
                    for prog, share in (("Capital projects", 0.6), ("Recurrent operations", 0.4)):
                        for m in range(1, 13):
                            if fy == now.year and m > now.month:
                                continue
                            rel = approp * share / 12 * r.uniform(0.5, 0.95)
                            act = rel * r.uniform(0.55, 0.98)
                            if a.code == "LGA" and fy == now.year - 1 and m == 12:
                                act = rel * 3.4          # year-end rush -> budget_drift
                            if a.code == "RDA" and fy == now.year:
                                act = rel * 1.12          # overspend vs release
                            s.add(BudgetLine(org_id=org_id, agency_id=a.id, jurisdiction_id=a.jurisdiction_id, fiscal_year=fy, period=f"{fy}-{m:02d}",
                                             sector=a.sector, programme=prog, economic_class="capital" if "Capital" in prog else "recurrent",
                                             appropriated=approp * share / 12, released=rel, actual=act))
            for item, unit, price, src in DRUGS:
                s.add(ReferencePrice(org_id=org_id, item=item, unit=unit, price=price, sector="health", source=src, tolerance=0.25))
            for item, unit, price, src in MATERIALS:
                s.add(ReferencePrice(org_id=org_id, item=item, unit=unit, price=price, sector="infrastructure", source=src, tolerance=0.2))
            vendors = []
            for i in range(70):
                nm = f"{r.choice(['Apex', 'Sahel', 'Delta', 'Unity', 'Crown', 'Zenith', 'Prime', 'Bright', 'Royal', 'Golden', 'Eko', 'Arewa', 'Niger'])} " \
                     f"{r.choice(['Pharma', 'Medical Supplies', 'Construction', 'Engineering', 'Ventures', 'Global Services', 'Contractors', 'Logistics', 'Technologies'])} {r.choice(['Ltd', 'Nig. Ltd', 'Limited', 'Enterprises'])}"
                reg = now - timedelta(days=r.randint(400, 6000))
                directors = [f"{r.choice(FIRST)} {r.choice(LAST)}" for _ in range(r.randint(1, 3))]
                v = Vendor(org_id=org_id, name=nm, reg_no=f"RC{r.randint(100000, 1999999)}", registered_on=reg, address=f"{r.randint(1, 120)} {r.choice(['Allen Avenue', 'Adeola Odeku Street', 'Ahmadu Bello Way', 'Aminu Kano Crescent', 'Aba Road'])}, {r.choice(['Lagos', 'Abuja', 'Kano', 'Port Harcourt'])}",
                           directors=directors)
                s.add(v)
                vendors.append(v)
            # related-party ring: three companies, one director
            ring_dir = "Alhaji Musa Danjuma"
            for v in vendors[:3]:
                v.directors = [ring_dir, f"{r.choice(FIRST)} {r.choice(LAST)}"]
            vendors[5].registered_on = now - timedelta(days=200)        # will be "new" relative to some awards
            vendors[9].debarred = True
            s.flush()
            n_c = 0

            def contract(a, v, title, sector, category, method, value, awarded, item="", unit="", qty=None, unit_price=None, bidders=None, classification="public"):
                nonlocal n_c
                n_c += 1
                ref = f"{a.code}/{awarded.year}/{n_c:04d}"
                t = Tender(org_id=org_id, agency_id=a.id, ref="T-" + ref, title=title, sector=sector, category=category, method=method,
                           estimated_value=value * r.uniform(0.9, 1.1), published_at=awarded - timedelta(days=r.randint(30, 70)),
                           closing_at=awarded - timedelta(days=r.randint(5, 20)), bidders=bidders if bidders is not None else r.randint(2, 9), status="awarded")
                s.add(t)
                s.flush()
                c = Contract(org_id=org_id, tender_id=t.id, agency_id=a.id, vendor_id=v.id, ref=ref, title=title, sector=sector, category=category, method=method,
                             item=item, unit=unit, quantity=qty, unit_price=unit_price, value=value, bidders=t.bidders, awarded_at=awarded,
                             classification=classification)
                s.add(c)
                s.flush()
                for k in range(r.randint(1, 3)):
                    s.add(VendorPayment(org_id=org_id, contract_id=c.id, vendor_id=v.id, agency_id=a.id, amount=value / 3 * r.uniform(0.8, 1.0),
                                        paid_at=awarded + timedelta(days=30 * (k + 1)), ref=f"PV-{n_c}-{k}"))
                return c
            pharma = [v for v in vendors if "Pharma" in v.name or "Medical" in v.name] or vendors[:8]
            builders = [v for v in vendors if any(x in v.name for x in ("Construction", "Engineering", "Contractors"))] or vendors[8:20]
            for i in range(220):
                awarded = now - timedelta(days=r.randint(0, 420))
                if r.random() < 0.4 and "health" in by_sector:
                    item, unit, price, _ = r.choice(DRUGS)
                    qty = r.choice([500, 1000, 2500, 5000, 10000])
                    up = price * r.uniform(0.85, 1.2) * (r.choice([1, 1, 1, 1, 1.45, 1.8]) if i % 7 == 0 else 1)
                    contract(by_sector["health"], r.choice(pharma), f"Supply of {item}", "health", "goods", "open", qty * up, awarded, item, unit, qty, up)
                else:
                    a = r.choice(exec_ags)
                    item, unit, price, _ = r.choice(MATERIALS)
                    qty = r.choice([200, 800, 2000, 5000]) if unit != "tonne" else r.choice([20, 60, 150])
                    up = price * r.uniform(0.9, 1.15)
                    method = r.choices(["open", "selective", "direct"], [0.75, 0.15, 0.10])[0]
                    bidders = 1 if r.random() < 0.08 else None
                    contract(a, r.choice(builders), f"Supply of {item} for {r.choice(['road rehabilitation', 'school renovation', 'PHC upgrade', 'drainage works'])}",
                             a.sector if a.sector != "general" else "infrastructure", "goods", method, qty * up, awarded, item, unit, qty, up, bidders)
            # splitting: 4 awards just under threshold, same vendor/agency, 3 weeks
            sv = builders[0]
            base = now - timedelta(days=60)
            for k in range(4):
                contract(by_sector.get("infrastructure", exec_ags[0]), sv, f"Rehabilitation of drainage, Lot {k + 1}", "infrastructure", "works", "selective",
                         r.uniform(44e6, 49.5e6), base + timedelta(days=k * 6))
            # related-party ring wins
            for v in vendors[:3]:
                contract(by_sector.get("education", exec_ags[0]), v, "Supply of classroom furniture", "education", "goods", "open", r.uniform(80e6, 140e6),
                         now - timedelta(days=r.randint(20, 200)))
            # new vendor large award
            contract(by_sector.get("health", exec_ags[0]), vendors[5], "Hospital equipment (emergency)", "health", "goods", "direct", 380e6, now - timedelta(days=150))
            # debarred vendor
            contract(by_sector.get("infrastructure", exec_ags[0]), vendors[9], "Street lighting maintenance", "infrastructure", "services", "open", 72e6, now - timedelta(days=40))
            # paid before award + overpaid
            c = contract(by_sector.get("education", exec_ags[0]), r.choice(builders), "Renovation of 12 classrooms", "education", "works", "open", 96e6, now - timedelta(days=90))
            s.add(VendorPayment(org_id=org_id, contract_id=c.id, vendor_id=c.vendor_id, agency_id=c.agency_id, amount=40e6, paid_at=c.awarded_at - timedelta(days=12), ref="PV-EARLY"))
            # defence: restricted + public non-classified
            if "MOD" in {a.code for a in ags}:
                mod = next(a for a in ags if a.code == "MOD")
                for k in range(8):
                    contract(mod, r.choice(builders), r.choice(["Barracks accommodation renovation", "Supply of uniforms", "Medical supplies for military hospitals", "Vehicle maintenance"]),
                             "defense", "goods", "open", r.uniform(120e6, 900e6), now - timedelta(days=r.randint(10, 400)))
                contract(mod, r.choice(builders), "Classified equipment (not published)", "defense", "goods", "restricted", 4.2e9, now - timedelta(days=30),
                         classification="restricted")
            out["contracts"] = n_c

        # ---------------- infrastructure + defence projects
        if {"infrastructure", "defense"} & set(modules) or "executive" in modules:
            vs = s.execute(select(Vendor).where(Vendor.org_id == org_id)).scalars().all()
            for i in range(34):
                sector = "defense" if i >= 28 else "infrastructure"
                a = by_sector.get(sector, exec_ags[0])
                kind = r.choice(["road", "bridge", "borehole", "school block", "PHC centre", "drainage"]) if sector == "infrastructure" else "barracks"
                start = now - timedelta(days=r.randint(120, 900))
                dur = r.randint(180, 720)
                budget = r.uniform(150e6, 6e9)
                health = r.random()
                progress = min(100, ((now - start).days / dur) * 100 * (r.uniform(0.85, 1.1) if health > 0.25 else r.uniform(0.2, 0.5)))
                status = "completed" if progress >= 100 else ("stalled" if health < 0.1 else "ongoing")
                cost = budget * (progress / 100) * (r.uniform(0.95, 1.08) if health > 0.2 else r.uniform(1.3, 1.9))
                j = r.choice(js)
                s.add(Project(org_id=org_id, agency_id=a.id, jurisdiction_id=j.id, vendor_id=r.choice(vs).id if vs else None,
                              name=f"{kind.title()} {'construction' if kind not in ('borehole',) else 'drilling'}, {j.name} #{i + 1}", sector=sector, kind=kind, budget=budget,
                              cost_to_date=cost, planned_start=start, planned_end=start + timedelta(days=dur), actual_start=start + timedelta(days=r.randint(0, 60)),
                              actual_end=now - timedelta(days=r.randint(1, 60)) if status == "completed" else None, progress_pct=round(min(progress, 100), 1), status=status,
                              lat=(j.lat or 9) + r.uniform(-0.6, 0.6), lon=(j.lon or 7) + r.uniform(-0.6, 0.6),
                              inspections=[{"at": (now - timedelta(days=r.randint(5, 200))).isoformat(), "quality": r.randint(2 if health < 0.25 else 3, 5), "note": ""}
                                           for _ in range(r.randint(0, 3))]))

        # ---------------- health
        if "health" in modules:
            for i in range(18):
                j = r.choice(js)
                f = Facility(org_id=org_id, kind="hospital" if i < 8 else "phc", name=f"{'General Hospital' if i < 8 else 'Primary Health Centre'}, {j.name} {i + 1}",
                             jurisdiction_id=j.id, level="secondary" if i < 8 else "primary", capacity=r.randint(80, 400) if i < 8 else r.randint(8, 30),
                             lat=(j.lat or 9) + r.uniform(-.5, .5), lon=(j.lon or 7) + r.uniform(-.5, .5))
                s.add(f)
                s.flush()
                for m in range(6):
                    per = (now - timedelta(days=30 * (5 - m))).strftime("%Y-%m")
                    s.add(FacilityStat(org_id=org_id, facility_id=f.id, period=per, metrics={"occupancy": round(r.uniform(0.45, 0.98), 2),
                                       "doctors": r.randint(3, 40) if i < 8 else r.randint(0, 2), "nurses": r.randint(10, 120) if i < 8 else r.randint(2, 8),
                                       "outpatients": r.randint(800, 9000)}))
            for d in ["Lassa fever", "Cholera", "Measles", "Meningitis", "Diphtheria", "Mpox", "Cholera", "Lassa fever"]:
                al = now - timedelta(days=r.randint(5, 300))
                s.add(Outbreak(org_id=org_id, disease=d, jurisdiction_id=r.choice(js).id, alerted_at=al, responded_at=al + timedelta(hours=r.uniform(6, 120)),
                               cases=r.randint(4, 300), deaths=r.randint(0, 20)))

        # ---------------- education
        if "education" in modules:
            for i in range(90):
                j = js[i % len(js)]
                stud = r.randint(300, 2400)
                f = Facility(org_id=org_id, kind="school", name=f"{r.choice(['Government', 'Community', 'Model', 'Unity'])} {r.choice(['Primary', 'Junior Secondary', 'Senior Secondary'])} School {i + 1}, {j.name}",
                             jurisdiction_id=j.id, level="senior", capacity=stud)
                s.add(f)
                s.flush()
                wealth = {"LA": 1.5, "FC": 1.4, "RI": 1.1, "EN": 0.95, "KD": 0.85, "KN": 0.8}.get(j.code, 1.0)
                for t, per in enumerate([f"{now.year - 1}-T3", f"{now.year}-T1", f"{now.year}-T2"]):
                    teachers = max(5, int(stud / r.uniform(25, 70)))
                    cands = int(stud * 0.18)
                    s.add(FacilityStat(org_id=org_id, facility_id=f.id, period=per, metrics={
                        "funding": round(stud * 60000 * wealth * r.uniform(0.7, 1.2)), "teachers": teachers, "teacher_attendance": round(r.uniform(0.72, 0.97), 3),
                        "candidates": cands, "passes": int(cands * min(0.95, r.uniform(0.35, 0.7) * wealth + t * 0.02)), "infra_score": round(r.uniform(1.5, 4.8) * min(wealth, 1.2), 1)}))

        # ---------------- legislative
        if "legislative" in modules:
            ms = []
            for i in range(45):
                m = Member(org_id=org_id, name=f"Hon. {r.choice(FIRST)} {r.choice(LAST)}", party=r.choices(PARTIES, [0.45, 0.3, 0.12, 0.08, 0.05])[0],
                           constituency=f"{r.choice([j.name for j in js])} {r.choice(['Central', 'North', 'South', 'East', 'West'])}", chamber="house")
                s.add(m)
                ms.append(m)
            s.flush()
            reliability = {m.id: r.uniform(0.45, 0.98) for m in ms}
            for d in range(70):
                s.add(Sitting(org_id=org_id, chamber="house", date=now - timedelta(days=d * 4), present=[m.id for m in ms if r.random() < reliability[m.id]]))
            from .engines.legislative import STAGES

            for i, title in enumerate(BILLS):
                intro = now - timedelta(days=r.randint(30, 600))
                reach = r.randint(0, len(STAGES) - 1)
                status = "assented" if STAGES[reach] == "assent" else ("passed" if STAGES[reach] == "passed" else "active")
                if r.random() < 0.1:
                    status = "withdrawn"
                b = Bill(org_id=org_id, number=f"HB {r.randint(100, 2400)}", title=title, summary=f"A Bill for an Act to provide for {title.lower().replace(' bill', '')} and related matters.",
                         sponsor_id=r.choice(ms).id, chamber="house", stage=STAGES[reach], status=status, topics=[r.choice(["governance", "health", "education", "economy", "justice", "environment"])],
                         introduced_at=intro, last_action_at=intro + timedelta(days=reach * 20), comments_open=status == "active" and reach >= 2,
                         comment_deadline=now + timedelta(days=21) if status == "active" else None)
                s.add(b)
                s.flush()
                for k in range(reach + 1):
                    s.add(BillEvent(org_id=org_id, bill_id=b.id, stage=STAGES[k], kind="stage", at=intro + timedelta(days=k * 20)))
                    if STAGES[k] in ("second_reading", "third_reading"):
                        casts = {}
                        for m in ms:
                            if r.random() > reliability[m.id]:
                                casts[m.id] = "absent"
                            else:
                                lean = 0.75 if m.party == "APC" else 0.45
                                casts[m.id] = r.choices(["yes", "no", "abstain"], [lean, 1 - lean - 0.05, 0.05])[0]
                        yes = sum(1 for c in casts.values() if c == "yes")
                        no = sum(1 for c in casts.values() if c == "no")
                        s.add(Vote(org_id=org_id, bill_id=b.id, stage=STAGES[k], held_at=intro + timedelta(days=k * 20), result="passed" if yes > no else "failed", casts=casts))
                if b.comments_open:
                    for c in range(r.randint(4, 18)):
                        txt = r.choice(["I support this bill, it is long overdue for our state.", "We oppose this, it will hurt small businesses. Contact me on 08031234567.",
                                        "Please consider rural communities in the implementation.", "Good bill but the penalties are too weak.",
                                        "Reject it, the consultation was inadequate.", "I welcome the transparency provisions. Mr Tunde Bakare agrees."])
                        from .engines.common import redact, sentiment

                        red, n = redact(txt)
                        s.add(PublicComment(org_id=org_id, bill_id=b.id, text=red, stance=sentiment(red), region=r.choice([j.name for j in js]),
                                            status=r.choice(["published", "published", "pending"]), redactions=n))
            out["bills"] = len(BILLS)

        # ---------------- judicial
        if "judicial" in modules:
            cts = []
            for name, ctype, judges in COURTS:
                c = Court(org_id=org_id, name=name, court_type=ctype, judges=judges, jurisdiction_id=js[0].id)
                s.add(c)
                cts.append(c)
            s.flush()
            speed = {"Magistrate Court": 9, "Customary Court": 5, "Sharia Court": 7, "High Court": 20, "Federal High Court": 26, "National Industrial Court": 14, "Court of Appeal": 30}
            rows = []
            for i in range(2600):
                c = r.choice(cts)
                filed = now - timedelta(days=r.randint(0, 6 * 365))
                months = r.expovariate(1 / speed[c.court_type])
                disposed = filed + timedelta(days=months * 30.44)
                cat = r.choice(["civil", "criminal", "land", "commercial", "family", "labour", "election"])
                if disposed < now:
                    rows.append(Case(org_id=org_id, court_id=c.id, case_ref=f"S/{r.randint(1, 9999)}/{filed.year}", category=cat, topic=r.choice(TOPICS),
                                     judge=f"Justice {r.choice(FIRST)[0]}. {r.choice(LAST)}", filed_at=filed, disposed_at=disposed, status="disposed",
                                     adjournments=r.randint(1, 20), sensitive=cat == "family"))
                else:
                    rows.append(Case(org_id=org_id, court_id=c.id, case_ref=f"S/{r.randint(1, 9999)}/{filed.year}", category=cat, topic=r.choice(TOPICS),
                                     judge=f"Justice {r.choice(FIRST)[0]}. {r.choice(LAST)}", filed_at=filed, status="pending", adjournments=r.randint(0, 30),
                                     sensitive=cat == "family"))
            s.add_all(rows)
            for i in range(24):
                c = r.choice(cts)
                cat = r.choice(["civil", "land", "commercial", "labour", "family", "election"])
                a, b = f"{r.choice(FIRST)} {r.choice(LAST)}", f"{r.choice(['Lagos State Government', 'Eko Holdings Ltd', r.choice(FIRST) + ' ' + r.choice(LAST)])}"
                from .engines.common import anonymise_parties

                text = (f"{a} v {b}. The claimant, {a}, of No. 14 Allen Avenue, Ikeja, sought a declaration on the {r.choice(TOPICS)} dispute. "
                        f"Having considered the evidence, including the testimony of Mrs Ngozi Okafor (phone 08051112222), the court holds that the claim "
                        f"{r.choice(['succeeds in part', 'fails', 'succeeds'])}. Costs of N{r.randint(50, 500)},000 awarded.")
                t, n1 = anonymise_parties(text)
                ti, n2 = anonymise_parties(f"{a} v {b}")
                delivered = now - timedelta(days=r.randint(1, 400))
                s.add(Ruling(org_id=org_id, court_id=c.id, judge=f"Justice {r.choice(FIRST)[0]}. {r.choice(LAST)}", topic=r.choice(TOPICS), category=cat,
                             delivered_at=delivered, title=ti, text=t, redactions=n1 + n2,
                             publish_after=delivered + timedelta(days=90 if cat == "family" else 0), published=True))

        # ---------------- grievances
        if "grievances" in modules:
            from .engines.citizen import CATEGORIES
            from .engines.common import code, pin, pin_hash, redact

            texts = ["No electricity in our area for 9 days and the bills keep coming.", "Teachers absent at the primary school every Friday.",
                     "Asked to pay N5,000 bribe for birth certificate at the LGA office.", "Borehole project abandoned since March.", "Hospital pharmacy had no insulin.",
                     "Potholes on the road to the market are causing accidents.", "Water bill charged twice this month, call me on 08061234567."]
            for i in range(160):
                a = r.choice(exec_ags)
                created = now - timedelta(days=r.randint(0, 200))
                c = code("G")
                red, _ = redact(r.choice(texts))
                st = r.choices(["received", "acknowledged", "in_progress", "resolved", "closed", "rejected"], [0.12, 0.12, 0.16, 0.38, 0.17, 0.05])[0]
                hist = [{"at": created.isoformat(), "status": "received", "note": "Received"}]
                res = None
                if st in ("resolved", "closed"):
                    res = created + timedelta(days=r.randint(2, 55) if a.code != "PWR" else r.randint(10, 80))
                    if res > now:
                        res = now
                    hist.append({"at": res.isoformat(), "status": st, "note": "Resolved", "public_note": "Issue fixed and confirmed with the complainant"})
                s.add(Grievance(org_id=org_id, code=c, pin_hash=pin_hash(pin(), c), agency_id=a.id, jurisdiction_id=r.choice(js).id, category=r.choice(CATEGORIES),
                                description=red, channel=r.choices(["web", "ussd", "sms", "agent"], [0.45, 0.3, 0.15, 0.1])[0], status=st,
                                due_at=created + timedelta(days=a.grievance_sla_days), acknowledged_at=created + timedelta(days=1) if st != "received" else None,
                                resolved_at=res, history=hist, created_at=created))

        # ---------------- scorecard
        if "scorecard" in modules:
            sv = Survey(org_id=org_id, title=f"Public services scorecard {now.year} Q{(now.month - 1) // 3 + 1}",
                        questions=[{"id": "q1", "text": "How satisfied are you with water supply?"}, {"id": "q2", "text": "How reliable is electricity in your area?"},
                                   {"id": "q3", "text": "How would you rate the nearest health centre?"}, {"id": "q4", "text": "How would you rate your children's school?"}],
                        period=f"{now.year}-Q{(now.month - 1) // 3 + 1}", min_responses=10)
            s.add(sv)
            s.flush()
            for i in range(420):
                j = r.choice(js)
                base = {"LA": 3.2, "FC": 3.4, "RI": 2.8, "EN": 3.0, "KD": 2.6, "KN": 2.7}.get(j.code, 3)
                s.add(SurveyResponse(org_id=org_id, survey_id=sv.id, jurisdiction_id=j.id, channel=r.choice(["web", "ussd", "ussd"]),
                                     answers={q: max(1, min(5, round(r.gauss(base + d, 1)))) for q, d in (("q1", 0), ("q2", -0.6), ("q3", 0.2), ("q4", 0.1))}))

        # ---------------- documents & governance
        if "defense" in modules:
            for t in ["House Committee on Defence: oversight visit to barracks renovation projects", "Senate Committee on Armed Forces: Q3 procurement review",
                      "Public Accounts Committee: audit queries on defence logistics"]:
                s.add(Document(org_id=org_id, kind="oversight_report", sector="defense", title=t, published=True, published_at=now - timedelta(days=r.randint(5, 200)),
                               body="The Committee inspected the projects listed in Annex A. Findings: (1) two projects behind schedule; (2) documentation for one "
                                    "contract incomplete; (3) recommendations accepted by the Ministry. Contact the clerk, Mrs Hauwa Sani, on 08091234567."))
        if "governance" in modules:
            for name, seat, voting in [("Dr Amina Yusuf", "civil_society", True), ("Mr Chidi Obi", "civil_society", True), ("Mrs Funke Adeyemi", "media", True),
                                       ("Prof. Ibrahim Bello", "academia", True), ("Hon. Justice (rtd) E. Okafor", "retired_judge", True),
                                       ("Engr. Kelechi Nwosu", "tech", True), ("Mr Musa Abubakar", "government_liaison", False)]:
                s.add(BoardMember(org_id=org_id, name=name, seat=seat, voting=voting, term_start=now - timedelta(days=300), term_end=now + timedelta(days=430)))
            s.add(Document(org_id=org_id, kind="audit_report", title=f"Independent audit {now.year - 1}: code, data integrity and finances", published=True,
                           published_at=now - timedelta(days=40), body="The auditors reviewed the platform code, the publication hash chain and the Transparency Fund accounts. "
                                                                         "No material findings. Two low-severity recommendations on access reviews have been implemented."))
            s.add(Document(org_id=org_id, kind="board_decision", title="Board resolution: publish anomaly signals scoring 75 or above automatically", published=True,
                           published_at=now - timedelta(days=12), body="Adopted 6-0. Signals are labelled as unreviewed until an analyst confirms or dismisses them."))
    # derived analytics and publication
    from .engines import executive, opendata, sectors

    if "executive" in modules:
        out["anomalies"] = executive.detect(org_id, "seed")
        with session_scope() as s:
            for a in s.execute(select(Anomaly).where(Anomaly.org_id == org_id, Anomaly.score >= 70)).scalars():
                a.published = True
    if "infrastructure" in modules or "defense" in modules:
        sectors.projects(org_id, "infrastructure")
    with session_scope() as s:
        mods = list(s.get(Org, org_id).modules)
    for slug in opendata.available(org_id, mods):
        opendata.publish(org_id, slug, "seed")
    out["datasets_published"] = len(opendata.available(org_id, mods))
    return out
