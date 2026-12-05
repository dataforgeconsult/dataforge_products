# API reference

The full machine-readable spec is [`openapi.json`](openapi.json) (also served live at `/api/docs` and `/api/openapi.json`). This page covers the three surfaces people integrate with.

## 1. Open data API (public, no key needed)

Rate-limited per IP (`OGP_PUBLIC_RATE_PER_MINUTE`, default 120/min). Send `X-API-Key` for the higher, metered limit of your plan. Available on National and Sovereign. Licence: CC BY 4.0.

| Method | Path | Returns |
|---|---|---|
| GET | `/api/v1/{slug}/datasets` | Catalogue: every published dataset with version, rows, content hash, freshness and reliability. |
| GET | `/api/v1/{slug}/datasets/{dataset}` | The latest **published snapshot**: exactly the rows that were hashed, with `version`, `published_at`, `content_hash`, `chain_hash`, freshness, reliability and licence. Live, unpublished changes are never served. `?format=csv` for CSV (hash in the `X-Content-Hash` header). 404 until the dataset is first published. |
| GET | `/api/v1/{slug}/executive/spending?department=health&year=2026` | Budget execution totals and by-agency breakdown. |
| GET | `/api/v1/{slug}/verify/{dataset}` | Re-hashes the live data and compares it with the published hash; returns chain validity. |

Datasets: `budget-execution`, `contracts`, `tenders`, `spending-signals`, `bills`, `court-cases`, `grievances`, `projects`, `schools` (only those whose module the customer subscribes to).

```bash
curl https://opengov.dataforgenigeria.com/api/v1/lagos/verify/contracts
{"published":true,"version":1,"matches_published":true,
 "published_hash":"3fb5f6d3…","current_hash":"3fb5f6d3…",
 "chain":{"valid":true,"versions":9,"head":"f4a91b3f…"}}
```

**Checking the chain yourself:** each version's `chain_hash = sha256(prev_chain_hash + content_hash + dataset + version + published_at)`, and `content_hash = sha256(canonical JSON of the rows)`, where canonical means keys sorted, no whitespace and floats rounded to 2 dp. Download a version, hash it, and compare.

## 2. Public portal API (what the portal itself calls)

Anonymous, rate-limited, returns only published/public data. Base: `/api/public/{slug}`.

| Method | Path | Purpose |
|---|---|---|
| GET | `` | Portal profile: name, branding, modules, jurisdictions, agencies, headline figures |
| GET | `/pulse?days=180`, `/budget`, `/contracts?q=&flagged=`, `/anomalies` | Spending |
| GET | `/bills`, `/bills/{id}`, `/members` | Legislature |
| POST | `/bills/{id}/comments` `{text, stance, region}` | Public comment (redacted, moderated unless auto-publish is on) |
| GET | `/courts`, `/rulings?q=` | Courts |
| GET | `/sector/{health\|education\|infrastructure\|defense}` | Sector dashboards |
| GET | `/governance` | Board, decisions, audits |
| POST | `/grievances` `{agency_id, jurisdiction_id, category, description, contact}` | Returns `{code, pin, due_at, agency, redactions}` |
| GET | `/grievances` | Per-agency response league table and categories |
| POST | `/grievances/track` `{code, pin}` | Status and public history |
| GET | `/whistle/key` | Active channel public key (JWK), id, fingerprint |
| POST | `/whistle/reports` `{key_id, envelope:{wrapped_key, iv, ciphertext}, category}` | Returns `{ref, pin}`. The envelope must be encrypted client-side (see `web/src/lib/whistle.ts`). |
| POST | `/whistle/status` `{ref, pin}` | Status updates sent by investigators |
| GET / POST | `/survey` | Active survey and results / submit `{survey_id, answers:{qid:1-5}, jurisdiction_id}` |
| GET | `/data` | Catalogue, chain status and missing-data flags |
| POST | `/data/flags` `{dataset, record_id, reason}` | Flag a record as wrong |

### USSD and SMS (Sovereign)

Point your aggregator at:

* `POST /api/public/{slug}/ussd?key=<OGP_USSD_SHARED_SECRET>`, form fields `sessionId`, `phoneNumber`, `text` (Africa's Talking format: `text` is the `*`-joined input so far). Replies start with `CON` (continue) or `END`.
  ```
  CON Federal Republic Transparency
  1. Report a problem
  2. Check a complaint
  3. Rate a public service
  ```
* `POST /api/public/{slug}/sms?key=<OGP_SMS_SHARED_SECRET>`, fields `from` + `text` (or `From` + `Body`). Commands: `COMPLAIN <AGENCY CODE> <message>`, `STATUS <code>`. The response body is the reply text to send back.

The secret can also be sent as an `X-Gateway-Key` header. A missing secret returns 503; a wrong one returns 403.

## 3. Console API (your organisation's data)

Authenticate with a session cookie (browser) or an API key from *Settings → API keys*:

```bash
curl -H "X-API-Key: ogp_live_…" https://opengov.dataforgenigeria.com/api/c/executive/anomalies
```

Keys with the `write` scope can load data and act on records. Browser sessions must send `x-csrf-token` (the value of the `ogp_csrf` cookie) on writes.

| Area | Endpoints |
|---|---|
| Overview & structure | `GET /api/c/overview`, `GET /api/c/structure`, `POST /api/c/agencies`, `POST /api/c/jurisdictions`, `POST /api/c/sample-data` |
| Executive | `GET /executive/budget?year=`, `GET /executive/contracts?q=&min_score=`, `GET /executive/vendors`, `GET /executive/templates`, `POST /executive/upload` (multipart `kind` + `file`: `budget`, `contracts`, `payments`, `vendors`, `reference_prices`), `POST /executive/detect`, `GET /executive/anomalies`, `POST /executive/anomalies/{id}` `{status, note, publish}` |
| Legislative | `GET/POST /legislative/bills`, `GET /legislative/bills/{id}`, `POST /legislative/bills/{id}/stage`, `POST /legislative/bills/{id}/votes`, `PATCH /legislative/bills/{id}/comments?open=`, `GET /legislative/members`, `GET /legislative/comments`, `POST /legislative/comments/{id}` |
| Judicial | `GET /judicial/performance`, `GET/POST /judicial/rulings`, `POST /judicial/cases/upload` |
| Sectors | `GET /health`, `GET /education`, `GET /infrastructure`, `GET /defense` |
| Documents & governance | `GET/POST /documents`, `POST /documents/{id}/publish`, `GET /governance`, `POST /governance/board` |
| Grievances | `GET /grievances?status=`, `PATCH /grievances/{id}` `{status, agency_id, note, public_note}` |
| Whistleblower | `GET/POST /whistle/key`, `GET /whistle/reports`, `POST /whistle/reports/{id}` `{status, message}`. Reports come back as ciphertext; decrypt them client-side with the channel private key. |
| Scorecard | `GET /scorecard`, `POST /scorecard/surveys` |
| Open data | `GET /opendata`, `POST /opendata/{dataset}/publish`, `GET /opendata/{dataset}/verify`, `POST /opendata/flags/{id}` |
| Branding | `PATCH /branding` `{brand_color, logo_url, intro}` (white label: Sovereign) |

Paths in this table are relative to `/api/c`. Platform endpoints (auth, MFA, SSO, team, API keys, billing, audit, admin) are the same as in the other DataForge suites; see `openapi.json`.

## Errors

JSON `{"detail": "…"}` with standard status codes: 401 not signed in, 402 module not on your plan, 403 role, 404, 409 conflict, 422 validation, 429 rate limit (with `Retry-After`).
