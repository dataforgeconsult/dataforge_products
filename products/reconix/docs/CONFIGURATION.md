# Reconix Configuration Reference

A recon definition is one YAML or JSON document. It is validated by `reconix validate`, `POST /api/v1/recons/validate` and on every save. The machine-readable JSON schema is served at `GET /api/v1/recons/schema`. Unknown fields are rejected, so typos fail loudly.

```
recon_id, name, description, owner, tags, version_comment
parameters        runtime inputs with defaults (§2)
variables         derived, formatted values (§2)
datasets[]        sources and temp views (§3)
legs[]            reconciliations (§5), each with output (§6)
pipeline          optional explicit stage order (§4)
default_output    output used by legs that do not define one (§6)
metrics_sink      per-leg metrics row per run (§7)
notifications     email (§8)
alerts            thresholds and anomaly detection (§9)
resume            checkpoint behaviour (§10)
spark_conf        Spark settings for this recon's runs (§11)
```

---

## 1. Top level

| Field | Type | Req. | Description |
|---|---|---|---|
| `recon_id` | string `[A-Za-z0-9_-]` | ✔ | Stable id. Saving the same id creates a new **version** |
| `name` | string | ✔ | Display name |
| `description`, `owner`, `tags`, `version_comment` | | | Metadata. `tags` can be used to filter the recon list |

---

## 2. Parameters, variables and templating

**Every string** in the config (queries, paths, options, filters, sink tables, email subject …) is a template rendered at run time.

### 2.1 Render context

| Name | Value |
|---|---|
| `recon_id`, `recon_name`, `run_id`, `version`, `attempt` | Run identity |
| `run_ts` | UTC datetime of the first attempt |
| `scheduled_at`, `schedule_id` | For scheduled runs: fire time (tz-aware, schedule zone) and schedule id; otherwise `None`. Example: `run_date: "{{ (scheduled_at or today()) \| date_add(-1) }}"` |
| `business_date` | Defaults to the `run_date` parameter if you don't define it |
| all `parameters` | Config defaults overridden by runtime `params` (API body / `-p k=v`) |
| all `variables` | Resolved in order. A variable may reference any parameter or other variable, and forward references are allowed |
| `leg`, `category` | Inside leg outputs (sink paths, tables) |
| `this` | Inside dataset `transforms` (the current intermediate view) |

Parameter and variable values are **frozen at the first attempt** and reused on resume.

### 2.2 Variables

```yaml
variables:
  business_date: { value: "{{ run_date }}", type: date }                # typed: date
  file_tag: "{{ business_date | date_format('yyyyMMdd') }}"           # plain template
  stmt_date: { value: "{{ run_date }}", type: date, format: "dd/MM/yyyy" }   # formatted output string
  legacy: { value: "05112026", type: date, input_format: "ddMMyyyy" } # parse custom input
  ref: "{{ concat('STL', '_', file_tag, '_', region | upper) }}"      # concatenation
  limit: { value: "5000", type: int }
  channels: { value: "POS,ATM", type: list }
```

`type`: `string | date | datetime | int | float | bool | list`. `format` sets the output format and `input_format` parses the input. Both accept **Java/Spark patterns** (`yyyy-MM-dd HH:mm:ss`, `dd-MMM-yy`, quoted literals `'T'`) or `strftime` (`%Y%m%d`).

### 2.3 Filters and functions

