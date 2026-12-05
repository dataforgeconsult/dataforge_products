# Nexus Energy

A multi-tenant energy operations platform covering the value chain from reservoir to the customer's meter: six modules, sign-up with Modules, Suite and Enterprise tiers, device ingest with per-device keys, a signed hash-chained ledger, and an offline inspection app for field inspectors.

![Landing](docs/images/landing.jpg)

| Module | Segment | What it does |
|---|---|---|
| **Optimus-PROD** | Upstream | Sensor readings (from a SCADA gateway or historian export) become a health score, a 7-day failure probability and remaining useful life per machine, measured against a robust baseline and the sensor's alarm and trip limits. A gradient-boosting model trained on the workspace's own failure history is used only when it beats the rule on held-out windows. Crossing the threshold opens a work order with the parts list and a due date before the projected trip; what the technician finds becomes a training label. Daily well data gives deferment by cause and ranked production opportunities. |
| **Reservoir AI** | Upstream | A catalogue of every file loaded (fingerprinted). LAS 2.0 logs are parsed and the pay zone summarised (porosity from PHIE/NPHI or density, Archie water saturation, GR shale volume, net pay). Arps hyperbolic declines per well with P10/P50/P90 from residual-bootstrap refits and a 6-month backtest. A Gaussian-process prospectivity map from well position and a seismic attribute, with leave-one-out error and ranked targets away from existing wells. |
| **Flare-Guard** | Upstream | Metered flaring checked against night-time satellite detections (radiant heat converted with a factor calibrated on the workspace's own matched days): under-reported stack-days and flares at no registered stack. Intensity against the cap, penalties at the Flare Gas Regulations 2018 default rates (or the organisation's own), monthly regulator returns (draft → approved → submitted, CSV), utilisation options (gas-to-power, CNG, mini-LNG, re-injection) with screening economics, and carbon credits from estimate to retirement on the signed ledger. |
| **Sentinel-PIPE** | Midstream | Minute-by-minute mass balance between neighbouring stations plus pressure drops find leaks and estimate their location; detection time is recorded per event. DAS acoustic events are classified (tapping, digging, vehicle, footsteps, background) and clusters of tapping or digging raise interference incidents. Two inline-inspection runs give wall-loss rates and the year each section reaches minimum wall. |
| **Fuel-Chain** | Downstream | Tanker trips from depot to station: GPS pings checked for route deviation, unplanned stops, valve opening outside the station, tracker gaps and short delivery. Within tolerance a trip settles on its own; outside it, it's disputed with the evidence. Every loading, settlement, dispute and resolution is written to a hash-chained ledger signed with the organisation's Ed25519 key, verifiable from an export or a public endpoint. Delivery runs are planned with a sweep + nearest-neighbour + 2-opt heuristic. |
| **Revenue-Shield** | Downstream | Interval reads rolled up per meter per day. Theft score from consumption drop (ignoring tariff changes), zero reads, flat profiles, phase/neutral mismatch, tamper events, peer gap and transformer losses, plus an Isolation Forest for unusual combinations. Transformer energy balance, an inspection queue ranked by expected recovery, assignment by zone, an offline inspection app, payment-risk scoring and ATC&C loss. |

**Platform:** self-service sign-up (Modules: any 2; Suite: any 4; Enterprise: all 6, sales-led), 14-day trials, Paystack / Stripe / invoice billing, roles (owner, admin, analyst, viewer, field inspector), invitations, seat and facility limits, scoped API keys with metering, device keys, TOTP MFA, OIDC SSO, hash-chained audit log, alert webhooks, sample-data onboarding, DataForge staff console.

## Run it locally

```bash
# backend (Python 3.11+)
cd backend && pip install -e ".[dev]"
python -m nexus_energy.cli seed-demo --email demo@nexus.example --password 'Demo-Password-2026!'
#   Enterprise demo operator; also creates inspector@nexus.example (inspector IN-001) with the same password
python -m nexus_energy.cli api --port 8093 --workers 1

# web app (Node 20+), in another terminal
cd web && npm install && npm run dev        # http://localhost:5177 (proxies /api to :8093)
# or build once and let the API serve it:  npm run build  ->  http://localhost:8093
```

The inspection app is at `/field` (sign in as the inspector; on a phone, open it in Chrome and add it to the home screen). Full stack with Postgres and the worker: `docker compose -f deploy/docker/docker-compose.yml up --build`.

Tests: `cd backend && python -m pytest -q` (27 tests: tiers, facility limits, roles and tenant isolation, CSRF, API key scopes, billing, webhooks, MFA and audit chain; and for every module, that the planted problems in the sample operator are found and honest cases are not: drifting machines vs a hot-but-steady turbine, leak location within its stated uncertainty, vehicles vs hot-tapping, ledger tamper detection, satellite under-reporting, credit lifecycle rules, decline backtests, LAS parsing, theft-queue precision and recall, inspector sync with replay and forged operations, device ingest authentication).

## Layout

```
backend/nexus_energy/   FastAPI app, models, plans, engines (optimus, reservoir, flare, sentinel, fuelchain, revenue, field sync), routers, worker, CLI, demo seed
web/                    React 18 + TypeScript + Vite: marketing site, sign-up, console, inspection app (PWA)
deploy/docker/          Dockerfile (web + API in one image), docker-compose
deploy/k8s/             Kustomize base + staging/production overlays, CI RBAC, deploy script
.github/workflows/      CI/CD: test -> build -> GHCR -> staging -> production
docs/                   DEPLOYMENT, ARCHITECTURE, SECURITY, API (+ openapi.json), screenshots
```

Start with [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md): it lists what to set before going live, including the placeholder prices, the default penalty, carbon and tariff rates, and the regulator report template.
