# Reconix REST API

* Base URL: `https://<host>`. Interactive docs are at **`/docs`** (Swagger UI) and `/redoc`. The machine-readable spec is at `/openapi.json` (a copy is in `docs/openapi.json`).
* **Auth:** send `X-API-Key: <key>` (keys come from `RECONIX_API_KEYS`, comma separated). If the variable is empty, auth is off, which is for dev only. The optional `X-User: <name>` header is recorded as `triggered_by`, `created_by` or `reviewed_by`. For SSO, put the API behind an OIDC-aware ingress or gateway and forward the user in `X-User`.
* **Content types:** recon definitions can be sent as YAML (`text/yaml`) or JSON. Everything else is JSON, except draft upload, which is multipart.
* **Errors:** `400` bad body, `401` auth, `404` not found, `409` invalid state (e.g. resuming a running run), `422` validation (with details), `502` AI gateway failure.

```json
{"detail": {"message": "invalid recon configuration",
            "errors": [{"loc": "legs.0.direction", "msg": "Input should be 'forward', 'backward' or 'both'"}]}}
```

---

## 1. Recon definitions

### `GET /api/v1/recons/schema`
Returns the JSON schema of a recon definition, for UI form builders.

### `POST /api/v1/recons/validate`
Validates a config and returns the stage order and a **render preview** (resolved parameters and variables, rendered queries, paths and sinks, with secrets masked).
```bash
curl -H "X-API-Key: $K" -H 'Content-Type: text/yaml' --data-binary @card_settlement.yaml \
     https://reconix/api/v1/recons/validate
```
```json
{"valid": true, "recon_id": "card_settlement_daily",
 "stage_order": ["switch_raw","switch_approved","cbs","scheme","switch_vs_cbs","unposted_vs_scheme"],
 "preview": {"parameters": {"run_date": "2026-11-05", "...": "..."},
             "variables": {"business_date": "2026-11-05", "file_tag": "20261105", "batch_ref": "STL_261105_CARD_SETTLEMENT_DAILY"},
             "datasets": {"switch_approved": {"connector": "tempview", "query": "SELECT s.*, 'STL_261105_...' ..."}},
             "sinks": {"switch_vs_cbs.exceptions": {"path": "/tmp/reconix-out/exceptions/card_settlement_daily/switch_vs_cbs/business_date=20261105/run_id=preview"}}}}
```

### `POST /api/v1/recons?comment=...`
Creates a recon. If `recon_id` already exists, it creates the **next version** instead. The body is the config (YAML or JSON), or `{"config": <object or YAML string>}`. Returns `201`:
```json
{"recon_id": "card_settlement_daily", "name": "Card Settlement Daily Recon", "active": true,
 "current_version": 1, "tags": ["cards"], "created_at": "2026-11-06T20:10:00Z", "...": "..."}
```

### `GET /api/v1/recons?active_only=false&tag=cards`
Lists recons.

### `GET /api/v1/recons/{recon_id}?version=&fmt=json|yaml`
Returns the recon metadata plus the config for that version (default: current).

### `PUT /api/v1/recons/{recon_id}?comment=...`
Saves a new version of an existing recon. `recon_id` is taken from the path.

### `GET /api/v1/recons/{recon_id}/versions`
Version history: `version, comment, created_by, source (manual|api|ai_draft), created_at, config_yaml`.

### `POST /api/v1/recons/{recon_id}/enable` and `/disable`
A disabled recon cannot be triggered (`409`).

### `POST /api/v1/recons/{recon_id}/preview`
The body holds runtime params, e.g. `{"run_date": "2026-11-05"}`. Returns the same preview as validate, for the stored config.

### `GET /api/v1/recons/{recon_id}/alerts?unacked_only=false&limit=100`

---

## 2. Runs

### `POST /api/v1/recons/{recon_id}/runs` → `202`
```json
{"params": {"run_date": "2026-11-05", "region": "NG"}, "version": null}
```
```json
{"run_id": "card_settlement_daily-20261106201251-123e7090", "recon_id": "card_settlement_daily",
 "version": 1, "status": "QUEUED", "attempt": 1, "params": {"run_date": "2026-11-05"}, "triggered_by": "ops-user"}
```
The run is picked up by a worker. Its status moves `QUEUED → RUNNING → COMPLETED | FAILED | CANCELLED`, plus `CANCEL_REQUESTED` while a cancel is pending.

