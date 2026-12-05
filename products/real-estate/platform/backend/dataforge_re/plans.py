"""Product catalog: the nine solutions and the three commercial tiers (Starter, Growth, Enterprise).

Prices are DEFAULTS - override them per deployment with DFRE_PLANS_FILE (YAML, same shape as PLANS).
Amounts are in minor units (kobo / cents).
"""
from __future__ import annotations

import copy
from functools import lru_cache
from typing import Any

from .settings import get_settings

MODULES: list[dict[str, Any]] = [
    {"id": "entity", "name": "Entity Resolution & Lakehouse", "short": "Entity resolution",
     "problem": "Fragmented property data", "summary": "Unify listings from CRMs, scrapes, PDFs and registries into one golden record per property with fuzzy matching and geocoding.",
     "outcomes": ["Single source of truth for listings", "Eliminates double counting and valuation errors"],
     "stack": ["Apache Spark", "Delta/Parquet lakehouse", "PostGIS-ready geohash blocking", "Jaro-Winkler + token matching"], "markets": "NG +++, Global ++"},
    {"id": "registry", "name": "Land Registry Ledger", "short": "Land registry",
     "problem": "Title fraud and land disputes", "summary": "Digitise titles with OCR, hash every document onto a permissioned, signed and hash-chained ledger and verify any title instantly.",
     "outcomes": ["Reduces land disputes and forgery", "Enables title insurance and faster due diligence"],
     "stack": ["Ed25519-signed blocks", "Merkle anchoring", "Tesseract OCR", "Hyperledger Fabric adapter"], "markets": "NG +++"},
    {"id": "rentrisk", "name": "Rent Default Prediction", "short": "Rent risk",
     "problem": "Cash-flow volatility", "summary": "Score each tenant's 30-day default probability from payment behaviour, mobile-money history and utilities, then automate reminders and deposit rules.",
     "outcomes": ["Reduce bad debt by 20-30%", "Dynamic deposits and reminder automation"],
     "stack": ["Gradient boosting (XGBoost / scikit-learn)", "Feature pipeline", "Kafka events"], "markets": "NG ++, Global +"},
    {"id": "avm", "name": "Automated Valuation Model", "short": "Valuation (AVM)",
     "problem": "Slow manual valuation", "summary": "Instant, explainable valuations with confidence bands and comparables from geospatial, listing and transaction data.",
     "outcomes": ["Underwriting from 2 weeks to under 1 day", "Drives mortgage market growth"],
     "stack": ["Hedonic gradient boosting + quantile bands", "Geospatial comparables", "FastAPI"], "markets": "NG +++, Global +"},
    {"id": "vacancy", "name": "Vacancy Intelligence (IoT)", "short": "Vacancy",
     "problem": "Unused properties", "summary": "Stream utility and motion sensor data, flag vacant units, match them with lease schedules and recommend re-listing.",
     "outcomes": ["Reduce holding costs by 15-25%", "More efficient leasing agents"],
     "stack": ["HTTP + MQTT ingest", "Time-series baselines", "Anomaly detection"], "markets": "Global ++, NG commercial +"},
    {"id": "maintenance", "name": "Maintenance Dispatch", "short": "Maintenance",
     "problem": "Slow, inefficient repairs", "summary": "Classify WhatsApp, email and voice complaints by trade and urgency, dispatch to the right team and track SLAs.",
     "outcomes": ["Cut average repair time by 40%", "Higher tenant retention"],
     "stack": ["NLP classifier (+ optional zero-shot)", "Twilio WhatsApp webhook", "SLA engine"], "markets": "NG ++, Global +"},
    {"id": "index", "name": "Real Estate Price Index", "short": "Price index",
     "problem": "Missing market benchmarks", "summary": "Monthly hedonic and repeat-sales indices by zone with confidence intervals, published through an API.",
     "outcomes": ["Institutional-grade benchmark", "Attracts pension funds and foreign capital"],
     "stack": ["Time-dummy hedonic regression", "Bailey-Muth-Nourse repeat sales", "Spark batch"], "markets": "NG +++, Global +"},
    {"id": "privacy", "name": "Privacy Data Mesh", "short": "Privacy & governance",
     "problem": "NDPR / GDPR exposure", "summary": "Domain ownership, PII tokenisation, consent records, a policy engine and data-subject request handling with a full audit trail.",
     "outcomes": ["Avoid fines up to 2% of annual revenue", "Builds tenant trust"],
     "stack": ["Format-preserving tokenisation + vault", "Policy engine (OPA-compatible)", "Consent ledger"], "markets": "NG +, Global ++"},
    {"id": "sync", "name": "Offline-First Field Sync", "short": "Field sync",
     "problem": "Intermittent internet", "summary": "Agents capture inspections and listings with no connectivity; CRDT merging syncs everything conflict-free when they reconnect.",
     "outcomes": ["3x more field data captured", "Seamless background sync"],
     "stack": ["CRDT (LWW-map + hybrid logical clocks)", "IndexedDB / SQLite clients", "Delta sync API"], "markets": "NG +++, Global +"},
]
MODULE_IDS = [m["id"] for m in MODULES]
STARTER_CHOICES = ["entity", "avm", "index"]

