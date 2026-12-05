# Architecture

```
 SCADA / historian ─┐
 DAS interrogator  ─┤ /api/ingest/<ws>/<stream>  (device code + key) ──────────────┐
 tanker trackers   ─┤                                                              │
 meter head-ends   ─┘                                                              │
 staff browsers ─► /app (React console) ─► /api/c/*  (session + CSRF / X-API-Key) ─┤  FastAPI (nxe api)
 inspectors' phones ─► /field (PWA: IndexedDB outbox, HLC ops) ─► /api/c/field/sync ┤
 carriers, auditors ─► /api/public/<ws>/ledger  (rate-limited) ────────────────────┘
                                          │
                  PostgreSQL (every row carries org_id) ◄── nxe worker (2 min / 15 min / hourly / nightly)
```

## Backend (`backend/nexus_energy`)

| Area | Files | Notes |
|---|---|---|
| Platform | `settings`, `db`, `plans`, `security`, `deps`, `services`, `billing`, `routers/auth`, `routers/org`, `routers/admin`, `routers/public` | Shared DataForge core: organisations, users, memberships, invitations, API keys, metering, invoices, hash-chained audit log. `deps.module(id)` gates every module route on the plan; the `agent` (field inspector) role can only reach Revenue-Shield, and the console router additionally keeps inspectors to `/api/c/field/*`. |
| Shared data | `db.Facility`, `Device`, `LedgerEntry`, `Agent`, `SyncDoc`, `SyncDevice` | Facilities (counted by the plan), devices with hashed keys, the signed ledger (`engines/common.ledger_append / ledger_verify`), inspectors and their sync documents. |
| Optimus-PROD | `engines/optimus.py` | Features per sensor at time *t* use only earlier data: median/MAD baseline over days 30–14, last-24 h level as a z-score, 7-day slope, ratio to alarm, days to trip at the current slope. Rule probability is a logistic blend; `train` builds labelled windows (failure within 7 days) every 2 days over 140 days and keeps a gradient-boosting model only if its held-out AUC beats the rule's by 0.02. `score` blends model and rule, writes health, probability, RUL and drivers, and opens one work order per asset. `production` computes deferment against well-test potential and flags chronic downtime, under-performance and rising water cut. |
| Reservoir AI | `engines/reservoir.py` | `parse_las` (LAS 2.0 sections, null handling), `petrophysics` (porosity from PHIE/PHIT/NPHI or density, Archie Sw with Rw from settings, GR Vsh, pay cut-offs 0.12/0.5/0.4). `decline`: monthly uptime-corrected rates from the peak, `scipy.optimize.curve_fit` on Arps hyperbolic (b ≤ 1.5), 200 residual-bootstrap refits for P10/P90, 6-month backtest, EUR to the economic limit. `prospectivity`: scikit-learn `GaussianProcessRegressor` (constant × anisotropic RBF + white noise) on standardised (x, y, attribute) against log first-90-day rate; leave-one-out with the fitted kernel; targets ranked by P(beat field median) at least 600 m from any well and 800 m from each other. |
| Flare-Guard | `engines/flare.py` | `attribute` assigns detections to the nearest stack within 1 km and calibrates mscf/MW (least squares through the origin on the 20th–95th percentile of matched days; default 95 below 10 days). `reconcile`, `monthly` (intensity, penalty, satellite variance on seen stack-days only, tCO₂e), `generate_report` / `set_report_status` / `report_csv`, `options` (screening economics), `estimate_credits` and `credit_action` (lifecycle enforced, every step on the ledger). |
| Sentinel-PIPE | `engines/sentinel.py` | `detect_leaks`: per neighbouring station pair, 3-minute rolling flow means, imbalance over the threshold for N minutes with pressure falling at both ends; location `L·dP_down/(dP_up+dP_down)`; de-duplicated within 2 h. `classify`: Gaussian likelihood over (log duration, energy, log frequency) per class. `detect_interference`: ≥2 tapping/digging events within 200 m and 2 h. `corrosion` / `forecast_corrosion`: minimum wall per 100 m bin, rate between first and last run, merged into features. |
| Fuel-Chain | `engines/fuelchain.py` | `load` (capacity and one-trip-per-tanker checks), `ingest_pings` (attached to the live trip), `analyse` (corridor distance by point-to-polyline, stops ≥ N minutes outside geofences, valve openings outside the station, 45-minute gaps), `deliver` (tolerance, value at `PRICES` or org prices, settled/disputed on the ledger), `resolve`, `optimise` (whole-tanker runs, angular sweep into loads, nearest neighbour, 2-opt). |
| Revenue-Shield | `engines/revenue.py`, `engines/field.py` | `ingest_intervals` rolls 5-minute reads into `MeterDay` (kWh, night kWh, max kW, zero and neutral-mismatch counts, 24 hourly values). `score`: rules over the last 30 days vs the prior 60, peers on the same transformer and band, transformer loss; Isolation Forest bonus. `balance`, `build_queue` (expected recovery = gap × 30 × back-billing months × tariff × probability), `assign` / `auto_assign` (writes the job into the inspector's sync documents), `apply_result` (called from the sync projection), `risk`, `collections`. `field.py` is the last-writer-wins CRDT shared with the phone. |
| Routers | `routers/console.py`, `routers/inbound.py` | Console (`/api/c`) for staff and API keys; inbound for device ingest and the public ledger check. |

## Web (`web/`)

React 18 + TypeScript + Vite, no UI framework. Public Sans; petrol teal `#0f5f63` for structure and action, flare amber `#f08c00` only for flaring, live readings and product in transit, red for alarms, green for within limits. Charts and drawings (pipeline line view, trip maps, prospectivity grid, delivery runs) are hand-built SVG.

* `pages/Public.tsx`: landing (the value chain drawn as a process schematic, one node per module), pricing, sign-up with module choice, login, legal.
* `pages/Console.tsx`: overview, facilities & data, Optimus-PROD, Reservoir AI.
* `pages/Operations.tsx`: Flare-Guard, Sentinel-PIPE, Fuel-Chain, Revenue-Shield.
* `pages/Field.tsx` + `lib/fieldstore.ts` + `public/sw.js`: the inspection app. The service worker caches the app shell; the inspector's profile and jobs are kept in IndexedDB, so it opens and records with no signal. One sync runs at a time.

## Plans

| | Modules | Suite | Enterprise |
|---|---|---|---|
| Modules | any 2 of 6 | any 4 of 6 | all 6 |
| Facilities / team seats | 3 / 25 | 15 / 150 | unlimited |
| SSO | – | ✓ | ✓ |
| On-premise | – | – | ✓ |
| Sign-up | self-serve, 14-day trial | self-serve, 14-day trial | sales-led (evaluation workspace on sign-up) |