### `GET /api/v1/runs?recon_id=&status=&limit=50&offset=0`

### `GET /api/v1/runs/{run_id}`
Returns the run and its stages:
```json
{"run_id": "...", "status": "RUNNING", "attempt": 1, "current_stage": "leg:switch_vs_cbs",
 "business_date": "2026-11-05", "spark_app_id": "app-20261106201253-0042", "heartbeat_at": "...",
 "context": {"business_date": {"$date": "2026-11-05"}, "file_tag": "20261105"},
 "stages": [
   {"name": "dataset:switch_raw", "kind": "dataset", "seq": 0, "status": "COMPLETED", "duration_seconds": 4.5,
    "metrics": {"rows": 1000, "columns": 12, "partitions": 2, "checkpoint_path": "/data/reconix/checkpoints/..."}},
   {"name": "leg:switch_vs_cbs", "kind": "leg", "status": "RUNNING"},
   {"name": "sink:switch_vs_cbs", "kind": "sink", "status": "PENDING"},
   {"name": "metrics", "kind": "metrics", "status": "PENDING"},
   {"name": "notify", "kind": "notify", "status": "PENDING"}]}
```

### `GET /api/v1/runs/{run_id}/stages`

### `GET /api/v1/runs/{run_id}/metrics`
Returns the run summary once the run has ended:
```json
{"recon_id": "card_settlement_daily", "run_id": "...", "status": "COMPLETED", "attempt": 2,
 "business_date": "2026-11-05", "duration_seconds": 57.4,
 "datasets": {"switch_raw": {"rows": 1000, "duration_seconds": 4.6}, "cbs": {"rows": 936, "duration_seconds": 2.6}},
 "legs": {"switch_vs_cbs": {
     "direction": "both", "left_count": 964, "right_count": 936, "matched": 904, "mismatched": 8,
     "forward_unmatched": 52, "backward_unmatched": 20, "duplicates_left": 0, "duplicates_right": 4,
     "exceptions": 84, "match_rate_forward": 0.937759, "match_rate_backward": 0.965812, "exception_rate": 0.087137,
     "matched_by_rule": {"primary": {"MATCHED": 904, "MISMATCHED": 8}},
     "amounts": {"MATCHED": {"left": 1123456.78, "right": 1123456.79}},
     "top_mismatch_fields": {"amount": 5, "status": 3}}},
 "totals": {"matched": 934, "mismatched": 8, "forward_unmatched": 74, "backward_unmatched": 20, "exceptions": 106},
 "stages": [{"name": "dataset:switch_raw", "status": "COMPLETED", "duration_seconds": 4.6}], "alerts": 2}
```

### `GET /api/v1/runs/{run_id}/alerts`

### `GET /api/v1/runs/{run_id}/events?after_id=0`
Run events stored in the DB (the same envelope as Kafka, plus `id` for paging).

### `GET /api/v1/runs/{run_id}/events/stream`
A **Server-Sent Events** stream, for UIs that do not consume Kafka directly. It ends with `event: END`.
```
event: STAGE_COMPLETED
data: {"id": 31, "event_type": "STAGE_COMPLETED", "stage": "leg:switch_vs_cbs", "payload": {...}}
```

### `POST /api/v1/runs/{run_id}/resume` → `202`
```json
{"from_stage": null}
```
Allowed for `FAILED`, `CANCELLED` and `COMPLETED` runs. The run keeps its `run_id`, `attempt` is incremented, and completed stages are restored or skipped. `from_stage` (e.g. `"leg:switch_vs_cbs"`) resets that stage and all later stages to `PENDING`. Use it to re-run part of a completed run, for example after a sink fix.

### `POST /api/v1/runs/{run_id}/cancel` → `202`
A `QUEUED` run becomes `CANCELLED` immediately. A `RUNNING` run becomes `CANCEL_REQUESTED`: the executor cancels its Spark jobs at the next heartbeat and the worker escalates to SIGTERM/SIGKILL after 60 s / 180 s. A cancelled run can be resumed.

### `POST /api/v1/alerts/{alert_id}/ack`

---

## 3. Schedules

Schedules belong to a **configured** recon (`404` if the recon does not exist). The scheduler runs inside every worker (`RECONIX_SCHEDULER_ENABLED`, tick `RECONIX_SCHEDULER_TICK_SECONDS`). Each fire is claimed atomically in the DB, so it happens exactly once however many workers run.

