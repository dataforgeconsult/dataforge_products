"""Nexus Energy catalogue: six modules; tiers Modules (any 2), Suite (any 4), Enterprise (all 6).

Prices are DEFAULT PLACEHOLDERS - set real ones per deployment with NXE_PLANS_FILE (YAML, same shape as PLANS).
Amounts are in minor units (kobo / cents).
"""
from __future__ import annotations

import copy
from functools import lru_cache
from typing import Any

from .settings import get_settings

MODULES: list[dict[str, Any]] = [
    {"id": "optimus", "code": "Optimus-PROD", "group": "Upstream", "name": "Optimus-PROD: predictive maintenance", "short": "Equipment & production",
     "summary": "Sensor readings from pumps, compressors and turbines become a health score, a 7-day failure probability and remaining useful life per asset. Alerts open work orders with the parts they'll need; well tests show where production is being lost.",
     "outcomes": ["Failures flagged days ahead", "Work orders raised before the trip, not after"]},
    {"id": "reservoir", "code": "Reservoir AI", "group": "Upstream", "name": "Reservoir AI", "short": "Reservoir",
     "summary": "Well logs, production history and seismic attributes in one catalogue. Decline-curve forecasts with P10/P50/P90 bands, backtested; a prospectivity map interpolated between wells with its uncertainty, and ranked sweet spots.",
     "outcomes": ["90-day forecasts with honest uncertainty", "Drilling targets ranked by value and confidence"]},
    {"id": "flare", "code": "Flare-Guard", "group": "Upstream", "name": "Flare-Guard: flaring and carbon", "short": "Flaring & carbon",
     "summary": "Metered flare volumes checked against satellite heat detections, flaring intensity against the regulatory cap, penalties estimated, monthly regulator reports generated, carbon credits tracked from project to retirement, and gas-utilisation options sized per facility.",
     "outcomes": ["Under-reported flaring caught before the regulator does", "Credits tracked by vintage"]},
    {"id": "sentinel", "code": "Sentinel-PIPE", "group": "Midstream", "name": "Sentinel-PIPE: pipeline integrity", "short": "Pipelines",
     "summary": "Mass balance and pressure trends per segment detect leaks within minutes; fibre-optic (DAS) acoustic events are classified as digging, tapping, vehicles or footsteps; inline inspection data projects wall loss to show where corrosion will breach first.",
     "outcomes": ["Leaks found in minutes", "Patrols sent to taps, not to trucks"]},
    {"id": "fuelchain", "code": "Fuel-Chain", "group": "Downstream", "name": "Fuel-Chain: tanker distribution", "short": "Tankers",
     "summary": "Every tanker trip from depot to station tracked by GPS, settled automatically when it arrives inside the station's geofence with the volume it loaded, and written to a tamper-evident signed ledger. Route deviations, unplanned stops and short deliveries become disputes.",
     "outcomes": ["Product loss in transit caught per trip", "An audit trail nobody can quietly edit"]},
    {"id": "revenue", "code": "Revenue-Shield", "group": "Downstream", "name": "Revenue-Shield: metering and revenue assurance", "short": "Meters & revenue",
     "summary": "Interval readings from smart meters checked for tampering and theft patterns, balanced against each transformer's energy, scored per customer, and turned into a prioritised inspection list that field inspectors work from an offline app.",
     "outcomes": ["Inspections where the money is", "Collection efficiency you can see per zone"]},
]
MODULE_IDS = [m["id"] for m in MODULES]

PLANS: dict[str, dict[str, Any]] = {
    "modules": {
        "name": "Modules", "tagline": "Any two modules. Prove value on one asset base first.",
        "self_serve": True, "module_slots": 2, "module_choices": MODULE_IDS, "fixed_modules": [],
        "seats": 25, "facilities": 3, "api_calls_month": 5_000_000, "flags": {"cross_module": False, "on_prem": False},
        "features": ["Any 2 of the 6 modules", "Up to 3 facilities, fields or networks", "SaaS or private cloud", "Standard support", "14-day free trial"],
        "prices": {"USD": {"month": 950_000, "year": 9_500_000}, "NGN": {"month": 1_450_000_000, "year": 14_500_000_000}},
        "sso": False, "sla": "99.5%", "support": "standard",
    },
    "suite": {
        "name": "Suite", "tagline": "Four modules across more of the value chain.",
        "self_serve": True, "module_slots": 4, "module_choices": MODULE_IDS, "fixed_modules": [],
        "seats": 150, "facilities": 15, "api_calls_month": 50_000_000, "flags": {"cross_module": True, "on_prem": False},
        "features": ["Any 4 of the 6 modules", "Up to 15 facilities", "150 team seats", "Single sign-on", "Hybrid deployment option", "14-day free trial"],
        "prices": {"USD": {"month": 3_800_000, "year": 38_000_000}, "NGN": {"month": 5_800_000_000, "year": 58_000_000_000}},
        "sso": True, "sla": "99.9%", "support": "priority",
    },
    "enterprise": {
        "name": "Enterprise", "tagline": "All six modules, your infrastructure, our team.",
        "self_serve": False, "module_slots": 0, "module_choices": MODULE_IDS, "fixed_modules": MODULE_IDS,
        "seats": None, "facilities": None, "api_calls_month": None, "flags": {"cross_module": True, "on_prem": True},
        "features": ["All 6 modules", "Unlimited facilities", "On-premise or air-gapped", "SCADA, ERP and regulator integrations", "Dedicated success team", "99.95% SLA"],
        "prices": None, "sso": True, "sla": "99.95%", "support": "dedicated",
    },
}
ROLES = {
    "owner": "Full control including billing and deleting the workspace",
    "admin": "Manage team, facilities, devices, API keys and settings",
    "analyst": "Engineer or analyst: load data, act on alerts, run models, raise work orders and reports",
    "viewer": "Read-only access to the console",
    "agent": "Field inspector: uses the inspection app only and sees only their own assignments",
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
