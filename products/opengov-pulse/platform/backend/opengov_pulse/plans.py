"""OpenGov Pulse catalogue: modules by arm, sector and cross-cutting feature; tiers Civic Pilot, National, Sovereign.

Prices are DEFAULT PLACEHOLDERS - set real ones per deployment with OGP_PLANS_FILE (YAML, same shape as PLANS).
Amounts are in minor units (kobo / cents).
"""
from __future__ import annotations

import copy
from functools import lru_cache
from typing import Any

from .settings import get_settings

MODULES: list[dict[str, Any]] = [
    {"id": "executive", "group": "Arms of government", "name": "Executive: budget & procurement", "short": "Budget & procurement",
     "summary": "Budget versus actual spend by agency and programme, tenders, contracts and vendor payments, with AI anomaly detection.",
     "outcomes": ["Real-time budget vs actual", "Above-market and single-bidder contracts flagged automatically"]},
    {"id": "legislative", "group": "Arms of government", "name": "Legislative: bills & votes", "short": "Bills & votes",
     "summary": "Every bill from proposal through amendment to vote, member voting records and attendance, and public comment on pending bills.",
     "outcomes": ["Bill lifecycle in one place", "Citizens comment before the vote"]},
    {"id": "judicial", "group": "Arms of government", "name": "Judicial: courts & rulings", "short": "Courts & rulings",
     "summary": "Pending cases by court type, resolution-time trends, disposal rate and backlog, and anonymised rulings searchable by topic and judge.",
     "outcomes": ["Quarterly court performance", "Anonymised rulings with publication delays for sensitive cases"]},
    {"id": "health", "group": "Sectors", "name": "Health sector", "short": "Health",
     "summary": "Drug procurement prices against reference bands, hospital utilisation and staffing, outbreak alert-to-response times.",
     "outcomes": ["Overpriced drug purchases flagged", "Response-time accountability"]},
    {"id": "education", "group": "Sectors", "name": "Education sector", "short": "Education",
     "summary": "Funding per student, aggregated teacher attendance, exam pass rates and learning infrastructure by school and region.",
     "outcomes": ["Funding equity across regions", "Privacy-preserving attendance figures"]},
    {"id": "infrastructure", "group": "Sectors", "name": "Infrastructure projects", "short": "Infrastructure",
     "summary": "Project timelines and cost overruns, contractor performance ratings and a map of flagged projects.",
     "outcomes": ["Overruns visible early", "Contractor league tables"]},
    {"id": "defense", "group": "Sectors", "name": "Defence (non-classified)", "short": "Defence oversight",
     "summary": "Non-classified defence procurement and parliamentary oversight reports, with redaction and publication control.",
     "outcomes": ["Oversight without exposing classified detail"]},
    {"id": "grievances", "group": "Citizen channels", "name": "Public grievance tracker", "short": "Grievances",
     "summary": "Complaints by web, SMS and USSD routed to agencies, tracked publicly with resolution status and average fix time.",
     "outcomes": ["80% resolved within 30 days target", "Works on any phone via USSD"]},
    {"id": "whistleblower", "group": "Citizen channels", "name": "Whistleblower channel", "short": "Whistleblower",
     "summary": "End-to-end encrypted anonymous reports: encrypted in the reporter's browser, readable only by your investigators, no IP logging.",
     "outcomes": ["Anonymous two-way status with a reference code", "Legal-protection referral"]},
    {"id": "scorecard", "group": "Citizen channels", "name": "Citizen scorecard", "short": "Scorecard",
     "summary": "Periodic service-delivery surveys by web and USSD, aggregated by region and agency with small-number suppression.",
     "outcomes": ["Service delivery measured by citizens"]},
    {"id": "open_data", "group": "Open data", "name": "Open data API & catalogue", "short": "Open data",
     "summary": "Every published dataset with freshness and reliability scores, a missing-data red-flag board, community flagging, a public API and a tamper-evident publication chain.",
     "outcomes": ["Machine-readable data for journalists and researchers", "Verifiable that published data was never altered"]},
    {"id": "governance", "group": "Open data", "name": "Independent governance", "short": "Governance",
     "summary": "The multi-stakeholder board, its decisions and the annual independent audit, published on the portal.",
     "outcomes": ["Independence you can show"]},
]
MODULE_IDS = [m["id"] for m in MODULES]
SECTORS = ["health", "education", "infrastructure", "defense"]
NATIONAL = ["executive", "legislative", "judicial", *SECTORS, "grievances", "whistleblower", "scorecard", "open_data"]