### `POST /api/v1/recons/{recon_id}/schedules` → `201`
```json
{"cron": "30 6 * * 1-5",
 "timezone": "Africa/Lagos",
 "name": "Weekday 06:30 card settlement",
 "params": {"region": "NG"},
 "version": null,
 "enabled": true,
 "overlap": "skip",
 "catchup": false,
 "skip_dates": ["2026-12-25", "2026-12-26", "2027-01-01"],
 "start_at": null, "end_at": null}
```

| Field | Description |
|---|---|
| `cron` | 5 fields: minute hour day-of-month month day-of-week. Examples: `0 6 * * *` daily 06:00, `30 6 * * 1-5` weekdays, `0 */2 * * *` every 2 h, `0 7 1 * *` monthly, `0 5 * * 1#1` first Monday |
| `timezone` | IANA zone (DST-aware). Default `RECONIX_SCHEDULER_DEFAULT_TIMEZONE` (Africa/Lagos) |
| `params` | Runtime params for every fired run (merged over the recon `parameters`) |
| `version` | Pin a config version; `null` uses the current version at fire time |
| `overlap` | `skip` (default): do not queue while a run of this recon is QUEUED/RUNNING. `queue`: always queue |
| `catchup` | `false` (default): after downtime, fire once for the latest missed slot. `true`: fire every missed slot |
| `skip_dates` | Holidays (YYYY-MM-DD in the schedule time zone) |
| `start_at` / `end_at` | UTC window. No fires outside it |

Response (plus every field above):
```json
{"schedule_id": "sch_b939d626e5654a6fa745", "recon_id": "card_settlement_daily",
 "next_run_at": "2026-11-09T05:30:00Z", "next_run_local": "2026-11-09T06:30:00+01:00",
 "last_fired_at": null, "last_run_id": null, "last_outcome": null, "fire_count": 0, "created_by": "ops-user"}
```
`last_outcome` is `QUEUED`, `SKIPPED: previous run … still active`, `SKIPPED: recon disabled` or `ERROR: …`.

| Endpoint | Purpose |
|---|---|
| `GET /api/v1/recons/{recon_id}/schedules` | Schedules of one recon |
| `GET /api/v1/schedules?recon_id=&enabled=` | All schedules |
| `GET /api/v1/schedules/{sid}` | One schedule (with `next_run_local`) |
| `PUT /api/v1/schedules/{sid}` | Partial update of any field above; `next_run_at` is recomputed |
| `POST /api/v1/schedules/{sid}/enable` / `disable` | Resume / pause |
| `DELETE /api/v1/schedules/{sid}` | `204` |
| `GET /api/v1/schedules/{sid}/next?n=10` | Upcoming fire times `[{"utc": …, "local": …}]`, honouring `skip_dates` |
| `POST /api/v1/schedules/{sid}/trigger` | Run now with the schedule's params (`202`, returns the run); the next fire time is unchanged |
| `POST /api/v1/tools/cron/validate?cron=0 6 * * 1-5&timezone=Africa/Lagos&n=5` | Validate a cron expression and preview it |

Scheduled runs get `triggered_by: "schedule:<sid>"` and the params `scheduled_at` (ISO fire time in the schedule zone) and `schedule_id`. Both are also available to templates as `{{ scheduled_at }}` / `{{ schedule_id }}`. Events: `SCHEDULE_FIRED` (with `run_id`) and `SCHEDULE_SKIPPED` (with `reason`).

---

## 3b. Connections and discovery (drives the console dropdowns)

