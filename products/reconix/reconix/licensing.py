"""Reconix editions and licences.

Reconix is installed on the customer's own infrastructure, so tiers are carried by a licence that
DataForge signs (Ed25519) and the platform verifies offline. No call home, so it works air-gapped.

Editions
    evaluation    no licence installed: every Professional feature, at small scale, for trying Reconix
    essentials    one operations team and its core reconciliations
    professional  reconciliation across the business: all connectors, AI reports, Kafka, SSH launch
    enterprise    no limits: AI drafting from requirement documents, custom connector plugins

Where limits are enforced
    saving a recon (API, CLI, approved AI draft)   active recons, legs per recon, connector types,
                                                   custom plugins, SSH launch override
    re-enabling a recon                            active recons
    saving a connection                            connection types
    creating / enabling a schedule                 schedules
    claiming a run (worker)                        runs executing at once
    at run time                                    Kafka events, AI run report, SSH launch
    AI endpoints                                   reports and insights, drafts

Expiry never stops reconciliations. A licence keeps its edition for GRACE_DAYS after it expires,
with a warning in the console. After that the configuration becomes read-only (no new or changed
recons, connections or schedules) until a renewed licence is installed; runs, resumes and existing
schedules carry on.

Licence token: base64url(payload JSON) + "." + base64url(Ed25519 signature of the payload bytes).
Install it with RECONIX_LICENSE (the token) or RECONIX_LICENSE_FILE (a file holding the token).
DataForge issues tokens with `reconix license issue` and the private signing key, which never ships.
"""
from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from .settings import get_settings

log = logging.getLogger(__name__)

# DataForge licence-signing public key (Ed25519, raw, base64). Rotate by shipping a new key here.
PUBLIC_KEY_B64 = "JQ+FgFAoaoLgiU8kH/hOpkBXWs/G+iagJ9MmF95/MrI="
GRACE_DAYS = 30
UNLIMITED = None

ESSENTIAL_CONNECTORS = ["jdbc", "file", "tempview", "sql", "s3", "storagegrid", "minio", "hdfs", "bank_statement"]
ESSENTIAL_SINKS = ["jdbc", "file", "tempview", "console", "s3", "storagegrid", "minio", "hdfs"]
ESSENTIAL_CONNECTIONS = ["postgres", "mysql", "sqlserver", "oracle", "db2", "sqlite", "jdbc",
                         "s3", "storagegrid", "minio", "hdfs", "local"]
ALL = ["*"]

FEATURES = {
    "ai_reports": "AI run reports",
    "ai_insights": "AI history insights",
    "ai_drafts": "AI drafting of recons from requirement documents",
    "kafka_events": "Run events to Kafka",
    "ssh_launch": "SSH launch on the Spark master",
    "custom_plugins": "Custom connector plugins",
}

