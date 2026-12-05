# Reconix Architecture

## 1. Components

| Component | Process | Responsibility | Scales by |
|---|---|---|---|
| **API** | `reconix api` (FastAPI/uvicorn) | Recon CRUD and versioning, run trigger/resume/cancel, metrics, events/SSE, AI endpoints, template tools | Stateless; N replicas behind LB |
| **Worker** | `reconix worker` | Claims `QUEUED` runs atomically from the DB, spawns one **executor process per run**, supervises it (cancel escalation, exit-code reconciliation), marks orphaned runs, and **runs the scheduler** (fires due cron schedules; each fire claimed with compare-and-set on `next_run_at`) | Pods/hosts × `RECONIX_WORKER_CONCURRENCY` |
| **Executor** | `reconix execute --run-id` (or `spark-submit … entry.py`), started locally **or over SSH on the Spark master/edge node** | **Spark driver** of the run (client mode). Executes stages, checkpoints, metrics, alerts, email, AI report, events, heartbeat | One per run |
| **Spark standalone cluster** | master(s) + workers | All data processing: reads, transforms, joins, writes | Add workers / cores |
| **Metadata DB** | PostgreSQL | Recons + versions, runs, stages, events, alerts, AI reports, config drafts | Managed Postgres / HA |
| **Checkpoint storage** | NFS / HDFS / S3 / ADLS / GCS | Stage outputs for resume | Storage |
| **Kafka** | external | Run events for the UI | |
| **SMTP** | external | Run emails | |
| **AI gateway** | `mfm.ai-gateway.com` | LLM calls (deepseek-4.1, kimi-2.6, …) | |

A failure in one recon never affects another one, because each run is its own process and its own Spark application.

### Launch modes

| `RECONIX_SPARK_LAUNCH_MODE` | Driver runs on | Use when |
|---|---|---|
| `python` (default) | Worker host/pod (`reconix execute`) | Workers sit in the cluster network |
| `spark-submit` | Worker host/pod via `$SPARK_HOME/bin/spark-submit` | Site policy requires spark-submit |
| `ssh` | **Spark master / edge node**, reached over SSH for every run | The cluster can only be reached by remoting into its master (firewalled cluster, bank DC policy) |

In SSH mode the worker opens `ssh user@master 'sh -c "cd …; . /etc/reconix/reconix.env; exec reconix execute --run-id X"'` (BatchMode, pinned host keys, optional ProxyJump). The remote executor talks to the same metadata DB, so heartbeat, cancel, resume, events, email and schedules behave identically. In **attached** mode the remote output streams into the worker's run log. In **detached** mode the run is started under nohup/setsid and followed through DB heartbeats. Cancel escalates from cooperative cancel (DB) to `pkill -TERM` / `-KILL` over SSH.

## 2. Run lifecycle

```
 API trigger ─► runs(status=QUEUED) ─► worker claim (UPDATE … WHERE status='QUEUED') ─► RUNNING
     executor: load run + config version ─► freeze context (params + variables) ─► plan stages
       ├─ dataset:* ─► leg:* ─► sink:* ─► metrics ─► notify
       ├─ heartbeat thread: runs.heartbeat_at every N s; reads CANCEL_REQUESTED -> cancelAllJobs
       └─ events: DB + Kafka at every transition
     end: COMPLETED (summary) | FAILED (error, failed stage, failure email) | CANCELLED
 resume ─► QUEUED (attempt+1, resume=true [, from_stage]) ─► same run_id, completed stages restored
 worker: executor exit without final state ─► FAILED ; no heartbeat > stale_run_seconds ─► FAILED (orphaned)
```

## 3. Stage model and resume

| Stage | Work | On completion stores | On resume when COMPLETED |
|---|---|---|---|
| `dataset:<n>` | Read, format, derive, filter, select, transforms, repartition, persist, count, register view | rows, columns, partitions, checkpoint path | Lazy read of the checkpoint, persist, register view (no source access) |
| `leg:<n>` | Match, single-pass metrics, register leg views | Full leg metrics, checkpoint path (`result`, `dup_left`, `dup_right`) | Restore from checkpoint and register views |
| `sink:<n>` | Shape outputs, apply `columns`, write every configured category | Written destinations | Skipped |
| `metrics` | Summary, alerts (history-aware), metrics sink | Alert count | Skipped |
| `notify` | AI run report and email | Recipients | Skipped |

Key properties:

* **Frozen context.** Resolved parameters and variables are stored on the run, type-preserving (`{"$date": …}`), at the first attempt. A resume renders identical SQL and paths even if `today()` has moved on.
* **Checkpoints** are written from the persisted cache, so there is no recomputation. They also cut Spark lineage. The path is `CHECKPOINT_DIR/<recon_id>/<run_id>/<stage>`. Clean old ones with the provided CronJob or a cron job.
* **Idempotent sinks.** Use a per-run path with `overwrite` for files, or `pre_actions` deleting by `run_id` for JDBC, so re-running a sink after a partial write cannot duplicate rows.
* **`from_stage`** resets a stage and everything after it, for surgical re-runs.
* **Failure inside a stage**: the stage is marked `FAILED` with its traceback, and `RUN_FAILED` (with `resumable: true`) plus a failure email and a `run_failed` alert are produced.

## 4. Data model (metadata DB)

