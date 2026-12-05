# Testing Reconix locally (connections, dropdowns, full recons)

Two ways to get real sources on your machine: **Docker** (everything in containers), or **without Docker** (Python plus local database servers).

## A. Docker sandbox (recommended)

Requirements: Docker Desktop or Docker Engine with Compose v2, and about 6 GB RAM for the containers.

```bash
cd deploy/docker
cp ../../.env.example .env                       # set RECONIX_API_KEYS=change-me and RECONIX_SECRET_KEY
docker compose -f docker-compose.yml -f docker-compose.sandbox.yml up -d --build
docker compose logs -f seed connections          # wait for the ✔ lines
```

This starts PostgreSQL, MySQL, SQL Server, MinIO (the S3 API, standing in for **StorageGRID** and AWS S3), Azurite (Azure Blob), fake-gcs-server (GCS), MongoDB, Kafka, a Spark master with two workers, the Reconix API and console, a worker, and MailHog. It seeds the card-settlement sample into every source and registers these connections:

| Connection | Type | What's in it |
|---|---|---|
| `src_postgres` | PostgreSQL | `switchdb.switch.transactions` (1,000 switch transactions), `switch.terminals` |
| `src_mysql` | MySQL | `cbs.postings` (936 core-banking postings, incl. duplicates and breaks), `cbs.accounts` |
| `src_sqlserver` | SQL Server | Empty instance, for connection testing |
| `src_storagegrid` | StorageGRID (S3) | Bucket `settlement`: `scheme/2026/11/05/scheme_20261105.{json,csv}`, `cbs/dt=2026-11-05/*.parquet` |
| `src_azure` | Azure Blob | Container `recon-archive`: `cbs/dt=2026-11-05/part-00000.parquet`, `switch/switch_20261105.csv` |
| `src_gcs` | GCS | Bucket `recon-gcs`: `switch/switch_20261105.parquet`, `scheme/scheme_20261105.json` |
| `src_mongo` | MongoDB | `recon.scheme_settlements` |
| `src_landing` | Local / NFS | Sample CSV and JSON files |

Open **http://localhost:8080** and sign in with key `change-me`. Then:
1. **Connections** → **Test** each one, then **Browse** to walk tables, buckets and files with a data preview.
2. **Reconciliations → Onboard reconciliation**:
   - add `switch` = Database / `src_postgres` / schema `switch` / table `transactions`;
   - add `cbs` = Database / `src_mysql` / `cbs` / `postings`;
   - add a leg on `rrn = ref_no`, comparing `amount` with `txn_amount` (numeric, 0.01);
   - set the exception columns, save, then **Run now**.
3. Watch the run live. Expect 52 left-only (forward), 20 right-only (backward), 4 duplicates and a 93.8% match rate.

Useful UIs: MinIO console http://localhost:9001 (minioadmin/minioadmin), Spark http://localhost:8081, MailHog http://localhost:8025, Kafka UI http://localhost:8090.

To use **your own** test databases instead, add them under **Connections → New connection**. The API container must be able to reach them: use `host.docker.internal` for databases on your laptop.

## B. Without Docker

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,postgres,connectors]" "pyspark==3.5.3"
# a local PostgreSQL/MySQL you already have, or any reachable dev databases
export RECONIX_DATABASE_URL=sqlite:///./reconix.db RECONIX_SPARK_MASTER_URL='local[4]' RECONIX_CHECKPOINT_DIR=/tmp/reconix/ckpt
export RECONIX_SECRET_KEY=$(python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())")
export RECONIX_API_KEYS=change-me RECONIX_SPARK_JARS=/path/to/postgresql-42.7.4.jar,/path/to/mysql-connector-j-9.0.0.jar
(cd ui && npm ci && npm run build)
reconix api &           # console + API on http://localhost:8080
reconix worker &        # runs recons (Spark local mode)
```

Local emulators can also run without Docker: `moto_server -p 9000` (S3 API), `npx azurite-blob`, and `gcp-storage-emulator start --port 9023`. Seed them with `SANDBOX_HOST=127.0.0.1 PG_PORT=… MYSQL_PORT=… python examples/sandbox/seed_sources.py`, then register the connections with `RECONIX_URL=http://localhost:8080 SANDBOX_PROFILE=localhost python examples/sandbox/create_connections.py`.

## Automated tests

```bash
pytest -q                                            # 62 tests; live-source tests are skipped
RECONIX_SANDBOX=1 PG_PORT=5433 MYSQL_PORT=3307 GCS_ENDPOINT=http://localhost:4443 pytest -q tests/test_connections.py
```
The live tests create connections to the sandbox PostgreSQL, MySQL, S3/StorageGRID, Azure and GCS, then test, browse and read columns from each.

## What was verified when this release was built
- Connection test, database/schema/table/column discovery, data preview, bucket/folder/file browsing, CSV type inference, Parquet footer reads, globs and Spark output folders, against **PostgreSQL 16, MariaDB 10.11, an S3-compatible server (StorageGRID stand-in), Azurite and a GCS emulator**.
- A browser-driven onboarding (headless Chrome) of a new recon through the form: a PostgreSQL table chosen from the dropdowns plus a CSV picked in the file browser, then saved, run by the worker on Spark, with correct results and no browser errors.
- A Spark recon reading PostgreSQL over JDBC with parallel partitioned reads, through a saved connection.

Not exercised in this build environment: SQL Server, Oracle, MongoDB and Kafka **servers**, and Spark reading S3/Azure/GCS (jars could not be downloaded there). These use the same code paths and run in the Docker sandbox.
