# Architecture

```
 browsers / field PWA ──┐                    ┌── Paystack / Stripe webhooks
 partner systems (API) ─┼──► Ingress ──► dfre-api (FastAPI, N pods) ──► PostgreSQL (all tenants, org_id-scoped)
 Twilio / email / voice ┘                    │        │
                                             │        └──► Kafka (events), SMTP, OIDC IdP, OPA, Nominatim, HF
                         dfre-worker (1 pod, advisory lock) ── schedules: ledger seal, nightly scoring, monthly index/AVM
                         Spark (optional) ── bulk entity resolution, lakehouse export (Parquet/Delta) for BI
```

## Multi-tenancy and entitlements
* Every tenant row carries `org_id`; all reads go through `deps.Ctx`, which resolves the caller (session cookie with double-submit CSRF, or `X-API-Key`), their organisation and role.
* `deps.module("<id>")` enforces, per request: the plan includes the solution, the key is scoped for it, viewers are read-only, field agents only reach sync + maintenance, the monthly API quota (metered per org).
* Plans (`plans.py`): Starter = 1 of {entity, avm, index}, 5 seats, 50k calls; Growth = any 3, 25 seats, 500k calls; Enterprise = all 9, SSO, unlimited. Trials expire into a paywall (HTTP 402) but data is kept.

## Engines (`backend/dataforge_re/engines`)
| Module | Core algorithm |
|---|---|
| `entity.py` | field mapping → gazetteer/Nominatim geocoding → geohash-6 + neighbour blocking and zone/name-key blocking → weighted similarity with hard constraints → union-find → survivorship (source priority, majority name, median size). Steward decisions are sticky (rejected pairs can never link). `spark/entity_resolution_job.py` runs the same scoring distributed (verified to give identical clusters). |
| `ledger.py` | append-only entries `H(seq, title, event, H(payload), prev)`; blocks = Merkle root over entry hashes + previous block hash, signed Ed25519; verification recomputes document hash, entry, chain link, Merkle proof, header and signature. `anchor_external()` is the Hyperledger Fabric / notary hook. |
| `rentrisk.py` | monthly snapshots from payment history (features only use data before the snapshot), GBM classifier, ablation explanations, banded actions. |
| `avm.py` | log-price GBM + quantile GBMs, split-conformal widening to hit 80 % coverage, ablation drivers, comparables by distance/similarity, hedonic prior until trained. |
| `priceindex.py` | OLS time-dummy hedonic (characteristics + zone + month dummies) and BMN repeat sales, CIs from the coefficient covariance. |
| `vacancy.py` | per-unit baseline vs recent daily usage, absolute floors, motion events → vacancy probability → lease-aware recommendation and holding cost. |
| `maintenance.py` | word + char n-gram TF-IDF, Complement NB, retrained with manual corrections; urgency regexes; SLA by priority; least-loaded team. |
| `privacy.py` | keyed HMAC stream → format-preserving token; Fernet vault; first-match policy engine with consent; DSAR export / crypto-shred. |
| `sync.py` | LWW-map CRDT with HLC stamps, server re-stamps for pull ordering, future-clock rejection, projection into entity + maintenance. |

## Security model
See SECURITY.md. Highlights: scrypt passwords, TOTP, OIDC, CSRF double-submit, scoped hashed API keys, per-IP/email rate limits, CSP and security headers, non-root read-only containers, tamper-evident audit chain per org.