| Filter / function | Example | Result |
|---|---|---|
| `date_format(fmt[, input_format])` | `{{ d \| date_format('dd-MMM-yyyy') \| upper }}` | `05-NOV-2026` |
| `date_add(days, hours=0, minutes=0)` | `{{ d \| date_add(-1) }}` | `2026-11-04` |
| `add_months(n)` | `{{ d \| add_months(-1) \| date_format('yyyyMM') }}` | `202610` |
| `month_start` / `month_end` / `week_start` | `{{ month_end(d) }}` | `2026-11-30` |
| `to_date(fmt)` / `to_datetime(fmt)` | `{{ '05/11/2026' \| to_date('dd/MM/yyyy') }}` | date |
| `concat(*parts, sep='')` | `{{ concat(a, '-', b) }}` / `{{ [a,b] \| concat(sep='|') }}` | `A-B` |
| `sql_quote` | `{{ name \| sql_quote }}` | `'O''Brien'` |
| `sql_in` | `{{ ['POS','ATM'] \| sql_in }}` or `{{ 'POS,ATM' \| sql_in }}` | `('POS', 'ATM')` |
| `lpad(width, char='0')` / `rpad` | `{{ 42 \| lpad(6) }}` | `000042` |
| `substr(start, len)`, `regex_replace(p, r)`, `split(sep)`, `number_format(dec)` | | |
| built-ins `upper`, `lower`, `replace`, `trim`, `default`, `join`, `int`, `round` … | standard Jinja | |
| `today()`, `yesterday()`, `now()`, `uuid()` | `{{ yesterday() }}` | |
| `env(NAME[, default])` | `{{ env('REGION', 'NG') }}` | environment variable |
| `secret(NAME[, default])` | `{{ secret('CORE_DB_PASSWORD') }}` | from env, `/var/run/secrets/reconix/NAME` or `/run/secrets/NAME` |

The engine is **sandboxed** (no attribute escapes) and uses **strict undefined**: a misspelt variable fails validation or the run, instead of rendering an empty string. Option keys that contain `password|secret|token|key` are masked in previews and logs.

Preview the rendering without reading data: `reconix render cfg.yaml -p run_date=2026-11-05` or `POST /api/v1/recons/{id}/preview`.

---

## 2b. Saved connections

Most datasets and sinks point to a **saved connection** by name. A connection is created in the console (**Connections**) or with `POST /api/v1/connections`, and its credentials are encrypted at rest. The recon only says *which* connection plus *what* to read:

```yaml
datasets:
  - { name: switch, connector: jdbc, connection: switch_oracle, table: POSTILION.TRAN_LOG }             # table picked from dropdowns
  - { name: cbs, connector: jdbc, connection: cbs_sqlserver, database: CBS, query: "SELECT ... WHERE ..." }
  - { name: scheme, connector: storagegrid, connection: settlement_sg, bucket: settlement,
      path: "scheme/{{ business_date | date_format('yyyy/MM/dd') }}/scheme_*.csv", format: csv }
  - { name: archive, connector: azure, connection: adls_archive, bucket: recon-archive, path: "cbs/dt={{ business_date }}/", format: parquet }
  - { name: lake, connector: gcs, connection: gcs_lake, path: "switch/switch_{{ file_tag }}.parquet", format: parquet }
  - { name: events, connector: kafka, connection: kafka_prod, topic: pg.settlements, schema: "ref STRING, amount DECIMAL(18,2)" }
  - { name: merchants, connector: mongodb, connection: mongo_ref, database: merchants, table: profiles }
```

| Connection type | Fields (form boxes) | Dataset connector | Spark binding |
|---|---|---|---|
| `postgres`, `mysql`, `sqlserver`, `oracle`, `db2`, `sqlite`, `jdbc` | host, port, database / service name, user, password, SSL options, extra properties (`jdbc`: URL + driver) | `jdbc` (+ `database` override) | JDBC url, driver, user, password |
| `s3` | region, access key / IAM role, secret, session token, default bucket | `s3` | `fs.s3a.bucket.<b>.*` |
| `storagegrid` | **S3 endpoint**, region, access key, secret, default bucket, path-style, TLS verification, CA bundle | `storagegrid` | `fs.s3a.bucket.<b>.endpoint/…` (several endpoints can be used in one run) |
| `minio` | endpoint, keys, bucket, path-style | `minio` | as above |
| `azure` | storage account, auth (account key, SAS, service principal, connection string), container, protocol (abfss/wasbs), endpoint override | `azure` | `fs.azure.account.*` |
| `gcs` | project, service-account JSON (or workload identity), bucket, endpoint override | `gcs` | `fs.gs.*` |
| `hdfs` | NameNode RPC URI, WebHDFS URL (for browsing), user | `hdfs` | `hdfs://` URI |
| `local` | base directory (NFS mount, same path on all nodes) | `file` | `file://` URI |
| `kafka` | bootstrap servers, security protocol, SASL mechanism, user, password, CA file | `kafka` | `kafka.*` options incl. JAAS |
| `mongodb` | connection URI, default database | `mongodb` | Mongo Spark connector |
| `http` | base URL, auth (bearer, basic, header), TLS verification | `http` | driver-side fetch |

