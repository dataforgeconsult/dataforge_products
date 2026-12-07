"""Platform-wide settings, loaded from environment variables (prefix RECONIX_) or a .env file.

Every deployment type (Kubernetes, on-prem, cloud) configures the platform exclusively
through these variables, so the same image / package runs everywhere.
"""
from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RECONIX_", env_file=".env", extra="ignore")

    # ---- general ----
    env_name: str = "dev"
    log_level: str = "INFO"
    api_keys: str = ""  # comma separated; empty = auth disabled (dev only)
    api_host: str = "0.0.0.0"
    api_port: int = 8080
    cors_origins: str = "*"

    # ---- licence (edition) ----
    license: str = ""  # licence token issued by DataForge; empty = Evaluation edition
    license_file: str = ""  # or a file holding the token (e.g. a mounted Secret)

    # ---- connection secrets (Fernet key: python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())")
    secret_key: str = ""  # REQUIRED in production; dev falls back to a key derived from the DB url (with a warning)
    discovery_timeout_seconds: int = 20
    ui_dir: str = ""  # built UI (ui/dist); auto-detected when empty
    ui_brand_name: str = "DataForge"
    ui_product_name: str = "Reconix"
    ui_logo_url: str = "/brand/logo.svg"

    # ---- metadata store ----
    database_url: str = "sqlite:///./reconix.db"
    db_pool_size: int = 10

    # ---- spark ----
    spark_master_url: str = "spark://spark-master:7077"
    spark_app_prefix: str = "reconix"
    spark_packages: str = ""  # comma separated maven coordinates (spark.jars.packages)
    spark_jars: str = ""  # comma separated local jar paths (spark.jars)
    spark_conf_json: str = "{}"  # extra spark conf as JSON object
    spark_shuffle_partitions: int = 200
    spark_driver_host: str = ""  # set to pod IP / host IP reachable from executors
    spark_driver_port: int = 0  # fixed port (k8s/firewalls); 0 = random
    spark_block_manager_port: int = 0
    spark_executor_memory: str = ""
    spark_executor_cores: str = ""
    spark_cores_max: str = ""
    spark_launch_mode: str = "python"  # python | spark-submit | ssh
    spark_home: str = "/opt/spark"

    # ---- ssh launch mode (driver started on the Spark master / edge node over SSH) ----
    ssh_hosts: str = ""  # "master1,master2:2222,user@master3" - first reachable wins
    ssh_user: str = ""
    ssh_port: int = 22
    ssh_key_file: str = ""  # private key (0600); empty = ssh-agent / default keys
    ssh_known_hosts_file: str = ""  # pinned host keys
    ssh_strict_host_key_checking: bool = True  # false = accept-new (first connect only)
    ssh_jump_host: str = ""  # bastion, e.g. ops@bastion:22 (ProxyJump)
    ssh_connect_timeout: int = 15
    ssh_extra_options: str = ""  # extra ssh args, e.g. "-o Ciphers=aes256-gcm@openssh.com"
    ssh_binary: str = "ssh"
    ssh_remote_mode: str = "reconix"  # reconix (python driver) | spark-submit
    ssh_remote_reconix_bin: str = "/opt/reconix/venv/bin/reconix"
    ssh_remote_spark_home: str = "/opt/spark"
    ssh_remote_entry: str = "/opt/reconix/src/reconix/entry.py"
    ssh_remote_env_file: str = "/etc/reconix/reconix.env"
    ssh_remote_workdir: str = "/opt/reconix"
    ssh_remote_command: str = ""  # full override; placeholders {run_id} {master} {reconix_bin} {spark_home} {entry}
    ssh_detach: bool = False
    ssh_remote_log_dir: str = "/var/log/reconix"

    # ---- checkpoint / resume ----
    checkpoint_dir: str = "/data/reconix/checkpoints"  # MUST be shared storage (NFS/HDFS/S3/ADLS/GCS)
    # ---- uploads from the console
    upload_dir: str = "/data/reconix/uploads"  # "Reconix server" destination; shared storage when Spark runs elsewhere
    upload_max_mb_local: int = 100  # size limit for files kept on the Reconix server
    upload_max_mb: int = 2048  # size limit for files sent to object storage or loaded into a database
    upload_jdbc_batch_rows: int = 5000
    checkpoint_retention_days: int = 7

    # ---- worker ----
    worker_concurrency: int = 2
    worker_poll_seconds: int = 5
    heartbeat_seconds: int = 30
    stale_run_seconds: int = 600

    # ---- scheduler ----
    scheduler_enabled: bool = True  # every worker runs the scheduler; firing is claimed atomically in the DB
    scheduler_tick_seconds: int = 15
    scheduler_default_timezone: str = "Africa/Lagos"

    # ---- kafka events ----
    kafka_enabled: bool = False
    kafka_bootstrap_servers: str = "kafka:9092"
    kafka_topic: str = "reconix.run.events"
    kafka_security_protocol: str = "PLAINTEXT"  # PLAINTEXT | SSL | SASL_PLAINTEXT | SASL_SSL
    kafka_sasl_mechanism: str = ""  # PLAIN | SCRAM-SHA-256 | SCRAM-SHA-512
    kafka_sasl_username: str = ""
    kafka_sasl_password: str = ""
    kafka_ssl_cafile: str = ""
    kafka_client_id: str = "reconix"

    # ---- email ----
    smtp_enabled: bool = False
    smtp_host: str = "localhost"
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = True
    smtp_ssl: bool = False
    smtp_from: str = "reconix@localhost"
    ui_base_url: str = ""  # used for deep links in emails

    # ---- AI gateway ----
    ai_enabled: bool = True
    ai_gateway_url: str = "https://mfm.ai-gateway.com"
    ai_gateway_api_key: str = ""
    ai_chat_path: str = "/v1/chat/completions"
    ai_models_path: str = "/v1/models"
    ai_auth_header: str = "Authorization"
    ai_auth_scheme: str = "Bearer"
    ai_default_model: str = "deepseek-4.1"
    ai_fallback_models: str = "kimi-2.6"
    ai_timeout_seconds: int = 180
    ai_max_retries: int = 2
    ai_temperature: float = 0.1
    ai_max_input_chars: int = 120_000
    ai_auto_run_report: bool = True

    # ---- testing hooks ----
    debug_fail_stage: str = Field(default="", description="Force a failure at this stage (testing resume)")

    @field_validator("spark_conf_json")
    @classmethod
    def _valid_json(cls, v: str) -> str:
        json.loads(v or "{}")
        return v

    @property
    def api_key_list(self) -> list[str]:
        return [k.strip() for k in self.api_keys.split(",") if k.strip()]

    @property
    def spark_conf(self) -> dict[str, Any]:
        return json.loads(self.spark_conf_json or "{}")

    @property
    def ai_models(self) -> list[str]:
        models = [self.ai_default_model] + [m.strip() for m in self.ai_fallback_models.split(",") if m.strip()]
        seen: list[str] = []
        for m in models:
            if m not in seen:
                seen.append(m)
        return seen


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
