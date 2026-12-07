# Uploaded files, bank statements, fuzzy matching and multi-source legs

Four features that work together. The worked example is [`examples/configs/bank_statement_3way.yaml`](../examples/configs/bank_statement_3way.yaml): a bank statement PDF reconciled against the company's receipts ledger and a payment gateway report, in one leg, with fuzzy matching on narrations.

---

## 1. Upload a data file as a source

In the console: **Onboard → Data sources → Upload a file**. Choose the file, choose where it is kept, and Reconix adds a ready source to the recon, with its columns and a preview.

| Keep the file on | What happens | Size limit |
|---|---|---|
| **Reconix server** | Saved under `RECONIX_UPLOAD_DIR/<timestamp>/` and read with `file://` | `RECONIX_UPLOAD_MAX_MB_LOCAL` (default 100 MB) |
| **File storage** | Uploaded to any saved S3, StorageGRID, MinIO, Azure Blob/ADLS, Google Cloud Storage, HDFS or shared-folder connection, at the bucket and folder you choose | `RECONIX_UPLOAD_MAX_MB` (default 2 GB) |
| **Database table** | CSV, Excel and JSON rows are loaded into a table through any saved database connection: create (stop if it exists), replace, or append. Column types are inferred (whole numbers, decimals, dates, text) | `RECONIX_UPLOAD_MAX_MB` |

