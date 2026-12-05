# Architecture

```
 agents' phones ─► /field (PWA: IndexedDB outbox, HLC-stamped ops) ──► /api/c/field/sync/push|pull ─┐
 staff browsers ─► /app (React console) ───────────────────────────► /api/c/*  (session + CSRF / X-API-Key)
 Paga / OPay / bank ─► /api/hooks/money/<ws>/<provider>  (HMAC-SHA512, per-org secret) ──────────┤  FastAPI (tih api)
 store cameras ─► /api/edge/<ws>/observations  (device code + key) ─────────────────────────────┤
 shoppers ─► /verify/<ws> ─► /api/public/<ws>/verify?code=  (rate-limited, anonymous) ──────────┘
                                         │
                              PostgreSQL (every row carries org_id) ◄── tih worker (15 min / hourly / nightly)
```

## Backend (`backend/trade_intel`)

| Area | Files | Notes |
|---|---|---|
| Platform | `settings`, `db`, `plans`, `security`, `deps`, `services`, `billing`, `routers/auth`, `routers/org`, `routers/admin`, `routers/public` | Shared DataForge core: organisations, users, memberships, invitations, API keys, metering, invoices, hash-chained audit log. `deps.module(id)` gates every module route on the plan; the `agent` role can only reach the field module. |
| Master data | `db.Region`, `Product`, `Agent`, `Store` | Shared by every module: territories (centre + radius), the product master (global SKUs, price, cost, weight), agents (email link to a user, Paga/OPay wallets), stores. |
| F1 Field | `engines/field.py` | `push` applies field-level ops (`collection`, `id`, `field`, `value`, `hlc`) with last-writer-wins per field; documents are owned by the agent who created them; unknown fields and clocks more than 5 min ahead are rejected; concurrent pushes from one phone retry on a uniqueness race. Submitted documents are projected into `captures` and scored (`_score`): weights add to a 0-100 risk, 40+ is flagged. |
| F2 Retailers | `engines/retailers.py` | Incremental placement on each capture/import (`_place`) plus a full union-find re-clustering (`resolve`) that keeps the oldest retailer code in each cluster and moves captures from merged codes. Survivorship: most frequent name, most frequent phone, median coordinates. Trust = sources + visits + phone + location stability + history. |
| F3 Counterfeit | `engines/counterfeit.py`, `common.merkle_*` | Leaf `sha256("leaf\|code\|sku\|expiry")`, nodes `sha256("node\|" + left + right)`, odd nodes paired with themselves. `verify_code` recomputes the leaf from the stored row and the root from all leaves. Scan checks run in the request (or in the sync projection for agents' scans); one open alert per code and kind. |
| F4 Cash | `engines/cash.py` | `normalise` adapts provider payloads; references are unique per provider, so retried webhooks are idempotent. `reconcile` runs four passes per agent, then ages out unmatched items. |
| F5 Mesh | `engines/mesh.py` | `MeshDomain` → `DataProduct` → `MeshFact` (harmonised: period, brand, market, local SKU, warehouse, revenue/cost in reporting currency, units, stock, daily demand); `SkuMap` local→global. Reloads replace the periods in the file. Queries run in pandas over the facts (fine to tens of millions of rows on a large pod; beyond that, point the same semantic layer at a warehouse). |
| F6 Promotions | `engines/promotions.py` | Least-squares log-linear model per SKU × territory, 14-day holdout for MAPE, elasticity clipped to [-4, -0.2]; coefficients stored as a model artifact and cached in memory. |
| F7 Emissions | `engines/emissions.py` | `calculate` stores the full working in `Shipment.calc`. Factors: org setting `emission_factors` overrides the indicative defaults; changing them recalculates every shipment. |
| F8 Stockouts | `engines/stockout.py` | `_state` per shelf: last count minus POS sales since, hourly demand profile (14 days), window until the next count (from the shelf's own count schedule, max 6 h), Poisson tail × chance of no restock (learned per shelf and count hour). A gradient-boosting classifier is trained nightly and only used if it beats the rule on held-out windows. Threshold: org setting, else the lowest reaching 80% precision with 10+ alerts, else best F1. `backtest` replays history without storing anything. |
| Routers | `routers/console.py`, `routers/inbound.py` | Console (`/api/c`) for staff and API keys; inbound for webhooks, edge devices and the shopper check. |

## Web (`web/`)

React 18 + TypeScript + Vite, no UI framework. Schibsted Grotesk; adire indigo `#28336e` as primary, danfo yellow `#f2b100` only for "live"/in-transit, red for alerts, green for fine. Charts are hand-built SVG.

* `pages/Public.tsx`: landing (a one-day trace through every module), pricing, sign-up, login, legal.
* `pages/Console.tsx`: overview, master data, one page per module, with review modals.
* `pages/Field.tsx` + `lib/fieldstore.ts` + `public/sw.js`: the field app. The service worker caches the app shell and assets; the agent's profile and product list are cached in IndexedDB, so the app opens and records with no signal. One sync runs at a time.
* `pages/Verify.tsx`: the shopper code check.

## Plans

| | Field | National | Global |
|---|---|---|---|
| Modules | F1 field, F2 retailer ID, F3 counterfeit | + F4 cash, F5 mesh | All eight |
| Agents / team seats | 200 / 15 | 3,000 / 60 | unlimited |
| Paga/OPay webhooks | – | ✓ | ✓ |
| SSO | – | ✓ | ✓ |
| Sign-up | self-serve, 14-day trial | self-serve, 14-day trial | sales-led |