EDITIONS: dict[str, dict[str, Any]] = {
    "evaluation": {
        "name": "Evaluation", "rank": 0,
        "summary": "No licence installed. Every Professional feature, at a small scale, to try Reconix.",
        "limits": {"active_recons": 5, "legs_per_recon": 4, "schedules": 5, "concurrent_runs": 2},
        "connectors": ALL, "sinks": ALL, "connection_types": ALL,
        "features": ["ai_reports", "ai_insights", "kafka_events", "ssh_launch"],
        "support": "Community: documentation and email",
    },
    "essentials": {
        "name": "Essentials", "rank": 1,
        "summary": "One operations team and its core reconciliations: databases and file stores, guided onboarding, "
                   "schedules, resume, exception outputs, alerts and email.",
        "limits": {"active_recons": 10, "legs_per_recon": 2, "schedules": 20, "concurrent_runs": 2},
        "connectors": ESSENTIAL_CONNECTORS, "sinks": ESSENTIAL_SINKS, "connection_types": ESSENTIAL_CONNECTIONS,
        "features": [],
        "support": "Business hours, next business day response",
    },
    "professional": {
        "name": "Professional", "rank": 2,
        "summary": "Reconciliation across the business: every connector, chained legs, AI run reports and insights, "
                   "Kafka events and SSH launch.",
        "limits": {"active_recons": 75, "legs_per_recon": 12, "schedules": 200, "concurrent_runs": 8},
        "connectors": [c for c in ["jdbc", "file", "table", "tempview", "sql", "kafka", "spark_format", "http", "s3",
                                   "storagegrid", "minio", "azure", "gcs", "hdfs", "mongodb", "bank_statement"]],
        "sinks": ["jdbc", "file", "table", "kafka", "tempview", "console", "spark_format", "s3", "storagegrid", "minio",
                  "azure", "gcs", "hdfs", "mongodb"],
        "connection_types": ALL,
        "features": ["ai_reports", "ai_insights", "kafka_events", "ssh_launch"],
        "support": "Priority, 4-hour response in business hours",
    },
    "enterprise": {
        "name": "Enterprise", "rank": 3,
        "summary": "No limits, AI drafting of recons from requirement documents, custom connector plugins and a "
                   "dedicated DataForge team.",
        "limits": {"active_recons": UNLIMITED, "legs_per_recon": UNLIMITED, "schedules": UNLIMITED, "concurrent_runs": UNLIMITED},
        "connectors": ALL, "sinks": ALL, "connection_types": ALL,
        "features": list(FEATURES),
        "support": "Dedicated team, 24x7 for production incidents",
    },
}
LIMIT_LABELS = {"active_recons": "active reconciliations", "legs_per_recon": "legs per reconciliation",
                "schedules": "enabled schedules", "concurrent_runs": "runs at once"}


class LicenseError(PermissionError):
    """A change or action is outside the installed edition. `code` is stable for API clients."""

    def __init__(self, message: str, code: str = "edition_limit", feature: Optional[str] = None):
        super().__init__(message)
        self.code, self.feature = code, feature


# ------------------------------------------------------------------ tokens
def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _public_key():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    return Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC_KEY_B64))


def issue(private_key_pem: bytes, customer: str, edition: str, expires: date, licence_id: Optional[str] = None,
          limits: Optional[dict[str, Optional[int]]] = None, features: Optional[list[str]] = None,
          notes: Optional[str] = None) -> str:
    """Sign a licence token (DataForge side). `limits` / `features` add to the edition for custom deals."""
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    if edition not in EDITIONS or edition == "evaluation":
        raise ValueError(f"edition must be one of {[e for e in EDITIONS if e != 'evaluation']}")
    bad = [f for f in (features or []) if f not in FEATURES]
    if bad:
        raise ValueError(f"unknown features {bad}")
    unknown = [k for k in (limits or {}) if k not in LIMIT_LABELS]
    if unknown:
        raise ValueError(f"unknown limits {unknown}")
    import secrets

    payload = {"v": 1, "licence_id": licence_id or "RCX-" + secrets.token_hex(4).upper(), "customer": customer,
               "edition": edition, "issued_at": date.today().isoformat(), "expires_at": expires.isoformat(),
               "limits": limits or {}, "features": features or [], "notes": notes or ""}
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    key = load_pem_private_key(private_key_pem, password=None)
    return _b64e(body) + "." + _b64e(key.sign(body))


def verify(token: str) -> dict[str, Any]:
    """Return the payload of a valid token; raise ValueError otherwise."""
    from cryptography.exceptions import InvalidSignature

    try:
        body_s, sig_s = token.strip().split(".")
        body = _b64d(body_s)
        _public_key().verify(_b64d(sig_s), body)
        payload = json.loads(body)
    except InvalidSignature:
        raise ValueError("licence signature is not valid (not issued by DataForge, or altered)")
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"licence cannot be read: {e}")
    if payload.get("edition") not in EDITIONS:
        raise ValueError(f"licence names an unknown edition: {payload.get('edition')}")
    return payload


