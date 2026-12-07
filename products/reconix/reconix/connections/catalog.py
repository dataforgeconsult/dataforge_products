"""Connector catalog: every source/target type, its connection fields (rendered as form boxes in the UI),
which fields are secret, and what can be discovered (databases / schemas / tables / columns / files)."""
from __future__ import annotations

from typing import Any

# field helpers --------------------------------------------------------------------------------
def F(name: str, label: str, type: str = "text", required: bool = False, default: Any = None, secret: bool = False,
      help: str = "", placeholder: str = "", options: list | None = None, show_if: dict | None = None) -> dict:
    d = {"name": name, "label": label, "type": type, "required": required, "secret": secret}
    if default is not None:
        d["default"] = default
    if help:
        d["help"] = help
    if placeholder:
        d["placeholder"] = placeholder
    if options:
        d["options"] = options
    if show_if:
        d["show_if"] = show_if
    return d


HOST = F("host", "Host", required=True, placeholder="db.example.com")
USER = F("user", "Username", required=True)
PWD = F("password", "Password", "password", secret=True)
PROPS = F("properties", "Extra JDBC properties", "textarea", placeholder="key=value per line",
          help="Appended to the JDBC URL/properties, e.g. ssl=true")

DB_ACTIONS = ["test", "databases", "schemas", "tables", "columns", "preview"]
OBJ_ACTIONS = ["test", "buckets", "list", "columns", "preview"]
FILE_FORMATS = ["csv", "parquet", "json", "orc", "avro", "delta", "text"]