Sinks accept `connection`, `bucket` and `database` in the same way, e.g. `{ connector: storagegrid, connection: settlement_sg, path: "exceptions/{{ leg }}/run_id={{ run_id }}", format: parquet }`.

## 3. Datasets (sources)

Each dataset is a **stage** that reads, formats, transforms, partitions, persists and registers a **temp view** named `tempview` (default `name`; the `name` is always registered too).

| Field | Description |
|---|---|
| `name` | Identifier `[A-Za-z_][A-Za-z0-9_]*` |
| `connector` | `jdbc` · `file` · `table` · `tempview` (alias `sql`) · `kafka` · `spark_format` · `http` · `custom` |
| `options` | Connector options (any Spark reader option) |
| `query` | SQL (jdbc: pushed down to the database; table/tempview: Spark SQL) |
| `table`, `path` (string or list), `format`, `schema` (DDL) | Location |
| `partitioning` | JDBC parallel read (§3.1) |
| `column_formats[]` | Column formatting (§3.2) |
| `derived_columns` | `name: <Spark SQL expr>`, e.g. `ref: "concat_ws('-', terminal_id, stan)"` |
| `filter` | Spark SQL predicate |
| `select` | List of Spark SQL select expressions |
| `transforms[]` | Sequential SQL, where `{{ this }}` is the current view: `SELECT ... FROM {{ this }} WHERE ...` |
| `repartition` | `{num, columns, coalesce}`. Repartition by the leg key to make joins cheaper |
| `persist` | Storage level (`MEMORY_AND_DISK` default, `MEMORY_ONLY`, `DISK_ONLY`, `MEMORY_AND_DISK_2`, `OFF_HEAP`) or `null` |
| `checkpoint` | Override `resume.checkpoint_datasets` for this dataset |
| `count_rows` | Count rows (also materialises the cache). Default `true` |
| `depends_on` | Names that must be produced earlier (validation only) |

Processing order: **read → column_formats → derived_columns → filter → select → transforms → repartition → persist → view**.

### 3.1 Connector examples

```yaml
# JDBC - Oracle with pushed-down query + parallel read (auto MIN/MAX bounds)
- name: gl
  connector: jdbc
  options: { url: "{{ secret('CORE_DB_URL') }}", driver: oracle.jdbc.OracleDriver,
             user: "{{ secret('CORE_DB_USER') }}", password: "{{ secret('CORE_DB_PASSWORD') }}",
             fetchsize: 20000, sessionInitStatement: "ALTER SESSION SET TIME_ZONE='UTC'" }
  query: "SELECT * FROM gltb WHERE trn_dt = DATE '{{ business_date }}'"
  partitioning: { column: gl_seq, num_partitions: 32 }      # or lower_bound/upper_bound
# JDBC - explicit predicates (one partition each)
  partitioning: { predicates: ["branch BETWEEN 1 AND 100", "branch BETWEEN 101 AND 200"] }

# Files (local / NFS / hdfs:// / s3a:// / abfss:// / gs://)
- { name: stmt, connector: file, format: csv, path: "s3a://landing/stmt_{{ file_tag }}*.csv",
    options: { header: "true", delimiter: "|", encoding: "UTF-8" }, schema: "ref STRING, amt STRING" }
- { name: hist, connector: file, format: parquet, path: ["/data/a/dt={{ d1 }}", "/data/a/dt={{ d2 }}"] }
- { name: lake, connector: file, format: delta, path: "s3a://lake/txn" }   # needs delta-spark package

# Metastore table or SQL
- { name: t, connector: table, table: finance.txn_daily }
- { name: t2, connector: table, query: "SELECT * FROM finance.txn WHERE dt = '{{ d_iso }}'" }

# Temp view from earlier datasets / legs in the SAME run
- { name: enriched, connector: tempview, query: "SELECT a.*, b.region FROM gl a JOIN branches b USING (branch)" }
- { name: leftovers, connector: tempview, query: "SELECT * FROM leg1_forward_unmatched WHERE amount > 0" }

# Kafka (bounded batch)
- name: events
  connector: kafka
  options: { kafka.bootstrap.servers: "k1:9092", subscribe: "pg.settlements",
             startingOffsets: earliest, endingOffsets: latest }
  schema: "txn_ref STRING, amount DECIMAL(18,2), settled_at TIMESTAMP"   # parsed from JSON value

# Any Spark datasource (MongoDB, Cassandra, Elasticsearch, Snowflake, BigQuery, Redshift ...)
- { name: merchants, connector: spark_format, format: mongodb,
    options: { connection.uri: "{{ secret('MONGO_URI') }}", database: m, collection: profiles } }
- { name: sf, connector: spark_format, format: snowflake,
    options: { sfURL: "...", sfUser: "...", sfPassword: "{{ secret('SF_PWD') }}", query: "select ..." } }

# REST (small reference data; fetched on the driver)
- { name: fx, connector: http, options: { url: "https://api.example.com/fx?date={{ d_iso }}",
    headers: { Authorization: "Bearer {{ secret('FX_TOKEN') }}" }, records_path: "data.rates" } }

# Custom python plugin: def read(spark, config, context) -> DataFrame
- { name: sftp, connector: custom, plugin: "my_plugins.sftp:read", options: { host: sftp1 } }
```