# ------------------------------------------------------------------ the installed licence
@dataclass
class License:
    edition: str
    name: str
    status: str  # evaluation | active | grace | expired | invalid
    limits: dict[str, Optional[int]]
    features: list[str]
    connectors: list[str]
    sinks: list[str]
    connection_types: list[str]
    support: str
    customer: Optional[str] = None
    licence_id: Optional[str] = None
    expires_at: Optional[str] = None
    days_left: Optional[int] = None
    message: Optional[str] = None
    read_only: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def has(self, feature: str) -> bool:
        return feature in self.features

    def limit(self, name: str) -> Optional[int]:
        return self.limits.get(name)

    @staticmethod
    def _allows(allowed: list[str], value: str) -> bool:
        return allowed == ALL or value in allowed

    def allows_connector(self, c: str) -> bool:
        return self._allows(self.connectors, c)

    def allows_sink(self, c: str) -> bool:
        return self._allows(self.sinks, c)

    def allows_connection(self, t: str) -> bool:
        return self._allows(self.connection_types, t)


def _build(edition: str, status: str, payload: Optional[dict[str, Any]] = None, message: Optional[str] = None,
           today: Optional[date] = None) -> License:
    e = EDITIONS[edition]
    limits = dict(e["limits"])
    features = list(e["features"])
    if payload:
        limits.update(payload.get("limits") or {})
        features += [f for f in payload.get("features") or [] if f not in features]
    lic = License(edition=edition, name=e["name"], status=status, limits=limits, features=features,
                  connectors=list(e["connectors"]), sinks=list(e["sinks"]), connection_types=list(e["connection_types"]),
                  support=e["support"], message=message)
    if payload:
        lic.customer, lic.licence_id, lic.expires_at = payload.get("customer"), payload.get("licence_id"), payload.get("expires_at")
        if lic.expires_at:
            lic.days_left = (date.fromisoformat(lic.expires_at) - (today or date.today())).days
    if "custom_plugins" in features and lic.connectors != ALL:
        lic.connectors.append("custom")
        lic.sinks.append("custom")
    return lic


def load_license(token: Optional[str] = None, today: Optional[date] = None) -> License:
    s = get_settings()
    if token is None:
        token = (getattr(s, "license", "") or "").strip()
        f = getattr(s, "license_file", "")
        if not token and f:
            try:
                token = Path(f).read_text().strip()
            except OSError as e:
                return _build("evaluation", "invalid", message=f"Licence file {f} cannot be read ({e}). Running as Evaluation.")
    if not token:
        msg = "No licence installed. Running as Evaluation."
        if s.env_name.lower().startswith("prod"):
            msg += " Production use needs a licence from DataForge (info@dataforgenigeria.com)."
        return _build("evaluation", "evaluation", message=msg)
    try:
        p = verify(token)
    except ValueError as e:
        log.error("licence: %s", e)
        return _build("evaluation", "invalid", message=f"{e}. Running as Evaluation.")
    today = today or date.today()
    exp = date.fromisoformat(p["expires_at"])
    if today <= exp:
        lic = _build(p["edition"], "active", p, today=today)
        if lic.days_left is not None and lic.days_left <= 30:
            lic.message = f"Licence expires on {exp:%d %B %Y}. Contact DataForge to renew."
        return lic
    if today <= exp + timedelta(days=GRACE_DAYS):
        lic = _build(p["edition"], "grace", p, today=today)
        lic.message = (f"Licence expired on {exp:%d %B %Y}. Everything keeps working until "
                       f"{exp + timedelta(days=GRACE_DAYS):%d %B %Y}; after that the configuration becomes read-only.")
        return lic
    lic = _build(p["edition"], "expired", p, today=today)
    lic.read_only = True
    lic.message = (f"Licence expired on {exp:%d %B %Y}. Reconciliations and schedules keep running, but recons, "
                   "connections and schedules cannot be added or changed until a renewed licence is installed.")
    return lic


@lru_cache
def current() -> License:
    lic = load_license()
    if lic.message:
        (log.warning if lic.status in ("invalid", "expired", "grace") else log.info)("licence: %s", lic.message)
    return lic


def reset_cache() -> None:
    current.cache_clear()


# ------------------------------------------------------------------ checks
def _upgrade(lic: License) -> str:
    return f"Your {lic.name} edition does not include this. Contact DataForge to upgrade (info@dataforgenigeria.com)."