PLANS: dict[str, dict[str, Any]] = {
    "starter": {
        "name": "Starter", "tagline": "One pipeline, one region.",
        "self_serve": True, "module_slots": 1, "module_choices": STARTER_CHOICES,
        "seats": 5, "regions": 1, "api_calls_month": 50_000, "records": 250_000,
        "features": ["One solution: entity resolution, AVM or price index", "API access with documentation", "1 region, 5 seats",
                     "Email support", "14-day free trial"],
        "prices": {"NGN": {"month": 75_000_000, "year": 750_000_000}, "USD": {"month": 49_000, "year": 490_000}},
        "sso": False, "sla": None, "support": "email",
    },
    "growth": {
        "name": "Growth", "tagline": "Three integrated pipelines plus a dashboard.",
        "self_serve": True, "module_slots": 3, "module_choices": MODULE_IDS,
        "seats": 25, "regions": 3, "api_calls_month": 500_000, "records": 5_000_000,
        "features": ["Any three solutions on one lakehouse", "Executive dashboard", "Quarterly model tuning", "3 regions, 25 seats",
                     "Priority support", "14-day free trial"],
        "prices": {"NGN": {"month": 295_000_000, "year": 2_950_000_000}, "USD": {"month": 195_000, "year": 1_950_000}},
        "sso": False, "sla": "99.5%", "support": "priority",
    },
    "enterprise": {
        "name": "Enterprise", "tagline": "The full suite, operated for you.",
        "self_serve": False, "module_slots": 9, "module_choices": MODULE_IDS,
        "seats": None, "regions": None, "api_calls_month": None, "records": None,
        "features": ["All nine solutions", "Dedicated environment", "SLA-backed managed operations", "SSO (OIDC) and enforced MFA",
                     "Custom integrations and data partnerships", "Unlimited seats and regions"],
        "prices": None, "sso": True, "sla": "99.9%", "support": "dedicated",
    },
}
ROLES = {
    "owner": "Full control including billing and deleting the organisation",
    "admin": "Manage team, API keys, settings and all solutions",
    "analyst": "Use and configure solutions, run jobs, export data",
    "viewer": "Read-only access to dashboards and results",
    "field_agent": "Offline field capture and maintenance updates only",
}
ROLE_RANK = {"viewer": 1, "field_agent": 1, "analyst": 2, "admin": 3, "owner": 4}


@lru_cache
def plans() -> dict[str, dict[str, Any]]:
    out = copy.deepcopy(PLANS)
    f = get_settings().plans_file
    if f:
        import yaml

        with open(f) as fh:
            override = yaml.safe_load(fh) or {}
        for k, v in override.items():
            out.setdefault(k, {}).update(v)
    return out


def plan(pid: str) -> dict[str, Any]:
    p = plans().get(pid)
    if not p:
        raise KeyError(pid)
    return p


def validate_modules(plan_id: str, modules: list[str]) -> list[str]:
    p = plan(plan_id)
    mods = list(dict.fromkeys(m for m in modules if m))
    if plan_id == "enterprise":
        return list(MODULE_IDS)
    bad = [m for m in mods if m not in p["module_choices"]]
    if bad:
        raise ValueError(f"{', '.join(bad)} not available on {p['name']}")
    if len(mods) != p["module_slots"]:
        raise ValueError(f"{p['name']} includes exactly {p['module_slots']} solution(s); you picked {len(mods)}")
    return mods


def public_catalog(currency: str | None = None) -> dict[str, Any]:
    cur = (currency or get_settings().default_currency).upper()
    out = []
    for pid, p in plans().items():
        price = (p.get("prices") or {}).get(cur)
        out.append({"id": pid, **{k: v for k, v in p.items() if k != "prices"}, "price": price, "currency": cur})
    return {"modules": MODULES, "plans": out, "roles": ROLES, "currencies": ["NGN", "USD"]}