### 3.2 Column formatting (`column_formats`)

Steps are applied in this order: `trim → regex_replace → type cast/parse → output_format → upper/lower → lpad → default → rename_to`.

```yaml
column_formats:
  - { column: amount, regex_replace: [",", ""], type: decimal, precision: 18, scale: 2 }   # "1,234.50" -> 1234.50
  - { column: value_date, type: date, input_format: "dd/MM/yyyy" }                          # parse
  - { column: txn_time, type: timestamp, input_format: "yyyyMMddHHmmss" }
  - { column: txn_time, output_format: "yyyy-MM-dd" , rename_to: txn_day }                 # format to string
  - { column: account, trim: true, lpad: 10, pad_char: "0" }
  - { column: status, trim: true, upper: true, default: "UNKNOWN" }
```

`type`: `string | date | timestamp | decimal | int | long | double | boolean`. Patterns are Spark datetime patterns.

---

### 3.3 Bank statements and uploaded files

`connector: bank_statement` reads PDF, Word, CSV, Excel, MT940, camt.053 and OFX statements into transaction rows; `statement:` holds reading options and filters (dates, credit/debit, amount range, include/exclude, fuzzy search). Files uploaded from the console become ordinary sources (`file`, an object-store connector or `jdbc`). See [SOURCES_AND_STATEMENTS.md](SOURCES_AND_STATEMENTS.md).

## 4. Stage order (`pipeline`)

By default all datasets run in the declared order, followed by all legs in the declared order. A dataset that reads a **leg's** output view needs an explicit order:

```yaml
pipeline: [switch, cbs, leg_switch_cbs, leftovers, scheme, leg_leftovers_scheme]
```

Validation checks that every leg's `left` and `right` (and every dataset's `depends_on`) is produced **earlier** in the pipeline.

---

## 5. Legs: matching logic

A leg compares `left` and `right`. Either side can be a dataset name, a temp view, or a view produced by an earlier leg.

