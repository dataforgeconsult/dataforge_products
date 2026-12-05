"""Trade Intelligence Hub catalogue: eight modules (F1-F8 in the product brief); tiers Field, National, Global.

Prices are DEFAULT PLACEHOLDERS - set real ones per deployment with TIH_PLANS_FILE (YAML, same shape as PLANS).
Amounts are in minor units (kobo / cents).
"""
from __future__ import annotations

import copy
from functools import lru_cache
from typing import Any

from .settings import get_settings

MODULES: list[dict[str, Any]] = [
    {"id": "field", "code": "F1", "group": "Last-mile trade", "name": "Offline field sales pipeline", "short": "Field sales",
     "summary": "An installable agent app that records visits, orders and stock counts for 7+ days without signal, syncs without conflicts, and flags captures whose GPS and time don't add up.",
     "outcomes": ["40% fewer falsified field reports", "Every order tied to a place and time"]},
    {"id": "retailers", "code": "F2", "group": "Last-mile trade", "name": "Informal retailer identity", "short": "Retailer ID",
     "summary": "Clusters kiosks, tables and shops captured by different agents and distributors into one persistent retailer ID with a trust score, using fuzzy names, geohash proximity and phone numbers.",
     "outcomes": ["70% of informal outlets with a persistent ID", "Credit and restocking on a known retailer"]},
    {"id": "counterfeit", "code": "F3", "group": "Last-mile trade", "name": "Counterfeit watch", "short": "Counterfeit watch",
     "summary": "Batch codes are sealed in a Merkle registry at the factory; scans in the market are checked against it and against each other. The same code 100 km apart inside an hour raises an alert to the nearest field rep.",
     "outcomes": ["Alerts in minutes, not weeks", "Proof a code was genuinely issued"]},
    {"id": "cash", "code": "F4", "group": "Finance", "name": "Cash reconciliation ledger", "short": "Cash reconciliation",
     "summary": "Matches agents' cash declarations to Paga, OPay and bank transfer events with amount tolerance and time windows, flags duplicates and shortfalls, and predicts when each agent needs a cash pickup.",
     "outcomes": ["Reconciliation in hours, not 14 days", "Shortfalls caught the same day"]},
    {"id": "mesh", "code": "F5", "group": "Enterprise data", "name": "Cross-brand data mesh", "short": "Data mesh",
     "summary": "Each brand or acquired business publishes certified data products from its own ERP. A shared product master maps local SKUs to global ones, so analysts query every brand at once without custom ETL.",
     "outcomes": ["Cross-brand reports in a day, not three weeks", "Owners, freshness and certification for every data product"]},
    {"id": "promotions", "code": "F6", "group": "Commercial", "name": "Promotion engine", "short": "Promotions",
     "summary": "A per-store feature store (rolling sales, price, competitor price, weather) and elasticity models that predict the uplift of a discount and recommend the depth that maximises margin.",
     "outcomes": ["+5% margin from promotions", "Every promotion measured against its forecast"]},
    {"id": "emissions", "code": "F7", "group": "Sustainability", "name": "Scope 3 emissions", "short": "Scope 3",
     "summary": "Joins batches to bills of lading, GPS routes and emission factors to give an auditable footprint per SKU and shipment, with data-quality scoring and a CSRD-ready export.",
     "outcomes": ["Footprint within ±10% of actual", "An audit trail behind every number"]},
    {"id": "stockout", "code": "F8", "group": "Commercial", "name": "Shelf stockout prediction", "short": "Stockouts",
     "summary": "Shelf images counted at the edge every 4 hours plus POS sales predict which facings will run empty in the next 6 hours, and alert store teams by WhatsApp, Slack or webhook.",
     "outcomes": ["Recover part of the 8-10% lost to empty shelves", "Under 20% false alerts"]},
]
MODULE_IDS = [m["id"] for m in MODULES]
FIELD = ["field", "retailers", "counterfeit"]
NATIONAL = [*FIELD, "cash", "mesh"]