| Table | Key columns |
|---|---|
| `recons` | recon_id PK, name, owner, tags, active, current_version |
| `recon_versions` | (recon_id, version) unique, config JSON, config_yaml, comment, created_by, source |
| `runs` | run_id PK, recon_id, version, status, params, context, attempt, resume, resume_from_stage, business_date, worker, pid, spark_app_id, current_stage, error, summary JSON, timestamps, heartbeat_at |
| `run_stages` | (run_id, name) unique, kind, seq, status, attempt, checkpoint_path, metrics JSON, error, timings |
| `run_events` | id, event_id, run_id, recon_id, event_type, stage, payload |
| `schedules` | schedule_id PK, recon_id, cron, timezone, params, version, enabled, overlap, catchup, skip_dates, start_at, end_at, next_run_at (UTC), last_fired_at, last_run_id, last_outcome, fire_count |
| `alerts` | recon_id, run_id, leg, rule, severity, message, value, threshold, acknowledged |
| `ai_reports` | recon_id, run_id, kind (RUN_REPORT / INSIGHTS), model, content |
| `config_drafts` | draft_id, source document text, config_yaml, assumptions, open_questions, field_sources, validation_errors, confidence, status, reviewer |

Tables are created by `reconix db init` (idempotent `create_all`). For managed schema migrations in regulated environments, generate an Alembic baseline from `reconix/store/db.py`.

## 5. Run events (Kafka)

The envelope and event types are in [API.md §6](API.md#6-kafka-event-contract-ui). Events are produced with `acks=all`, keyed by `run_id`, and also persisted to `run_events`. If Kafka is unavailable the run continues and events are kept in the DB; the UI can fall back to the SSE endpoint.

## 6. Performance design

| Technique | Where | Effect |
|---|---|---|
| **Push-down + parallel JDBC** | `partitioning.column/num_partitions` (auto MIN/MAX) or `predicates`; `fetchsize` 10k+ | N parallel DB cursors, only the business-date slice crosses the network |
| **Repartition by key** at read | `datasets[].repartition` | Data lands hash-partitioned for the join |
| **Co-partitioned join** | `legs[].partitions: N` | Both sides are hashed on the key into N partitions. Dedupe window and join reuse the same partitioning (one shuffle) |
| **Broadcast small side** | `broadcast: left/right` or AQE auto (≤64 MB) | No shuffle of the large side |
| **Single join, single aggregation** | Matcher | Status for all categories in one outer join; every count and sum in one `groupBy(status, rule)` |
| **Persist** | `persist:` on datasets and legs | Each source read once; leg result reused by metrics, views, sinks, chained legs |
| **Checkpoint from cache** | runner | Truncates lineage for downstream stages |
| **AQE** | defaults | Coalesces small shuffle partitions, splits skewed partitions (`skewJoin`), local shuffle reader |
| **Kryo**, snappy parquet, dynamic partition overwrite | defaults | |
| **Vectorised comparisons** | Native Spark expressions (no Python UDFs) | Executors never call Python for matching |
| **Waterfall rules on remainders** | `match_rules` | Each fallback pass only processes still-unmatched rows |

Sizing guidance (start point; tune with the Spark UI):

* `spark.sql.shuffle.partitions` / `legs[].partitions` ≈ (largest side in MB) / 128, rounded to a multiple of total cores. For example, 200 M rows × 300 B ≈ 60 GB gives ~480 partitions.
* Executor memory 8 to 16 GB with 4 to 5 cores per executor. Set `spark.cores.max` per recon so concurrent runs share the cluster.
* Put `SPARK_LOCAL_DIRS` on fast local disks (shuffle and DISK persistence).
* Use `MEMORY_AND_DISK` for large datasets and `MEMORY_ONLY` for small reference data. Set `persist: null` for datasets used only once.
* For extremely skewed keys (e.g. a default RRN), add `left_filter`/`right_filter`, or rely on the AQE skew join.

## 7. Security

* API keys (constant-time comparison); put TLS and SSO at the ingress or nginx.
* Secrets are never stored in configs. Configs reference `{{ secret('NAME') }}`, which resolves from env or from mounted secret files (Kubernetes Secret, Vault agent, Docker secrets). Previews and logs mask password-like keys.
* Templates run in a **sandboxed** Jinja environment.
* Containers run as non-root UID 10001.
* What is sent to the AI gateway: run metrics, config structure and FRD text. **No record-level data** is sent (see [AI.md §5](AI.md#5-data-handling)).
* Audit trail: every config version (who and when), every run (`triggered_by`), every draft review (`reviewed_by`), plus stage-level events.

## 8. Extensibility

* **Custom source**: `connector: custom`, `plugin: "pkg.module:fn"` with `fn(spark, config, context) -> DataFrame`.
* **Custom sink**: `connector: custom`, `plugin: "pkg.module:fn"` with `fn(spark, df, config)`.
* **Any Spark datasource**: `spark_format` plus the right package (`RECONIX_SPARK_PACKAGES`).
* **Scheduling**: built-in cron schedules (`/api/v1/recons/{id}/schedules`). External schedulers (Airflow, Control-M, Kubernetes CronJob) can also call `POST /api/v1/recons/{id}/runs` or `POST /api/v1/schedules/{sid}/trigger`.

### Scheduler design
```
every worker, every RECONIX_SCHEDULER_TICK_SECONDS:
  due = schedules WHERE enabled AND next_run_at <= now
  for each: slot = next_run_at
            (catchup=false) advance slot to the latest missed slot <= now
            UPDATE schedules SET next_run_at = next_after(slot) WHERE id = ? AND next_run_at = slot   -- claim
            rowcount = 1 -> this worker fires: overlap/disabled checks -> create run (QUEUED) -> SCHEDULE_FIRED
```
Times are computed with croniter in the schedule's IANA zone (DST-correct) and stored in UTC. `skip_dates` are evaluated in the local zone. Because state lives in the DB, a restart or failover loses no schedule. With `catchup=false`, missed slots collapse into one run.
