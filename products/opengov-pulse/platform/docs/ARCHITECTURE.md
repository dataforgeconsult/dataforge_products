# Architecture

```
 citizens ──► /p/<slug> (React portal) ─┐            ┌─► /api/public/<slug>/*   portal reads, comments, grievances, surveys, encrypted reports
 phones ───► USSD / SMS aggregator ─────┤            ├─► /api/public/<slug>/ussd|sms   (Sovereign, shared-secret callbacks)
 newsrooms ► /api/v1/<slug>/* (CSV/JSON)┤  FastAPI   ├─► /api/v1/<slug>/*      open data, verify
 staff ────► /app (React console) ──────┘  (ogp api) ├─► /api/c/*              console (cookie session + CSRF, or X-API-Key)
                                                     ├─► /api/auth|org|admin   platform: sign-up, MFA, SSO, team, keys, billing
                                                     └─► /api/hooks/billing/*  Paystack / Stripe (signature-verified)
                         │
                         ▼
                 PostgreSQL (every row has org_id) ◄── ogp worker (daily detection + publication, hourly escalation, trial reminders)
```

## Backend (`backend/opengov_pulse`)

| Area | Files | Notes |
|---|---|---|
| Platform | `settings`, `db`, `plans`, `security`, `deps`, `services`, `billing`, `routers/auth`, `routers/org`, `routers/admin`, `routers/public` | Shared DataForge core: organisations, users, memberships, invitations, API keys, usage metering, invoices, hash-chained audit log. `deps.Ctx` carries the request's org, user, role and plan; `module(id)` gates every module endpoint on the subscription. |
| Executive | `engines/executive.py` | `detect()` runs ten detectors over contracts, payments and budget lines and upserts `Anomaly` rows (unique per org/kind/entity, so re-runs update rather than duplicate). Related parties: union-find over shared directors, addresses and phones. Outliers: scikit-learn IsolationForest on value, bidders, days-to-award and unit-price ratio, enabled by the `ai_anomalies` plan flag. Scores combine detector severity with amount at risk. |
| Legislative | `engines/legislative.py` | Stage machine (introduced → … → assent / rejected / withdrawn), roll-call tallies, attendance, comment redaction and stance counts. |
| Judicial | `engines/judicial.py` | Disposal rate = closed / filed (12 months); backlog years = pending / annual disposals; quarterly time-to-resolve; `anonymise_parties` + `redact` on rulings; `publish_after` for family/juvenile categories. |
| Sectors | `engines/sectors.py` | Drug price premium vs `ReferencePrice` bands; facility occupancy and staffing; outbreak response hours; education aggregates with `min_group_size` suppression; project progress vs linear plan, overrun, forecast delay, contractor rating (on time 40 %, on budget 35 %, inspection 25 %). |
| Citizen | `engines/citizen.py` | Grievance codes + PINs (scrypt-hashed), SLA due dates, escalation; USSD state machine driven by the `text` path (`1*3*2*…`); whistleblower key registration, opaque report storage and status; survey scoring with suppression. |
| Open data | `engines/opendata.py` | Nine dataset builders, canonical JSON → SHA-256 content hash, `DatasetVersion` chain (`prev_hash` + content hash + metadata → `chain_hash`), `verify_chain`, `verify_current`, freshness (age vs cadence), reliability (1 − upheld flags / rows), missing-data detection from each agency's `expected_datasets`. |
| Shared text | `engines/common.py` | Regex redaction (Nigerian and international phone formats, emails, NIN/BVN-like IDs, addresses), party anonymisation, rule-based sentiment. |
| Routers | `routers/console.py`, `routers/portal.py` | Console requires a session or API key and enforces roles (viewer < analyst < investigator < admin < owner). Portal is anonymous, rate-limited per IP, only returns published/public rows, and never returns restricted contracts, unpublished signals, reviewer notes, contact details or pending rulings. |
| Worker | `worker.py` | Single leader via `pg_try_advisory_lock`. |

## Data model (module tables)

`Jurisdiction`, `Agency(expected_datasets)`, `BudgetLine`, `Vendor`, `Tender`, `Contract(classification, anomaly_score)`, `VendorPayment`, `ReferencePrice`, `Anomaly`, `Member`, `Bill`, `BillEvent`, `Vote(casts)`, `Sitting`, `PublicComment`, `Court`, `Case`, `Ruling(publish_after)`, `Facility`, `FacilityStat(metrics)`, `Outbreak`, `Project`, `Document`, `Grievance(code, pin_hash, contact_token)`, `WhistleKey`, `WhistleReport(created_day, envelope)`, `Survey`, `SurveyResponse`, `DatasetVersion`, `RecordFlag`, `BoardMember`. All carry `org_id`.

## Web (`web/`)

React 18 + TypeScript + Vite, no UI framework. Public Sans; plum `#5b2a86` primary, amber `#e2a23b` accent, red `#c0392b` reserved for alerts. Charts are hand-built SVG.

* `pages/Public.tsx`: landing, pricing, sign-up (Civic Pilot picks a sector), login, password reset, invitations, legal.
* `pages/Console.tsx`: one page per module plus agencies & regions.
* `pages/Portal.tsx`: the citizen portal; reads the org's brand colour and logo (white label).
* `pages/Workspace.tsx`: get started, team, API keys, billing, organisation (publishing rules, branding), security, audit, DataForge admin.
* `lib/whistle.ts`: all whistleblower cryptography (WebCrypto).

## Plans

| | Civic Pilot | National | Sovereign |
|---|---|---|---|
| Modules | Executive + 1 sector | All except governance | All 12 |
| Jurisdictions / seats | 1 / 10 | 60 / 100 | unlimited |
| AI anomaly detection, public API | – | ✓ | ✓ |
| USSD/SMS, white label, SSO SLA | – | – | ✓ |
| Sign-up | self-serve, 30-day trial | self-serve, 30-day trial | sales-led |
