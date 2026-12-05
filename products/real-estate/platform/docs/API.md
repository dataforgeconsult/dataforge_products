# API reference

Interactive docs: `https://<host>/api/docs` (Swagger) and `/api/redoc`. Machine-readable: `docs/openapi.json`.

Authenticate with `X-API-Key: dfre_…` (Settings → API keys) or the web session. Errors are `{"detail": "…"}` with 401 (sign-in), 402 (plan/trial/quota), 403 (role/scope/entitlement), 404, 409, 422, 429.

## Example

```bash
curl -X POST https://<host>/api/m/avm/value -H "X-API-Key: $KEY" -H "content-type: application/json" \
  -d '{"zone":"Lekki Phase 1","property_type":"flat","size_m2":150,"bedrooms":3,"age_years":5,"condition":"good"}'
```

## Endpoints

| Method | Path | Summary |
|---|---|---|
| GET | `/api/admin/invoices` | Invoices |
| POST | `/api/admin/invoices/{iid}/mark-paid` | Mark Paid |
| GET | `/api/admin/leads` | Leads |
| PATCH | `/api/admin/leads/{lid}` | Lead Status |
| GET | `/api/admin/orgs` | Orgs |
| PATCH | `/api/admin/orgs/{oid}` | Patch |
| GET | `/api/admin/stats` | Stats |
| POST | `/api/auth/change-password` | Change Password |
| POST | `/api/auth/contact-sales` | Contact Sales |
| POST | `/api/auth/forgot-password` | Forgot |
| POST | `/api/auth/invite/accept` | Invite Accept |
| GET | `/api/auth/invite/{token}` | Invite Info |
| POST | `/api/auth/login` | Login |
| POST | `/api/auth/logout` | Logout |
| GET | `/api/auth/me` | Me |
| POST | `/api/auth/mfa/disable` | Mfa Disable |
| POST | `/api/auth/mfa/enable` | Mfa Enable |
| POST | `/api/auth/mfa/setup` | Mfa Setup |
| PATCH | `/api/auth/profile` | Profile |
| POST | `/api/auth/resend-verification` | Resend |
| POST | `/api/auth/reset-password` | Reset |
| POST | `/api/auth/signup` | Signup |
| GET | `/api/auth/sso/callback` | Sso Callback |
| GET | `/api/auth/sso/config` | Sso Config |
| GET | `/api/auth/sso/start` | Sso Start |
| POST | `/api/auth/switch-org` | Switch Org |
| POST | `/api/auth/verify-email` | Verify Email |
| POST | `/api/hooks/billing/paystack` | Paystack |
| POST | `/api/hooks/billing/stripe` | Stripe |
| POST | `/api/hooks/maintenance/{token}/email` | Email In |
| POST | `/api/hooks/maintenance/{token}/twilio` | Twilio |
| POST | `/api/hooks/maintenance/{token}/voice` | Voice In |
| POST | `/api/m/avm/batch` | Avm Batch |
| GET | `/api/m/avm/model` | Avm Model |
| POST | `/api/m/avm/train` | Avm Train |
| GET | `/api/m/avm/valuations` | Avm List |
| POST | `/api/m/avm/value` | Avm Value |
| POST | `/api/m/entity/compare` | Ent Compare |
| GET | `/api/m/entity/export.csv` | Ent Export |
| GET | `/api/m/entity/golden` | Ent Golden |
| GET | `/api/m/entity/golden/{gid}` | Ent Golden One |
| POST | `/api/m/entity/golden/{gid}/lock` | Ent Lock |
| POST | `/api/m/entity/ingest` | Ent Ingest |
| POST | `/api/m/entity/resolve` | Ent Resolve |
| GET | `/api/m/entity/review` | Ent Review |
| POST | `/api/m/entity/review/{did}` | Ent Decide |
| GET | `/api/m/entity/stats` | Ent Stats |
| POST | `/api/m/entity/upload` | Ent Upload |
| GET | `/api/m/index/available` | Ix Available |
| POST | `/api/m/index/compute` | Ix Compute |
| POST | `/api/m/index/publish` | Ix Publish |
| GET | `/api/m/index/series` | Ix Series |
| GET | `/api/m/maintenance/board` | Mt Board |
| GET | `/api/m/maintenance/channels` | Mt Channels |
| POST | `/api/m/maintenance/classify` | Mt Classify |
| POST | `/api/m/maintenance/retrain` | Mt Retrain |
| POST | `/api/m/maintenance/teams` | Mt Team |
| POST | `/api/m/maintenance/tickets` | Mt Create |
| PATCH | `/api/m/maintenance/tickets/{tid}` | Mt Update |
| GET | `/api/m/overview` | Overview |
| GET | `/api/m/privacy/catalog` | Pv Catalog |
| POST | `/api/m/privacy/consents` | Pv Consent |
| POST | `/api/m/privacy/decide` | Pv Decide |
| PUT | `/api/m/privacy/domains` | Pv Domain |
| POST | `/api/m/privacy/policies` | Pv Policy |
| PATCH | `/api/m/privacy/policies/{pid}` | Pv Policy Patch |
| POST | `/api/m/privacy/requests` | Pv Request |
| POST | `/api/m/privacy/requests/{rid}/fulfil` | Pv Fulfil |
| POST | `/api/m/privacy/reveal` | Pv Reveal |
| POST | `/api/m/privacy/tokenize` | Pv Tokenize |
| GET | `/api/m/registry/chain` | Reg Chain |
| POST | `/api/m/registry/seal` | Reg Seal |
| GET | `/api/m/registry/titles` | Reg Titles |
| POST | `/api/m/registry/titles` | Reg Register |
| POST | `/api/m/registry/titles/{tid}/events` | Reg Event |
| POST | `/api/m/registry/verify` | Reg Verify |
| GET | `/api/m/rentrisk/model` | Rr Model |
| GET | `/api/m/rentrisk/portfolio` | Rr Portfolio |
| POST | `/api/m/rentrisk/rescore` | Rr Rescore |
| POST | `/api/m/rentrisk/score` | Rr Score |
| POST | `/api/m/rentrisk/tenants` | Rr Tenants |
| POST | `/api/m/rentrisk/train` | Rr Train |
| POST | `/api/m/sample-data` | Sample Data |
| GET | `/api/m/sync/pull` | Sy Pull |
| POST | `/api/m/sync/push` | Sy Push |
| GET | `/api/m/sync/status` | Sy Status |
| POST | `/api/m/transactions/upload` | Tx Upload |
| POST | `/api/m/vacancy/assess` | Vac Assess |
| GET | `/api/m/vacancy/overview` | Vac Overview |
| POST | `/api/m/vacancy/readings` | Vac Readings |
| POST | `/api/m/vacancy/units` | Vac Units |
| GET | `/api/m/vacancy/units/{uid}/series` | Vac Series |
| GET | `/api/m/zones` | Zones |
| GET | `/api/org` | Get Org |
| PATCH | `/api/org` | Patch Org |
| GET | `/api/org/api-keys` | Keys |
| POST | `/api/org/api-keys` | Create Key |
| DELETE | `/api/org/api-keys/{kid}` | Revoke Key |
| GET | `/api/org/audit` | Get Audit |
| GET | `/api/org/billing` | Get Billing |
| POST | `/api/org/billing/cancel` | Cancel |
| POST | `/api/org/billing/checkout` | Checkout |
| POST | `/api/org/billing/confirm` | Confirm |
| POST | `/api/org/billing/modules` | Set Modules |
| POST | `/api/org/invites` | Invite |
| DELETE | `/api/org/invites/{iid}` | Revoke Invite |
| GET | `/api/org/jobs` | Jobs |
| GET | `/api/org/jobs/{jid}` | Job |
| GET | `/api/org/members` | Members |
| PATCH | `/api/org/members/{mid}` | Set Role |
| DELETE | `/api/org/members/{mid}` | Remove Member |
| POST | `/api/org/new` | New Org |
| POST | `/api/org/onboarding` | Onboarding |
| GET | `/api/org/usage` | Get Usage |
| GET | `/api/public/catalog` | Catalog |
| GET | `/api/public/index/{org_slug}` | Public Index |
| GET | `/health` | Health |
| GET | `/metrics` | Metrics |
| GET | `/ready` | Ready |
