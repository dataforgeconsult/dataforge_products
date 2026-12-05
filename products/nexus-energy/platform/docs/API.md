# API reference

The full spec is [`openapi.json`](openapi.json) (live at `/api/docs` and `/api/openapi.json`). Console paths below are relative to `/api/c`. Volumes are in mscf, bbl, m³/h, litres and kWh as named; Revenue-Shield money is in **kobo** (`*_minor`), Flare-Guard and Fuel-Chain values are in **US dollars** (`*_usd`).

## Authentication
* **Console API** `/api/c/*`: a browser session (writes need `x-csrf-token` = the `nxe_csrf` cookie) or `X-API-Key: nxe_…` from *Settings → API keys*. Keys are scoped to modules (`optimus`, `reservoir`, `flare`, `sentinel`, `fuelchain`, `revenue`) and `write`, and metered against the plan's monthly quota.
* **Devices** post to `/api/ingest/<workspace>/<stream>` with `X-Device-Code` and `X-Device-Key` (issued with `POST /devices`, shown once).

## Device ingest
`POST /api/ingest/{workspace}/{stream}` with `{"rows": [ … ]}` (up to `NXE_INGEST_MAX_BATCH` rows). Returns `{accepted, rejected}`; unknown assets, stations, tankers or meters and unreadable values are counted as rejected, not stored.

| Stream | Device kind | Row |
|---|---|---|
| `readings` | `scada` | `{asset: "P-101A", sensor: "vibration_mm_s", ts: ISO-8601, value}` |
| `flow` | `flow`, `scada` | `{station: "TDL-MP1", ts, pressure_bar, flow_m3h}` |
| `das` | `das` | `{pipeline: "TDL-1", km, ts, duration_s, energy_db, dominant_hz}` (classified on arrival) |
| `gps` | `tracker` | `{tanker: "TK-07", ts, lat, lon, speed_kmh, valve_open}` |
| `meter` | `meter_headend` | `{meter: "0142…", ts, kwh, neutral_mismatch}` (5- or 15-minute intervals; rolled up per day, local time UTC+1) |
| `tamper` | `meter_headend` | `{meter, ts, kind: cover_open \| magnet \| reverse_energy \| neutral_missing \| power_off}` |

Public: `GET /api/public/{workspace}/ledger` → `{organisation, valid, entries, head, broken_at, public_key}` (rate-limited per IP).

