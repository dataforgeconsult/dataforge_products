"""Register the sandbox sources as Reconix connections (idempotent) and test each one.

    RECONIX_URL=http://localhost:8080 RECONIX_API_KEY=change-me SANDBOX_PROFILE=localhost python examples/sandbox/create_connections.py

SANDBOX_PROFILE=compose  -> hostnames of docker-compose.sandbox.yml services (used by the `connections` container)
SANDBOX_PROFILE=localhost -> ports published on your machine
"""
import os
import sys
import time

import httpx

URL = os.environ.get("RECONIX_URL", "http://localhost:8080").rstrip("/")
KEY = os.environ.get("RECONIX_API_KEY", "change-me")
P = os.environ.get("SANDBOX_PROFILE", "localhost")
AZ_KEY = "Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw=="
h = (lambda svc, port_c, port_l: (svc, port_c) if P == "compose" else ("localhost", port_l))

pg_h, pg_p = h("src-postgres", 5432, 5433)
my_h, my_p = h("src-mysql", 3306, 3307)
ms_h, ms_p = h("src-sqlserver", 1433, 1434)
s3_h, s3_p = h("src-minio", 9000, 9000)
az_h, az_p = h("src-azurite", 10000, 10000)
gc_h, gc_p = h("src-gcs", 4443, 4443)
mg_h, mg_p = h("src-mongo", 27017, 27017)

CONNECTIONS = [
    ("src_postgres", "postgres", "Switch transactions (PostgreSQL)",
     {"host": pg_h, "port": pg_p, "database": "switchdb", "user": "recon", "password": "recon123", "sslmode": "disable"}),
    ("src_mysql", "mysql", "Core banking postings (MySQL)",
     {"host": my_h, "port": my_p, "database": "cbs", "user": "recon", "password": "recon123"}),
    ("src_sqlserver", "sqlserver", "SQL Server (connection test)",
     {"host": ms_h, "port": ms_p, "database": "master", "user": "sa", "password": "Recon_12345", "encrypt": False}),
    ("src_storagegrid", "storagegrid", "Settlement files (S3 / StorageGRID-compatible MinIO)",
     {"endpoint": f"http://{s3_h}:{s3_p}", "access_key": "minioadmin", "secret_key": "minioadmin", "bucket": "settlement",
      "path_style": True, "verify_ssl": False}),
    ("src_azure", "azure", "Archive (Azurite)",
     {"account_name": "devstoreaccount1", "auth": "account_key", "account_key": AZ_KEY, "container": "recon-archive",
      "endpoint": f"http://{az_h}:{az_p}/devstoreaccount1", "protocol": "wasbs"}),
    ("src_gcs", "gcs", "Lake (fake GCS)", {"project": "reconix", "bucket": "recon-gcs", "endpoint": f"http://{gc_h}:{gc_p}"}),
    ("src_mongo", "mongodb", "MongoDB", {"uri": f"mongodb://{mg_h}:{mg_p}", "database": "recon"}),
    ("src_landing", "local", "Landing folder", {"base_path": os.environ.get("SANDBOX_LOCAL_DIR", "/data/reconix/landing")}),
]

c = httpx.Client(base_url=URL, headers={"X-API-Key": KEY, "X-User": "sandbox"}, timeout=60)
for _ in range(60):
    try:
        if c.get("/health").status_code == 200:
            break
    except httpx.HTTPError:
        pass
    time.sleep(2)
failed = 0
for name, t, desc, values in CONNECTIONS:
    if c.get(f"/api/v1/connections/{name}").status_code == 404:
        r = c.post("/api/v1/connections", json={"name": name, "type": t, "values": values, "description": desc})
        if r.status_code != 201:
            print(f"✘ {name}: {r.text}")
            failed += 1
            continue
    res = c.post(f"/api/v1/connections/{name}/test").json()
    print(("✔" if res.get("ok") else "✘"), f"{name:16s}", res.get("message"))
    failed += 0 if res.get("ok") else 1
sys.exit(1 if failed else 0)
