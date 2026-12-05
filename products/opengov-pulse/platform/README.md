# OpenGov Pulse

A multi-tenant governance transparency platform built from the [OpenGov Pulse product brief](../index.html). A government, legislature, anti-corruption agency or civic coalition signs up, connects its records, and runs two things:

* **a transparency console** for its own staff: budget execution, procurement anomaly review, bills and votes, court performance, sector dashboards, grievances, whistleblower reports, citizen scorecards, open data publishing and board governance;
* **a public portal** at `/p/<slug>` (and a keyless open-data API at `/api/v1/<slug>`) where citizens see the same data, comment on bills, file and track complaints, rate services and report corruption over an end-to-end encrypted channel. On the Sovereign plan the same flows work on any phone over USSD and SMS.

![Public portal](docs/images/portal_home.jpg)

| Module | What it does |
|---|---|
| **Executive: budget & procurement** | Budget vs released vs actual by agency and month; tenders, contracts, vendor payments; CSV/Excel/JSON upload with per-row validation. Ten detectors: above reference price, above peer price, single bidder / direct award, contract splitting under approval thresholds, related-party vendors (shared directors / addresses / phones, union-find groups), new vendor with a large award, payment irregularities, year-end budget drift, IsolationForest statistical outliers, debarred vendors. Each signal has a 0–100 score, reasons and an amount at risk; reviewers confirm, dismiss or publish. Restricted (defence) contracts never leave the console. |
| **Legislative** | Bills through eight stages, roll-call votes with member-level casts, sitting attendance, public comment windows with PII redaction and moderation. |
| **Judicial** | Caseload, disposal rate, backlog and time-to-resolve by court and court type, quarterly trend; rulings anonymised (party names to initials, IDs/phones/addresses redacted) and family/juvenile rulings held back for a configurable delay. |
| **Health / Education / Infrastructure / Defence** | Drug prices against reference bands, bed occupancy, outbreak alert-to-response; school funding, pupil-teacher ratio, pass rates with small-number suppression; capital projects with progress-vs-plan, cost overrun, forecast delay and contractor ratings; non-classified defence oversight reports. |
| **Grievances** | Web, SMS and USSD intake; routed to the responsible agency with a deadline; public tracker by code + PIN; hourly escalation of overdue complaints; per-agency closure league table. |
| **Whistleblower** | Reports are encrypted in the reporter's browser (AES-256-GCM, key wrapped with RSA-OAEP-3072) before upload. The private key is wrapped with the investigators' passphrase (PBKDF2, 310k iterations) and only ever unwrapped in their browser. The server stores ciphertext, a day (not a time) and no IP address; requests to whistleblower paths are not logged. |
| **Citizen scorecard** | Short 1–5 surveys by web and USSD, regional results with minimum-response suppression. |
| **Open data** | Nine datasets published as hash-chained versions anyone can verify; freshness and reliability scores; "missing data" flags for agencies that owe datasets; public record flags; CSV/JSON open API. |
| **Independent governance** | Board, decisions and audit reports published on the portal. |

**Platform:** self-service sign-up with tier choice (Civic Pilot picks one sector module alongside Executive; National gets every module; Sovereign is sales-led), 30-day trials, Paystack / Stripe / invoice billing with verified webhooks, roles (owner, admin, investigator, analyst, viewer), invitations, seat and jurisdiction limits, scoped API keys with metering, TOTP MFA and org-enforced MFA, OIDC SSO, hash-chained audit log, white-label portal (brand colour, logo, intro text), sample-data onboarding, DataForge staff console.

## Run it locally

```bash
# backend (Python 3.11+)
cd backend && pip install -e ".[dev]"
python -m opengov_pulse.cli seed-demo        # Sovereign demo org with every module: demo@opengov.example / Demo-Password-2026!
python -m opengov_pulse.cli api --port 8091 --workers 1

# web app (Node 20+), in another terminal
cd web && npm install && npm run dev          # http://localhost:5175 (proxies /api to :8091)
# or build once and let the API serve it:  npm run build  ->  http://localhost:8091
```

`seed-demo` prints the portal URL (`/p/demo-…`). Everything runs on SQLite locally; production uses PostgreSQL.

Full stack with Postgres and the worker: `docker compose -f deploy/docker/docker-compose.yml up --build`.

Tests: `cd backend && python -m pytest -q` (22 tests: tenancy isolation, auth/CSRF/MFA, plan gating, every detector, restricted-contract filtering, redaction, whistleblower opacity, grievance lifecycle, USSD, chain tamper detection, open API).

## Layout

```
backend/opengov_pulse/   FastAPI app, models, plans, engines (executive, legislative, judicial, sectors, citizen, opendata), routers, worker, CLI, demo seed
web/                     React 18 + TypeScript + Vite: marketing site, sign-up, console, public portal
deploy/docker/           Dockerfile (web + API in one image), docker-compose
deploy/k8s/              Kustomize base + staging/production overlays, CI RBAC, deploy script
.github/workflows/       CI/CD: test -> build -> GHCR -> staging -> production
docs/                    DEPLOYMENT, ARCHITECTURE, SECURITY, API (+ openapi.json), screenshots
```

Start with [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md): it lists everything you must edit before going live, including the placeholder prices.
