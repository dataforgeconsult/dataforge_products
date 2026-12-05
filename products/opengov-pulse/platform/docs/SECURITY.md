# Security model

## Tenancy and access
* Every module row has `org_id`; every console query filters on the caller's org from `deps.Ctx`. Tests check that one org cannot read or write another's rows.
* Sessions: signed JWT in an `HttpOnly`, `SameSite=Lax` cookie (`Secure` in production), 12-hour lifetime. Double-submit CSRF: mutating requests must send `x-csrf-token` equal to the `ogp_csrf` cookie.
* API keys: `X-API-Key`, stored as SHA-256 hashes, scoped (`read`, `write`), metered against the plan's monthly quota.
* Roles: viewer < analyst < investigator < admin < owner. Reading whistleblower reports needs investigator or above; creating the channel key needs owner or admin.
* Passwords: scrypt; lockout after repeated failures; TOTP MFA, enforceable per organisation; OIDC SSO with domain allow-list.
* Audit: every write is appended to a hash-chained audit log (each entry includes the previous entry's hash); the console shows chain validity.
* Security headers: CSP, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, HSTS behind TLS.

## Whistleblower channel
| Threat | Control |
|---|---|
| Server operator or database breach reads reports | Reports are encrypted in the reporter's browser: a fresh AES-256-GCM key per report, wrapped with the channel's RSA-OAEP-3072 public key. The server stores only the envelope. Evidence files are inside the encrypted payload. |
| Stolen staff session reads reports | The private key is stored wrapped with AES-GCM under a PBKDF2-SHA256 (310,000 iterations) key derived from the investigators' passphrase. The passphrase never leaves the browser; a session alone gets ciphertext. |
| Reporter identified from metadata | No IP address, user agent or exact time is stored (only the day). Request logging is skipped for `/whistle` paths. The page warns reporters about monitored devices and file metadata. Status is checked with a reference + PIN (PIN stored as a hash). |
| Lost passphrase | By design no one can recover it, including DataForge. Customers must store it in their own vault; rotating to a new key leaves older reports readable only with the old passphrase. |

Residual risks to tell customers: a compromised investigator device, ingress/CDN logs (disable for `/whistle`), and traffic analysis by a network observer.

## Citizen data
* Comments, grievances and rulings pass through `redact()` (phones, emails, ID numbers, addresses) before storage; ruling party names are reduced to initials. The number of redactions is shown to staff.
* Grievance contact details are encrypted (Fernet, `OGP_VAULT_KEY` or a key derived from `OGP_SECRET_KEY`) and never returned by any portal endpoint.
* Small-number suppression: education attendance below `min_group_size`, survey regions below `min_responses`.
* Restricted contracts (`classification=restricted`), unpublished signals, reviewer notes and rulings before `publish_after` are filtered out of every public and open-data response.
* A signal is presented publicly as "a signal for review, not a finding of wrongdoing", with its review status.

## Integrity
* Open-data publications form a hash chain; anyone can call `/api/v1/<slug>/verify/<dataset>`. Tampering with published rows or the chain is detected (tested).
* Payment webhooks are verified (Paystack HMAC-SHA512, Stripe signature with tolerance). USSD/SMS callbacks require a shared secret compared in constant time.

## Rate limits
Per-IP limits on sign-up, login, password reset, the public portal and the keyless open API; per-key quotas on the authenticated API.

## Reporting a vulnerability
Email info@dataforgenigeria.com. Please don't test against customer portals.