* Data files: CSV (delimiter detected), JSON / JSON lines, Parquet, ORC, Avro, Excel. Excel workbooks are stored as CSV so Spark reads them natively.
* The size limit is enforced while the file streams in, so an oversized upload stops early and nothing is kept.
* **Server uploads and clusters:** when Spark runs on other machines, `RECONIX_UPLOAD_DIR` must be a shared mount (NFS) visible at the same path on the Spark nodes. Otherwise choose file storage.
* API: `GET /api/v1/uploads/options`, `POST /api/v1/uploads` (multipart). See [API.md](API.md#uploads-statements-and-fuzzy-matching).

---

## 2. Bank statements (`connector: bank_statement`)

Statements are read as banks send them and turned into one row per transaction, always with the same columns:

| Column | Meaning |
|---|---|
| `txn_date`, `value_date` | Posting and value dates |
| `description` | Narration, with wrapped lines joined |
| `reference` | Reference column, or one found in the narration (REF, RRN, session ID, cheque number, long digit strings) |
| `debit`, `credit` | Money out / in, positive numbers |
| `amount` | Signed: credits positive, debits negative |
| `direction` | `CR` or `DR` |
| `balance`, `account`, `currency` | When the statement gives them (or from `statement.account` / `currency`) |
| `statement_file`, `line_no`, `raw` | Where the row came from, for audit |

**Formats:** PDF (text PDFs; scanned images need OCR first), Word (.docx tables or text), CSV, Excel, SWIFT MT940, ISO 20022 camt.053 XML, OFX/QFX. The format is detected from the file; set `statement.format` to force one.

**How PDF lines are read.** A line that starts with a date is a transaction; the numbers at its end are the amount and the running balance. When there is a balance, whether a line is money in or out comes from the change in balance, which works for every layout. Otherwise DR/CR markers, minus signs, brackets or debit/credit columns decide. Opening and closing balance lines, page headers and totals are skipped. For a layout this does not understand, set `line_pattern` to a regex with named groups (`date`, `description`, `amount` or `debit`/`credit`, `balance`, `reference`, `value_date`).

**Where the files are.** `path` is a file, a folder (every statement in it is read) or a list; variables are allowed (`statements/{{ file_tag }}/`). With a file-storage `connection` the path is inside that bucket; without one it is a path Spark can read (`file:///…`, `s3a://…`).

### Filters applied while reading

```yaml
- name: statement
  connector: bank_statement
  path: "{{ data_dir }}/statement.pdf"
  statement:
    date_from: "{{ period_from }}"     # keep transactions on/after
    date_to: "{{ period_to }}"
    direction: credit                   # both | credit | debit
    min_amount: 1000                    # absolute amount range
    max_amount: 5000000
    include: ["TRF", "re:INV\\s?\\d+"] # keep narrations containing any of these (re: = regex)
    exclude: ["CHARGES", "SMS ALERT"]   # drop these
    search: "kano agro invoice"         # fuzzy search (below)
    search_threshold: 0.7
    account: "0123456789"
    password: "{{ statement_password }}"
    pages: "1-3"
```

Everything a dataset can do still applies afterwards (`filter`, `derived_columns`, `column_formats`, `transforms`). For example `gateway_batch: "regexp_extract(description, 'GATEWAY BATCH ([0-9]+)', 1)"` pulls a key out of the narration.

### Fuzzy search

`statement.search` keeps lines whose narration resembles the text: words in any order, typos ("bluewatr" finds "BLUEWATER"), common bank abbreviations (TRF, PYMT, INV, CHQ) and plurals. An exact reference always matches. In the console, **Preview transactions** shows the kept lines ranked by how well they match, with a percentage.

---

## 3. Fuzzy matching in legs

Narrations rarely agree word for word between a statement and a ledger. Three tools:

**Compare fields of type `fuzzy`** decide MATCHED vs MISMATCHED on text similarity:

```yaml
compare:
  - { name: narration, left: description, right: narrative, type: fuzzy, fuzzy_method: token_set, fuzzy_threshold: 0.6 }
```

**`fuzzy_score(a, b [, method])`** is available in every Spark SQL expression of the run: rule conditions, join conditions, dataset filters and derived columns. It returns 0 (nothing alike) to 1 (the same after normalising).

**Fallback rules with `best_match`.** Normally a fallback rule only accepts a pair when it is the only candidate on both sides. With `best_match: true`, each record is paired with its highest-scoring candidate (one-to-one), so two payments of the same amount on the same day are told apart by their narrations. Candidates are ranked by `score`, or by the `fuzzy_score` terms in the condition. Keys are optional on a rule that has a condition; keep a cheap key (amount) when you can, because a rule with no keys compares every pair.

```yaml
match_rules:
  - name: fuzzy_narration
    keys: [{ left: amount, right: amount, cast: "decimal(20,2)" }]
    condition: "abs(datediff(l.txn_date, r.receipt_date)) <= 3 AND fuzzy_score(l.description, r.narrative) >= 0.6"
    best_match: true
```

| Method | Best for |
|---|---|
| `token_set` (default) | Narrations: word order, extra words, abbreviations, typos. Different reference numbers lower the score |
| `levenshtein` | Codes and names with typos |
| `jaro_winkler` | Short names that share a beginning |
| `partial` | One text contained in a longer, noisier one |

The console's **Try** button on a fuzzy compare field shows the score for any two values. API: `POST /api/v1/fuzzy/score`.

---

## 4. More than two sources in one leg

A leg compares its left (anchor) source with its right source and with any number of `additional_sources`. Each additional source has its own keys, rules, compare fields, direction, filter and amount column, so every comparison is a full two-way reconciliation.

```yaml
legs:
  - name: collections
    left: statement
    right: ledger
    right_name: ledger
    keys: [...]
    additional_sources:
      - name: gateway
        dataset: gateway
        keys: [{ left: gateway_batch, right: batch_id }]
        compare: [{ name: amount, left: amount, right: net_amount, type: numeric, tolerance: 0.01 }]
        filter: "status = 'SETTLED'"           # on the gateway rows
        anchor_filter: "gateway_batch <> ''"   # only card settlements are expected here
        required: true                         # needed for ALL_MATCHED
    output:
      consolidated: { connector: file, format: csv, path: ... }
      consolidated_exceptions: { connector: jdbc, connection: ops_db, table: recon_open_items }
```

What runs: `leg:collections` (anchor vs ledger), `leg:collections__gateway` (anchor vs gateway), each with its own metrics, exceptions, views and checkpoints, then `consolidate:collections`, which lines every anchor record up across all sources:

| Column | Meaning |
|---|---|
| anchor columns | The left record |
| `status_<source>` | `MATCHED`, `MISMATCHED`, `FORWARD_UNMATCHED` (missing there), `DUPLICATE_LEFT`, or `NOT_APPLICABLE` (outside that source's `anchor_filter`) |
| `mismatch_<source>` | Fields that differed in that source |
| `consolidated_status` | `ALL_MATCHED`, `MISMATCHED` (found everywhere, a field differs), `PARTIAL` (found in some required sources), `UNMATCHED`, `DUPLICATE` |
| `missing_in`, `mismatched_in`, `matched_in_count` | For quick filtering |

Views `<leg>_consolidated` and `<leg>_consolidated_exceptions` can feed later legs. The run page shows a panel per multi-source leg; the run summary carries `consolidated.<leg>`.

**Editions:** each additional source counts as one more leg towards the edition's "legs per reconciliation" limit. Bank statements, uploads and fuzzy matching are in every edition.