## Workspace
`GET /overview`, `POST /sample-data` (admin), `GET /templates`, `GET /templates/{key}.csv`, `GET|POST /facilities` (`{code, name, kind: field|flow_station|terminal|depot|plant|network, lat, lon, radius_m, oil_bpd_class}`; **402** past the plan's facility limit), `POST /facilities/upload`, `GET|POST /devices` (`{code, kind: scada|flow|das|tracker|meter_headend, facility_id}`), `DELETE /devices/{code}`, `POST /wells/upload`, `POST /production/upload` (`well, day, oil_bbl, gas_mscf, water_bbl, hours_on, potential_bbl, downtime_cause`).

## Optimus-PROD
`GET /optimus` (counts and the active model's metrics), `GET /optimus/assets`, `GET /optimus/assets/{id}` (21 days of 6-hourly means per sensor, events, work orders), `POST /optimus/score`, `POST /optimus/train`, `GET /optimus/work-orders?status=open|done|cancelled`, `POST /optimus/work-orders/{id} {status: scheduled|done|cancelled, note, failure_found}`, `GET /optimus/production?days=30&oil_price_usd=75`, uploads `POST /optimus/assets/upload` (`tag, name, kind, facility, criticality, limits` as `sensor:alarm:trip;…`, `parts` as `a;b`), `/optimus/readings/upload`, `/optimus/events/upload` (`asset, kind: failure|trip|maintenance, at, mode, note`).

## Reservoir AI
`GET /reservoir`, `GET /reservoir/catalogue`, `GET /reservoir/wells`, `POST /reservoir/las` (multipart LAS 2.0), `POST /reservoir/seismic/upload` (multipart `field_id`, file `x_km, y_km, amplitude`; replaces the field's grid), `GET /reservoir/declines`, `GET /reservoir/decline/{well_id}?months=36` (history, P10/P50/P90 forecast, parameters, EUR, backtest; 422 with under 8 months), `GET /reservoir/prospectivity/{field_id}` (grid mean and std, wells, ranked targets, leave-one-out validation; 422 without a grid and 6 wells with 60 days of production).

## Flare-Guard
`GET /flare`, `GET /flare/trend?days=120`, `GET /flare/monthly?period=YYYY-MM`, `GET /flare/reconcile?days=90`, `GET /flare/options/{facility_id}?gas_price_usd_mmbtu=2.5&power_usd_mwh=90`, `GET|POST /flare/reports` (`{facility_id, period}` creates or refreshes a draft), `POST /flare/reports/{id}/status {status: approved|submitted}` (admin; approve before submit), `GET /flare/reports/{id}.csv`, `GET /flare/credits`, `POST /flare/credits/{id} {action: verify|issue|sell|retire, serial, price_usd, buyer}` (issue needs a serial, sell a price and buyer), `POST /flare/credits/estimate?period=YYYY-MM`, `POST /flare/projects`, `GET|POST /flare/stacks`, uploads `/flare/flaring/upload` (`stack, day, flared_mscf, gas_produced_mscf, oil_bbl`), `/flare/satellite/upload` (`day, lat, lon, radiant_heat_mw, source`).

## Sentinel-PIPE
`GET /sentinel`, `GET /sentinel/network` (pipelines, stations with latest reading, open events), `GET /sentinel/events?kind=leak|interference|corrosion&status=open|…`, `POST /sentinel/events/{id} {status: dispatched|confirmed|false_alarm|resolved, note}`, `GET /sentinel/pipelines/{id}/trace?hours=6`, `GET /sentinel/pipelines/{id}/corrosion`, `POST /sentinel/scan`, `POST /sentinel/pipelines` (`{code, name, route: [[lat, lon], …], stations: [{code, km}], mop_bar, nominal_wall_mm, min_wall_mm, …}`), uploads `/sentinel/flow/upload`, `/sentinel/das/upload`, `/sentinel/ili/upload` (multipart `pipeline`, `run_date`, file `km, wall_mm`).

## Fuel-Chain
`GET /fuel`, `GET /fuel/trips?status=in_transit|settled|disputed`, `GET /fuel/trips/{code}` (pings, flags, settlement, ledger entries), `POST /fuel/trips {tanker, depot, station, product: PMS|AGO|DPK, litres}`, `POST /fuel/trips/{code}/deliver {received_l}`, `POST /fuel/trips/{code}/resolve {outcome: carrier_liable|accepted_shortage|measurement_error, note}`, `GET /fuel/ledger`, `GET /fuel/ledger/verify`, `GET /fuel/ledger/export.json` (entries + public key), `POST /fuel/optimise {depot, demand: {station_code: litres}, capacity_l}`, `GET /fuel/fleet`, uploads `/fuel/gps/upload`, `/fuel/stations/upload`, `/fuel/tankers/upload`.

**Verifying an export independently:** for each entry, build the JSON object `{"seq", "kind", "ref", "payload", "prev": prev_hash, "at": created_at}` with sorted keys and compact separators; its SHA-256 must equal `hash`, `prev_hash` must equal the previous entry's `hash` (64 zeros for the first), and `signature` must verify against that byte string with the Ed25519 `public_key_ed25519`.

## Revenue-Shield
`GET /revenue`, `GET /revenue/meters?q=&min_score=`, `GET /revenue/meters/{id}`, `GET /revenue/balance?days=30`, `GET /revenue/collections`, `POST /revenue/score`, `GET /revenue/inspections?status=queued|assigned|done`, `POST /revenue/inspections/build`, `POST /revenue/inspections/auto-assign`, `POST /revenue/inspections/{id}/assign {agent_id}`, `GET|POST /revenue/inspectors`, uploads `/revenue/meters/upload` (`meter_no, customer, tariff` as `<band A–E>-<R|C|D>`, `zone, transformer, lat, lon, payment`), `/revenue/intervals/upload`, `/revenue/tamper/upload`, `/revenue/transformer-energy/upload` (`transformer, day, kwh_out`), `/revenue/bills/upload` (`meter, period, kwh, amount, paid, paid_at`, amounts in naira).

## Inspection app sync
Used by `/field` with an inspector's session.

| Method | Path | |
|---|---|---|
| GET | `/field/me` | The inspector, organisation and today's counts. |
| GET | `/field/sync/pull?device_id=&since=` | The inspector's assigned jobs changed since `since`, with each job's status. |
| POST | `/field/sync/push` | `{device_id, ops: [{collection: "inspections", id: <job code>, field, value, hlc}]}`; max 5,000 ops. Returns `{applied, superseded, rejected, server_clock, projected}`. |

`hlc` is `"<epoch ms, 13 digits>:<counter, 4 digits>:<device>"`. Fields a phone may write: `result` (`theft_confirmed`, `faulty_meter`, `no_issue`, `no_access`), `findings`, `recovered_minor`, `lat`, `lon`, `accuracy_m`, `photo_hash`, `done_at`, `note`, `submitted`. The result is applied to the inspection when `submitted` is true.
