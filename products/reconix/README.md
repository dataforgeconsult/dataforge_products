# Reconix: Reconciliation Platform on Apache Spark

Reconix runs data reconciliations that you describe in configuration. A reconciliation can have several **legs**. Each leg can match **forward, backward or both ways**, on **several columns joined with AND/OR logic**, and can use a **temp view** created earlier in the same run. All data processing happens on a **standalone Spark cluster**. Every run can **resume** from the point where it failed, emits a **summary and metrics**, sends **email**, and publishes **Kafka events** for the UI. An **AI layer** (through `mfm.ai-gateway.com`) writes run reports, turns an FRD/PRD into a draft configuration for review, and reports on recon history.

Reconix comes in three editions, **Essentials**, **Professional** and **Enterprise**, carried by a licence that DataForge signs and the platform checks offline; without a licence it runs as a small-scale **Evaluation**. See [docs/EDITIONS.md](docs/EDITIONS.md).

Reconix deploys to **Kubernetes**, to **on-prem servers** or to **cloud** (AWS / Azure / GCP) using one image or package. That image includes a **web console**, where reconciliations are onboarded through a guided form. The form's dropdowns list the real databases, schemas, tables, buckets, files and columns as soon as a connection is chosen.

![Reconix console](docs/images/02_overview.jpg)

---