| Endpoint | Purpose |
|---|---|
| `GET /api/v1/connectors/catalog` | Every connection type with its form fields (`name`, `label`, `type` text/password/number/bool/select/textarea, `required`, `secret`, `default`, `show_if`), supported discovery actions, dataset/sink connector lists and file formats |
| `GET /api/v1/connections?type=` | Saved connections (secrets shown as `••••••••`, `secrets_set` lists which are stored, `last_test_ok/at/message`) |
| `POST /api/v1/connections` | `{"name": "cbs_sqlserver", "type": "sqlserver", "values": {...}, "description": "..."}` → `201` |
| `GET / PUT / DELETE /api/v1/connections/{name}` | Read / update (empty or masked secrets keep the stored value; `null` clears) / delete |
| `POST /api/v1/connections/test` | Test **unsaved** details: `{"type": "storagegrid", "values": {...}, "name": "<optional, reuse stored secrets>"}` → `{"ok": true, "message": "Connected; bucket 'settlement' has 2 folders…", "elapsed_ms": 118}` |
| `POST /api/v1/connections/{name}/test` | Test a saved connection (result stored on it) |
| `POST /api/v1/connections/{name}/discover` | `{"action": ..., "ref": {...}, "limit": 20}` (see below) |
| `POST /api/v1/connections/discover` | Same, with `"connection"` = name or inline spec |
| `POST /api/v1/discovery/dataset-columns` | `{"config": <draft recon>, "dataset": "cbs", "params": {}}` → columns of that dataset after rendering variables, incl. derived/renamed columns |
| `POST /api/v1/discovery/context` | `{"config": <draft>}` → resolved parameters and variables (wizard preview) |
| `GET /api/v1/alerts?recon_id=&unacked_only=&limit=` | All alerts |
| `GET /api/v1/ui/config` | Branding and auth info for the console (no auth) |

Discovery actions:

| Action | SQL connections | Object storage | Kafka / MongoDB |
|---|---|---|---|
| `databases` | `{}` → databases | – | MongoDB databases |
| `schemas` | `{"database"?}` → schemas (system schemas hidden) | – | – |
| `tables` | `{"database"?, "schema"}` → tables and views | – | MongoDB `{"database"}` → collections |
| `buckets` | – | `{}` → buckets / containers | – |
| `list` | – | `{"bucket"?, "path"}` → folders and files with size/modified | – |
| `topics` | – | – | Kafka topics |
| `columns` | `{"schema","table"}` or `{"query"}` → name + type | `{"bucket"?, "path", "format"?, "options"?}`: file, folder (first data file) or glob; CSV header + type inference, JSON keys, Parquet/ORC schema from footer only, Delta log | Kafka sample message keys; MongoDB sampled fields |
| `preview` | First N rows | First N rows | MongoDB first N docs |

```bash
curl -s -H "X-API-Key: $K" -H 'Content-Type: application/json' localhost:8080/api/v1/connections/settlement_sg/discover \
  -d '{"action":"columns","ref":{"path":"scheme/*/*/*/scheme_*.json","format":"json"}}'
{"ok": true, "action": "columns", "resolved_file": "scheme/2026/11/05/scheme_20261105.json", "format": "json",
 "columns": [{"name": "retrieval_ref", "type": "str"}, {"name": "settle_amount", "type": "float"}, ...], "elapsed_ms": 41}
```
Discovery errors return `422` with a readable message. A failed **test** returns `200` with `"ok": false`.

---

## 4. AI

### `GET /api/v1/ai/models`
```json
{"available": ["deepseek-4.1", "kimi-2.6", "..."], "configured": ["deepseek-4.1", "kimi-2.6"]}
```

### `POST /api/v1/ai/runs/{run_id}/report?model=kimi-2.6`
Generates a Markdown run report and stores it. Reports are also generated automatically at the end of each run when `RECONIX_AI_AUTO_RUN_REPORT=true`.
```json
{"id": 12, "recon_id": "card_settlement_daily", "run_id": "...", "kind": "RUN_REPORT", "model": "deepseek-4.1",
 "content": "## Outcome\nThe run completed ... 93.78% forward match rate ...\n## Recommended actions\n1. ..."}
```

### `GET /api/v1/ai/runs/{run_id}/report`
Returns the latest stored report.

### `GET /api/v1/ai/recons/{recon_id}/insights?days=30&narrative=true&model=`
```json
{"stats": {"total_runs": 30, "status_counts": {"COMPLETED": 29, "FAILED": 1}, "failure_rate": 0.0333,
           "avg_duration_seconds": 412.5, "p95_duration_seconds": 640.0,
           "legs": {"switch_vs_cbs": {"runs": 29, "avg_match_rate": 0.9951, "latest_match_rate": 0.9377,
                    "match_rate_trend": -0.0041, "avg_exceptions": 61.2, "max_exceptions": 512,
                    "recurring_mismatch_fields": {"amount": 140, "status": 31},
                    "anomalies": [{"business_date": "2026-11-05", "exceptions": 512, "z": 9.7}],
                    "series": [{"business_date": "2026-10-07", "match_rate": 0.996, "exceptions": 48}]}},
           "alerts_by_rule": {"min_match_rate": 3}, "unacknowledged_alerts": 2, "recent_alerts": []},
 "narrative": "## Health summary\n...", "model": "deepseek-4.1"}
```
Use `narrative=false` to get the statistics only, with no gateway call.