| Field | Description |
|---|---|
| `left`, `right` | Dataset / temp view names |
| `direction` | `forward` = left→right (reports left records missing in right), `backward` = right→left, `both` = two-way |
| `keys[]` | **Primary rule**: all key pairs **AND**-ed |
| `join_condition` | Extra SQL predicate **AND**-ed with the primary keys. Use `l.<col>` / `r.<col>` and any operators (`AND OR NOT`, `abs`, `datediff`, `BETWEEN`, `LIKE`, `CASE` …) |
| `match_rules[]` | **Fallback rules (OR)**: `{name, keys[], condition}` tried in order on records still unmatched |
| `compare[]` | Fields compared on matched pairs |
| `compare_logic` | Boolean expression over compare names deciding MATCHED vs MISMATCHED |
| `duplicates` | `flag` (default: duplicates on primary keys are excluded and reported), `first` (keep first by `duplicate_order_by`), `allow` (many-to-many) |
| `left_filter`, `right_filter` | Spark SQL predicates on each side before matching |
| `amount_left`, `amount_right` | Columns summed per status in metrics |
| `partitions` | Co-partition both sides by key into N partitions (one shuffle for dedupe and join) |
| `broadcast` | `left`, `right`, `none`, `auto` (AQE decides) |
| `persist` | Storage level of the leg result |
| `register_views` | Publish `<leg>_*` views (default true) |
| `output` | Sinks and columns (§6) |

### 5.1 Keys

```yaml
keys:
  - { left: rrn, right: ref_no }                                   # trim (default) + string compare
  - { left: acct, right: account_no, cast: bigint }                # numeric key
  - { left: ref, right: ref, case_insensitive: true }
  - { left: stan, right: narration, right_expr: "try_element_at(split(narration, '/'), 3)" }   # derived key
```

`left_expr`/`right_expr` are Spark SQL over that side's **original** column names. Prefer `try_element_at`/`get` over `arr[i]`, because Spark 4 (ANSI mode) raises an error on out-of-range indexes.

### 5.2 Combining columns with logical operators

**AND within a rule.** Every key pair must be equal, **and** `join_condition` / `condition` must be true:

```yaml
keys: [{ left: rrn, right: ref_no }, { left: terminal_id, right: tid }]
join_condition: "abs(l.amount - r.amount) <= 0.5 AND (l.channel = r.channel OR r.channel IS NULL)"
```

**OR across rules (waterfall).** Records that are not matched by the primary rule are tried against each `match_rule` in order:

```yaml
match_rules:
  - name: terminal_stan_amount
    keys: [{ left: terminal_id, right: term }, { left: stan, right: stan }]
    condition: "abs(l.amount - r.amount) <= 1 AND l.txn_date BETWEEN r.value_date - 1 AND r.value_date + 1"
  - name: account_amount_date
    keys: [{ left: account, right: acct }, { left: amount, right: amount, cast: "decimal(18,2)" }]
    condition: "l.txn_date = r.value_date"
```

* In fallback passes a pair is accepted **only when it is unique on both sides**. Ambiguous candidates (one record matching several) are not force-matched; they fall through to the next rule and end up unmatched.
* Each output row carries `match_rule` (`primary` or the rule name). The metrics report `matched_by_rule`.
* Duplicate handling (`duplicates`) applies to the **primary** keys.

**Compare logic.** Each compare field produces true/false. `compare_logic` combines them by name:

```yaml
compare:
  - { name: amount, left: amount, right: amt, type: numeric, tolerance: 0.01 }
  - { name: date,   left: txn_date, right: value_date, type: date }
  - { name: narr,   left: narration, right: narration, case_insensitive: true }
  - { name: status, left: status_norm, right: status }
compare_logic: "amount AND status AND (date OR narr)"
```

* If `compare_logic` is omitted, all fields must agree (AND).
* `mismatch_fields` always lists **every** field that differed, even on MATCHED rows, so an audit can see that a date differed while the narration agreed.
* A compare field's name is `name`, falling back to the `left` column name. Unknown names fail validation.

Compare field options:

| Option | Applies to | Meaning |
|---|---|---|
| `type` | | `string`, `numeric`, `date`, `timestamp`, `boolean` |
| `tolerance` | numeric | Absolute: `abs(l-r) <= tolerance` |
| `tolerance_pct` | numeric | Relative: `abs(l-r) <= abs(l) * pct`. The larger of the two tolerances is used |
| `left_format`, `right_format` | date/timestamp | Parse string values with this pattern |
| `time_tolerance_seconds` | timestamp | Allowed difference |
| `trim`, `case_insensitive` | string | Normalisation |
| `null_equals_null` | all | Both null counts as equal (default true). One null is never equal |

### 5.2b Fuzzy matching and more than two sources

