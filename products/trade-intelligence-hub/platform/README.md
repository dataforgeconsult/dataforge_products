# Trade Intelligence Hub

A multi-tenant trade data platform for consumer-goods companies, built from the [Trade Intelligence Hub product brief](../index.html). It covers the eight modules in the brief (F1 to F8), sign-up with Field, National and Global tiers, an offline field app for agents, and a public page where shoppers check a pack's code.

![Overview](docs/images/overview.jpg)

| Module | What it does |
|---|---|
| **F1 Offline field sales** | An installable web app (`/field`) for agents on any Android phone with Chrome. Visits, orders and stock counts are stored in IndexedDB for 7+ days without signal, as field-level operations stamped with hybrid logical clocks; the server merges them last-writer-wins, so phones can sync in any order and converge. Submitted captures are checked for: impossible travel, distance from the outlet's known location, off territory, copied coordinates, a reused photo (only a SHA-256 fingerprint leaves the phone), captures under 90 s apart at different outlets, late sync, weak GPS, outside working hours, unusual order size. Supervisors clear or reject flagged captures. |
| **F2 Informal retailer identity** | Every sighting of an outlet (agent captures, distributor lists, imports) is blocked by 6-character geohash and its neighbours plus phone number, and scored on name (ignoring words like "Stores", understanding initials and misspellings), distance and phone. Confident pairs merge; doubtful ones go to a review queue. Each outlet gets a stable code (`R-XXXXXX`) that survives re-runs, and a 0-100 trust score. |
| **F3 Counterfeit watch** | Batch codes are sealed into a Merkle-tree register per production release. Each scan is checked against the register (proof to the sealed root) and against the code's other scans: the same code more than 100 km apart within 60 minutes, never-issued codes, expired codes, codes outside their destination market, more shopper checks than units made, and register tampering. Alerts go to the nearest field agent and to Slack or webhooks. Shoppers can check a code at `/verify/<workspace>`. |
| **F4 Cash reconciliation** | Agents' declarations are matched to Paga, OPay and bank events (signed webhooks or statements) every 15 minutes: by reference, by amount within ₦200 and 4 hours, by split payments, then by closest amount as a recorded variance. Missing settlements, unexpected receipts and duplicate references become exceptions to resolve. Pickups are suggested from estimated cash on hand. |
| **F5 Cross-brand data mesh** | Each brand or acquired business is a domain owning certified data products (sales, inventory) loaded from its ERP export. Rows are validated, converted to the reporting currency and mapped to the global product master (pack size must agree). A semantic layer answers revenue, units, cost, margin and stock cover by brand, market, product, warehouse and month across every brand. |
| **F6 Promotion engine** | A feature store of daily store sales, price, competitor price, rain and promotions. Log-linear demand models per product and territory give price elasticity and promotion lift; a simulator shows uplift, revenue and margin for any depth and recommends the margin-maximising depth in milliseconds. Finished promotions are scored against their forecast. |
| **F7 Scope 3 emissions** | Category 1 from bills of materials and material factors; categories 4 and 9 from bills of lading: GPS track length, else declared km, else straight line with a detour factor, weighted inside emission zones. Every shipment keeps its full calculation; reports export to CSV. Mode factors are indicative defaults until you set your own. |
| **F8 Shelf stockouts** | In-store cameras post shelf counts (with a per-device key); POS posts hourly sales. For each shelf: units now, demand until the next count, and the shelf's own restock history give a probability of being empty. The alert threshold is calibrated on the workspace's history; a 14-day backtest reports precision, recall and lead time. |

**Platform:** self-service sign-up (Field, National; Global is sales-led), 14-day trials, Paystack / Stripe / invoice billing, roles (owner, admin, analyst, viewer, field agent), invitations, seat and agent limits, scoped API keys with metering, TOTP MFA, OIDC SSO, hash-chained audit log, alert webhooks, sample-data onboarding, DataForge staff console.

## Run it locally

```bash
# backend (Python 3.11+)
cd backend && pip install -e ".[dev]"
python -m trade_intel.cli seed-demo        # Global demo company: demo@tradehub.example / Demo-Password-2026!
                                           # field agent: agent@tradehub.example / same password
python -m trade_intel.cli api --port 8092 --workers 1

# web app (Node 20+), in another terminal
cd web && npm install && npm run dev        # http://localhost:5176 (proxies /api to :8092)
# or build once and let the API serve it:  npm run build  ->  http://localhost:8092
```

The field app is at `/field` (sign in as the agent; on a phone, open it in Chrome and add it to the home screen). The seed prints the workspace slug for the shopper page `/verify/<slug>`.

Full stack with Postgres and the worker: `docker compose -f deploy/docker/docker-compose.yml up --build`.

Tests: `cd backend && python -m pytest -q` (19 tests: tiers and agent limits, roles and tenant isolation, CRDT convergence and owner scoping, every field check, retailer clustering and stable codes, Merkle proofs and tamper detection, cash webhooks and every matching pass, FX and SKU mapping, elasticity recovery, emissions arithmetic, stockout alerts and outcome scoring, sample data).

## Layout

```
backend/trade_intel/   FastAPI app, models, plans, engines (field, retailers, counterfeit, cash, mesh, promotions, emissions, stockout), routers, worker, CLI, demo seed
web/                   React 18 + TypeScript + Vite: marketing site, sign-up, console, field app (PWA), shopper code check
deploy/docker/         Dockerfile (web + API in one image), docker-compose
deploy/k8s/            Kustomize base + staging/production overlays, CI RBAC, deploy script
.github/workflows/     CI/CD: test -> build -> GHCR -> staging -> production
docs/                  DEPLOYMENT, ARCHITECTURE, SECURITY, API (+ openapi.json), screenshots
```

Start with [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md): it lists what to set before going live, including the placeholder prices and the indicative emission factors.
