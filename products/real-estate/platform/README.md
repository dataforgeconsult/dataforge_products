# DataForge Real Estate Suite

A multi-tenant SaaS platform that turns the nine data solutions in the [Real Estate product brief](../spec.html) into working software, with self-service sign-up, Starter / Growth / Enterprise tiers and a full web app.

| Solution | What it does in the platform |
|---|---|
| **Entity Resolution & Lakehouse** | Upload CRM, listing, PDF and registry extracts (CSV, Excel, JSON). Fields are auto-mapped, addresses geocoded, records blocked by geohash, scored (name, distance, size, units, house number, type), auto-merged above 85 %, queued for a data steward between 65 and 85 %, and survived into golden records. Spark job for millions of records. |
| **Land Registry Ledger** | Register titles with an OCR'd document; the SHA-256 fingerprint goes onto an append-only, hash-chained ledger sealed into Ed25519-signed Merkle blocks. Verify any title + document in one step; transfers are blocked while disputed. Owner identities are tokenised. |
| **Rent Default Prediction** | Gradient-boosting model (XGBoost when installed, scikit-learn otherwise) trained on each customer's own payment history; 30-day probability, the factors that moved it, and recommended actions (reminder cadence, deposit, instalments). |
| **Automated Valuation Model** | Hedonic GBM with conformally calibrated 80 % bands, value drivers, five comparable sales, batch CSV valuation, model versioning and metrics. |
| **Vacancy Intelligence (IoT)** | Electricity / water / motion readings over HTTP or MQTT; per-unit baselines produce a vacancy probability that is matched to the lease: re-list, check occupancy, pre-market, or possible unauthorised use / leak. |
| **Maintenance Dispatch** | WhatsApp/SMS (Twilio, signature-verified), email and voice-transcript webhooks; TF-IDF + naive Bayes classifier that understands Nigerian Pidgin, urgency rules, SLA clocks, least-loaded team dispatch, learns from re-categorisation. |
| **Real Estate Price Index** | Monthly hedonic time-dummy and Bailey-Muth-Nourse repeat-sales indices per zone with 95 % intervals; publish months to a public, unauthenticated endpoint. |
| **Privacy Data Mesh** | Format-preserving deterministic tokenisation with an encrypted vault, policy engine (allow / mask / deny, consent-aware; OPA-compatible), consent ledger, NDPR/GDPR data-subject requests with crypto-shredding. |
| **Offline-First Field Sync** | Installable field app (IndexedDB + service worker) using an LWW-map CRDT with hybrid logical clocks; any device, any order, converges. Submitted listings flow into entity resolution and complaints into maintenance. |

**Platform:** sign-up with tier and solution choice, 14-day trials, Paystack / Stripe / invoice billing with verified webhooks, organisations and multi-org users, roles (owner, admin, analyst, viewer, field agent), invitations, seat and quota limits, scoped API keys with metering, TOTP two-factor and org-enforced MFA, OIDC single sign-on, password reset, tamper-evident (hash-chained) audit log, sample-data onboarding, DataForge staff console (organisations, leads, invoices, MRR).

## Run it locally

```bash
# backend (Python 3.11+)
cd backend && pip install -e ".[dev]"
python -m dataforge_re.cli seed-demo          # demo org with all nine solutions: demo@dataforge.example / Demo-Password-2026!
python -m dataforge_re.cli api --port 8090 --workers 1

# web app (Node 20+), in another terminal
cd web && npm install && npm run dev           # http://localhost:5174 (proxies /api to :8090)
# or build once and let the API serve it:  npm run build  ->  http://localhost:8090
```

Or the whole stack with PostgreSQL: `docker compose -f deploy/docker/docker-compose.yml up --build`.

Tests: `cd backend && python -m pytest -q` (27 tests: tier rules, tenant isolation, roles, CSRF, API keys, billing webhooks, MFA, audit tampering, and every engine).

## Layout

```
backend/dataforge_re/   FastAPI app, models, engines/ (one per solution), spark/ jobs, worker, CLI
backend/tests/          pytest suite
web/                    React + TypeScript + Vite web app (public site, sign-up, workspace, field PWA)
deploy/docker/          Dockerfile, docker-compose
deploy/k8s/             kustomize base + staging/production overlays, CI RBAC, deploy script
.github/workflows/      GitHub Actions CI/CD (copy to the repo root - see docs/DEPLOYMENT.md)
docs/                   ARCHITECTURE, DEPLOYMENT, API, SECURITY
```

## Before production

Read **docs/DEPLOYMENT.md §2 "What to edit"**: secret key, database, domain, billing provider and prices, SMTP, Twilio, staff emails, legal pages. Prices in `plans.py` are placeholders until DataForge sets them (override without code changes via `DFRE_PLANS_FILE`).