CATALOG: list[dict[str, Any]] = [
    # ---------------------------------------------------------------- databases (JDBC)
    {"type": "postgres", "label": "PostgreSQL", "group": "Databases", "kind": "jdbc", "actions": DB_ACTIONS,
     "fields": [HOST, F("port", "Port", "number", default=5432), F("database", "Database", required=True), USER, PWD,
                F("sslmode", "SSL mode", "select", default="prefer", options=["disable", "prefer", "require", "verify-full"]),
                PROPS]},
    {"type": "mysql", "label": "MySQL / MariaDB", "group": "Databases", "kind": "jdbc", "actions": DB_ACTIONS,
     "fields": [HOST, F("port", "Port", "number", default=3306), F("database", "Database"), USER, PWD, PROPS]},
    {"type": "sqlserver", "label": "Microsoft SQL Server", "group": "Databases", "kind": "jdbc", "actions": DB_ACTIONS,
     "fields": [HOST, F("port", "Port", "number", default=1433), F("database", "Database", required=True), USER, PWD,
                F("encrypt", "Encrypt", "bool", default=True), F("trust_server_certificate", "Trust server certificate", "bool", default=True),
                PROPS]},
    {"type": "oracle", "label": "Oracle", "group": "Databases", "kind": "jdbc", "actions": DB_ACTIONS,
     "fields": [HOST, F("port", "Port", "number", default=1521),
                F("service_name", "Service name", required=True, placeholder="ORCLPDB1"), USER, PWD, PROPS]},
    {"type": "db2", "label": "IBM Db2", "group": "Databases", "kind": "jdbc", "actions": ["test"],
     "fields": [HOST, F("port", "Port", "number", default=50000), F("database", "Database", required=True), USER, PWD, PROPS]},
    {"type": "sqlite", "label": "SQLite (local testing)", "group": "Databases", "kind": "jdbc", "actions": DB_ACTIONS,
     "fields": [F("path", "Database file path", required=True, placeholder="/data/test.db")]},
    {"type": "jdbc", "label": "Other JDBC (Teradata, Sybase, Snowflake, Hive ...)", "group": "Databases", "kind": "jdbc",
     "actions": ["test", "schemas", "tables", "columns", "preview"],
     "fields": [F("url", "JDBC URL", required=True, placeholder="jdbc:teradata://host/DATABASE=db"),
                F("driver", "Driver class", required=True, placeholder="com.teradata.jdbc.TeraDriver"), USER, PWD,
                F("sqlalchemy_url", "SQLAlchemy URL (optional, for browsing)", help="Enables table/column dropdowns, "
                  "e.g. teradatasql://host; password is injected"), PROPS]},
    # ---------------------------------------------------------------- object storage
    {"type": "s3", "label": "Amazon S3", "group": "Object storage", "kind": "object", "scheme": "s3a",
     "actions": OBJ_ACTIONS,
     "fields": [F("region", "Region", default="us-east-1"),
                F("auth", "Authentication", "select", default="keys", options=["keys", "iam_role"]),
                F("access_key", "Access key ID", show_if={"auth": "keys"}),
                F("secret_key", "Secret access key", "password", secret=True, show_if={"auth": "keys"}),
                F("session_token", "Session token (optional)", "password", secret=True, show_if={"auth": "keys"}),
                F("bucket", "Default bucket", placeholder="recon-landing")]},
    {"type": "storagegrid", "label": "NetApp StorageGRID (S3)", "group": "Object storage", "kind": "object", "scheme": "s3a",
     "actions": OBJ_ACTIONS,
     "fields": [F("endpoint", "S3 endpoint URL", required=True, placeholder="https://storagegrid.bank.local:10443",
                  help="Gateway node / load balancer endpoint"),
                F("region", "Region", default="us-east-1"),
                F("access_key", "Access key ID", required=True), F("secret_key", "Secret access key", "password", required=True, secret=True),
                F("bucket", "Default bucket"),
                F("path_style", "Path-style access", "bool", default=True),
                F("verify_ssl", "Verify TLS certificate", "bool", default=True),
                F("ca_bundle", "CA bundle path (optional)", placeholder="/etc/pki/tls/certs/storagegrid-ca.pem")]},
    {"type": "minio", "label": "MinIO / other S3-compatible", "group": "Object storage", "kind": "object", "scheme": "s3a",
     "actions": OBJ_ACTIONS,
     "fields": [F("endpoint", "S3 endpoint URL", required=True, placeholder="http://minio:9000"),
                F("region", "Region", default="us-east-1"),
                F("access_key", "Access key ID", required=True), F("secret_key", "Secret access key", "password", required=True, secret=True),
                F("bucket", "Default bucket"), F("path_style", "Path-style access", "bool", default=True),
                F("verify_ssl", "Verify TLS certificate", "bool", default=True)]},
    {"type": "azure", "label": "Azure Blob / ADLS Gen2", "group": "Object storage", "kind": "object", "scheme": "abfss",
     "actions": OBJ_ACTIONS,
     "fields": [F("account_name", "Storage account", required=True),
                F("auth", "Authentication", "select", default="account_key",
                  options=["account_key", "sas", "service_principal", "connection_string"]),
                F("account_key", "Account key", "password", secret=True, show_if={"auth": "account_key"}),
                F("sas_token", "SAS token", "password", secret=True, show_if={"auth": "sas"}),
                F("tenant_id", "Tenant ID", show_if={"auth": "service_principal"}),
                F("client_id", "Client ID", show_if={"auth": "service_principal"}),
                F("client_secret", "Client secret", "password", secret=True, show_if={"auth": "service_principal"}),
                F("connection_string", "Connection string", "password", secret=True, show_if={"auth": "connection_string"}),
                F("container", "Default container"),
                F("protocol", "Spark protocol", "select", default="abfss", options=["abfss", "wasbs"],
                  help="abfss for ADLS Gen2 (hierarchical namespace), wasbs for classic Blob"),
                F("endpoint", "Blob endpoint override (optional)", placeholder="http://127.0.0.1:10000/devstoreaccount1",
                  help="For Azurite / sovereign clouds")]},
    {"type": "gcs", "label": "Google Cloud Storage", "group": "Object storage", "kind": "object", "scheme": "gs",
     "actions": OBJ_ACTIONS,
     "fields": [F("project", "Project ID"),
                F("service_account_json", "Service account JSON key", "textarea", secret=True,
                  help="Leave empty to use workload identity / application default credentials"),
                F("bucket", "Default bucket"),
                F("endpoint", "Endpoint override (optional)", placeholder="http://127.0.0.1:9023", help="For emulators")]},
    {"type": "hdfs", "label": "HDFS", "group": "Object storage", "kind": "object", "scheme": "hdfs",
     "actions": ["test", "list", "columns", "preview"],
     "fields": [F("namenode", "NameNode RPC URI", required=True, placeholder="hdfs://namenode:8020"),
                F("webhdfs", "WebHDFS URL (for browsing)", placeholder="http://namenode:9870"),
                F("user", "HDFS user", default="reconix")]},
    {"type": "local", "label": "Local / NFS files", "group": "Object storage", "kind": "object", "scheme": "file",
     "actions": ["test", "list", "columns", "preview"],
     "fields": [F("base_path", "Base directory", required=True, placeholder="/data/landing",
                  help="Must be mounted at the same path on the Reconix worker and every Spark worker")]},
    # ---------------------------------------------------------------- streaming / nosql / api
    {"type": "kafka", "label": "Kafka", "group": "Streaming & NoSQL", "kind": "kafka", "actions": ["test", "topics", "columns"],
     "fields": [F("bootstrap_servers", "Bootstrap servers", required=True, placeholder="kafka-1:9092,kafka-2:9092"),
                F("security_protocol", "Security protocol", "select", default="PLAINTEXT",
                  options=["PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL"]),
                F("sasl_mechanism", "SASL mechanism", "select", default="PLAIN", options=["PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512"]),
                F("username", "Username"), F("password", "Password", "password", secret=True),
                F("ssl_cafile", "CA file path (optional)")]},
    {"type": "mongodb", "label": "MongoDB", "group": "Streaming & NoSQL", "kind": "mongodb",
     "actions": ["test", "databases", "tables", "columns", "preview"],
     "fields": [F("uri", "Connection URI", "password", required=True, secret=True, placeholder="mongodb://user:pass@host:27017"),
                F("database", "Default database")]},
    {"type": "http", "label": "REST API", "group": "Streaming & NoSQL", "kind": "http", "actions": ["test", "columns", "preview"],
     "fields": [F("base_url", "Base URL", required=True, placeholder="https://api.example.com"),
                F("auth", "Authentication", "select", default="none", options=["none", "bearer", "basic", "header"]),
                F("token", "Bearer token", "password", secret=True, show_if={"auth": "bearer"}),
                F("username", "Username", show_if={"auth": "basic"}),
                F("password", "Password", "password", secret=True, show_if={"auth": "basic"}),
                F("header_name", "Header name", show_if={"auth": "header"}),
                F("header_value", "Header value", "password", secret=True, show_if={"auth": "header"}),
                F("verify_ssl", "Verify TLS certificate", "bool", default=True)]},
]

