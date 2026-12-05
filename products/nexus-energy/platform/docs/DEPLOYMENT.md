# Deployment guide

## 1. Shape of a deployment

| Component | Runs as | Notes |
|---|---|---|
| Web app + API | `nxe-api` Deployment (`nxe api`) | Stateless, HPA 2–8 replicas. Serves the React build (site, console, inspection app) and the APIs, including device ingest. |
| Worker / scheduler | `nxe-worker` Deployment (`nxe worker`), 1 replica | Every 2 min: pipeline leak and interference scans. Every 15 min: equipment health scoring, trial reminders. Hourly: flare satellite attribution, corrosion forecasts. Daily 02:00 UTC: failure-model retraining, meter theft and payment-risk scoring, inspection queue and assignment by zone, carbon credit estimates. Takes a PostgreSQL advisory lock, so a second replica idles. |
| Database | PostgreSQL 14+ (managed or HA) | All tenants, row-scoped by `org_id`. Tables are created on start (`init-db` init container). Sensor readings and pipeline flow are the largest tables; plan retention or partitioning by month once a tenant streams live SCADA data. |
| Optional | SMTP, Paystack/Stripe, OIDC IdP, Slack or SMS/WhatsApp-provider webhooks, Kafka | Everything degrades gracefully when not configured. |

## 2. What to edit before deploying

| # | Where | Setting | How |
|---|---|---|---|
| 1 | GitHub environment secret | `NXE_SECRET_KEY` (**required**) | `python -c "import secrets;print(secrets.token_urlsafe(48))"`. Signs sessions, encrypts MFA secrets and **derives each organisation's Ed25519 ledger key**. Never change it after go-live: ledger entries signed with the old key would stop verifying. Escrow it. Different value per environment. |
| 2 | GitHub environment secret | `NXE_DATABASE_URL` (**required**) | `postgresql+psycopg2://nxe:<pw>@<host>:5432/nxe?sslmode=require` |
| 3 | `deploy/k8s/overlays/*/kustomization.yaml` + `config-patch.yaml` | Hostnames, `NXE_BASE_URL` | Defaults: `nxe-staging.dataforgenigeria.com`, `nexus.dataforgenigeria.com`. |
| 4 | `deploy/k8s/base/api.yaml` | Ingress class, TLS | nginx + cert-manager `letsencrypt` by default. **HTTPS is required**: the inspection app's service worker and geolocation only work on a secure origin, and devices send keys in headers. |
| 5 | `config-patch.yaml` + secrets | Billing | `NXE_BILLING_PROVIDER=manual\|paystack\|stripe`. Paystack: `NXE_PAYSTACK_SECRET_KEY`, webhook `https://<host>/api/hooks/billing/paystack`. Stripe: `NXE_STRIPE_SECRET_KEY`, `NXE_STRIPE_WEBHOOK_SECRET`, webhook `…/api/hooks/billing/stripe`. |
| 6 | `backend/nexus_energy/plans.py` or `NXE_PLANS_FILE` | **Prices, seats, facilities** | **The prices are placeholders:** Modules $9,500 / ₦14.5m per month ($95,000 / ₦145m per year), Suite $38,000 / ₦58m per month ($380,000 / ₦580m per year); Enterprise is sales-led. Amounts in `plans.py` are in cents / kobo. Limits: Modules 25 seats and 3 facilities, Suite 150 and 15. Override with a YAML file (same keys as `PLANS`) and `NXE_PLANS_FILE`. |
| 7 | `config-patch.yaml` + secrets | Email | `NXE_SMTP_HOST/PORT/FROM`, `NXE_SMTP_USERNAME/PASSWORD`. Without SMTP, invite links are shown in the UI. Inspectors are invited by email like any user, with the Field inspector role. |
| 8 | `base/configmap.yaml` | `NXE_SUPERADMIN_EMAILS` | DataForge staff who get the admin console. Or `nxe create-admin you@dataforgenigeria.com`. |
| 9 | secrets (Suite / Enterprise SSO) | `NXE_OIDC_ISSUER`, `NXE_OIDC_CLIENT_ID`, `NXE_OIDC_CLIENT_SECRET`, `NXE_OIDC_ALLOWED_DOMAINS` | Redirect URI `https://<host>/api/auth/sso/callback`. Inspectors usually keep passwords. |
| 10 | `config-patch.yaml` | `NXE_INGEST_MAX_BATCH` (20000), `NXE_OFFLINE_DAYS` (7), `NXE_MAX_FUTURE_SKEW_MINUTES` (5), `NXE_PUBLIC_RATE_PER_MINUTE` (120) | Rows per device request (each device is also limited to 600 requests a minute); how long results may wait on a phone; how far ahead of the server a phone's clock may be before its operations are rejected; per-IP limit on the public ledger check. |
| 11 | Each customer, in Settings | **Rates and thresholds** | Defaults to check with each customer: flare penalty ($2.00/mscf at 10,000 bbl/d or more, $0.50 below, from the Flare Gas Regulations 2018: confirm current NUPRC guidance), 0.066 tCO₂e per mscf avoided (set by the registry methodology), carbon price $12/t, **electricity tariffs by band (placeholders: set the currently approved rates)**, fuel prices used to value shortfalls, volume tolerance 0.5%, leak imbalance 2% for 3 minutes, theft threshold 60. |
| 12 | `engines/flare.py::report_csv` | Regulator return layout | The monthly return is a working template. Align its columns with the current NUPRC / NOSDRA format before any customer files from it. |
| 13 | `engines/sentinel.py::SIGNATURES` | DAS class signatures | Starting values for duration, energy and dominant frequency per class. Calibrate on each customer's fibre with a few labelled events before relying on interference alerts. |
| 14 | `web/src/pages/Public.tsx` (`Legal`) | Privacy notice and terms | Template text; **must be reviewed by counsel** (NDPA 2023, GDPR; electricity customers' consumption data and inspectors' location need clear notices). |

