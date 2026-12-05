"""Executive arm: budget execution, procurement and AI anomaly detection.

Detectors (each yields a 0-100 score with plain-language reasons):
  above_market        unit price above the reference band for the item (health drugs, standard materials)
  peer_price          unit price far above the median paid by other agencies for the same item
  single_bidder       open tender with one bid, or direct procurement above the threshold
  contract_splitting  several awards to one vendor by one agency within 30 days, each just under the approval threshold
  related_parties     vendors sharing directors or addresses that bid against each other / win from the same agency
  new_vendor          vendor registered < 90 days before a large award
  payment_irregular   paid before award, or paid more than the contract value
  budget_drift        actual spend > released, or spend spikes in the last weeks of the fiscal year
  statistical_outlier IsolationForest over contract features (value, unit price ratio, bidders, vendor age, timing) - National+
  project_overrun     cost or time overrun beyond tolerance on infrastructure / defence projects
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import timedelta
from typing import Any

import numpy as np
from sqlalchemy import delete, func, select

from ..db import (Agency, Anomaly, BudgetLine, Contract, Org, Project, ReferencePrice, Tender, Vendor, VendorPayment, aware, session_scope,
                  to_dict, utcnow)
from ..plans import flag
from ..services import audit, emit, job_handler

APPROVAL_THRESHOLD = 50_000_000.0          # NGN; tenders above require higher approval (BPP-style). Tune per jurisdiction.
DIRECT_LIMIT = 10_000_000.0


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
        self.p[self.find(b)] = self.find(a)


def vendor_groups(s, org_id: str) -> dict[str, str]:
    """Cluster vendors that share a director or a normalised address (related parties)."""
    vs = s.execute(select(Vendor).where(Vendor.org_id == org_id)).scalars().all()
    uf = _UF()
    by_key: dict[str, list[str]] = defaultdict(list)
    for v in vs:
        uf.find(v.id)
        for d in v.directors or []:
            by_key["d:" + d.strip().lower()].append(v.id)
        if v.address:
            by_key["a:" + " ".join(v.address.lower().replace(",", " ").split())].append(v.id)
    for ids in by_key.values():
        for x in ids[1:]:
            uf.union(ids[0], x)
    groups = {v.id: uf.find(v.id) for v in vs}
    sizes = defaultdict(int)
    for g in groups.values():
        sizes[g] += 1
    for v in vs:
        v.group_id = groups[v.id] if sizes[groups[v.id]] > 1 else None
    return {k: g for k, g in groups.items() if sizes[g] > 1}


def detect(org_id: str, actor: str = "system") -> dict[str, Any]:
    now = utcnow()
    found: list[dict[str, Any]] = []
    with session_scope() as s:
        o = s.get(Org, org_id)
        ai = flag(o.plan, "ai_anomalies")
        threshold = float((o.settings or {}).get("anomaly_threshold") or 60)
        contracts = s.execute(select(Contract).where(Contract.org_id == org_id)).scalars().all()
        vendors = {v.id: v for v in s.execute(select(Vendor).where(Vendor.org_id == org_id)).scalars()}
        agencies = {a.id: a for a in s.execute(select(Agency).where(Agency.org_id == org_id)).scalars()}
        refs = {r.item.lower(): r for r in s.execute(select(ReferencePrice).where(ReferencePrice.org_id == org_id)).scalars()}
        groups = vendor_groups(s, org_id) if ai else {}
        payments = defaultdict(list)
        for p in s.execute(select(VendorPayment).where(VendorPayment.org_id == org_id)).scalars():
            if p.contract_id:
                payments[p.contract_id].append(p)
        by_item: dict[str, list[float]] = defaultdict(list)
        for c in contracts:
            if c.item and c.unit_price:
                by_item[c.item.lower()].append(c.unit_price)

        def add(kind, c_or_id, etype, title, score, reasons, amount=0.0, agency_id=None, sector="general"):
            found.append(dict(kind=kind, entity_type=etype, entity_id=c_or_id, title=title, score=round(min(100.0, score), 1), reasons=reasons,
                              amount_at_risk=round(amount, 2), agency_id=agency_id, sector=sector))

        cscore: dict[str, float] = defaultdict(float)
        for c in contracts:
            ag = agencies.get(c.agency_id)
            agname = ag.name if ag else "agency"
            v = vendors.get(c.vendor_id)
            # above reference
            ref = refs.get((c.item or "").lower())
            if ref and c.unit_price:
                ratio = c.unit_price / ref.price
                if ratio > 1 + ref.tolerance:
                    over = (c.unit_price - ref.price) * (c.quantity or 0)
                    sc = 55 + min(45, (ratio - 1 - ref.tolerance) * 90)
                    add("above_market", c.id, "contract", f"{c.item} bought at {ratio * 100 - 100:.0f}% above reference by {agname}", sc,
                        [f"Unit price NGN {c.unit_price:,.0f} vs reference NGN {ref.price:,.0f} ({ref.source or 'reference list'})",
                         f"Tolerance {ref.tolerance * 100:.0f}%", f"Estimated excess NGN {over:,.0f}"], over, c.agency_id, c.sector)
                    cscore[c.id] = max(cscore[c.id], sc)
            # peer price
            peers = by_item.get((c.item or "").lower(), [])
            if c.unit_price and len(peers) >= 5 and not ref:
                med = statistics.median(peers)
                if med and c.unit_price > med * 1.6:
                    over = (c.unit_price - med) * (c.quantity or 0)
                    sc = 50 + min(40, (c.unit_price / med - 1.6) * 50)
                    add("peer_price", c.id, "contract", f"{c.item}: {c.unit_price / med:.1f}x the median price other agencies paid", sc,
                        [f"Median across {len(peers)} purchases NGN {med:,.0f}", f"This purchase NGN {c.unit_price:,.0f}"], over, c.agency_id, c.sector)
                    cscore[c.id] = max(cscore[c.id], sc)
            # single bidder / direct procurement
            if (c.method == "open" and c.bidders == 1) or (c.method == "direct" and c.value > DIRECT_LIMIT):
                sc = 45 + min(35, c.value / APPROVAL_THRESHOLD * 10)
                add("single_bidder", c.id, "contract", f"{'Single-bidder' if c.method == 'open' else 'Direct'} award: {c.title[:80]}", sc,
                    [f"Method: {c.method}", f"Bids received: {c.bidders}", f"Value NGN {c.value:,.0f}"], c.value * 0.15, c.agency_id, c.sector)
                cscore[c.id] = max(cscore[c.id], sc)
            # new vendor
            if v and v.registered_on and c.value > DIRECT_LIMIT:
                age = (aware(c.awarded_at) - aware(v.registered_on)).days
                if 0 <= age < 90:
                    sc = 50 + (90 - age) / 3
                    add("new_vendor", c.id, "contract", f"{v.name} won NGN {c.value / 1e6:,.1f}m {age} days after registration", sc,
                        [f"Registered {aware(v.registered_on).date()}", f"Awarded {aware(c.awarded_at).date()}"], c.value * 0.1, c.agency_id, c.sector)
                    cscore[c.id] = max(cscore[c.id], sc)
            if v and v.debarred:
                add("debarred_vendor", c.id, "contract", f"Award to debarred vendor {v.name}", 90, ["Vendor is on the debarment list"], c.value, c.agency_id, c.sector)
                cscore[c.id] = 90
            # payments
            ps = payments.get(c.id, [])
            if ps:
                paid = sum(p.amount for p in ps)
                early = [p for p in ps if aware(p.paid_at) < aware(c.awarded_at)]
                if paid > c.value * 1.02 or early:
                    reasons = []
                    if paid > c.value * 1.02:
                        reasons.append(f"Paid NGN {paid:,.0f} on a contract of NGN {c.value:,.0f}")
                    if early:
                        reasons.append(f"{len(early)} payment(s) before the award date")
                    add("payment_irregular", c.id, "contract", f"Payment irregularity on {c.ref}", 70 + (10 if early else 0), reasons,
                        max(0.0, paid - c.value) + sum(p.amount for p in early), c.agency_id, c.sector)
                    cscore[c.id] = max(cscore[c.id], 75)
        # contract splitting
        by_av: dict[tuple, list[Contract]] = defaultdict(list)
        for c in contracts:
            by_av[(c.agency_id, c.vendor_id)].append(c)
        for (ag, vid), cs in by_av.items():
            near = sorted([c for c in cs if 0.6 * APPROVAL_THRESHOLD <= c.value < APPROVAL_THRESHOLD], key=lambda c: c.awarded_at)
            for i in range(len(near)):
                window = [c for c in near if 0 <= (aware(c.awarded_at) - aware(near[i].awarded_at)).days <= 30]
                if len(window) >= 3:
                    total = sum(c.value for c in window)
                    v = vendors.get(vid)
                    add("contract_splitting", window[0].id, "contract", f"{len(window)} awards to {v.name if v else 'one vendor'} just under the approval threshold",
                        60 + len(window) * 6, [f"Each between NGN {0.6 * APPROVAL_THRESHOLD / 1e6:.0f}m and {APPROVAL_THRESHOLD / 1e6:.0f}m within 30 days",
                                              f"Combined NGN {total:,.0f} would have needed higher approval", "Refs: " + ", ".join(c.ref for c in window)],
                        total * 0.1, ag, window[0].sector)
                    for c in window:
                        cscore[c.id] = max(cscore[c.id], 65)
                    break
        # related parties: same group winning repeatedly from same agency, or both bidding
        if groups:
            wins: dict[tuple, list[Contract]] = defaultdict(list)
            for c in contracts:
                g = groups.get(c.vendor_id)
                if g:
                    wins[(c.agency_id, g)].append(c)
            for (ag, g), cs in wins.items():
                names = sorted({vendors[c.vendor_id].name for c in cs})
                if len(names) >= 2:
                    total = sum(c.value for c in cs)
                    add("related_parties", g, "vendor", f"Related companies ({', '.join(names[:3])}) won {len(cs)} contracts from one agency", 72,
                        ["Vendors share a director or registered address", f"{len(cs)} contracts worth NGN {total:,.0f}"], total * 0.1, ag)
        # statistical outlier (National+)
        if ai and len(contracts) >= 50:
            from sklearn.ensemble import IsolationForest

            feats, ids = [], []
            for c in contracts:
                v = vendors.get(c.vendor_id)
                vage = (aware(c.awarded_at) - aware(v.registered_on)).days if v and v.registered_on else 3650
                peers = by_item.get((c.item or "").lower(), [])
                pr = (c.unit_price / statistics.median(peers)) if c.unit_price and len(peers) >= 3 else 1.0
                feats.append([np.log1p(c.value), pr, c.bidders, min(vage, 3650) / 365, aware(c.awarded_at).month, 1.0 if c.method == "direct" else 0.0])
                ids.append(c)
            X = np.array(feats)
            iso = IsolationForest(n_estimators=200, contamination=0.03, random_state=7).fit(X)
            sc = -iso.score_samples(X)
            cut = np.quantile(sc, 0.97)
            for c, val in zip(ids, sc):
                if val >= cut and cscore.get(c.id, 0) < threshold:
                    add("statistical_outlier", c.id, "contract", f"Unusual contract pattern: {c.title[:80]}", 55 + min(30, (val - cut) * 200),
                        ["Combination of value, price, bidders, vendor age and timing is rare in this portfolio", "Review supporting documents"],
                        c.value * 0.05, c.agency_id, c.sector)
        # budget drift
        lines = s.execute(select(BudgetLine).where(BudgetLine.org_id == org_id)).scalars().all()
        agg: dict[tuple, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        for b in lines:
            k = (b.agency_id, b.fiscal_year)
            agg[k]["released"] += b.released
            agg[k]["actual"] += b.actual
            agg[k]["appropriated"] += b.appropriated
            if b.period.endswith("-12"):
                agg[k]["dec"] += b.actual
        for (ag, fy), v in agg.items():
            name = agencies[ag].name if ag in agencies else "agency"
            if v["released"] and v["actual"] > v["released"] * 1.05:
                add("budget_drift", f"{ag}:{fy}", "budget_line", f"{name} spent {v['actual'] / v['released'] * 100:.0f}% of released funds in {fy}", 70,
                    [f"Released NGN {v['released']:,.0f}", f"Actual NGN {v['actual']:,.0f}"], v["actual"] - v["released"], ag)
            if v["actual"] and v["dec"] / v["actual"] > 0.2:      # December normally ~8% of the year
                add("budget_drift", f"{ag}:{fy}:yearend", "budget_line", f"{name}: {v['dec'] / v['actual'] * 100:.0f}% of {fy} spending in December", 58,
                    ["Year-end spending rush can indicate rushed or fictitious procurement"], v["dec"] * 0.2, ag)
        # project overruns
        for p in s.execute(select(Project).where(Project.org_id == org_id)).scalars():
            cost_over = (p.cost_to_date / p.budget - 1) if p.budget else 0
            planned = (aware(p.planned_end) - aware(p.planned_start)).days or 1
            elapsed = ((aware(p.actual_end) if p.actual_end else now) - aware(p.actual_start or p.planned_start)).days
            expected_progress = min(100, elapsed / planned * 100)
            time_over = elapsed / planned - 1 if p.status != "completed" or p.actual_end else 0
            if cost_over > 0.2 or (p.status in ("ongoing", "stalled") and expected_progress - p.progress_pct > 35):
                add("project_overrun", p.id, "project", f"{p.name}: {'cost +' + format(cost_over * 100, '.0f') + '%' if cost_over > 0.2 else 'behind schedule'}",
                    55 + min(40, max(cost_over * 60, (expected_progress - p.progress_pct) / 2)),
                    [f"Budget NGN {p.budget:,.0f}, spent NGN {p.cost_to_date:,.0f}", f"Progress {p.progress_pct:.0f}% vs {expected_progress:.0f}% expected"],
                    max(0.0, p.cost_to_date - p.budget), p.agency_id, p.sector)
        # persist (keep reviewer decisions)
        existing = {(a.kind, a.entity_id): a for a in s.execute(select(Anomaly).where(Anomaly.org_id == org_id)).scalars()}
        seen = set()
        new = 0
        auto_pub = bool((o.settings or {}).get("publish_anomalies_automatically"))
        for f in found:
            if f["score"] < threshold * 0.8:
                continue
            key = (f["kind"], f["entity_id"])
            if key in seen:
                continue
            seen.add(key)
            a = existing.get(key)
            if a is None:
                a = Anomaly(org_id=org_id, **f, published=auto_pub and f["score"] >= 75)
                s.add(a)
                new += 1
                if f["score"] >= 80:
                    emit("anomaly.raised", {"org_id": org_id, "kind": f["kind"], "score": f["score"], "title": f["title"]})
            elif a.status in ("open", "under_review"):
                for k2 in ("title", "score", "reasons", "amount_at_risk"):
                    setattr(a, k2, f[k2])
        for key, a in existing.items():
            if key not in seen and a.status == "open":
                s.delete(a)
        for cid, sc in cscore.items():
            c = s.get(Contract, cid)
            c.anomaly_score = round(sc, 1)
        audit(s, org_id, actor, "executive.anomalies_detected", "", {"signals": len(seen), "new": new})
    return {"signals": len(seen), "new": new, "ai_detectors": ai}


@job_handler("executive.detect")
def _job(org_id: str, params: dict[str, Any]) -> dict[str, Any]:
    return detect(org_id, params.get("actor", "scheduler"))


def budget_summary(org_id: str, year: int | None = None, sector: str = "", public: bool = False) -> dict[str, Any]:
    with session_scope() as s:
        years = sorted({y for (y,) in s.execute(select(BudgetLine.fiscal_year).where(BudgetLine.org_id == org_id).distinct())})
        if not years:
            return {"years": [], "by_agency": [], "by_month": [], "totals": {}}
        year = year or years[-1]
        q = select(BudgetLine).where(BudgetLine.org_id == org_id, BudgetLine.fiscal_year == year)
        if sector:
            q = q.where(BudgetLine.sector == sector)
        rows = s.execute(q).scalars().all()
        ag = {a.id: a for a in s.execute(select(Agency).where(Agency.org_id == org_id)).scalars()}
    by_a: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    by_m: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in rows:
        for k in ("appropriated", "released", "actual"):
            by_a[r.agency_id][k] += getattr(r, k)
            by_m[r.period][k] += getattr(r, k)
    tot = {k: sum(v[k] for v in by_a.values()) for k in ("appropriated", "released", "actual")}
    return {"year": year, "years": years, "totals": {**tot, "utilisation": round(tot["actual"] / tot["released"], 4) if tot["released"] else None},
            "by_agency": sorted([{"agency": ag[a].name if a in ag else a, "agency_id": a, "sector": ag[a].sector if a in ag else "", **v,
                                  "utilisation": round(v["actual"] / v["released"], 4) if v["released"] else None} for a, v in by_a.items()],
                                key=lambda x: -x["appropriated"]),
            "by_month": [{"period": p, **v} for p, v in sorted(by_m.items())]}


def contracts(org_id: str, sector: str = "", agency_id: str = "", q: str = "", min_score: float = 0, public: bool = False, limit: int = 200) -> list[dict[str, Any]]:
    with session_scope() as s:
        stmt = select(Contract).where(Contract.org_id == org_id)
        if public:
            stmt = stmt.where(Contract.classification == "public")
        if sector:
            stmt = stmt.where(Contract.sector == sector)
        if agency_id:
            stmt = stmt.where(Contract.agency_id == agency_id)
        if q:
            stmt = stmt.where(Contract.title.ilike(f"%{q}%") | Contract.ref.ilike(f"%{q}%") | Contract.item.ilike(f"%{q}%"))
        if min_score:
            stmt = stmt.where(Contract.anomaly_score >= min_score)
        rows = s.execute(stmt.order_by(Contract.awarded_at.desc()).limit(limit)).scalars().all()
        vend = {v.id: v.name for v in s.execute(select(Vendor).where(Vendor.org_id == org_id)).scalars()}
        ag = {a.id: a.name for a in s.execute(select(Agency).where(Agency.org_id == org_id)).scalars()}
        out = []
        for c in rows:
            d = to_dict(c)
            d["vendor"], d["agency"] = vend.get(c.vendor_id, ""), ag.get(c.agency_id, "")
            if public:
                d.pop("classification", None)
            out.append(d)
        return out


def anomalies(org_id: str, status: str = "", public: bool = False, limit: int = 300) -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(Anomaly).where(Anomaly.org_id == org_id)
        if public:
            q = q.where(Anomaly.published.is_(True), Anomaly.status.in_(["open", "under_review", "confirmed"]))
        if status:
            q = q.where(Anomaly.status == status)
        ag = {a.id: a.name for a in s.execute(select(Agency).where(Agency.org_id == org_id)).scalars()}
        out = []
        for a in s.execute(q.order_by(Anomaly.score.desc()).limit(limit)).scalars():
            d = to_dict(a)
            d["agency"] = ag.get(a.agency_id or "", "")
            if public:
                d.pop("note", None)
                d.pop("reviewed_by", None)
            out.append(d)
        return out


def review(org_id: str, aid: str, status: str, note: str, publish: bool | None, actor: str) -> dict[str, Any]:
    if status not in ("open", "under_review", "confirmed", "dismissed"):
        raise ValueError("status must be open, under_review, confirmed or dismissed")
    with session_scope() as s:
        a = s.get(Anomaly, aid)
        if not a or a.org_id != org_id:
            raise KeyError(aid)
        a.status, a.reviewed_by = status, actor
        if note:
            a.note = note
        if publish is not None:
            a.published = publish and status != "dismissed"
        if status == "dismissed":
            a.published = False
        audit(s, org_id, actor, f"anomaly.{status}", a.title[:120], {"published": a.published})
        return to_dict(a)


def pulse(org_id: str, days: int = 120, public: bool = False) -> list[dict[str, Any]]:
    """Daily anomaly counts - the 'pulse' line on the portal."""
    since = utcnow() - timedelta(days=days)
    with session_scope() as s:
        q = select(Contract.awarded_at, Contract.anomaly_score).where(Contract.org_id == org_id, Contract.awarded_at >= since)
        if public:
            q = q.where(Contract.classification == "public")
        rows = s.execute(q).all()
    by: dict[str, list[float]] = defaultdict(list)
    for at, sc in rows:
        by[aware(at).date().isoformat()].append(sc or 0)
    out = []
    for i in range(days, -1, -1):
        d = (utcnow() - timedelta(days=i)).date().isoformat()
        xs = by.get(d, [])
        out.append({"date": d, "contracts": len(xs), "flags": sum(1 for x in xs if x >= 60)})
    return out
