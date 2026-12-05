# API reference

The full spec is [`openapi.json`](openapi.json) (live at `/api/docs` and `/api/openapi.json`). Amounts are in **kobo** (minor units) unless a field says otherwise.

## Authentication
* **Console API** `/api/c/*`: a browser session (writes need `x-csrf-token` = the `tih_csrf` cookie) or `X-API-Key: tih_xxxxxxxx_…` from *Settings → API keys*. Keys are scoped to modules (`field`, `retailers`, `counterfeit`, `cash`, `mesh`, `promotions`, `emissions`, `stockout`) and `write`, and metered against the plan's monthly quota.
* **Webhooks, edge devices and the shopper check** have their own authentication (below).

## Field app sync (F1)
Used by `/field` with an agent's session.

| Method | Path | |
|---|---|---|
| GET | `/api/c/field/me` | The agent, their territory, the product list and today's totals. |
| POST | `/api/c/field/sync/push` | `{device_id, ops: [{collection: "captures", id, field, value, hlc}]}` (or `{…, delete: true}`); max 5,000 ops. Returns `{applied, superseded, rejected, server_clock, projected}`. |
| GET | `/api/c/field/sync/pull?device_id=&since=` | The agent's own documents changed since `since`, plus server status (`ok` / `flagged` / `cleared` / `rejected`) for each. |

`hlc` is `"<epoch ms, 13 digits>:<counter, 4 digits>:<device>"`. Capture fields: `kind` (order, visit, stock), `retailer_name`, `retailer_phone`, `retailer_type`, `lat`, `lon`, `accuracy_m`, `captured_at` (ISO), `lines` (`[{sku, qty, price_minor}]`), `photo_hash`, `note`, `scans` (batch codes), `submitted`. A capture is projected and checked when `submitted` is true.

Console: `GET /field/overview`, `GET /field/captures?status=&agent_id=`, `POST /field/captures/{id}/review {status: cleared|rejected, note}`, `GET /field/agents`, `POST /field/rescore`.