### Per-customer integrations (done in the console, no redeploy)
* **Devices:** Facilities & data → Devices issues a key per device (shown once; only its SHA-256 is stored). The device posts `{"rows": [...]}` to `https://<host>/api/ingest/<workspace>/<stream>` with `X-Device-Code` and `X-Device-Key`. Streams: `readings` (SCADA), `flow` (flow or SCADA), `das`, `gps` (tracker), `meter` and `tamper` (meter head-end). See docs/API.md for row formats.
* **Files:** every module accepts CSV, Excel or JSON uploads; Facilities & data → File templates lists the columns and downloads a header row. Logs upload as LAS 2.0.
* **Alerts:** Settings → Alert channels (Slack incoming webhook, or any HTTPS endpoint such as an SMS or WhatsApp provider). Events: `maintenance`, `leak`, `interference`, `fuel`.
* **Ledger checks for third parties:** a carrier or auditor can call `GET /api/public/<workspace>/ledger` (no sign-in) for the chain status and public key, and verify an export from Fuel-Chain → Signed ledger.

## 3. CI/CD with GitHub Actions

The workflow is `.github/workflows/nexus.yml` in this folder. GitHub only runs workflows from the repository root, so copy it to `/.github/workflows/nexus.yml` in `dataforge_products` (pushing it needs a token with the *workflows* permission).

Flow: pull request → tests + web build. Push to `develop` → build `ghcr.io/dataforgeconsult/nexus-energy:<branch>-<sha>` → deploy **staging**. Push to `main` → staging → **production** (add required reviewers to the `production` environment). *Run workflow* with `image_tag` rolls back.

### One-time setup
1. **Cluster access (per namespace):**
   ```bash
   kubectl create ns nxe-staging && kubectl create ns nxe
   kubectl apply -n nxe-staging -f deploy/k8s/ci-rbac.yaml
   kubectl apply -n nxe -f deploy/k8s/ci-rbac.yaml
   NS=nxe-staging
   SERVER=$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')
   CA=$(kubectl config view --raw --minify -o jsonpath='{.clusters[0].cluster.certificate-authority-data}')
   TOKEN=$(kubectl -n $NS get secret nxe-deployer-token -o jsonpath='{.data.token}' | base64 -d)
   cat > kc <<EOF
   apiVersion: v1
   kind: Config
   clusters: [{name: c, cluster: {server: $SERVER, certificate-authority-data: $CA}}]
   users: [{name: nxe-deployer, user: {token: $TOKEN}}]
   contexts: [{name: d, context: {cluster: c, user: nxe-deployer, namespace: $NS}}]
   current-context: d
   EOF
   base64 -w0 kc   # -> GitHub: Settings > Environments > staging > secret KUBECONFIG_B64 ; repeat for production (NS=nxe)
   rm kc
   ```
2. **GitHub → Settings → Environments:** create `staging` and `production` with secrets `KUBECONFIG_B64`, `NXE_DATABASE_URL`, `NXE_SECRET_KEY` (+ any from §2) and variable `APP_URL`.
3. **Image pulls:** GHCR packages are private by default: set `GHCR_PULL_USER` / `GHCR_PULL_TOKEN` (read:packages) or make the package public.
4. **Private clusters:** use a self-hosted runner inside the network.

### Manual deploy (no CI)
```bash
docker build -f deploy/docker/Dockerfile -t ghcr.io/dataforgeconsult/nexus-energy:1.0.0 . && docker push ghcr.io/dataforgeconsult/nexus-energy:1.0.0
ENV=staging IMAGE=ghcr.io/dataforgeconsult/nexus-energy:1.0.0 NXE_DATABASE_URL=… NXE_SECRET_KEY=… deploy/k8s/scripts/deploy.sh
```

## 4. After the first deploy
1. Open `https://<host>/health` and `/ready`.
2. `kubectl -n nxe exec deploy/nxe-api -- nxe create-admin you@dataforgenigeria.com`.
3. Sign up a test company, load sample data from *Get started*, open every module, open `/field` on a real Android phone as an inspector, record a result in airplane mode, reconnect and check it reaches the inspection queue.
4. Per customer: add facilities, issue device keys, upload equipment registers, wells, pipelines, stations and meters, invite inspectors with the Field inspector role, set alert channels, and set the rates in item 11.

## 5. Operations
* **Backups:** PostgreSQL point-in-time recovery. Inspection results pending on phones are safe on the device until they sync.
* **Keys:** losing `NXE_SECRET_KEY` invalidates sessions and MFA and breaks ledger signature verification; rotating it requires re-signing the ledger (not automated).
* **Phones:** a phone whose clock is more than 5 minutes fast has its operations rejected (it shows "check the phone's date and time"). Each inspector's last sync is on Revenue-Shield → Inspectors.
* **Models:** the failure model retrains nightly and is used only when it beats the rule (the Optimus page shows both AUCs); decline forecasts report their backtest error; the prospectivity map reports its leave-one-out error against a median guess.
* **Monitoring:** `/metrics` (Prometheus, Datadog annotation on the pod): organisations, jobs, work orders, pipeline events, trips and inspections by status.