### `POST /api/v1/ai/drafts` (multipart) → `201`
| Form field | Description |
|---|---|
| `file` | FRD/PRD/spec: `.pdf`, `.docx` (tables included), `.md`, `.txt`, `.xlsx` (needs openpyxl). Max 25 MB |
| `model` | Optional model override |
| `hint` | Optional guidance for the generator, e.g. "exceptions go to RECON.EXC; Oracle sources" |
| `recon_id` | Force an id (e.g. to draft a new version of an existing recon) |

```bash
curl -H "X-API-Key: $K" -H "X-User: analyst1" -F file=@sample_frd.md -F hint="use Oracle for S1 and S2" \
     https://reconix/api/v1/ai/drafts
```
```json
{"draft_id": "drf_3f2c...", "status": "PENDING_REVIEW", "recon_id": "pos_acquiring_daily", "model": "deepseek-4.1",
 "config_yaml": "recon_id: pos_acquiring_daily\nname: POS Acquiring Daily Reconciliation\n...",
 "assumptions": ["Switch amount converted from kobo with amount/100", "..."],
 "open_questions": ["Provide JDBC URL / credentials secret names for Postilion and Finacle", "..."],
 "field_sources": [{"field": "legs[0].keys", "source": "§3 Rule 1: RRN = REF_NUM"}],
 "validation_errors": [], "confidence": 0.78}
```
`status` is `FAILED` (with `validation_errors`) only if no valid config could be produced after the automatic repair attempts. The YAML is still returned for manual fixing.

### `GET /api/v1/ai/drafts?status=PENDING_REVIEW` and `GET /api/v1/ai/drafts/{draft_id}?include_source=false`

### `PUT /api/v1/ai/drafts/{draft_id}`
```json
{"config_yaml": "<edited yaml>"}
```
Re-validates the edited YAML and returns the draft with any `validation_errors`.

### `POST /api/v1/ai/drafts/{draft_id}/approve` → `201`
```json
{"comment": "checked with recon lead"}
```
Creates the recon, or a new version of it (`source: ai_draft`). Returns `422` if the YAML is still invalid.

### `POST /api/v1/ai/drafts/{draft_id}/reject`
```json
{"comment": "wrong sources"}
```

---

## 5. Tools

### `POST /api/v1/tools/render`
Formats any template, for query, date and concatenation testing:
```json
{"template": "SELECT * FROM t WHERE d = '{{ biz | date_format(\"yyyy-MM-dd\") }}' AND c IN {{ ch | sql_in }}",
 "variables": {"biz": {"value": "05/11/2026", "type": "date", "input_format": "dd/MM/yyyy"}, "ch": "POS,ATM"},
 "context": {}}
```
```json
{"result": "SELECT * FROM t WHERE d = '2026-11-05' AND c IN ('POS', 'ATM')", "variables": {"biz": "2026-11-05", "ch": "POS,ATM"}}
```

### `GET /api/v1/tools/ssh-check?hosts=&user=`
Checks SSH launch mode: connectivity to each Spark master/edge host, and the remote reconix/pyspark/python versions compared with the local ones.
```json
{"results": [{"host": "sparkops@spark-master-1:22", "reachable": true, "ok": true,
              "remote": {"reconix": "1.0.0", "pyspark": "3.5.3", "python": "3.11.9"}, "warnings": []},
             {"host": "sparkops@spark-master-2:22", "reachable": false, "ok": false, "error": "Connection timed out"}]}
```

### `POST /api/v1/tools/preview`
```json
{"config": "<yaml>", "params": {"run_date": "2026-11-05"}}
```
Returns a render preview of an unsaved config.

---

## 6. Operations

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness check (no dependencies) |
| `GET /ready` | Readiness check (DB reachable) |
| `GET /metrics` | Prometheus metrics, e.g. `reconix_runs{status=...}` |

## 7. Kafka event contract (UI)

* Topic: `RECONIX_KAFKA_TOPIC` (default `reconix.run.events`).
* Key: `run_id`, so the events of a run arrive in order within one partition.
* Value: JSON.