* Compare fields accept `type: fuzzy` with `fuzzy_method` (`token_set`, `levenshtein`, `jaro_winkler`, `partial`) and `fuzzy_threshold` (0..1).
* `fuzzy_score(a, b [, method])` can be used in any condition; fallback rules accept `best_match: true` (and an optional `score` expression) to pair each record with its closest candidate. Rules may omit `keys` when they have a `condition`.
* `additional_sources` compares the leg's left records with further sources; each has `name`, `dataset`, `keys`, optional `match_rules`, `compare`, `compare_logic`, `direction`, `filter`, `anchor_filter`, `amount` and `required`. Outputs gain `consolidated` and `consolidated_exceptions`.

Details and examples: [SOURCES_AND_STATEMENTS.md](SOURCES_AND_STATEMENTS.md).

### 5.3 Statuses

| Status | Meaning | Included when direction is |
|---|---|---|
| `MATCHED` | Keys matched and `compare_logic` true | all |
| `MISMATCHED` | Keys matched, `compare_logic` false | all |
| `FORWARD_UNMATCHED` | In left, not found in right | forward, both |
| `BACKWARD_UNMATCHED` | In right, not found in left | backward, both |
| `DUPLICATE_LEFT` / `DUPLICATE_RIGHT` | Duplicate primary keys (flag/first) | all |

### 5.4 Leg views (for chaining)

With `register_views: true`, a leg publishes:

* `<leg>_forward_unmatched` / `<leg>_backward_unmatched`: unmatched records with their **original** column names, so they can be fed directly into another leg
* `<leg>_matched`, `<leg>_mismatched`, `<leg>_exceptions`, `<leg>_duplicates`: output-shaped rows (`key_*`, `left_*`, `right_*`)
* `<leg>_result`: the raw joined result with `recon_status`

---

## 6. Outputs: choosing exception columns

```yaml
output:
  column_mode: all            # all = every left_/right_ column; compact = keys + compared fields only
  include_meta: true          # prepend recon_id, run_id, leg, business_date, exception_type (+ recon_ts at end)
  include_record_json: false  # add record_json with the full left+right record
  columns:                    # explicit columns, in order: names, aliases or Spark SQL expressions
    - key_rrn
    - match_rule
    - mismatch_fields
    - left_terminal_id
    - left_amount AS switch_amount
    - right_txn_amount AS cbs_amount
    - round(right_txn_amount - left_amount, 2) AS amount_diff
    - "CASE WHEN exception_type = 'FORWARD_UNMATCHED' THEN 'Missing in CBS' ELSE exception_type END AS reason"
  exceptions:          { <sink> }     # all exception types in one place
  forward_unmatched:   { <sink> }     # and/or one sink per category
  backward_unmatched:  { <sink> }
  mismatched:          { <sink> }
  duplicates:          { <sink> }
  matched:             { <sink> }     # optional: write matched pairs too
```

**Columns available to `columns` expressions:**
`recon_id, run_id, leg, business_date, exception_type, key_<left key name>…, match_rule, mismatch_fields (array), left_<every left column>, right_<every right column>, recon_ts` and `record_json` (if enabled).

`columns` applies to every category of the leg. A sink-level `columns:` selects further from the result. With `include_meta: false` you get exactly your list.

### 6.1 Sinks

| Field | Description |
|---|---|
| `connector` | `jdbc`, `file`, `table`, `kafka`, `tempview`, `console`, `spark_format`, `custom` |
| `path` / `table` / `topic` / `tempview` | Destination (templated: `{{ leg }}`, `{{ run_id }}`, `{{ file_tag }}` …) |
| `format` | Files/spark_format: `parquet` (default), `csv`, `json`, `orc`, `delta`, `avro` … |
| `mode` | `append` (default), `overwrite`, `ignore`, `error` |
| `partition_by`, `coalesce`, `columns`, `options` | |
| `pre_actions` / `post_actions` | SQL run on the JDBC target (or Spark SQL for `table`) before / after the write |

Arrays and structs are flattened automatically for `csv` and `jdbc` (`mismatch_fields` becomes `amount;status`).

