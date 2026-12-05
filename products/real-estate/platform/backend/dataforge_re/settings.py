"""All runtime settings come from environment variables prefixed DFRE_ (12-factor)."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DFRE_", env_file=".env", extra="ignore")

    env_name: str = "dev"
    product_name: str = "DataForge Real Estate Suite"
    company_name: str = "DataForge Consulting"
    support_email: str = "info@dataforgenigeria.com"
    base_url: str = "http://localhost:8090"

    database_url: str = "sqlite:///./var/dfre.db"
    db_pool_size: int = 10

    # security
    secret_key: str = ""                     # signs sessions + derives the PII vault key. REQUIRED in production.
    vault_key: str = ""                      # optional separate Fernet key for the PII token vault
    session_hours: int = 12
    cookie_secure: bool = False              # true behind HTTPS
    cors_origins: list[str] = Field(default_factory=list)
    password_min_length: int = 10
    login_max_attempts: int = 8              # per email per 15 minutes
    signup_enabled: bool = True
    signup_rate_per_hour: int = 10           # per client IP
    superadmin_emails: list[str] = Field(default_factory=list)   # these users get the DataForge admin console

    # SSO (OIDC) - enterprise
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_allowed_domains: list[str] = Field(default_factory=list)

    # billing
    billing_provider: str = "manual"         # manual | paystack | stripe
    paystack_secret_key: str = ""
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    default_currency: str = "NGN"
    trial_days: int = 14
    plans_file: str = ""                     # optional YAML overriding plans/prices

    # email
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = "DataForge <no-reply@dataforgenigeria.com>"
    smtp_starttls: bool = True
    sales_notify_email: str = "info@dataforgenigeria.com"

    # events / integrations
    kafka_bootstrap_servers: str = ""
    kafka_topic: str = "dataforge.realestate.events"
    twilio_auth_token: str = ""              # verifies WhatsApp/SMS webhooks for maintenance intake
    hf_zero_shot_url: str = ""               # optional HF inference endpoint for zero-shot ticket classification
    hf_api_key: str = ""
    nominatim_url: str = ""                  # optional geocoder (OpenStreetMap Nominatim) - offline gazetteer is used otherwise
    opa_url: str = ""                        # optional Open Policy Agent; built-in policy engine otherwise
    mqtt_url: str = ""                       # optional MQTT broker for IoT readings (HTTP ingest is always available)

    # spark (batch jobs for large tenants)
    spark_master_url: str = "local[*]"
    lakehouse_dir: str = "./var/lakehouse"

    # ledger
    ledger_anchor_hours: int = 24
    ledger_signing_key: str = ""             # Ed25519 private key (PEM, base64). Generated per install if empty.

    # rate limiting
    rate_limit_per_minute: int = 600

    web_dir: str = ""
    log_level: str = "INFO"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    def resolved_web_dir(self) -> Path | None:
        cands = [self.web_dir] if self.web_dir else []
        here = Path(__file__).resolve()
        cands += [str(here.parents[2] / "web" / "dist"), "/app/web/dist"]
        for c in cands:
            if c and (Path(c) / "index.html").exists():
                return Path(c)
        return None


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.is_sqlite:
        p = s.database_url.replace("sqlite:///", "")
        if p and p != ":memory:":
            Path(p).parent.mkdir(parents=True, exist_ok=True)
    return s


def reset_settings():
    get_settings.cache_clear()


def is_production() -> bool:
    return get_settings().env_name.lower() in ("prod", "production")


os.environ.setdefault("PYTHONHASHSEED", "0")