```json
{"event_id": "9b1f...", "event_type": "STAGE_COMPLETED", "ts": "2026-11-06T20:13:05.101+00:00",
 "recon_id": "card_settlement_daily", "run_id": "card_settlement_daily-2026...", "attempt": 1,
 "stage": "leg:switch_vs_cbs", "status": "COMPLETED", "payload": {"duration_seconds": 12.4, "metrics": {"...": "..."}}}
```

| event_type | When | payload |
|---|---|---|
| `RUN_QUEUED` | Trigger / resume accepted | `params`, `triggered_by`, `resume`, `from_stage` |
| `RUN_STARTED` / `RUN_RESUMED` | Executor started | `stages[]` (full plan), `business_date` |
| `STAGE_STARTED` | Stage begins | `kind` |
| `STAGE_COMPLETED` | Stage done | `duration_seconds`, `metrics` |
| `STAGE_SKIPPED` | Resume: restored from checkpoint (`status: RESTORED`) or already done (`SKIPPED`) | `checkpoint` / `reason` |
| `STAGE_FAILED` | Stage error | `error` |
| `LEG_METRICS` | After each leg | Full leg metrics |
| `ALERT_RAISED` | Each alert | `alert` |
| `AI_REPORT_READY`, `NOTIFICATION_SENT` | | `recipients` |
| `SCHEDULE_FIRED` / `SCHEDULE_SKIPPED` | Scheduler | `schedule_id`, `slot`, `reason` |
| `RUN_COMPLETED` | Success | `summary` |
| `RUN_FAILED` / `RUN_CANCELLED` | Failure | `error`, `failed_stage`, `resumable: true` |

A UI can draw the run flow from `RUN_STARTED.payload.stages` and colour each node from the `STAGE_*` events.

## Licence and editions

### `GET /api/v1/license`
The installed edition (`evaluation`, `essentials`, `professional`, `enterprise`), its status (`evaluation`, `active`, `grace`, `expired`, `invalid`), customer, licence id, expiry, each limit with current usage, and each feature with whether it is included:
```json
{"edition": "essentials", "name": "Essentials", "status": "active", "customer": "Lagoon Bank Plc", "expires_at": "2027-11-30",
 "limits": {"active_recons": {"label": "active reconciliations", "limit": 10, "used": 3}, "...": {}},
 "features": {"ai_reports": {"label": "AI run reports", "included": false}, "...": {}}, "read_only": false}
```
`GET /api/v1/ui/config` also carries `edition` (`id`, `name`, `status`, `message`) for the console.

**Edition errors.** A request outside the installed edition answers `403`:
```json
{"detail": "Essentials allows 10 active reconciliations; this would make 11. ...", "code": "edition_limit",
 "feature": "active_recons", "edition": "essentials", "edition_name": "Essentials"}
```
`code` is one of `edition_limit`, `connector_not_in_edition`, `feature_not_in_edition`, `licence_expired`. See [EDITIONS.md](EDITIONS.md).

## Uploads, statements and fuzzy matching

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/uploads/options` | Destinations: the Reconix server (with its size limit), saved file stores and databases |
| POST | `/api/v1/uploads` | Multipart: `file`, `destination` (`server`, `connection`, `database`), `connection`, `bucket`, `folder`, `table`, `mode` (`create`, `replace`, `append`), `kind` (`data`, `statement`), `dataset_name`, `sheet`, `statement` (JSON reading options and filters). Returns `stored`, a ready `dataset` definition and a `preview`. `413` above the size limit, `409` when the table exists in `create` mode |
| POST | `/api/v1/statements/preview` | Multipart `file` + `statement` options: parsed transactions after the filters, ranked by the fuzzy search; nothing is stored |
| POST | `/api/v1/statements/preview-stored` | `{connection?, bucket?, path, statement}`: the same for a stored statement (server upload folder or a file-store connection) |
| POST | `/api/v1/fuzzy/score` | `{a, b}`: similarity of two texts by each fuzzy method |

Run summaries of legs with additional sources carry `consolidated.<leg>`: `anchor_records`, `all_matched`, `partial`, `mismatched`, `unmatched`, `duplicates`, `all_matched_rate` and per-source status counts. See [SOURCES_AND_STATEMENTS.md](SOURCES_AND_STATEMENTS.md).