## Master data
`GET/POST /regions`, `POST /agents` (`{code, name, phone, email, region_id, wallets: [{provider, account}], active}`; 402 past the plan's agent limit), `POST /agents/upload`, `GET /products`, `POST /products/upload` (prices in naira in the file), `GET /stores`, `GET /templates`, `POST /sample-data`, `GET /overview`.

## Retailers (F2)
`GET /retailers/stats`, `GET /retailers?q=&min_trust=`, `GET /retailers/{id}`, `POST /retailers/resolve`, `GET /retailers/reviews`, `POST /retailers/reviews/{id} {decision: merged|separate}`, `POST /retailers/upload` (multipart `source`, `file`: `ref, name, phone, lat, lon, area, type`).

## Counterfeit (F3)
Console: `GET /counterfeit/stats`, `GET /counterfeit/alerts?status=open|confirmed_fake|false_alarm`, `POST /counterfeit/alerts/{id} {status, note, agent_id}`, `POST /counterfeit/registries` (multipart `name`, `plant`, `file`: `code, sku, produced_at, expires_at, units, region`), `POST /counterfeit/scans {code, lat, lon, place, scanned_at, source}`, `GET /counterfeit/verify/{code}` (verdict, Merkle proof and root).

Shopper check, no authentication, rate-limited per IP:
```
GET /api/public/{workspace}/verify?code=NG-12345-X[&lat=6.452&lon=3.395&place=…]
{"brand": "…", "code": "NG-12345-X", "verdict": "genuine", "message": "This code was issued by the manufacturer.", "product": "…", "expires_at": "…", "reported": false}
```
Verdicts: `genuine`, `expired`, `unknown`, `conflict`, `diverted`, `over_scanned`, `tampered`.

## Cash (F4)
Console: `GET /cash/summary?days=`, `GET /cash/ledger?status=`, `GET /cash/exceptions`, `POST /cash/exceptions/{id}/resolve {resolution: accepted|written_off|recovered, note}`, `POST /cash/declarations {agent_id, amount_minor, channel: paga|opay|bank|cash_pickup, reference, declared_at}`, `POST /cash/events/upload` (multipart `provider`, `file`: `reference, amount, account, received_at, narration`, amount in naira), `POST /cash/reconcile`, `GET /cash/pickups`, `GET /cash/integrations`, `POST /cash/integrations/{paga|opay|bank}/secret` (admin; returns the secret once).

Webhook:
```
POST /api/hooks/money/{workspace}/{paga|opay|bank}
X-Signature: <hex HMAC-SHA512(raw body, secret)>
{"reference": "P-1029", "amount": 150000.00, "payerPhoneNumber": "+2348030000007", "transactionDate": "2026-12-05T16:40:00Z", "narration": "Remit AG-7"}
-> {"received": 1, "duplicates": 0}
```
A JSON array of events is also accepted. The agent is found by wallet number or an agent code (`AG-7`) in the narration. Only NGN is reconciled.

## Data mesh (F5)
`GET /mesh/stats`, `GET /mesh/catalogue`, `POST /mesh/domains {name, brand, owner, source_system, currency}`, `POST /mesh/products {domain_id, slug, title, kind: sales|inventory, freshness_sla_hours}`, `POST /mesh/products/{id}/load` (multipart file; sales: `date, sku, name, market, warehouse, revenue, cost, units, currency`; inventory: `date, sku, name, warehouse, stock_units, daily_demand`), `POST /mesh/products/{id}/certify` (422 with the reasons if it doesn't meet the bar), `GET /mesh/skus?unmapped=`, `PATCH /mesh/skus/{id} {sku_global}`, `GET/POST /mesh/fx {currency, to_base}`, `GET /mesh/saved/{top_skus|margin_by_brand|stock_cover|monthly_trend}`.

```
POST /api/c/mesh/query
{"metrics": ["revenue", "margin_pct"], "group_by": ["brand", "market"], "filters": {"days": 90, "brand": ["Accra Pantry"]}, "certified_only": true}
-> {"columns": [...], "rows": [...], "facts": 3454, "ms": 41.2}
```
Metrics: `revenue, units, cost, margin, margin_pct, stock_cover_days`. Dimensions: `brand, market, sku, warehouse, month`. Filters: any dimension, `from`, `to` (dates), `days`.

## Promotions (F6)
`GET /promotions`, `POST /promotions/train`, `POST /promotions/simulate {sku, region_id, depth: 0-0.6, days}` → baseline vs promotion units, revenue, margin, uplift, the curve 0-40% and the recommended depth; `POST /promotions {sku, region_id, depth, starts, ends, name}`.

## Emissions (F7)
`GET /emissions/footprint?year=`, `GET /emissions/report.csv?year=`, `GET /emissions/shipments`, `GET /emissions/shipments/{id}` (with the full calculation), `POST /emissions/shipments/upload` (`bol, batch_code, sku, leg, mode, origin, destination, weight_kg, units, departed_at, declared_km, route` with `route` as `lat lon;lat lon;…`, or `origin_lat, origin_lon, dest_lat, dest_lon`), `GET/POST /emissions/materials`, `POST /emissions/factors {factors: {road, rail, sea, air}, source}` (admin; recalculates every shipment).

## Stockouts (F8)
Console: `GET /stockout`, `POST /stockout/predict`, `POST /stockout/train`, `GET /stockout/backtest?days=`, `POST /stockout/alerts/{id} {status: acknowledged|restocked}`, `GET /stockout/shelf?store_id=&sku=`, `POST /stockout/pos/upload` (`store, sku, hour, units`), `GET/POST /stockout/devices {store_id, code}` (admin; returns the device key once).

Edge device:
```
POST /api/edge/{workspace}/observations
X-Device-Code: CAM-ST-01
X-Device-Key: <key>
{"observations": [{"sku": "KF-50CL-12", "units_visible": 7, "capacity": 36, "confidence": 0.94, "observed_at": "2026-12-05T15:05:00Z"}]}
-> {"accepted": 1}
```

## Errors
JSON `{"detail": "…"}`: 401 not signed in / bad signature or device key, 402 trial ended, account suspended or over the agent limit, 403 module not on the plan or role not allowed, 404, 409, 422 validation (with the reason), 429 rate limit or API quota.