## Contents
1. [Feature map](#1-feature-map)
2. [How it works](#2-how-it-works)
3. [Quick start (local, 5 minutes)](#3-quick-start-local-5-minutes)
4. [Defining a reconciliation](#4-defining-a-reconciliation)
5. [Running, resuming, cancelling](#5-running-resuming-cancelling)
6. [Outputs: exceptions, summary, metrics, email, events](#6-outputs)
7. [AI features](#7-ai-features)
8. [Project layout](#8-project-layout)
9. [Documentation index](#9-documentation-index)
10. [Requirements and libraries](#10-requirements-and-libraries)

---

## 1. Feature map

| Requirement | How Reconix delivers it | Where |
|---|---|---|
| **Web console, onboarding by form (no YAML)** | A React console served by the API: a 7-step onboarding form; live runs; schedules; connections; AI drafts; alerts; insights. Every screen uses the REST API | `ui/`, [UI.md](docs/UI.md) |
| **Dropdowns from live sources** | As soon as a connection is chosen, the form lists databases → schemas → tables → columns, or buckets → folders → files → columns (CSV/JSON/Parquet/ORC/Delta), Kafka topics and MongoDB collections, with a data preview. Variables in paths and queries are resolved first | `connections/drivers.py`, `/api/v1/connections/*`, `/api/v1/discovery/*` |
| **Saved connections with secure secrets** | Connection forms generated from a catalog, "Test connection", secrets encrypted (`RECONIX_SECRET_KEY`) and never returned; recons reference connections by name | `connections/` |
| **Storage connectors** | Amazon S3, **NetApp StorageGRID**, MinIO, **Azure Blob / ADLS Gen2**, **Google Cloud Storage**, HDFS, local/NFS (sources and sinks) next to databases, Kafka, MongoDB and REST. Per-bucket endpoints and credentials are injected into Spark at run time | `connections/spark_bind.py` |
| **Local test sandbox** | `docker-compose.sandbox.yml` with PostgreSQL, MySQL, SQL Server, MinIO (S3/StorageGRID), Azurite, GCS emulator and MongoDB, seeded with sample data and pre-registered connections | [LOCAL_TESTING.md](docs/LOCAL_TESTING.md) |
| Deploy to Kubernetes, on-prem or cloud | One Docker image (API, worker and Spark driver), kustomize manifests, systemd units, cloud guides | `deploy/`, [DEPLOYMENT.md](docs/DEPLOYMENT.md) |
| Connect to any kind of source | `jdbc` (Oracle, Postgres, MSSQL, MySQL, DB2, Teradata ...), `file` (csv/parquet/json/orc/avro/delta on local, NFS, HDFS, S3, ADLS, GCS), `table` (Hive/Glue/Unity), `kafka`, `spark_format` (any Spark datasource: MongoDB, Cassandra, Elasticsearch, Snowflake, BigQuery ...), `http` (REST), `custom` (Python plugin) | `reconix/connectors/readers.py` |
| Read from a temp view built by an earlier read in the same run, and create temp views | Every dataset is registered as a temp view (`tempview:` sets the name). `connector: tempview` runs SQL over earlier views. Each leg also publishes `<leg>_matched`, `_mismatched`, `_forward_unmatched`, `_backward_unmatched`, `_exceptions`, `_duplicates` and `_result` views for later legs | `engine/datasets.py`, `engine/runner.py` |
| Write exceptions to any environment | Sinks: `jdbc` (with idempotent `pre_actions`), `file`, `table`, `kafka`, `tempview`, `spark_format`, `console`, `custom`. Each exception category can go to its own sink | `connectors/writers.py` |
| **Choose the columns shown in exceptions** | `output.columns` takes names, aliases or SQL expressions such as `right_amt - left_amt AS diff`, plus per-sink `columns` and `column_mode: all/compact` | [CONFIGURATION.md §6](docs/CONFIGURATION.md#6-outputs--choosing-exception-columns) |
| **Match on multiple columns with logical operators** | AND across keys, plus `join_condition` (any SQL logic over `l.`/`r.`). OR across `match_rules` (a waterfall of fallback passes, each one-to-one). `compare_logic` such as `amount AND (date OR narration)` decides MATCHED vs MISMATCHED | [CONFIGURATION.md §5](docs/CONFIGURATION.md#5-legs--matching-logic) |
| Query formatting, date formatting, concatenation, variable formatting | A sandboxed Jinja template engine with filters `date_format` (Java or strftime patterns), `date_add`, `add_months`, `month_start/end`, `concat`, `sql_in`, `sql_quote`, `lpad` ..., typed variables (`date`, `int`, `list` ...) that can reference each other, and column-level `column_formats` | `templating.py`, [CONFIGURATION.md §2](docs/CONFIGURATION.md#2-parameters-variables-and-templating) |
| Forward and backward reconciliation on any leg | `direction: forward / backward / both` set per leg | `engine/legs.py` |
| Multiple legs | A list of legs that can be chained (one leg's unmatched records feed the next leg) | `config/models.py` |
| All processing on a standalone Spark cluster | Each run is a Spark application on `spark://master:7077` (client mode) | `spark_session.py`, `worker.py` |
| Summary and metrics on every run | Per-leg counts, rates, amounts and top mismatch fields, plus per-dataset rows and timings. Stored in the DB, sent over Kafka, included in email, and optionally written to a metrics sink | `engine/runner.py` |
| Email at the end of a run | SMTP HTML summary, alerts, AI report, a CSV sample of exceptions and the summary JSON. Recipients can be set for `always`, `on_success`, `on_failure` and `on_alert` | `notify/` |
| Resume after failure | Stage-level state, checkpoints on shared storage, and variables frozen at the first attempt. `resume` restores completed stages and continues; `from_stage` forces a re-run from a given stage | `engine/runner.py` |
| Kafka events for UI visibility | `RUN_*`, `STAGE_*`, `LEG_METRICS`, `ALERT_RAISED` ... keyed by `run_id`, also stored in the DB and available as an SSE stream | `events/publisher.py` |
| Fast processing | Partitioned JDBC reads, co-partitioned joins (`partitions`), broadcast, `persist` storage levels, AQE with skew-join handling, Kryo, a single join pass and a single aggregation per leg, checkpoint-based lineage truncation | [ARCHITECTURE.md §6](docs/ARCHITECTURE.md#6-performance-design) |
| **SSH into the Spark master for every job** | `RECONIX_SPARK_LAUNCH_MODE=ssh` (or per recon `execution.launch_mode: ssh`). Every run, manual or scheduled, SSHes into the master or edge node and starts the Spark driver there. Supports key auth, pinned host keys, bastion/ProxyJump, failover across several masters, attached or detached runs, remote cancel, and `reconix ssh-check` | `remote.py`, [DEPLOYMENT.md §7.7](docs/DEPLOYMENT.md#77-ssh-launch-mode-remote-into-the-spark-master) |
| **Scheduling configured recons** | Cron schedules (5-field) with IANA time zones and DST handling, holiday `skip_dates`, `overlap` (skip/queue), `catchup`, start/end windows, pinned config version, run-now. Each schedule fires exactly once even with many workers | `scheduler.py`, [API.md §3](docs/API.md#3-schedules) |
| **Upload a file as a source** | From the console, upload a data file or a bank statement and keep it on the Reconix server (size-limited), in any file storage connection (S3, StorageGRID, MinIO, Azure, GCS, HDFS, shared folder) or load it into a database table; the source is added to the recon with its columns and a preview | `uploads.py`, [SOURCES_AND_STATEMENTS.md](docs/SOURCES_AND_STATEMENTS.md) |
| **Bank statements** | `connector: bank_statement` reads PDF, Word, CSV, Excel, MT940, camt.053 and OFX into transaction rows (dates, narration, reference, debit/credit, signed amount, balance), with filters while reading (dates, credit/debit, amount range, include/exclude words or regexes) and fuzzy search | `statements.py`, [SOURCES_AND_STATEMENTS.md §2](docs/SOURCES_AND_STATEMENTS.md#2-bank-statements-connector-bank_statement) |
| **Fuzzy matching** | Compare fields of type `fuzzy`, `fuzzy_score()` in any SQL condition, and best-match fallback rules that pair each record with its closest candidate | `fuzzy.py`, [SOURCES_AND_STATEMENTS.md §3](docs/SOURCES_AND_STATEMENTS.md#3-fuzzy-matching-in-legs) |
| **More than two sources per leg** | `additional_sources` compare the same anchor records with several sources in one leg; a consolidated result shows each record's status in every source (`ALL_MATCHED`, `PARTIAL`, `MISMATCHED`, `UNMATCHED`) | `engine/legs.py`, [SOURCES_AND_STATEMENTS.md §4](docs/SOURCES_AND_STATEMENTS.md#4-more-than-two-sources-in-one-leg) |
| **Editions (Essentials, Professional, Enterprise)** | Signed licence checked offline; limits on active recons, legs, schedules and runs at once, connector and feature gates, expiry with grace period, licence panel in the console | `licensing.py`, [EDITIONS.md](docs/EDITIONS.md) |
| AI run reports, FRD to config with review, historical reports and alerts | `ai/` modules, the `/api/v1/ai/*` endpoints and an OpenAI-compatible gateway client with model fallback | [AI.md](docs/AI.md) |

---

## 2. How it works

```
             ┌──────────────┐  REST / OpenAPI   ┌──────────────────────┐
  UI / CI ──►│  Reconix API │──────────────────►│ Metadata DB (Postgres)│ recons, versions, runs,
             └──────┬───────┘                   └──────────┬───────────┘ stages, events, alerts, AI
                    │ queue run (QUEUED)                    │ claim (atomic)
                    ▼                                       ▼
             ┌──────────────────────────────────────────────────────┐
             │ Reconix Worker  ──spawns──►  Run executor = Spark DRIVER │──► Kafka topic (run events) ──► UI
             └──────────────────────────────┬───────────────────────┘──► SMTP (summary email)
                                            │ spark://master:7077        ──► AI gateway (reports)
                                            ▼
                         ┌────────────── Spark standalone cluster ──────────────┐
                         │ executors: read sources ► transform ► persist ► match │
                         │ ► write exceptions / checkpoints (shared storage)     │
                         └───────────────────────────────────────────────────────┘
```

A run executes as ordered, resumable **stages**:

`dataset:<name>` … → `leg:<name>` → `sink:<name>` … → `metrics` → `notify`

See [ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full design.

---

## 3. Quick start (local, 5 minutes)

Requirements: Python 3.10 to 3.12 (3.13 works with PySpark 4) and Java 17.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]" "pyspark==3.5.3"        # pyspark version = your cluster version

# local mode: Spark in-process, SQLite metadata, files in /tmp
export RECONIX_SPARK_MASTER_URL='local[4]'
export RECONIX_DATABASE_URL=sqlite:///./reconix.db
export RECONIX_CHECKPOINT_DIR=/tmp/reconix/ckpt

python examples/data/generate.py --out examples/data --date 2026-11-05     # sample data
reconix validate examples/configs/card_settlement.yaml
reconix render   examples/configs/card_settlement.yaml -p run_date=2026-11-05   # see resolved SQL / paths
reconix run      examples/configs/card_settlement.yaml -p run_date=2026-11-05 --inline
```

Expected result for leg `switch_vs_cbs`: 904 matched, 8 mismatched, 52 forward-unmatched, 20 backward-unmatched and 4 duplicates. The chained leg `unposted_vs_scheme` then finds 30 of those 52 in the scheme file.

**Full stack with the web console and sample sources** (Postgres, Kafka, Spark master with 2 workers, API and console, worker, MailHog, plus PostgreSQL/MySQL/SQL Server/MinIO/Azurite/GCS/MongoDB sources):

```bash
cd deploy/docker && cp ../../.env.example .env    # set RECONIX_AI_GATEWAY_API_KEY
docker compose -f docker-compose.yml -f docker-compose.sandbox.yml up -d --build
# Console: http://localhost:8080 (key: change-me) | API docs: /docs | Spark: :8081 | Mail: :8025 | Kafka UI: :8090
```

**API flow:**

```bash
H='X-API-Key: change-me'
curl -s -H "$H" -H 'Content-Type: text/yaml' --data-binary @examples/configs/card_settlement.yaml localhost:8080/api/v1/recons
curl -s -H "$H" -H 'Content-Type: application/json' -d '{"params":{"run_date":"2026-11-05","data_dir":"/opt/reconix/examples/data"}}' \
     localhost:8080/api/v1/recons/card_settlement_daily/runs
curl -s -H "$H" localhost:8080/api/v1/runs/<run_id>            # status + stages
curl -s -H "$H" -X POST localhost:8080/api/v1/runs/<run_id>/resume -d '{}'
```

Run the tests with `pytest -q` (62 tests, including connection/discovery tests that run against live sources with `RECONIX_SANDBOX=1`: templating, config validation, matching semantics, multi-rule logic, exception columns, end-to-end failure and resume, scheduling, SSH launch, API, AI with a mocked gateway).

---

## 4. Defining a reconciliation

A recon is a YAML or JSON document. Abridged:

```yaml
recon_id: card_settlement_daily
name: Card Settlement Daily Recon
parameters: { run_date: "{{ yesterday() }}" }                    # overridable per run
variables:
  business_date: { value: "{{ run_date }}", type: date }
  file_tag: "{{ business_date | date_format('yyyyMMdd') }}"
  batch_ref: "{{ concat('STL_', file_tag, '_', recon_id | upper) }}"

datasets:
  - name: switch
    connector: jdbc
    options: { url: "{{ secret('SWITCH_DB_URL') }}", driver: oracle.jdbc.OracleDriver,
               user: "{{ secret('SWITCH_USER') }}", password: "{{ secret('SWITCH_PWD') }}" }
    query: "SELECT * FROM tran_log WHERE tran_date = DATE '{{ business_date }}'"
    partitioning: { column: tran_id, num_partitions: 32 }
  - name: switch_ok                                      # temp view over the previous read
    connector: tempview
    query: "SELECT *, '{{ batch_ref }}' AS batch FROM switch WHERE rsp_code = '00'"
  - name: cbs
    connector: file
    format: csv
    path: "/landing/cbs_{{ file_tag }}.csv"
    column_formats: [{ column: amount, regex_replace: [",", ""], type: decimal }]

legs:
  - name: switch_vs_cbs
    left: switch_ok
    right: cbs
    direction: both                                       # forward | backward | both
    keys: [{ left: rrn, right: ref_no }]                  # AND
    join_condition: "abs(datediff(l.tran_date, r.value_date)) <= 1"
    match_rules:                                          # OR (fallback passes)
      - name: terminal_stan
        keys: [{ left: terminal_id, right: term }, { left: stan, right: stan }]
        condition: "abs(l.amount - r.amount) <= 1"
    compare:
      - { name: amount, left: amount, right: amount, type: numeric, tolerance: 0.01 }
      - { name: date,   left: tran_date, right: value_date, type: date }
      - { name: narr,   left: narration, right: narration }
    compare_logic: "amount AND (date OR narr)"
    output:
      columns: [key_rrn, match_rule, mismatch_fields, "left_amount AS switch_amt",
                "right_amount AS cbs_amt", "right_amount - left_amount AS diff"]
      exceptions: { connector: jdbc, table: recon.exceptions, options: {...},
                    pre_actions: ["DELETE FROM recon.exceptions WHERE run_id='{{ run_id }}'"] }
notifications: { always: [recon-ops@bank.com], on_failure: [oncall@bank.com] }
alerts: { min_match_rate: 0.99, max_exceptions: 2000 }
```

Full examples are in `examples/configs/card_settlement.yaml` (it runs as-is) and `examples/configs/jdbc_sources.yaml` (Oracle, Postgres, Kafka, MongoDB and S3, with JDBC and Kafka sinks). Every field is documented in **[docs/CONFIGURATION.md](docs/CONFIGURATION.md)**, and the JSON schema is served at `GET /api/v1/recons/schema`.

---

## 5. Running, resuming, cancelling

| Action | CLI | API |
|---|---|---|
| Register / new version | `reconix register cfg.yaml` | `POST /api/v1/recons` (YAML or JSON body) |
| Preview rendered SQL and paths | `reconix render cfg.yaml -p run_date=...` | `POST /api/v1/recons/{id}/preview` |
| Trigger | `reconix run <id> -p k=v` | `POST /api/v1/recons/{id}/runs` |
| Status / stages / metrics | `reconix status <run_id>` | `GET /api/v1/runs/{run_id}` (+ `/stages`, `/metrics`, `/events`) |
| Resume after failure | `reconix resume <run_id>` | `POST /api/v1/runs/{run_id}/resume` |
| Re-run from a stage | `reconix resume <run_id> --from-stage leg:x` | `{"from_stage": "leg:x"}` |
| Cancel | | `POST /api/v1/runs/{run_id}/cancel` |
| **Schedule** | `reconix schedule add <id> --cron "0 6 * * 1-5" --tz Africa/Lagos` | `POST /api/v1/recons/{id}/schedules` |
| Upcoming fire times / run now | `reconix schedule next|trigger <schedule_id>` | `GET /api/v1/schedules/{sid}/next`, `POST …/trigger` |
| Pause / resume a schedule | `reconix schedule disable|enable <sid>` | `POST /api/v1/schedules/{sid}/disable|enable` |

**Scheduling.** Any configured recon can have one or more schedules:

```bash
curl -H "$H" -H 'Content-Type: application/json' localhost:8080/api/v1/recons/card_settlement_daily/schedules -d '{
  "cron": "30 6 * * 1-5", "timezone": "Africa/Lagos",
  "params": {"region": "NG"}, "skip_dates": ["2026-12-25", "2026-12-26"],
  "overlap": "skip", "catchup": false }'
```

The scheduler runs inside every worker, so no extra component is needed (`reconix scheduler` can also run it on its own). A fire is claimed atomically in the database, so it happens exactly once. Each scheduled run receives `scheduled_at` (the fire time in the schedule's time zone), and templates can derive the business date from it, e.g. `run_date: "{{ (scheduled_at or today()) | date_add(-1) }}"`. Scheduled runs are ordinary runs: they show `triggered_by: schedule:<id>`, emit a `SCHEDULE_FIRED` event, and can be resumed or cancelled like any other run.

**Resume semantics.** The first attempt freezes the resolved parameters and variables, so a resumed run renders exactly the same queries even if it resumes a day later. Completed `dataset` and `leg` stages are restored from checkpoint storage without re-reading sources or re-joining. Completed `sink`, `metrics` and `notify` stages are skipped. Everything from the failed stage onwards runs again. Write sinks idempotently: use a per-run path with `mode: overwrite` for files, or `pre_actions: DELETE … WHERE run_id = '{{ run_id }}'` for JDBC.

---

## 6. Outputs

* **Exceptions.** One row per exception, with `exception_type` set to `MISMATCHED`, `FORWARD_UNMATCHED` (in left, not in right), `BACKWARD_UNMATCHED` (in right, not in left), `DUPLICATE_LEFT` or `DUPLICATE_RIGHT`. Each row also carries `key_*`, `match_rule`, `mismatch_fields`, and `left_*` / `right_*` columns, or exactly the `output.columns` you choose.
* **Run summary** (DB, `GET /runs/{id}/metrics`, email, Kafka `RUN_COMPLETED`). It holds left/right counts, matched, mismatched, forward/backward unmatched, duplicates, match rates, exception rate, `matched_by_rule`, amounts per status, top mismatch fields, dataset row counts and per-stage durations.
* **Metrics sink** (optional). One row per leg per run, written to any sink, for BI dashboards.
* **Email.** An HTML summary, alerts, the AI report, `*_exceptions_sample.csv` and `*_summary.json`.
* **Kafka events.** See [ARCHITECTURE.md §5](docs/ARCHITECTURE.md#5-run-events-kafka) for the envelope and event types.
* **Alerts.** Static thresholds plus z-score anomaly detection against recent run history.

---

## 7. AI features

All AI calls go through `RECONIX_AI_GATEWAY_URL` (default `https://mfm.ai-gateway.com`). The API key `RECONIX_AI_GATEWAY_API_KEY` is set per deployed environment. Models are `deepseek-4.1`, with fallback to `kimi-2.6` or any model the gateway lists (`GET /api/v1/ai/models`).

1. **Run report.** Generated automatically at the end of each run and emailed, or produced on demand with `POST /api/v1/ai/runs/{run_id}/report`.
2. **FRD/PRD to configuration with review.** Upload a PDF, DOCX, MD, TXT or XLSX to `POST /api/v1/ai/drafts`. Reconix returns a schema-validated draft (it repairs its own validation errors) together with assumptions, open questions and field provenance. A reviewer edits it (`PUT`) and then `approve`s or `reject`s it. Only an approved draft becomes a recon.
3. **Historical insights and alerts.** `GET /api/v1/ai/recons/{id}/insights?days=30` returns computed trends, anomalies, failure rate, recurring mismatch fields and alert history, plus an AI narrative.

Details, the gateway contract and data-handling notes are in [docs/AI.md](docs/AI.md).

---

## 8. Project layout

```
reconix/
├── reconix/
│   ├── settings.py            # all RECONIX_* environment settings
│   ├── templating.py          # query/date/variable formatting engine
│   ├── spark_session.py       # SparkSession factory (standalone cluster, perf defaults)
│   ├── config/                # recon definition models (pydantic) + YAML/JSON loader
│   ├── connectors/            # readers (sources) and writers (sinks)
│   ├── engine/                # datasets, legs (matching), runner (stages/resume), alerts
│   ├── store/                 # metadata DB (SQLAlchemy) + repository
│   ├── events/                # Kafka publisher
│   ├── notify/                # email + HTML template
│   ├── ai/                    # gateway client, run reports, FRD->config, insights
│   ├── connections/           # connector catalog, encrypted store, discovery drivers, Spark binding
│   ├── api/                   # FastAPI app + routers (also serves the web console)
│   ├── worker.py              # claims runs, launches Spark drivers, runs the scheduler
│   ├── scheduler.py           # cron schedules (tz, holidays, overlap, catch-up)
│   ├── remote.py              # SSH launch mode (driver on the Spark master/edge node)
│   ├── entry.py               # spark-submit entry point
│   └── cli.py                 # `reconix` command
├── ui/                        # web console (React + TypeScript, Vite); built into the image
├── examples/                  # sample recon, data generator, production-style config, sample FRD, sandbox seeding
├── deploy/
│   ├── docker/                # Dockerfile, Dockerfile.spark, docker-compose.yml
│   ├── k8s/                   # kustomize base (api, worker, config, pvc, cronjobs) + optional Spark cluster
│   └── onprem/                # install.sh, systemd units, nginx, Spark standalone setup
├── docs/                      # CONFIGURATION, API, ARCHITECTURE, DEPLOYMENT, AI, openapi.json
└── tests/                     # pytest suite (runs on local Spark)
```

---

## 9. Documentation index

| Document | Contents |
|---|---|
| [docs/UI.md](docs/UI.md) | Web console user guide: onboarding form, connections, runs, schedules, AI drafts, branding |
| [docs/LOCAL_TESTING.md](docs/LOCAL_TESTING.md) | Sandbox with real sources, testing connections and dropdowns, automated tests |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | Every config field, templating functions, connectors, sinks, matching logic, exception columns, examples |
| [docs/API.md](docs/API.md) | Every endpoint with request/response examples, auth, errors, event stream; `docs/openapi.json` |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Components, run lifecycle, stages and resume, data model, Kafka events, performance design, security |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Prerequisites, versions, libraries and JDBC jars, env reference, Docker, Kubernetes, on-prem, AWS/Azure/GCP, operations runbook, troubleshooting |
| [docs/AI.md](docs/AI.md) | AI gateway contract, run reports, FRD-to-config review workflow, insights, privacy |
| [docs/SOURCES_AND_STATEMENTS.md](docs/SOURCES_AND_STATEMENTS.md) | Uploading files as sources, bank statements and their filters, fuzzy matching, multi-source legs |
| [docs/EDITIONS.md](docs/EDITIONS.md) | Essentials, Professional and Enterprise: limits, features, licence install, expiry, issuing licences |

---

## 10. Requirements and libraries

| Component | Version |
|---|---|
| Python | 3.10, 3.11 (recommended) or 3.12. 3.13 needs PySpark 4.x |
| Java | 17 (Spark 3.5 or 4.0); 21 is also fine with Spark 4.0 |
| Apache Spark (standalone cluster) | 3.5.x (tested) or 4.0.x (tested). `pyspark` must equal the cluster version |
| Metadata DB | PostgreSQL 13+ (prod); SQLite (dev only) |
| Kafka | 2.8+ / any Kafka-compatible service (MSK, Confluent, Event Hubs, Redpanda) |
| Python packages | pydantic 2, pydantic-settings, PyYAML, Jinja2, SQLAlchemy 2, FastAPI, uvicorn, python-multipart, httpx, kafka-python, pypdf, python-docx, prometheus-client, croniter, psycopg2-binary (+ optional PyMySQL / oracledb / openpyxl) |
| Spark-side jars | JDBC drivers (Oracle ojdbc11, PostgreSQL, MSSQL, MySQL, DB2 …), plus optional `spark-sql-kafka-0-10`, `hadoop-aws` / `hadoop-azure` / `gcs-connector`, `mongo-spark-connector`, `delta-spark` |

The full installation matrix (`spark.jars.packages` coordinates included) is in [DEPLOYMENT.md §2](docs/DEPLOYMENT.md#2-software-requirements--libraries).
