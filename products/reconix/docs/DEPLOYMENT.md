# Reconix Deployment Guide

> Release 1.1 adds the web console (served by the API image), saved connections (`RECONIX_SECRET_KEY`) and storage connectors (S3, StorageGRID, MinIO, Azure, GCS, HDFS). For Kubernetes, follow §6.2 step by step. For local testing with real sources, see [LOCAL_TESTING.md](LOCAL_TESTING.md).

Reconix ships as **one image or Python package** with three roles: `api`, `worker` and the per-run `execute` (Spark driver). The same artefact is deployed to Kubernetes, on-prem servers or cloud. Only environment variables differ.

1. [Topology and choosing a deployment type](#1-topology--choosing-a-deployment-type)
2. [Software requirements and libraries](#2-software-requirements--libraries)
3. [Environment variable reference](#3-environment-variable-reference)
4. [Building artefacts](#4-building-artefacts)
5. [Docker Compose (single host / dev / UAT)](#5-docker-compose-single-host--dev--uat)
6. [Kubernetes](#6-kubernetes)
7. [On-prem servers (VMs / bare metal)](#7-on-prem-servers-vms--bare-metal)
8. [Cloud: AWS, Azure, GCP](#8-cloud-aws-azure-gcp)
9. [Post-install verification](#9-post-install-verification)
10. [Operations runbook](#10-operations-runbook)
11. [Troubleshooting](#11-troubleshooting)

---

## 1. Topology and choosing a deployment type

```
            users / UI / schedulers
                     │ HTTPS
              [ingress / nginx / ALB]
                     │
        ┌────────────┴────────────┐
        │  reconix-api  (N, stateless)  ──► PostgreSQL (metadata)
        │  reconix-worker (M)  ── one Spark driver per running recon
        └────────────┬────────────┘
                     │ spark://master:7077  (+ executors connect BACK to the driver)
        ┌────────────┴────────────────────────────────┐
        │ Spark standalone: master(s) + workers        │──► sources / exception targets
        └────────────┬────────────────────────────────┘
                     │ read/write
               shared checkpoint storage (NFS / HDFS / S3 / ADLS / GCS)
   worker ──► Kafka (events) · SMTP (email) · mfm.ai-gateway.com (AI)
```

Four rules apply to every deployment type:

1. **Version lock.** `pyspark` in the Reconix image or venv must equal the Spark cluster version (major.minor.patch recommended). Spark executors need the **same Python minor version** as the Reconix driver (`PYSPARK_PYTHON`).
2. **Driver reachability.** Spark executors open connections back to the driver, which runs on the Reconix worker host or pod. The worker's IP (`RECONIX_SPARK_DRIVER_HOST`) and ports (`RECONIX_SPARK_DRIVER_PORT`, `RECONIX_SPARK_BLOCK_MANAGER_PORT`, or the ephemeral range) must be reachable from every Spark worker.
3. **Shared checkpoint storage.** `RECONIX_CHECKPOINT_DIR` must be the same path or URI for the Reconix worker and every Spark executor.
4. **Network egress** from the worker to the sources, sinks, Kafka, SMTP and `mfm.ai-gateway.com:443`.

| Deployment type | When to use it | Spark cluster | Checkpoint storage |
|---|---|---|---|
| Docker Compose | Dev, demo, UAT on one VM | In compose | Docker volume |
| Kubernetes | Standard production | In-cluster (`deploy/k8s/spark`) or external | RWX PVC or object store |
| On-prem servers | Existing Spark nodes / bank DC | Existing standalone cluster (e.g. 5 nodes) | NFS or HDFS |
| Cloud (EKS/AKS/GKE or VMs) | Cloud tenancy | Spark on k8s pods or VMs | S3 / ADLS / GCS |

---

## 2. Software requirements and libraries

### 2.1 Runtime matrix

| Component | Supported | Recommended | Notes |
|---|---|---|---|
| OS | Linux x86_64 (RHEL/Rocky 8-9, Ubuntu 22.04/24.04, Debian 12) | RHEL 9 / Ubuntu 24.04 | |
| Python | 3.10 – 3.12 (3.13 with PySpark 4) | 3.11 | Same minor on Spark workers |
| Java | 17 (Spark 3.5 / 4.0), 21 (Spark 4.0) | 17 | Headless JRE |
| Apache Spark | 3.5.x, 4.0.x (standalone) | 3.5.3 | `pyspark==<cluster version>` |
| PostgreSQL | 13+ | 16 | MySQL 8 also works via SQLAlchemy (`mysql+pymysql://`) |
| Kafka | 2.8+ / MSK / Confluent / Event Hubs (Kafka API) / Redpanda | | SASL/SSL supported |
| SMTP | Any (STARTTLS / SSL / plain) | | O365, SES, SendGrid, Postfix |
| Kubernetes | 1.26+ | | kustomize built into kubectl |
| CPU/RAM (Reconix) | API 0.25-2 vCPU / 0.5-2 GB; worker 1-4 vCPU / 4-8 GB per concurrent run | | Driver collects only metrics/samples |

### 2.2 Python packages (installed by `pip install .`)

| Package | Version | Purpose |
|---|---|---|
| pydantic, pydantic-settings | ≥2.6 / ≥2.2 | Config models, settings |
| PyYAML | ≥6.0 | YAML configs |
| Jinja2 | ≥3.1 | Template engine (sandboxed) |
| SQLAlchemy | ≥2.0 | Metadata DB |
| psycopg2-binary | ≥2.9 | PostgreSQL driver (`.[postgres]`) |
| fastapi, uvicorn[standard], python-multipart | ≥0.110 / ≥0.29 / ≥0.0.9 | REST API, uploads |
| httpx | ≥0.27 | AI gateway / HTTP sources |
| kafka-python | ≥2.0.2 | Event publishing |
| pypdf, python-docx | ≥4 / ≥1.1 | FRD/PRD text extraction |
| prometheus-client | ≥0.20 | `/metrics` |
| croniter | ≥2.0 | Cron schedule computation |
| pyspark | = cluster | Spark client |
| cryptography | ≥42 | Encryption of saved connection secrets |
| **connectors extra** (`pip install ".[connectors]"`): PyMySQL, python-tds + sqlalchemy-pytds, oracledb, boto3, azure-storage-blob, azure-identity, google-cloud-storage, pyarrow, pymongo | | "Test connection" and the table/column/file dropdowns for MySQL, SQL Server, Oracle, S3/StorageGRID/MinIO, Azure, GCS, Parquet/ORC, MongoDB (pure-Python drivers, no ODBC or Oracle client needed) |
| optional: openpyxl, ibm_db_sa | | Excel FRDs, Db2 browsing |

### 2.3 Spark-side jars and packages

JDBC drivers go in `RECONIX_SPARK_JARS` (local paths, shipped to executors automatically). Other connectors go in `RECONIX_SPARK_PACKAGES` (Maven coordinates resolved at start-up; in air-gapped sites download the jars and use `RECONIX_SPARK_JARS` instead).

| Need | Artefact (Spark 3.5 / Scala 2.12) |
|---|---|
| Oracle | `com.oracle.database.jdbc:ojdbc11:23.5.0.24.07` |
| PostgreSQL | `org.postgresql:postgresql:42.7.4` |
| SQL Server | `com.microsoft.sqlserver:mssql-jdbc:12.8.1.jre11` |
| MySQL / MariaDB | `com.mysql:mysql-connector-j:9.0.0` / `org.mariadb.jdbc:mariadb-java-client:3.4.1` |
| DB2 / Teradata / Sybase | `com.ibm.db2:jcc:11.5.9.0` / `com.teradata.jdbc:terajdbc:20.00.00.24` / vendor jconn4.jar |
| Kafka source/sink | `org.apache.spark:spark-sql-kafka-0-10_2.12:3.5.3` |
| S3 (`s3a://`) | `org.apache.hadoop:hadoop-aws:3.3.4` (+ bundled `aws-java-sdk-bundle:1.12.262`) |
| ADLS Gen2 (`abfss://`) | `org.apache.hadoop:hadoop-azure:3.3.4` |
| GCS (`gs://`) | `com.google.cloud.bigdataoss:gcs-connector:hadoop3-2.2.22` (shaded jar) |
| Delta Lake | `io.delta:delta-spark_2.12:3.2.1` + conf `spark.sql.extensions=io.delta.sql.DeltaSparkSessionExtension` |
| MongoDB | `org.mongodb.spark:mongo-spark-connector_2.12:10.4.0` |
| Elasticsearch | `org.elasticsearch:elasticsearch-spark-30_2.12:8.15.0` |
| Excel files | `com.crealytics:spark-excel_2.12:3.5.1_0.20.4` |
| Avro | `org.apache.spark:spark-avro_2.12:3.5.3` |

For Spark 4.0 use the Scala `_2.13` artefacts and matching versions.

---

## 3. Environment variable reference

All settings use the `RECONIX_` prefix and can come from the environment, a `.env` file, a ConfigMap/Secret, or `/etc/reconix/reconix.env`. A template is in `.env.example`.

| Variable | Default | Description |
|---|---|---|
| **General** | | |
| `RECONIX_ENV_NAME` | dev | Environment label |
| `RECONIX_LOG_LEVEL` | INFO | Python log level |
| `RECONIX_API_KEYS` | (empty) | Comma-separated API keys; empty disables auth |
| `RECONIX_API_HOST` / `RECONIX_API_PORT` | 0.0.0.0 / 8080 | Bind address |
| `RECONIX_CORS_ORIGINS` | * | Comma-separated origins for the UI |
| `RECONIX_SECRET_KEY` | (derived, dev only) | **Required in production.** Fernet key that encrypts saved connection secrets; keep it stable |
| `RECONIX_UI_BRAND_NAME` / `RECONIX_UI_PRODUCT_NAME` | DataForge / Reconix | Console header |
| `RECONIX_LICENSE` / `RECONIX_LICENSE_FILE` | (none: Evaluation) | Licence token from DataForge, or a file holding it. Sets the edition; see [EDITIONS.md](EDITIONS.md). Set it on the API and every worker |
| `RECONIX_UI_LOGO_URL` | /brand/logo.svg | Logo shown in the console |
| `RECONIX_UI_BRAND_DIR` | | Directory served at `/brand/` (mount the logo here) |
| `RECONIX_UI_DIR` | auto | Built console files (`ui/dist`, or `/opt/reconix/ui` in the image) |
| `RECONIX_DISCOVERY_TIMEOUT_SECONDS` | 20 | Timeout for Test connection and dropdown lookups |
| `RECONIX_UI_BASE_URL` | | Deep links in emails |
| **Metadata DB** | | |
| `RECONIX_DATABASE_URL` | sqlite:///./reconix.db | e.g. `postgresql+psycopg2://user:pwd@host:5432/reconix` |
| `RECONIX_DB_POOL_SIZE` | 10 | |
| **Spark** | | |
| `RECONIX_SPARK_MASTER_URL` | spark://spark-master:7077 | HA: `spark://m1:7077,m2:7077`; `local[*]` for dev |
| `RECONIX_SPARK_LAUNCH_MODE` | python | `python` (in-process driver), `spark-submit`, or `ssh` (driver started on the Spark master/edge node over SSH, §7.7) |
| `RECONIX_SPARK_HOME` | /opt/spark | Used with `spark-submit` mode |
| `RECONIX_SPARK_DRIVER_HOST` | auto | IP/host of the worker reachable from executors (k8s: pod IP) |
| `RECONIX_SPARK_DRIVER_PORT` / `RECONIX_SPARK_BLOCK_MANAGER_PORT` | 0 (random) | Pin for firewalls (then 1 run per host/pod) |
| `RECONIX_SPARK_EXECUTOR_MEMORY` / `_EXECUTOR_CORES` / `_CORES_MAX` | | Per-run resources (overridable per recon `spark_conf`) |
| `RECONIX_SPARK_SHUFFLE_PARTITIONS` | 200 | Default shuffle partitions |
| `RECONIX_SPARK_JARS` | | Comma-separated jar paths (JDBC drivers) |
| `RECONIX_SPARK_PACKAGES` | | Comma-separated Maven coordinates |
| `RECONIX_SPARK_CONF_JSON` | {} | Any extra Spark conf, e.g. S3 credentials provider |
| `RECONIX_SPARK_LOG_LEVEL` | WARN | Spark driver log level |
| **SSH launch mode** | | |
| `RECONIX_SSH_HOSTS` | | `m1,m2:2222,user@m3`; first reachable is used (failover) |
| `RECONIX_SSH_USER` / `RECONIX_SSH_PORT` | / 22 | Default user and port |
| `RECONIX_SSH_KEY_FILE` | | Private key (0600). Empty uses ssh-agent / default keys |
| `RECONIX_SSH_KNOWN_HOSTS_FILE` | | Pinned host keys |
| `RECONIX_SSH_STRICT_HOST_KEY_CHECKING` | true | `false` means accept-new (first connection only) |
| `RECONIX_SSH_JUMP_HOST` | | Bastion (`-J`) |
| `RECONIX_SSH_CONNECT_TIMEOUT` | 15 | Seconds per host when probing/failing over |
| `RECONIX_SSH_EXTRA_OPTIONS` | | Extra ssh args |
| `RECONIX_SSH_REMOTE_MODE` | reconix | `reconix` (python driver) or `spark-submit` on the remote node |
| `RECONIX_SSH_REMOTE_RECONIX_BIN` | /opt/reconix/venv/bin/reconix | |
| `RECONIX_SSH_REMOTE_SPARK_HOME` / `RECONIX_SSH_REMOTE_ENTRY` | /opt/spark / /opt/reconix/src/reconix/entry.py | For `spark-submit` remote mode |
| `RECONIX_SSH_REMOTE_ENV_FILE` | /etc/reconix/reconix.env | Sourced on the remote node (DB url, secrets, Spark settings) |
| `RECONIX_SSH_REMOTE_WORKDIR` | /opt/reconix | |
| `RECONIX_SSH_REMOTE_COMMAND` | | Full override, placeholders `{run_id} {master} {reconix_bin} {spark_home} {entry}` |
| `RECONIX_SSH_DETACH` | false | true = nohup/setsid, survives SSH disconnects |
| `RECONIX_SSH_REMOTE_LOG_DIR` | /var/log/reconix | Remote log location in detached mode |
| `RECONIX_SSH_BINARY` | ssh | OpenSSH client path |
| **Checkpoints** | | |
| `RECONIX_CHECKPOINT_DIR` | /data/reconix/checkpoints | Shared path/URI |
| `RECONIX_UPLOAD_DIR` | /data/reconix/uploads | Where console uploads kept "on the Reconix server" are saved; put it on the same shared volume as checkpoints when Spark runs on other machines |
| `RECONIX_UPLOAD_MAX_MB_LOCAL` / `RECONIX_UPLOAD_MAX_MB` | 100 / 2048 | Upload size limits: Reconix server / file storage and database tables. Also raise the ingress body limit (e.g. `nginx.ingress.kubernetes.io/proxy-body-size`) |
| `RECONIX_CHECKPOINT_RETENTION_DAYS` | 7 | Used by the cleanup job |
| **Worker** | | |
| `RECONIX_WORKER_CONCURRENCY` | 2 | Concurrent runs per worker process |
| `RECONIX_WORKER_POLL_SECONDS` | 5 | Queue polling interval |
| `RECONIX_HEARTBEAT_SECONDS` | 30 | Executor heartbeat |
| `RECONIX_STALE_RUN_SECONDS` | 600 | No heartbeat for this long marks the run FAILED (resumable) |
| `RECONIX_LOG_DIR` | /tmp/reconix-logs | Per-run executor log files `<run_id>.log` |
| **Scheduler** | | |
| `RECONIX_SCHEDULER_ENABLED` | true | Run the scheduler inside each worker (safe with many workers) |
| `RECONIX_SCHEDULER_TICK_SECONDS` | 15 | How often due schedules are checked (fire precision) |
| `RECONIX_SCHEDULER_DEFAULT_TIMEZONE` | Africa/Lagos | Zone used when a schedule omits `timezone` |
| **Kafka** | | |
| `RECONIX_KAFKA_ENABLED` | false | |
| `RECONIX_KAFKA_BOOTSTRAP_SERVERS` | kafka:9092 | |
| `RECONIX_KAFKA_TOPIC` | reconix.run.events | |
| `RECONIX_KAFKA_SECURITY_PROTOCOL` | PLAINTEXT | PLAINTEXT, SSL, SASL_PLAINTEXT, SASL_SSL |
| `RECONIX_KAFKA_SASL_MECHANISM` / `_SASL_USERNAME` / `_SASL_PASSWORD` | | PLAIN, SCRAM-SHA-256/512 |
| `RECONIX_KAFKA_SSL_CAFILE` | | CA bundle path |
| `RECONIX_KAFKA_CLIENT_ID` | reconix | |
| **Email** | | |
| `RECONIX_SMTP_ENABLED` | false | |
| `RECONIX_SMTP_HOST` / `_PORT` | localhost / 587 | |
| `RECONIX_SMTP_USERNAME` / `_PASSWORD` | | |
| `RECONIX_SMTP_STARTTLS` / `_SSL` | true / false | |
| `RECONIX_SMTP_FROM` | reconix@localhost | |
| **AI** | | |
| `RECONIX_AI_ENABLED` | true | |
| `RECONIX_AI_GATEWAY_URL` | https://mfm.ai-gateway.com | |
| `RECONIX_AI_GATEWAY_API_KEY` | | **Per environment**; keep it in a Secret |
| `RECONIX_AI_DEFAULT_MODEL` / `RECONIX_AI_FALLBACK_MODELS` | deepseek-4.1 / kimi-2.6 | Tried in order |
| `RECONIX_AI_CHAT_PATH` / `RECONIX_AI_MODELS_PATH` | /v1/chat/completions / /v1/models | Adjust if the gateway differs |
| `RECONIX_AI_AUTH_HEADER` / `RECONIX_AI_AUTH_SCHEME` | Authorization / Bearer | e.g. `x-api-key` with an empty scheme |
| `RECONIX_AI_TIMEOUT_SECONDS` / `_MAX_RETRIES` / `_TEMPERATURE` | 180 / 2 / 0.1 | |
| `RECONIX_AI_MAX_INPUT_CHARS` | 120000 | FRD text truncation |
| `RECONIX_AI_AUTO_RUN_REPORT` | true | Generate a report at the end of each run |
| **Secrets for configs** | | |
| any `NAME` | | Referenced as `{{ secret('NAME') }}`; or file `/var/run/secrets/reconix/NAME` (`RECONIX_SECRETS_DIR`) |

---

## 4. Building artefacts

```bash
# Container image (pin the Spark version of your cluster)
docker build -f deploy/docker/Dockerfile --build-arg SPARK_VERSION=3.5.3 -t registry.example.com/reconix:1.0.0 .
docker push registry.example.com/reconix:1.0.0

# Optional Spark node image (if Spark runs in containers)
docker build -f deploy/docker/Dockerfile.spark --build-arg SPARK_VERSION=3.5.3 -t registry.example.com/reconix-spark:3.5.3 .

# Python wheel / source tarball for VMs
pip install build && python -m build      # dist/reconix-1.0.0-py3-none-any.whl, dist/reconix-1.0.0.tar.gz
```

**Air-gapped sites:** mirror PyPI (`pip download -r requirements.txt -d wheels/`), download the JDBC/connector jars, and use `RECONIX_SPARK_JARS` instead of `RECONIX_SPARK_PACKAGES`.

Run `pytest -q` before releasing; all tests run against local Spark.

---

## 5. Docker Compose (single host / dev / UAT)

```bash
cd deploy/docker
cp ../../.env.example .env          # set RECONIX_API_KEYS, RECONIX_AI_GATEWAY_API_KEY
docker compose up -d --build
docker compose logs -f worker
```

| URL | Service |
|---|---|
| http://localhost:8080/docs | Reconix API (Swagger) |
| http://localhost:8081 | Spark master UI |
| http://localhost:8025 | MailHog (emails) |
| http://localhost:8090 | Kafka UI (topic `reconix.run.events`) |

The sample data is mounted at `/opt/reconix/examples`. Trigger the sample recon with `params.data_dir=/opt/reconix/examples/data` (generate the data first: `python examples/data/generate.py`).

The driver is reachable because the worker sets `hostname: reconix-worker` and `RECONIX_SPARK_DRIVER_HOST=reconix-worker` on the compose network.

---

## 6. Kubernetes

### 6.1 Prerequisites
* A namespace, an image registry, an ingress controller, and cert-manager (optional).
* PostgreSQL (managed or operator such as CloudNativePG / Crunchy).
* A Spark standalone cluster: **in-cluster** (`deploy/k8s/spark/spark-cluster.yaml`) or external.
* Checkpoint storage: an RWX StorageClass (NFS, CephFS, EFS, Azure Files, Filestore) or an object store.
* Kafka (Strimzi, Confluent or managed) and SMTP relay access.

### 6.2 Step-by-step: deploy the console + API + workers

The web console is built into the same image and served by the API pods at `/`, so there is one image, one Service and one Ingress.

**Step 1: build and push the image** (from a machine with Docker and access to npm, PyPI and Maven Central):
```bash
docker build -f deploy/docker/Dockerfile --build-arg SPARK_VERSION=3.5.3 -t registry.example.com/reconix:1.1.0 .
docker push registry.example.com/reconix:1.1.0
```
Air-gapped registry: build where the internet is available, then `docker save` / `docker load` (or skopeo copy) into the internal registry.

**Step 2: namespace and image pull secret**
```bash
kubectl create namespace reconix
kubectl -n reconix create secret docker-registry regcred --docker-server=registry.example.com \
  --docker-username=<user> --docker-password=<token>        # skip if the registry is open to the cluster
```
If you use `regcred`, add `imagePullSecrets: [{name: regcred}]` to `api.yaml` and `worker.yaml`.

**Step 3: secrets**
Create `prod.secrets.env` (never commit it):
```bash
RECONIX_DATABASE_URL=postgresql+psycopg2://reconix:<pwd>@<pg-host>:5432/reconix
RECONIX_API_KEYS=<long-random-key-1>,<long-random-key-2>
RECONIX_SECRET_KEY=<fernet key>     # python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"
RECONIX_AI_GATEWAY_API_KEY=<key for this environment>
RECONIX_SMTP_USERNAME=<smtp user>
RECONIX_SMTP_PASSWORD=<smtp password>
RECONIX_LICENSE=<licence token from DataForge>
```
```bash
kubectl -n reconix create secret generic reconix-secrets --from-env-file=prod.secrets.env
```
`RECONIX_SECRET_KEY` encrypts every saved connection password. Keep it stable across releases and back it up: losing it means re-entering all connection secrets. Source credentials no longer need to be in this Secret; enter them in the console under **Connections**.

**Step 4: settings**
Edit `deploy/k8s/base/configmap.yaml`:
- `RECONIX_SPARK_MASTER_URL`: your standalone master, e.g. `spark://10.0.0.20:7077`, or the in-cluster service.
- `RECONIX_CHECKPOINT_DIR`: the RWX PVC path or an `s3a://` / `abfss://` / `gs://` URI.
- Kafka, SMTP, `RECONIX_UI_BASE_URL` (the console URL used in email links) and the AI gateway URL.
- `RECONIX_UI_BRAND_NAME`, `RECONIX_UI_PRODUCT_NAME`: what the console header shows.

Set the image tag in `deploy/k8s/base/kustomization.yaml` (`images: newTag`), and the host and TLS secret in `api.yaml` (Ingress).

**Step 5: logo (optional)**
```bash
kubectl -n reconix create configmap reconix-brand --from-file=logo.svg=./dataforge-logo-light.svg
```
The image already contains the DataForge logo. Create this ConfigMap only to override it: it is mounted at `/opt/reconix/brand` and served at `/brand/logo.svg`. Use light/reversed artwork, because the sidebar is dark navy. To change it later, recreate the ConfigMap and run `kubectl -n reconix rollout restart deploy/reconix-api`.

**Step 6: storage, then deploy**
```bash
kubectl apply -k deploy/k8s/base                     # namespace objects, config, PVC, api, worker, cronjobs
kubectl -n reconix apply -f deploy/k8s/spark/spark-cluster.yaml   # ONLY if Spark should run inside this cluster
kubectl -n reconix rollout status deploy/reconix-api
kubectl -n reconix rollout status deploy/reconix-worker
```
Tables are created automatically on API start-up (`reconix db init` is idempotent).

**Step 7: TLS and DNS**
Point `reconix.example.com` at the ingress controller and create the TLS secret, either manually (`kubectl -n reconix create secret tls reconix-tls --cert=... --key=...`) or with cert-manager. The Ingress already disables proxy buffering and allows long-lived connections, so live run updates (server-sent events) reach the browser immediately.

**Step 8: network access for the console's dropdowns**
"Test connection" and the database/table/column/file dropdowns run **in the API pods**. API pods therefore need egress to every source database, object store, Kafka and MongoDB, the same as the worker pods. If you use NetworkPolicies or firewalls, open those destinations for both (`deploy/k8s/base/networkpolicy.yaml` is a starting point).

**Step 9: verify**
```bash
kubectl -n reconix port-forward svc/reconix-api 8080:80     # or use the ingress URL
curl -s localhost:8080/health ; curl -s localhost:8080/ready ; curl -s localhost:8080/api/v1/ui/config
```
Then open `https://reconix.example.com/`, sign in with one of `RECONIX_API_KEYS`, and:
1. **Settings & tools**: the metadata DB shows Reachable, and AI models are listed.
2. **Connections → New connection** for one database and one StorageGRID/S3 bucket. **Test**, then **Browse**.
3. **Reconciliations → Onboard reconciliation**. Build a small recon from the dropdowns, **Save**, **Run now**, and watch the stage strip go green.
4. **Schedules**: add a schedule and check the next run time is in Africa/Lagos time.

**Step 10: upgrades and rollback**
```bash
kubectl -n reconix set image deploy/reconix-api api=registry.example.com/reconix:1.1.1
kubectl -n reconix set image deploy/reconix-worker worker=registry.example.com/reconix:1.1.1
kubectl -n reconix rollout undo deploy/reconix-api           # rollback
```
Runs interrupted by a worker restart become FAILED after the heartbeat timeout and can be resumed from the console.

### 6.3 Spark networking on Kubernetes (important)

The worker pod is the Spark driver. Executors must connect to `POD_IP:7078/7079`.

| Spark location | Setting |
|---|---|
| In the same Kubernetes cluster | Works out of the box (`RECONIX_SPARK_DRIVER_HOST` = pod IP from the downward API) |
| External cluster, routable pod IPs (Calico BGP, AWS VPC CNI, Azure CNI) | Works; open the firewall from Spark workers to the pod CIDR on 7078-7079 |
| External cluster, non-routable pod IPs | Set `hostNetwork: true` + `dnsPolicy: ClusterFirstWithHostNet` in `worker.yaml`; the driver then binds on the node IP; open 7078-7079 on nodes and pin worker pods with a nodeSelector |
| Alternative | Run the worker as a VM/systemd service next to the Spark cluster (§7) and keep only the API on Kubernetes |

With pinned ports, keep `RECONIX_WORKER_CONCURRENCY=1` and scale the worker **replicas** to the number of concurrent runs you want.

### 6.4 Checkpoints on Kubernetes
* RWX PVC (`pvc.yaml`) mounted at `/data/reconix` on workers **and** on the Spark worker pods (the in-cluster StatefulSet mounts the same claim), **or**
* object storage: `RECONIX_CHECKPOINT_DIR=s3a://bucket/reconix/checkpoints` plus the `hadoop-aws` package and credentials (§8).

### 6.5 Scaling and HA
* API: HPA on CPU (2 to 6 replicas), PDB `minAvailable: 1`.
* Workers: replicas = maximum concurrent runs. `terminationGracePeriodSeconds: 600`. A killed run becomes `FAILED` through the heartbeat timeout and can be resumed.
* Spark: add worker replicas. For master HA, use ZooKeeper recovery mode with a comma-separated master URL.
* Postgres: HA operator or managed service with PITR backups.

### 6.6 Upgrades
`kubectl -n reconix set image deploy/reconix-api api=registry/reconix:1.1.0` (and the same for the worker). Running recons on a terminated worker pod can be resumed with `POST /runs/{id}/resume`. The DB schema is created idempotently on start-up.

### 6.7 Scheduling
The built-in scheduler runs inside the worker pods, so nothing extra needs deploying. Create schedules with `POST /api/v1/recons/{id}/schedules`. If you run workers with `RECONIX_SCHEDULER_ENABLED=false`, run `reconix scheduler` as a 1-replica Deployment instead.
`maintenance.yaml` also contains a checkpoint-cleanup CronJob, plus an example of external triggering through a Kubernetes CronJob for teams that prefer an enterprise scheduler (Airflow, Control-M).

---

## 7. On-prem servers (VMs / bare metal)

### 7.1 Reference topology (example: 5-node Spark cluster)

| Host | Role | Size |
|---|---|---|
| spark-m1 (+ m2 optional HA) | Spark master (+ ZooKeeper for HA) | 4 vCPU / 8 GB |
| spark-w1 … w5 | Spark workers | 16-32 vCPU / 128 GB, local SSD for `SPARK_LOCAL_DIRS` |
| recon-app1, recon-app2 | Reconix API + worker (Spark drivers), nginx | 8 vCPU / 32 GB |
| db1 (+ replica) | PostgreSQL | 4 vCPU / 16 GB |
| nfs1 or HDFS | Checkpoint share mounted on app + Spark workers | 1-2 TB |

### 7.2 Spark cluster
Follow `deploy/onprem/spark-standalone-setup.md`. Install the same Python minor version as Reconix on every Spark worker and set `PYSPARK_PYTHON`. Configure `SPARK_LOCAL_DIRS` on fast disks. Enable worker cleanup.

### 7.3 Shared storage (NFS)
```bash
# nfs1
echo "/export/reconix 10.0.0.0/24(rw,sync,no_root_squash)" >> /etc/exports && exportfs -ra
# every app node and Spark worker
mkdir -p /data/reconix && echo "nfs1:/export/reconix /data/reconix nfs defaults,_netdev 0 0" >> /etc/fstab && mount -a
```
The Spark worker processes need write access. Use the same UID/GID or `chmod 2775` with a common group.

### 7.4 Reconix install (app nodes)
```bash
tar -xzf reconix-1.0.0.tar.gz && cd reconix-1.0.0
sudo SPARK_VERSION=3.5.3 ./deploy/onprem/install.sh .
sudo vi /etc/reconix/reconix.env       # DB, Spark master, RECONIX_SPARK_DRIVER_HOST=<this host IP>, Kafka, SMTP, AI key
sudo -u reconix /opt/reconix/venv/bin/reconix db init
sudo systemctl enable --now reconix-api reconix-worker
sudo cp deploy/onprem/nginx/reconix.conf /etc/nginx/conf.d/ && sudo systemctl reload nginx
```
`install.sh` installs Java 17 and Python 3.11, creates the `reconix` user, a venv in `/opt/reconix/venv`, the JDBC jars in `/opt/reconix/jars`, the config at `/etc/reconix/reconix.env` (0640) and the systemd units.

Manual equivalent: `python3.11 -m venv /opt/reconix/venv && /opt/reconix/venv/bin/pip install "pyspark==3.5.3" ".[postgres]"`.

### 7.5 Firewall

| From | To | Ports |
|---|---|---|
| Users / LB | nginx | 443 |
| nginx | API nodes | 8080 |
| App nodes | Spark master | 7077 (and 8080 UI) |
| Spark workers | App nodes (drivers) | `RECONIX_SPARK_DRIVER_PORT`, `RECONIX_SPARK_BLOCK_MANAGER_PORT` (or 1024-65535 if random) |
| App nodes | Spark workers | executor ports (random) |
| Spark workers | Sources / sinks | DB ports (1521, 5432, 1433 …), Kafka 9092/9093, HDFS/S3 |
| App nodes | PostgreSQL / Kafka / SMTP / `mfm.ai-gateway.com` | 5432 / 9092 / 587 / 443 |

### 7.6 HA
Run the API on 2 nodes behind nginx or a hardware LB, and run workers on both nodes (they coordinate through the DB's atomic claim). Use Postgres streaming replication or Patroni, and Spark master HA with ZooKeeper.

### 7.7 SSH launch mode (remote into the Spark master)

Use this when the standalone cluster can only be reached by logging into its master (or edge) node. Every job, whether **triggered manually or by a schedule**, is started over SSH on that node, and the Spark driver runs there, inside the cluster network.

```
Reconix worker (k8s pod / VM)  ──ssh sparkops@spark-master──►  reconix execute --run-id X  ──► spark://master:7077
          ▲                                                             │
          └──────────── run state / heartbeats / events (PostgreSQL) ◄──┘
```

What changes in this mode:
* **The driver-reachability rule (§1) moves to the master.** Executors connect back to the master node, so no ports need opening towards the Reconix workers.
* **Workers only need SSH access to the master(s)**, plus access to the DB and the API.
* **The master needs Reconix installed** (same version), an env file, and network access to the DB, sources/sinks, Kafka, SMTP and the AI gateway.

Setup (full walkthrough in `deploy/onprem/ssh-master-setup.md`):
1. On the master: create a service user (`sparkops`), install Reconix with `install.sh` (do not enable services), and write `/etc/reconix/reconix.env` (0640) containing the DB url, Spark settings and source secrets.
2. On the worker: generate a key, `ssh-keygen -t ed25519 -f /etc/reconix/ssh/id_ed25519`, and add it on the master with `restrict,from="<worker IPs>"`.
3. Pin the host keys: `ssh-keyscan master1 master2 > /etc/reconix/ssh/known_hosts`, then verify the fingerprints.
4. Configure the worker:
   ```bash
   RECONIX_SPARK_LAUNCH_MODE=ssh
   RECONIX_SSH_HOSTS=spark-master-1,spark-master-2
   RECONIX_SSH_USER=sparkops
   RECONIX_SSH_KEY_FILE=/etc/reconix/ssh/id_ed25519
   RECONIX_SSH_KNOWN_HOSTS_FILE=/etc/reconix/ssh/known_hosts
   ```
   On Kubernetes, create `reconix-ssh` with `kubectl -n reconix create secret generic reconix-ssh --from-file=id_ed25519 --from-file=known_hosts`. `worker.yaml` mounts it at `/etc/reconix/ssh` (mode 0400). The image includes `openssh-client`.
5. Verify: `reconix ssh-check` or `GET /api/v1/tools/ssh-check`.

Behaviour:
* **Failover**: hosts are probed in order and the first reachable one runs the job (`runs.worker` shows `… -> ssh:sparkops@spark-master-1:22`). If none is reachable, the run is `FAILED` with "SSH launch failed (resumable)" and can be resumed once a host is back.
* **Attached** (default): remote output streams into `$RECONIX_LOG_DIR/<run_id>.log` on the worker. If the SSH session drops, the run stops and can be resumed from its last completed stage.
* **Detached** (`RECONIX_SSH_DETACH=true`): the run survives SSH or worker restarts. The worker follows it through DB heartbeats, and the log is on the master at `RECONIX_SSH_REMOTE_LOG_DIR`.
* **Cancel**: cooperative first (the remote executor sees `CANCEL_REQUESTED` in the DB and cancels its Spark jobs), then `pkill -TERM` and `-KILL` over SSH after 60 s and 180 s.
* **Per recon**: an `execution:` block can route only some recons through SSH (CONFIGURATION.md §12).
* **Security**: BatchMode (no password prompts), strict host-key checking, a key restricted by `from=`/`restrict`, and secrets kept in the master's env file. Nothing sensitive goes on the SSH command line.

---

## 8. Cloud: AWS, Azure, GCP

Use the Kubernetes deployment (§6) on the managed Kubernetes service, or the VM deployment (§7) on cloud VMs. Map the dependencies to managed services:

| Need | AWS | Azure | GCP |
|---|---|---|---|
| Kubernetes | EKS | AKS | GKE |
| Metadata DB | RDS / Aurora PostgreSQL | Azure Database for PostgreSQL Flexible | Cloud SQL for PostgreSQL |
| Checkpoints + exception files | S3 (`s3a://`) | ADLS Gen2 (`abfss://`) | GCS (`gs://`) |
| Kafka | MSK (SASL/SCRAM or IAM) | Event Hubs (Kafka endpoint) / Confluent Cloud | Managed Service for Apache Kafka / Confluent |
| SMTP | SES SMTP | Azure Communication Services / O365 | SendGrid / Workspace relay |
| Secrets | Secrets Manager + External Secrets | Key Vault + CSI driver | Secret Manager + External Secrets |
| Spark | Spark standalone on EKS pods (`deploy/k8s/spark`) or EC2 | on AKS pods or VMs | on GKE pods or GCE |
| Ingress / TLS | ALB Ingress + ACM | App Gateway / NGINX + cert-manager | GCLB Ingress + managed certs |

### 8.1 AWS specifics
```bash
RECONIX_SPARK_PACKAGES=org.apache.hadoop:hadoop-aws:3.3.4
RECONIX_CHECKPOINT_DIR=s3a://my-recon-bucket/reconix/checkpoints
RECONIX_SPARK_CONF_JSON={"spark.hadoop.fs.s3a.aws.credentials.provider":"com.amazonaws.auth.WebIdentityTokenCredentialsProvider","spark.hadoop.fs.s3a.endpoint.region":"eu-west-1"}
# MSK SASL/SCRAM
RECONIX_KAFKA_SECURITY_PROTOCOL=SASL_SSL  RECONIX_KAFKA_SASL_MECHANISM=SCRAM-SHA-512
```
Give the worker and Spark pods an IAM role (IRSA) with `s3:GetObject/PutObject/ListBucket/DeleteObject` on the bucket. The Spark executors need the same credentials, so run the Spark pods with the same service account. Use the AWS VPC CNI so pod IPs are routable for the driver.

### 8.2 Azure specifics
```bash
RECONIX_SPARK_PACKAGES=org.apache.hadoop:hadoop-azure:3.3.4
RECONIX_CHECKPOINT_DIR=abfss://recon@mystorage.dfs.core.windows.net/reconix/checkpoints
RECONIX_SPARK_CONF_JSON={"spark.hadoop.fs.azure.account.auth.type.mystorage.dfs.core.windows.net":"OAuth","spark.hadoop.fs.azure.account.oauth.provider.type.mystorage.dfs.core.windows.net":"org.apache.hadoop.fs.azurebfs.oauth2.MsiTokenProvider"}
# Event Hubs (Kafka protocol)
RECONIX_KAFKA_BOOTSTRAP_SERVERS=myns.servicebus.windows.net:9093 RECONIX_KAFKA_SECURITY_PROTOCOL=SASL_SSL
RECONIX_KAFKA_SASL_MECHANISM=PLAIN RECONIX_KAFKA_SASL_USERNAME='$ConnectionString' RECONIX_KAFKA_SASL_PASSWORD='Endpoint=sb://...'
```
Use Azure CNI (routable pod IPs) and Workload Identity for storage access.

### 8.3 GCP specifics
```bash
RECONIX_SPARK_JARS=/opt/reconix/jars/gcs-connector-hadoop3-2.2.22-shaded.jar,...
RECONIX_CHECKPOINT_DIR=gs://my-recon-bucket/reconix/checkpoints
RECONIX_SPARK_CONF_JSON={"spark.hadoop.fs.gs.impl":"com.google.cloud.hadoop.fs.gcs.GoogleHadoopFileSystem","spark.hadoop.google.cloud.auth.type":"APPLICATION_DEFAULT"}
```
GKE VPC-native clusters have routable pod IPs. Use Workload Identity for GCS.

---

## 9. Post-install verification

```bash
H="X-API-Key: <key>"; U=https://reconix.example.com
curl -fs $U/health && curl -fs $U/ready                                    # 1. API + DB
curl -fs -H "$H" $U/api/v1/ai/models                                       # 2. AI gateway key valid
curl -fs -H "$H" -H 'Content-Type: text/yaml' --data-binary @examples/configs/card_settlement.yaml $U/api/v1/recons
curl -fs -H "$H" -H 'Content-Type: application/json' \
     -d '{"params":{"run_date":"2026-11-05","data_dir":"<shared path with sample data>","out_dir":"<shared out dir>"}}' \
     $U/api/v1/recons/card_settlement_daily/runs                          # 3. Spark + checkpoints + sinks
curl -fs -H "$H" $U/api/v1/runs/<run_id>                                   #    status COMPLETED, 10 stages
kafka-console-consumer --bootstrap-server <kafka> --topic reconix.run.events --from-beginning   # 4. events
# 5. email received by the addresses in notifications.always
```
Expected counts are in the README (904 / 8 / 52 / 20 / 4). The sample data path must be readable by the Spark executors.

---

## 10. Operations runbook

| Task | How |
|---|---|
| A run failed | Read `error` and the failed stage (`GET /runs/{id}`), plus the executor log `$RECONIX_LOG_DIR/<run_id>.log` and the Spark UI of `spark_app_id`. Fix the cause, then `POST /runs/{id}/resume` |
| Re-run part of a completed run | `POST /runs/{id}/resume {"from_stage":"sink:<leg>"}` |
| Stop a run | `POST /runs/{id}/cancel` |
| Pause all runs of a recon for a period | `POST /schedules/{sid}/disable` (and `enable` later), or add `skip_dates` |
| Why didn't a schedule fire? | `GET /schedules/{sid}` → `last_outcome` (SKIPPED reason / ERROR), `next_run_local`; confirm a worker is running with `RECONIX_SCHEDULER_ENABLED=true`; check `SCHEDULE_SKIPPED` events |
| Worker host died | The run becomes `FAILED` after `RECONIX_STALE_RUN_SECONDS`; resume it on any worker |
| Clean checkpoints | k8s CronJob `reconix-checkpoint-cleanup`, or cron `find $DIR -mindepth 2 -maxdepth 2 -mtime +7 -exec rm -rf {} +` |
| Monitor | Prometheus `/metrics` (`reconix_runs{status}`), alerts table/API, Kafka `ALERT_RAISED`, Spark master UI |
| Back up | PostgreSQL (configs, versions, run history, drafts). Checkpoints are disposable after success |
| Rotate the AI key | Update the Secret `RECONIX_AI_GATEWAY_API_KEY` and restart API and workers |
| Promote config dev → prod | `GET /recons/{id}?fmt=yaml` in dev, then `POST /recons` in prod. Configs only reference secrets by name, so nothing environment-specific is embedded |

## 11. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Run stuck at first stage; Spark UI shows executors "connection refused" to driver | Driver not reachable: set `RECONIX_SPARK_DRIVER_HOST`, open the ports, use `hostNetwork` on k8s (§6.3) |
| `Python in worker has different version` | Install the same Python minor on Spark workers and set `PYSPARK_PYTHON` |
| `InvalidClassException` / serialVersionUID errors | `pyspark` version ≠ cluster version |
| `ClassNotFoundException: oracle.jdbc.OracleDriver` | Add the jar to `RECONIX_SPARK_JARS` (on the driver host path) |
| Checkpoint read fails on resume | Checkpoint dir not shared or not writable by executors; use NFS/HDFS/S3 |
| `INVALID_ARRAY_INDEX` / ANSI errors on Spark 4 | Use `try_element_at`, `try_cast`, or set `spark.sql.ansi.enabled=false` in `spark_conf` |
| CSV sink error with array column | Fixed automatically by flattening; for custom formats set `options.flatten: true` |
| AI endpoints 502 | Check `GET /api/v1/ai/models`, the key, egress to `mfm.ai-gateway.com`, and the `RECONIX_AI_CHAT_PATH` / auth header settings |
| Emails not sent | `RECONIX_SMTP_ENABLED=true`; check the `notify` stage `error` in `GET /runs/{id}` |
| SSH: `Permission denied (publickey)` | Key not in `authorized_keys`, wrong owner/permissions (`~/.ssh` 700, file 600), `from=` doesn't match the worker IP, or the account is locked (`usermod -p '*' sparkops`) |
| SSH: `Host key verification failed` | Master host key changed or isn't in `RECONIX_SSH_KNOWN_HOSTS_FILE`; re-scan and verify the fingerprint |
| SSH run fails at once with `remote env file … not found` / `reconix: not found` | Fix `RECONIX_SSH_REMOTE_ENV_FILE` / `RECONIX_SSH_REMOTE_RECONIX_BIN` on the master; run `reconix ssh-check` |
| SSH run fails writing to the DB | The master can't reach PostgreSQL, or a different `RECONIX_DATABASE_URL` is in the remote env file |
| Slow joins / skew | Raise `legs[].partitions`, keep AQE skew join on, broadcast small sides, filter junk keys, check the Spark UI stage task-time distribution |
| OOM on executors | Raise `spark.executor.memory` or partitions; `persist: DISK_ONLY` for very large datasets |