PLANS: dict[str, dict[str, Any]] = {
    "field": {
        "name": "Field", "tagline": "The Nigeria MVP: clean last-mile data from up to 200 agents.",
        "self_serve": True, "module_slots": 0, "module_choices": FIELD, "fixed_modules": FIELD,
        "seats": 15, "agents": 200, "api_calls_month": 250_000, "flags": {"mobile_money": False, "ml_models": False, "edge_devices": False},
        "features": ["Offline-first agent app, 7 days without signal", "GPS and timestamp falsification flags", "Persistent retailer IDs with trust scores",
                     "Counterfeit batch watch", "Up to 200 field agents", "14-day free trial"],
        "prices": {"NGN": {"month": 250_000_000, "year": 2_500_000_000}, "USD": {"month": 180_000, "year": 1_800_000}},
        "sso": False, "sla": None, "support": "email",
    },
    "national": {
        "name": "National", "tagline": "Nationwide rollout with same-day cash reconciliation.",
        "self_serve": True, "module_slots": 0, "module_choices": NATIONAL, "fixed_modules": NATIONAL,
        "seats": 60, "agents": 3000, "api_calls_month": 3_000_000, "flags": {"mobile_money": True, "ml_models": False, "edge_devices": False},
        "features": ["Everything in Field", "Up to 3,000 agents", "Cash reconciliation inside a 4-hour window", "Paga and OPay webhooks",
                     "Cross-brand data mesh", "Single sign-on", "14-day free trial"],
        "prices": {"NGN": {"month": 950_000_000, "year": 9_500_000_000}, "USD": {"month": 650_000, "year": 6_500_000}},
        "sso": True, "sla": "99.5%", "support": "priority",
    },
    "global": {
        "name": "Global", "tagline": "All eight modules, every market, enterprise terms.",
        "self_serve": False, "module_slots": 0, "module_choices": MODULE_IDS, "fixed_modules": MODULE_IDS,
        "seats": None, "agents": None, "api_calls_month": None, "flags": {"mobile_money": True, "ml_models": True, "edge_devices": True},
        "features": ["Everything in National", "Promotion engine", "Scope 3 emissions with CSRD export", "Shelf stockout prediction with edge cameras",
                     "Unlimited agents and markets", "Dedicated support and 99.9% SLA"],
        "prices": None, "sso": True, "sla": "99.9%", "support": "dedicated",
    },
}
ROLES = {
    "owner": "Full control including billing and deleting the workspace",
    "admin": "Manage team, agents, API keys, integrations and settings",
    "analyst": "Load data, review flags, merge retailers, run models and reconciliations",
    "viewer": "Read-only access to the console",
    "agent": "Field agent: uses the field app only and sees only their own captures",
}
ROLE_RANK = {"agent": 0, "viewer": 1, "analyst": 2, "admin": 3, "owner": 4}


@lru_cache
def plans() -> dict[str, dict[str, Any]]:
    out = copy.deepcopy(PLANS)
    f = get_settings().plans_file
    if f:
        import yaml

        with open(f) as fh:
            for k, v in (yaml.safe_load(fh) or {}).items():
                out.setdefault(k, {}).update(v)
    return out


def plan(pid: str) -> dict[str, Any]:
    p = plans().get(pid)
    if not p:
        raise KeyError(pid)
    return p


def flag(plan_id: str, name: str) -> bool:
    return bool(plan(plan_id).get("flags", {}).get(name))


def validate_modules(plan_id: str, modules: list[str]) -> list[str]:
    p = plan(plan_id)
    if p["module_slots"] == 0:
        return list(p["fixed_modules"])
    chosen = [m for m in dict.fromkeys(modules) if m not in p["fixed_modules"]]
    bad = [m for m in chosen if m not in p["module_choices"]]
    if bad:
        raise ValueError(f"{', '.join(bad)} not available on {p['name']}")
    if len(chosen) != p["module_slots"]:
        raise ValueError(f"{p['name']} includes exactly {p['module_slots']} optional module(s); you picked {len(chosen)}")
    return list(p["fixed_modules"]) + chosen


def public_catalog(currency: str | None = None) -> dict[str, Any]:
    cur = (currency or get_settings().default_currency).upper()
    out = []
    for pid, p in plans().items():
        price = (p.get("prices") or {}).get(cur)
        out.append({"id": pid, **{k: v for k, v in p.items() if k != "prices"}, "price": price, "currency": cur})
    return {"modules": MODULES, "plans": out, "roles": ROLES, "currencies": ["NGN", "USD"]}