BY_TYPE = {c["type"]: c for c in CATALOG}
JDBC_TYPES = {c["type"] for c in CATALOG if c["kind"] == "jdbc"}
OBJECT_TYPES = {c["type"] for c in CATALOG if c["kind"] == "object"}

# dataset "connector" choices shown in the onboarding UI (source types). Object-store connectors read files.
DATASET_CONNECTORS = [
    {"connector": "jdbc", "label": "Database table / SQL query", "connection_types": sorted(JDBC_TYPES)},
    {"connector": "s3", "label": "Amazon S3 files", "connection_types": ["s3"]},
    {"connector": "storagegrid", "label": "NetApp StorageGRID files", "connection_types": ["storagegrid"]},
    {"connector": "minio", "label": "MinIO / S3-compatible files", "connection_types": ["minio"]},
    {"connector": "azure", "label": "Azure Blob / ADLS Gen2 files", "connection_types": ["azure"]},
    {"connector": "gcs", "label": "Google Cloud Storage files", "connection_types": ["gcs"]},
    {"connector": "hdfs", "label": "HDFS files", "connection_types": ["hdfs"]},
    {"connector": "file", "label": "Local / NFS files", "connection_types": ["local"]},
    {"connector": "bank_statement", "label": "Bank statement (PDF, Word, CSV, Excel, MT940, CAMT.053, OFX)",
     "connection_types": ["s3", "storagegrid", "minio", "azure", "gcs", "hdfs", "local"], "connection_optional": True},
    {"connector": "kafka", "label": "Kafka topic", "connection_types": ["kafka"]},
    {"connector": "mongodb", "label": "MongoDB collection", "connection_types": ["mongodb"]},
    {"connector": "http", "label": "REST API", "connection_types": ["http"]},
    {"connector": "tempview", "label": "SQL over earlier datasets (temp view)", "connection_types": []},
    {"connector": "table", "label": "Hive / catalog table", "connection_types": []},
    {"connector": "spark_format", "label": "Other Spark data source", "connection_types": []},
    {"connector": "custom", "label": "Custom Python plugin", "connection_types": []},
]
OBJECT_CONNECTORS = {"s3": "s3", "storagegrid": "storagegrid", "minio": "minio", "azure": "azure", "gcs": "gcs",
                     "hdfs": "hdfs"}


def secret_fields(conn_type: str) -> set[str]:
    return {f["name"] for f in BY_TYPE[conn_type]["fields"] if f.get("secret")}


def public_catalog() -> dict[str, Any]:
    return {"connection_types": CATALOG, "dataset_connectors": DATASET_CONNECTORS, "file_formats": FILE_FORMATS,
            "sink_connectors": ["jdbc", "s3", "storagegrid", "minio", "azure", "gcs", "hdfs", "file", "table", "kafka",
                                "tempview", "console", "spark_format", "custom"]}