PLANS: dict[str, dict[str, Any]] = {
    "pilot": {
        "name": "Civic Pilot", "tagline": "One sector, one jurisdiction. Prove value first.",
        "self_serve": True, "module_slots": 1, "module_choices": SECTORS, "fixed_modules": ["executive"],
        "seats": 10, "jurisdictions": 1, "api_calls_month": 0, "flags": {"ai_anomalies": False, "public_api": False, "ussd": False, "white_label": False},
        "features": ["Open budget and procurement tracking", "One sector module of your choice", "Public portal for one jurisdiction",
                     "Rule-based price and single-bidder flags", "Data-sharing MoU templates", "30-day free trial"],
        "prices": {"NGN": {"month": 150_000_000, "year": 1_500_000_000}, "USD": {"month": 100_000, "year": 1_000_000}},
        "sso": False, "sla": None, "support": "email",
    },
    "national": {
        "name": "National", "tagline": "All three arms, every sector, public API.",
        "self_serve": True, "module_slots": 0, "module_choices": NATIONAL, "fixed_modules": NATIONAL,
        "seats": 100, "jurisdictions": 60, "api_calls_month": 2_000_000, "flags": {"ai_anomalies": True, "public_api": True, "ussd": False, "white_label": False},
        "features": ["Executive, legislative and judicial modules", "All four sector modules", "Grievance tracker, whistleblower channel and scorecards",
                     "Open data API with integrity chain", "AI anomaly alerts", "Single sign-on", "30-day free trial"],
        "prices": {"NGN": {"month": 1_200_000_000, "year": 12_000_000_000}, "USD": {"month": 800_000, "year": 8_000_000}},
        "sso": True, "sla": "99.5%", "support": "priority",
    },
    "sovereign": {
        "name": "Sovereign", "tagline": "White-label, multi-country, independently governed.",
        "self_serve": False, "module_slots": 0, "module_choices": MODULE_IDS, "fixed_modules": MODULE_IDS,
        "seats": None, "jurisdictions": None, "api_calls_month": None, "flags": {"ai_anomalies": True, "public_api": True, "ussd": True, "white_label": True},
        "features": ["Everything in National", "White-label portal on your own domain", "Any number of countries and jurisdictions",
                     "USSD and SMS gateway", "Multi-stakeholder governance board module", "Custom integrations with government ERPs"],
        "prices": None, "sso": True, "sla": "99.9%", "support": "dedicated",
    },
}
ROLES = {
    "owner": "Full control including billing and deleting the workspace",
    "admin": "Manage team, agencies, API keys, publishing and settings",
    "analyst": "Load and edit data, review anomalies, triage grievances",
    "investigator": "Read and act on whistleblower reports (holds the decryption passphrase)",
    "viewer": "Read-only access to the console",
}
ROLE_RANK = {"viewer": 1, "investigator": 2, "analyst": 2, "admin": 3, "owner": 4}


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
        raise ValueError(f"{p['name']} includes exactly {p['module_slots']} sector module; you picked {len(chosen)}")
    return list(p["fixed_modules"]) + chosen


def public_catalog(currency: str | None = None) -> dict[str, Any]:
    cur = (currency or get_settings().default_currency).upper()
    out = []
    for pid, p in plans().items():
        price = (p.get("prices") or {}).get(cur)
        out.append({"id": pid, **{k: v for k, v in p.items() if k != "prices"}, "price": price, "currency": cur})
    return {"modules": MODULES, "plans": out, "roles": ROLES, "currencies": ["NGN", "USD"]}
