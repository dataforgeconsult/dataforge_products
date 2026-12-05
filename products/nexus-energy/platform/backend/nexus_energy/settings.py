"""All runtime settings come from environment variables prefixed NXE_ (12-factor)."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="NXE_", env_file=".env", extra="ignore")

    env_name: str = "dev"
    product_name: str = "Nexus Energy"
    company_name: str = "DataForge Consulting"
    support_email: str = "info@dataforgenigeria.com"
    base_url: str = "http://localhost:8093"

    database_url: str = "sqlite:///./var/nxe.db"
    db_pool_size: int = 10

    # security
    secret_key: str = ""                     # signs sessions, derives encryption keys. REQUIRED in production.
    vault_key: str = ""                      # optional separate Fernet key; reserved, no Nexus module uses it today
    session_hours: int = 12
    cookie_secure: bool = False
    cors_origins: list[str] = Field(default_factory=list)
    password_min_length: int = 10
    login_max_attempts: int = 8
    signup_enabled: bool = True
    signup_rate_per_hour: int = 10
    superadmin_emails: list[str] = Field(default_factory=list)

    # SSO (OIDC) - Sovereign / National
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_allowed_domains: list[str] = Field(default_factory=list)

    # billing
    billing_provider: str = "manual"         # manual | paystack | stripe
    paystack_secret_key: str = ""
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    default_currency: str = "USD"
    trial_days: int = 14
    plans_file: str = ""

    # email
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = "Nexus Energy <no-reply@dataforgenigeria.com>"
    smtp_starttls: bool = True
    sales_notify_email: str = "info@dataforgenigeria.com"

    # ingest + field app
    public_rate_per_minute: int = 120        # per IP, unauthenticated endpoints
    ingest_max_batch: int = 20000            # readings per device request
    offline_days: int = 7                    # how long the inspection app may hold unsynced results
    max_future_skew_minutes: int = 5         # device clocks further ahead than this are rejected
    alert_webhook_timeout: float = 5.0       # seconds, for outbound Slack / WhatsApp-provider / generic alert webhooks

    # events / integrations
    kafka_bootstrap_servers: str = ""
    kafka_topic: str = "nexus.energy.events"

    lakehouse_dir: str = "./var/lake"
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
