# Reconix web console: user guide

The console is served by the Reconix API at the same address, e.g. `https://reconix.example.com/`. Every screen uses the REST API documented in [API.md](API.md), so anything done in the console can also be automated.

![Overview](images/02_overview.jpg)

## Signing in
Enter your name or staff ID (it is recorded on runs, versions and approvals) and an API key from `RECONIX_API_KEYS`. For single sign-on, put the console behind your OIDC-aware ingress or gateway and have it forward the user name in the `X-User` header.

## Screens

| Screen | What you do there |
|---|---|
| **Overview** | Runs completed and failed in the last 24 h, runs in progress, open alerts, failed runs with a one-click **Resume**, the latest runs with their balance bars, and the next scheduled runs |
| **Reconciliations** | Search recons and see each one's last run and match rate. Open one for **Runs**, **Schedules**, **Insights** (trends, recurring breaks, AI briefing), **Alerts**, **Versions** and **Configuration** (YAML). Use **Run now**, **Edit**, **Enable/Disable** |
| **Runs** | Filter by status or recon. A run page shows the live stage strip (server-sent events), the balance bar and metrics per leg, sources read, alerts, the AI run report and the event log. Actions: **Cancel**, **Resume**, **Re-run from a stage** |
| **Schedules** | All schedules with their next run time in local time. **Run now**, **Pause/Resume**, **Edit** (cron presets, time zone, holidays, overlap and catch-up, parameters, a live preview of upcoming runs), **Delete** |
| **Alerts** | Open or all alerts; **Acknowledge** |
| **Connections** | Databases, object storage, Kafka, MongoDB and REST connections. **New connection**, **Test**, **Browse** (databases → schemas → tables → columns, or buckets → folders → files → columns, with a data preview), **Edit**, **Delete** |
| **AI config drafts** | Upload an FRD/PRD, review the proposed configuration with its open questions, assumptions and field sources, edit the YAML, **Approve and create**, **Reject**, or **Open in form** to continue in the wizard |
| **Settings & tools** | Platform status, AI gateway models, SSH check to the Spark master, template playground |

## Onboarding a reconciliation (form, no YAML)

**Reconciliations → Onboard reconciliation** opens a seven-step form. Steps can be visited in any order. A step turns red when the final check finds a problem in it.

1. **Basics**: recon ID, display name, owner, tags, description.
2. **Dates & variables**: run parameters (e.g. `run_date`, which defaults to the day before the scheduled time) and formatted variables (date formats, concatenations, lists for SQL `IN`). The **Resolved values** table updates as you type.
3. **Data sources**: add one card per system.
   - **Source type**: database table or SQL query, Amazon S3, **NetApp StorageGRID**, MinIO, **Azure Blob / ADLS Gen2**, **Google Cloud Storage**, HDFS, local/NFS files, Kafka topic, MongoDB collection, REST API, SQL over earlier sources (temp view), Hive/catalog table, other Spark format, custom plugin.
   - **Connection**: pick a saved connection, or click **New connection** to enter the details (host, port, database, user, password; or endpoint, access key, secret key, bucket; or storage account, key or SAS, container …), **Test connection**, then **Save connection**.
   - **Location**: dropdowns fill as soon as the connection is chosen.
     - *Database*: **Database → Schema → Table** dropdowns, or **Write SQL** (filter to the business date with variables).
     - *Object storage*: **Bucket/container** dropdown and a **folder/file browser**. You can also type a path with wildcards or variables, such as `landing/cbs_{{ file_tag }}.csv`. The format is detected from the extension.
     - *Kafka*: topic dropdown. *MongoDB*: database and collection dropdowns.
   - **Columns** load automatically (with types) from the real table or file, after rendering variables. **Preview data** shows the first 20 rows.
   - **Format, derive and filter columns**: convert types, parse dates (`dd/MM/yyyy`), remove characters (thousand separators), trim, upper-case, rename; derived columns (`concat_ws(...)`); a row filter; keep-only columns.
   - **Performance and view name**: persistence level, repartitioning, checkpointing.
