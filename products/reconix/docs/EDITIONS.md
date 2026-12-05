# Editions and licences

Reconix runs on the customer's own infrastructure, so its tiers are carried by a **licence** that DataForge signs and the platform checks offline (Ed25519 signature, no call home, works air-gapped). The code lives in `reconix/licensing.py`; `GET /api/v1/license` and **Settings & tools → Licence** in the console show the installed edition, its limits with current usage, and its features.

![Licence panel](images/11_licence.jpg)

## The editions

| | Essentials | Professional | Enterprise |
|---|---|---|---|
| For | One operations team and its core reconciliations | Reconciliation across the business | Bank-wide, with custom integrations |
| Active reconciliations | 10 | 75 | Unlimited |
| Legs per reconciliation | 2 | 12 | Unlimited |
| Enabled schedules | 20 | 200 | Unlimited |
| Runs at once | 2 | 8 | Unlimited |
| Sources and connections | Databases (Oracle, PostgreSQL, SQL Server, MySQL, Db2, any JDBC), local/NFS, S3, StorageGRID, MinIO, HDFS | Everything in Essentials, plus Azure Blob/ADLS, Google Cloud Storage, Kafka, MongoDB, REST, catalogue tables and any Spark data source | Everything, plus custom Python connector plugins |
| Guided onboarding form, live dropdowns, versions | ✓ | ✓ | ✓ |
| Forward / backward / both, AND/OR matching, tolerances | ✓ | ✓ | ✓ |
| Resume from the failed stage, re-run from a stage | ✓ | ✓ | ✓ |
| Exception outputs, run summary, metrics sink, email | ✓ | ✓ | ✓ |
| Threshold and anomaly alerts | ✓ | ✓ | ✓ |
| AI run reports and history insights | | ✓ | ✓ |
| Run events to Kafka | | ✓ | ✓ |
| SSH launch on the Spark master | | ✓ | ✓ |
| AI drafting of recons from requirement documents | | | ✓ |
| Support | Business hours, next business day | Priority, 4-hour response in business hours | Dedicated team, 24x7 for production incidents |

**Evaluation.** With no licence installed, Reconix runs as *Evaluation*: every Professional feature at a small scale (5 active reconciliations, 4 legs each, 5 schedules, 2 runs at once). Production use needs a licence. Prices are set per deployment; ask info@dataforgenigeria.com.

A licence can also carry custom limits or extra features for a specific deal (for example Essentials with 25 reconciliations, or Professional with AI drafting).

## What is checked, and when

| Check | When |
|---|---|
| Active reconciliations, legs, source and output connectors, SSH launch override | Saving a recon (console, API, CLI `register`, approving an AI draft) and re-enabling a disabled one |
| Connection types | Saving a connection |
| Enabled schedules | Creating or enabling a schedule |
| Runs at once | The worker claims a queued run only when a slot is free; the run waits in the queue, it is not rejected |
| Kafka events | At run time: without the feature, events still go to the database and the console's live view |
| AI run report | At the end of a run; AI endpoints answer 403 when the feature is not included (insights still return the computed statistics) |
| SSH launch | At launch: the run fails with a clear message and can be resumed after changing the launch mode |

Limits apply to changes, not to what is already running: lowering an edition never deletes or stops a configured reconciliation. Over-limit requests to the API return **403** with a stable `code` (`edition_limit`, `connector_not_in_edition`, `feature_not_in_edition` or `licence_expired`), the `feature` concerned and the installed `edition`.

## Expiry

* Thirty days before expiry the console shows a renewal notice.
* After the expiry date there is a **30-day grace period** with the full edition and a warning banner.
* After the grace period the configuration becomes **read-only**: recons, connections and schedules cannot be added or changed (schedules can still be switched off). Runs, resumes and existing schedules carry on.

## Installing a licence

Set one of these on the API **and** every worker, then restart them:

```bash
RECONIX_LICENSE=<token>                       # the token itself, or
RECONIX_LICENSE_FILE=/etc/reconix/licence     # a file holding it
```

On Kubernetes keep the token in the `reconix-secrets` Secret:

```bash
kubectl -n reconix patch secret reconix-secrets --type merge -p "{\"stringData\":{\"RECONIX_LICENSE\":\"$(cat licence.txt)\"}}"
kubectl -n reconix rollout restart deploy/reconix-api deploy/reconix-worker
```

Check it with `reconix license show` or `reconix license verify <token-or-file>`.

## Issuing a licence (DataForge only)

Licences are signed with DataForge's private Ed25519 key. The key **never** goes into this repository, an image or a customer environment; keep it in the company vault. The matching public key is `PUBLIC_KEY_B64` in `reconix/licensing.py`.

```bash
reconix license issue --key /secure/reconix-licence-signing-key.pem \
  --customer "Lagoon Bank Plc" --edition professional --expires 2027-11-30 --id RCX-LGB-0001 \
  [--limit active_recons=100] [--feature ai_drafts] [--notes "PO 4471"]
```

The command prints the token to send to the customer. To rotate the key, generate a new pair, replace `PUBLIC_KEY_B64`, release, and re-issue the licences of customers who upgrade.