def require_feature(feature: str, lic: Optional[License] = None) -> None:
    lic = lic or current()
    if not lic.has(feature):
        raise LicenseError(f"{FEATURES[feature]}: {_upgrade(lic)}", code="feature_not_in_edition", feature=feature)


def require_writable(lic: Optional[License] = None) -> None:
    lic = lic or current()
    if lic.read_only:
        raise LicenseError(lic.message or "The licence has expired; configuration is read-only.", code="licence_expired")


def _over(lic: License, name: str, count: int) -> None:
    lim = lic.limit(name)
    if lim is not None and count > lim:
        raise LicenseError(f"{lic.name} allows {lim} {LIMIT_LABELS[name]}; this would make {count}. {_upgrade(lic)}",
                           code="edition_limit", feature=name)


def check_recon(cfg: Any, active_after_save: int, lic: Optional[License] = None) -> None:
    """Validate a recon definition against the edition before it is saved."""
    lic = lic or current()
    require_writable(lic)
    _over(lic, "active_recons", active_after_save)
    _over(lic, "legs_per_recon", sum(len(l.pairs()) for l in cfg.legs))  # each extra source counts as a comparison
    for d in cfg.datasets:
        c = getattr(d.connector, "value", d.connector)
        if not lic.allows_connector(c):
            raise LicenseError(f"Source '{d.name}' uses the {c} connector. {_upgrade(lic)}", code="connector_not_in_edition", feature=c)
    sinks = []
    for leg in cfg.legs:
        out = getattr(leg, "output", None)
        if out is not None:
            sinks += [(f"leg '{leg.name}'", getattr(out, k)) for k in ("exceptions", "forward_unmatched", "backward_unmatched",
                                                                       "mismatched", "duplicates", "matched")]
    out = cfg.default_output
    sinks += [("default output", getattr(out, k)) for k in ("exceptions", "forward_unmatched", "backward_unmatched",
                                                            "mismatched", "duplicates", "matched")]
    if cfg.metrics_sink is not None:
        sinks.append(("metrics sink", cfg.metrics_sink))
    for where, sk in sinks:
        if sk is None:
            continue
        c = getattr(sk.connector, "value", sk.connector)
        if not lic.allows_sink(c):
            raise LicenseError(f"The {where} writes with the {c} connector. {_upgrade(lic)}", code="connector_not_in_edition", feature=c)
    if cfg.execution is not None and cfg.execution.launch_mode == "ssh":
        require_feature("ssh_launch", lic)


def check_connection(conn_type: str, lic: Optional[License] = None) -> None:
    lic = lic or current()
    require_writable(lic)
    if not lic.allows_connection(conn_type):
        raise LicenseError(f"{conn_type} connections: {_upgrade(lic)}", code="connector_not_in_edition", feature=conn_type)


def check_schedules(enabled_after: int, lic: Optional[License] = None) -> None:
    lic = lic or current()
    require_writable(lic)
    _over(lic, "schedules", enabled_after)


def run_slots_free(running: int, lic: Optional[License] = None) -> bool:
    lim = (lic or current()).limit("concurrent_runs")
    return lim is None or running < lim


def summary(lic: Optional[License] = None, usage: Optional[dict[str, int]] = None) -> dict[str, Any]:
    """What the console and GET /api/v1/license show."""
    lic = lic or current()
    return {
        "edition": lic.edition, "name": lic.name, "status": lic.status, "customer": lic.customer,
        "licence_id": lic.licence_id, "expires_at": lic.expires_at, "days_left": lic.days_left,
        "message": lic.message, "read_only": lic.read_only, "support": lic.support,
        "limits": {k: {"label": LIMIT_LABELS[k], "limit": v, "used": (usage or {}).get(k)} for k, v in lic.limits.items()},
        "features": {k: {"label": v, "included": lic.has(k)} for k, v in FEATURES.items()},
        "connectors": lic.connectors, "sinks": lic.sinks, "connection_types": lic.connection_types,
        "editions": [{"id": k, "name": v["name"], "summary": v["summary"], "limits": v["limits"],
                      "features": v["features"], "support": v["support"]} for k, v in EDITIONS.items() if k != "evaluation"],
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
