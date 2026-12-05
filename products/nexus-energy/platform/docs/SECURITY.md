# Security model

## Tenancy and access
* Every module row has `org_id`; every query filters on the caller's organisation. Tests check one organisation can't read another's rows.
* Sessions: signed JWT in an `HttpOnly`, `SameSite=Lax` cookie (`Secure` in production). Double-submit CSRF: writes must send `x-csrf-token` equal to the `nxe_csrf` cookie.
* API keys: `X-API-Key`, stored as SHA-256 hashes, scoped per module and `write`, metered against the plan's monthly quota.
* Roles: field inspector < viewer < analyst < admin < owner. **Field inspectors** reach only the inspection app endpoints (`/api/c/field/*`): they pull the jobs assigned to them and push results for those jobs. They can't open the console, meter lists, other inspectors' jobs or any other module, can't create jobs, and can't change the office fields of a job (meter, customer, reason). Reassigning a job removes it from the previous inspector's account.
* Passwords: scrypt; sign-in attempts limited per email and per IP (15-minute window); TOTP MFA (enforceable per organisation, secrets encrypted with a key derived from `NXE_SECRET_KEY`); OIDC SSO with domain allow-list.
* Audit: every write is appended to a hash-chained audit log, including work-order updates, incident decisions, trip settlements and dispute resolutions, report approvals, credit actions, device keys and setting changes.
* Headers: CSP (`default-src 'self'`), `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, HSTS behind TLS, `Permissions-Policy` allowing camera and geolocation for this origin only.

## Machine endpoints
| Endpoint | Authentication |
|---|---|
| `/api/ingest/<ws>/<stream>` | `X-Device-Code` + `X-Device-Key`; only the SHA-256 of the key is stored, compared in constant time. Each device kind may send only its own streams (a tracker can't post meter reads). At most 600 requests per device per minute and `NXE_INGEST_MAX_BATCH` rows per request. Keys can be revoked from the console. |
| `/api/public/<ws>/ledger` | None; rate-limited per IP. Returns only the chain status, entry count, head hash and the public key, no entry contents. Only for organisations with Fuel-Chain. |
| `/api/hooks/billing/*` | Paystack HMAC-SHA512; Stripe signature with a 5-minute tolerance. |

## Integrity
* **Signed ledger.** Fuel-Chain trip events, flare report approvals and carbon credit actions are appended to a per-organisation ledger. Each entry's hash covers `{seq, kind, ref, payload, prev, at}` in canonical JSON including the previous entry's hash, and the entry is signed with an Ed25519 key derived from `NXE_SECRET_KEY` and the organisation ID. Changing, removing or reordering any entry breaks verification from that point (tested). The public key is published so an export can be checked without the platform.
* **Inspection sync.** Operations carry hybrid logical clock stamps; merges are last-writer-wins per field and deterministic, so replaying a batch changes nothing (tested). Unknown fields, unknown jobs and clocks more than 5 minutes ahead are rejected.
* **Files.** Every catalogued dataset keeps its SHA-256, so a log or production file can be matched to the version analysed.

## Personal data
* **Inspectors:** location is recorded only with each result submitted, to show the visit happened at the meter; the app doesn't track inspectors between jobs. Photos never leave the phone: only a SHA-256 fingerprint is sent.
* **Electricity customers:** names, meter numbers, consumption and payments are processed for the distribution company that loaded them. Theft scores are indicators for inspection, not findings.
* **Tanker crews:** trip GPS is processed for the marketer operating the trip; positions outside trips are not linked to a trip.
* **Request logs** carry method, path, status and a request ID; no bodies.

## What the platform does not decide
Failure probabilities, leak and interference alarms, satellite discrepancies, trip disputes and theft scores are indicators for a person to review. Decisions are recorded with the person's name and note.

## Reporting a vulnerability
Email info@dataforgenigeria.com.