```yaml
exceptions:   # idempotent JDBC
  connector: jdbc
  table: RECON.EXCEPTIONS
  options: { url: "{{ secret('RECON_DB_URL') }}", driver: oracle.jdbc.OracleDriver,
             user: "{{ secret('RECON_DB_USER') }}", password: "{{ secret('RECON_DB_PASSWORD') }}", batchsize: 20000 }
  pre_actions: ["DELETE FROM RECON.EXCEPTIONS WHERE RUN_ID = '{{ run_id }}' AND LEG = '{{ leg }}'"]
exceptions:   # idempotent files
  connector: file
  format: parquet
  mode: overwrite
  path: "s3a://recon/exceptions/{{ recon_id }}/{{ leg }}/dt={{ file_tag }}/run_id={{ run_id }}"
forward_unmatched:   # Excel-friendly single CSV for ops
  { connector: file, format: csv, coalesce: 1, mode: overwrite, path: "/reports/{{ leg }}_{{ file_tag }}" }
mismatched:  # stream to Kafka for a case-management system
  { connector: kafka, topic: recon.exceptions, options: { kafka.bootstrap.servers: "k1:9092", key_column: key_rrn } }
```

Legs without their own sinks use `default_output`.

---

## 7. Metrics sink

```yaml
metrics_sink: { connector: jdbc, table: recon.run_metrics, options: {...} }
```

One row per leg per run, with columns `recon_id, run_id, business_date, leg, direction, left_count, right_count, matched, mismatched, forward_unmatched, backward_unmatched, duplicates_left, duplicates_right, exceptions, match_rate_forward, duration_seconds, run_ts`.

## 8. Notifications

```yaml
notifications:
  always: [recon-ops@bank.com]
  on_success: []
  on_failure: [oncall@bank.com]
  on_alert: [head-recon@bank.com]
  cc: []
  subject: "[Reconix][{{ status }}] {{ recon_name }} {{ business_date }}"
  attach_exception_sample: true
  sample_rows: 200
  include_ai_report: true
```

## 9. Alerts

```yaml
alerts:
  min_match_rate: 0.99          # per leg, forward match rate (CRITICAL)
  max_exceptions: 2000          # per leg (WARNING)
  max_exception_rate: 0.02      # per leg (WARNING)
  max_duration_minutes: 45
  anomaly_zscore: 3.0           # vs last `lookback_runs` completed runs: exceptions, counts, unmatched, duration
  lookback_runs: 30
  min_history: 5
```

Alerts are stored (`/api/v1/recons/{id}/alerts`), emitted as `ALERT_RAISED` events, and included in the email (also sent to `on_alert`). A failed run always raises `run_failed`.

## 10. Resume / checkpoints

```yaml
resume: { checkpoint_datasets: true, checkpoint_legs: true, checkpoint_format: parquet }
```

Checkpoints are written to `RECONIX_CHECKPOINT_DIR/<recon_id>/<run_id>/<stage>`, which must be shared storage. Turning off dataset checkpoints for huge, cheap-to-reread sources saves I/O, but those stages are re-read on resume.

## 11. Spark configuration per recon

```yaml
spark_conf:
  spark.sql.shuffle.partitions: "800"
  spark.executor.memory: 16g
  spark.cores.max: "64"
  spark.sql.adaptive.skewJoin.skewedPartitionThresholdInBytes: "268435456"
```

This conf is merged over the platform defaults and `RECONIX_SPARK_CONF_JSON`.

## 12. Execution (how runs are launched)

The platform default comes from `RECONIX_SPARK_LAUNCH_MODE`. A recon can override it, for example so that only some recons go through a firewalled cluster's master node:

```yaml
execution:
  launch_mode: ssh                 # python | spark-submit | ssh
  ssh_hosts: [spark-master-1, ops@spark-master-2:2222]   # first reachable wins
  ssh_user: sparkops
  remote_mode: reconix             # reconix (python driver) | spark-submit
  remote_env_file: /etc/reconix/reconix.env
  detach: false                    # true = keep running if the SSH session drops
```

The SSH key, known_hosts, bastion and remote paths are platform settings (`RECONIX_SSH_*`, see DEPLOYMENT.md §3) and are never stored in recon configs.
