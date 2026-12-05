# Security and compliance

| Area | Control |
|---|---|
| Passwords | scrypt (N=2^14, r=8), minimum 10 chars with 3 character classes, common-password and email-name checks; reset links single-use, 1 hour; no account enumeration. |
| Sessions | HS256 JWT in an `HttpOnly`, `SameSite=Lax`, `Secure` (prod) cookie; double-submit CSRF token required for every cookie-authenticated write. |
| MFA / SSO | TOTP (RFC 6238) per user; organisations can require MFA; OIDC authorization-code flow with nonce, signed state and JWKS verification; allowed e-mail domains. |
| API keys | `dfre_<prefix>_<secret>`, only SHA-256 stored, scoped to solutions and read/write, revocable, last-used tracking, metered quota, per-key rate limit. |
| Abuse | Rate limits on sign-in (per email and IP), sign-up, password reset, sales form and API keys. |
| Tenant isolation | Every query is scoped by `org_id` from the authenticated context; tests assert cross-tenant reads return 404. |
| PII | Names, phones and owner identities are tokenised before storage; originals live Fernet-encrypted in the vault; reveal is policy- and consent-checked and audited; erasure crypto-shreds. |
| Integrity | Land titles on a signed hash-chained ledger; audit log hash-chained per organisation (Audit log page shows chain status). |
| Webhooks | Paystack HMAC-SHA512, Stripe `t=/v1=` HMAC-SHA256 with 5-minute tolerance, Twilio HMAC-SHA1 request signatures. |
| Transport / browser | HSTS (when `DFRE_COOKIE_SECURE`), CSP `default-src 'self'`, `X-Frame-Options: DENY`, `nosniff`, strict referrer policy. |
| Runtime | Non-root UID 10001, read-only root filesystem, all capabilities dropped, seccomp RuntimeDefault, NetworkPolicy, least-privilege CI role. |
| Regulation | NDPA 2023 / NDPR and GDPR: lawful basis + consent ledger, DSAR (access, portability, erasure, rectification) with 30-day due dates, data-region setting, models never trained across tenants. Protected characteristics are never model inputs. |

Before go-live: penetration test, counsel review of the privacy notice and terms, DPIA for the rent-risk model, and key escrow for `DFRE_SECRET_KEY` / `DFRE_VAULT_KEY` / `DFRE_LEDGER_SIGNING_KEY`.