4. **Matching legs**: left and right dropdowns list sources and the unmatched views of earlier legs.
   - **Match when ALL of these agree**: key column pairs from **column dropdowns** (ignore case; compare as text, number, amount or date) plus an optional SQL condition over `l.` and `r.` columns.
   - **OR, try these rules in order**: fallback rules for records still unmatched.
   - **Compare these fields**: numeric tolerance (absolute or %), date/time tolerance, case-insensitive text. **Treat as matched when** combines field names with AND, OR, NOT and brackets.
   - **Direction**: forward, backward or both ways.
   - **Exception output**: choose **which columns to show** (dropdown of `key_*`, `left_*`, `right_*`, `match_rule`, `mismatch_fields`, or expressions such as `right_amount - left_amount AS difference`). Then choose where each category is written (database table, S3/StorageGRID, Azure, GCS, HDFS, NFS folder, Kafka …).
5. **Notify & alert**: email recipients (always, on success, on failure, on alert), subject, exception sample and AI report; alert thresholds; an optional metrics table.
6. **Execution**: platform default, or SSH into the Spark master node for this recon; Spark settings; resume checkpoints.
7. **Review & save**: the configuration is checked and the stage order shown. **Resolved queries & paths** shows exactly what will run for today, and **YAML** shows the stored definition. **Save** creates the recon, or a new version when editing. Then **Run now** or **Add a schedule**.

![Data source with live dropdowns](images/e2e_1_switch.jpg)
![Leg editor with column dropdowns](images/07_wizard_leg.jpg)

## Connections and security
- Passwords, keys, SAS tokens and service-account JSON are encrypted in the metadata DB with `RECONIX_SECRET_KEY`. They are never returned to the browser (shown as `••••••••`), and leaving a secret box empty when editing keeps the stored value.
- Recon configurations only reference connections **by name**, so the same recon can be promoted between environments that use different credentials.
- Values can also be environment or secret references: `{{ secret('CBS_DB_PASSWORD') }}`.
- "Test connection" and the dropdowns run **on the API server**, so the API pods or servers need network access to every source, in the same way the workers do.

## Branding (logo)
The sidebar and sign-in page show the logo from `RECONIX_UI_LOGO_URL` (default `/brand/logo.svg`). The DataForge logo (light version, for the navy sidebar) ships as `ui/public/brand/logo.svg`. To use a different logo, replace `logo.svg`:
- **Kubernetes**: `kubectl -n reconix create configmap reconix-brand --from-file=logo.svg=dataforge-logo-light.svg`. It is mounted at `/opt/reconix/brand`, with no rebuild needed.
- **VM / Docker**: set `RECONIX_UI_BRAND_DIR=/etc/reconix/brand` and put `logo.svg` there, or copy it into `ui/public/brand/` before building.

Until a logo is present, the brand name (`RECONIX_UI_BRAND_NAME`, default "DataForge") is shown as text.

## Developing the console
```bash
cd ui && npm ci
RECONIX_API=http://127.0.0.1:8080 npm run dev      # http://localhost:5173, proxies /api to the API
npm run build                                      # type-check + production build into ui/dist (served by the API)
```

## Licence
**Settings & tools → Licence** shows the installed edition (Evaluation, Essentials, Professional or Enterprise), who it is licensed to, when it expires, each limit with current usage, and which features are included. The sidebar shows the edition under the product name and links here. When a licence is in its grace period, expired or not valid, every page shows a banner. Saving something the edition does not allow (an extra reconciliation, a Kafka source, an Azure connection) shows the reason in the form. See [EDITIONS.md](EDITIONS.md).

## Uploading files and bank statements
**Data sources → Upload a file** takes a data extract or a bank statement. Choose where it is kept: the Reconix server (up to the configured size), a file storage connection (bucket and folder), or a database table (create, replace or append). The new source appears with its columns and a sample. For statements, tick *This is a bank statement*, set the date range, money in/out, amount range, words to keep or leave out and an optional fuzzy search, and **Preview transactions** before uploading. A statement source can be previewed again later with different filters from its editor.

## Fuzzy matching and extra sources in a leg
In a leg, a compare field can be *fuzzy text* (with a method and a similarity threshold; **Try** shows the score for two sample values). Fallback rules accept `fuzzy_score(l.col, r.col)` in their condition and a *pair with the closest record* option. **More sources for the same left records** adds further sources to the leg, each with its own keys and checks; the run page then shows, per leg, how many left records matched in every source, in some, or in none. See [SOURCES_AND_STATEMENTS.md](SOURCES_AND_STATEMENTS.md).
