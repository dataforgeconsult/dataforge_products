# Deployment guide

## 1. Shape of a deployment

| Component | Runs as | Notes |
|---|---|---|
| Web app + API | `tih-api` Deployment (`tih api`) | Stateless, HPA 2–8 replicas. Serves the React build (console, field app, shopper page) and the APIs. |
| Worker / scheduler | `tih-worker` Deployment (`tih worker`), 1 replica | Every 15 min: cash reconciliation, trial reminders. Hourly: stockout predictions and outcome scoring, promotion status and actuals. Daily 02:00 UTC: re-cluster retailers, re-score captures, retrain promotion and stockout models. Takes a PostgreSQL advisory lock, so a second replica idles. |
| Database | PostgreSQL 14+ (managed or HA) | All tenants, row-scoped by `org_id`. Tables are created on start (`init-db` init container). |
| Optional | SMTP, Paystack/Stripe, OIDC IdP, Paga/OPay/bank webhooks, Slack or WhatsApp-provider webhooks, in-store edge cameras, Kafka | Everything degrades gracefully when not configured. |

## 2. What to edit before deploying

| # | Where | Setting | How |
|---|---|---|---|
| 1 | GitHub environment secret | `TIH_SECRET_KEY` (**required**) | `python -c "import secrets;print(secrets.token_urlsafe(48))"`. Signs sessions and derives encryption keys. **Never change it after go-live** without migrating; escrow it. Different value per environment. |
| 2 | GitHub environment secret | `TIH_DATABASE_URL` (**required**) | `postgresql+psycopg2://tih:<pw>@<host>:5432/tih?sslmode=require` |
| 3 | GitHub environment secret (recommended) | `TIH_VAULT_KEY` | Fernet key that encrypts each organisation's payment-webhook secrets: `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"`. Set it before any customer creates a webhook secret. |
| 4 | `deploy/k8s/overlays/*/kustomization.yaml` + `config-patch.yaml` | Hostnames, `TIH_BASE_URL` | Defaults: `tih-staging.dataforgenigeria.com`, `tradehub.dataforgenigeria.com`. `TIH_BASE_URL` is also used to build the webhook URLs shown to customers. |
| 5 | `deploy/k8s/base/api.yaml` | Ingress class, TLS | nginx + cert-manager `letsencrypt` by default. **HTTPS is required**: the field app's service worker, geolocation and camera only work on a secure origin. |
| 6 | `config-patch.yaml` + secrets | Billing | `TIH_BILLING_PROVIDER=manual\|paystack\|stripe`. Paystack: `TIH_PAYSTACK_SECRET_KEY`, webhook `https://<host>/api/hooks/billing/paystack`. Stripe: `TIH_STRIPE_SECRET_KEY`, `TIH_STRIPE_WEBHOOK_SECRET`, webhook `…/api/hooks/billing/stripe`. |
| 7 | `backend/trade_intel/plans.py` or `TIH_PLANS_FILE` | **Prices, seats, agents** | **The prices are placeholders:** Field ₦2.5m / $1,800 per month (₦25m / $18,000 per year), National ₦9.5m / $6,500 per month (₦95m / $65,000 per year); Global is sales-led. Amounts in `plans.py` are in kobo / cents. Agent limits: Field 200, National 3,000. Override with a YAML file (same keys as `PLANS`) and `TIH_PLANS_FILE`. |
| 8 | `config-patch.yaml` + secrets | Email | `TIH_SMTP_HOST/PORT/FROM`, `TIH_SMTP_USERNAME/PASSWORD`. Without SMTP, invite links are shown in the UI. Field agents are invited by email like any user, with the Field agent role. |
| 9 | `base/configmap.yaml` | `TIH_SUPERADMIN_EMAILS` | DataForge staff who get the admin console. Or `tih create-admin you@dataforgenigeria.com`. |
| 10 | secrets (National / Global SSO) | `TIH_OIDC_ISSUER`, `TIH_OIDC_CLIENT_ID`, `TIH_OIDC_CLIENT_SECRET`, `TIH_OIDC_ALLOWED_DOMAINS` | Redirect URI `https://<host>/api/auth/sso/callback`. Field agents usually keep passwords (shared phones, no corporate identity). |
| 11 | `config-patch.yaml` | `TIH_OFFLINE_DAYS` (7), `TIH_MAX_FUTURE_SKEW_MINUTES` (5), `TIH_PUBLIC_RATE_PER_MINUTE` (120), `TIH_ALERT_WEBHOOK_TIMEOUT` (5 s) | How long captures may wait on a phone before they're flagged as late; how far ahead of the server a phone's clock may be before its operations are rejected; the per-IP limit on the shopper code check; outbound alert timeout. |
| 12 | Each customer, in the console | Emission factors | The road/rail/sea/air factors shipped (0.105 / 0.028 / 0.016 / 0.60 kg CO₂e per tonne-km) and the sample material factors are **indicative**. Customers must enter their reporting year's GLEC / DEFRA / carrier values and source under Scope 3 before publishing anything. |
| 13 | `web/src/pages/Public.tsx` (`Legal`) | Privacy notice and terms | Template text; **must be reviewed by counsel** (NDPA 2023, GDPR; agents' location data needs a clear notice to agents). |

### Per-customer integrations (done in the console, no redeploy)
* **Paga / OPay / bank:** Cash reconciliation → Connect. The console shows `https://<host>/api/hooks/money/<workspace>/<provider>` and creates a secret (shown once). Requests must carry `X-Signature`: hex HMAC-SHA512 of the raw body with that secret. The payload adapters cover common field names (`reference`, `amount`, `payerPhoneNumber`, `transactionDate`, `narration`, OPay's `amount.total` in kobo, …); **check them against each provider's current contract** during onboarding and adjust `engines/cash.py::normalise` if needed.
* **Edge cameras:** Stockouts → devices (`POST /api/c/stockout/devices`) issues a key per camera; the device posts counts to `/api/edge/<workspace>/observations` with `X-Device-Code` and `X-Device-Key`. The counting model runs on the device; only counts are sent.
* **POS:** hourly sales by upload (`store, sku, hour, units`) or an API key scoped to `stockout`.
* **Alerts:** Settings → Alert channels (Slack incoming webhook, or any HTTPS endpoint such as a WhatsApp Business provider).

## 3. CI/CD with GitHub Actions

The workflow is `.github/workflows/tradehub.yml` in this folder. GitHub only runs workflows from the repository root, so copy it to `/.github/workflows/tradehub.yml` in `dataforge_products` (pushing it needs a token with the *workflows* permission).

Flow: pull request → tests + web build. Push to `develop` → build `ghcr.io/dataforgeconsult/trade-intelligence-hub:<branch>-<sha>` → deploy **staging**. Push to `main` → staging → **production** (add required reviewers to the `production` environment). *Run workflow* with `image_tag` rolls back.

### One-time setup
1. **Cluster access (per namespace):**
   ```bash
   kubectl create ns tih-staging && kubectl create ns tih
   kubectl apply -n tih-staging -f deploy/k8s/ci-rbac.yaml
   kubectl apply -n tih -f deploy/k8s/ci-rbac.yaml
   NS=tih-staging
   SERVER=$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')
   CA=$(kubectl config view --raw --minify -o jsonpath='{.clusters[0].cluster.certificate-authority-data}')
   TOKEN=$(kubectl -n $NS get secret tih-deployer-token -o jsonpath='{.data.token}' | base64 -d)
   cat > kc <<EOF
   apiVersion: v1
   kind: Config
   clusters: [{name: c, cluster: {server: $SERVER, certificate-authority-data: $CA}}]
   users: [{name: tih-deployer, user: {token: $TOKEN}}]
   contexts: [{name: d, context: {cluster: c, user: tih-deployer, namespace: $NS}}]
   current-context: d
   EOF
   base64 -w0 kc   # -> GitHub: Settings > Environments > staging > secret KUBECONFIG_B64 ; repeat for production (NS=tih)
   rm kc
   ```
2. **GitHub → Settings → Environments:** create `staging` and `production` with secrets `KUBECONFIG_B64`, `TIH_DATABASE_URL`, `TIH_SECRET_KEY` (+ any from §2) and variable `APP_URL`.
3. **Image pulls:** GHCR packages are private by default: set `GHCR_PULL_USER` / `GHCR_PULL_TOKEN` (read:packages) or make the package public.
4. **Private clusters:** use a self-hosted runner inside the network.

### Manual deploy (no CI)
```bash
docker build -f deploy/docker/Dockerfile -t ghcr.io/dataforgeconsult/trade-intelligence-hub:1.0.0 . && docker push ghcr.io/dataforgeconsult/trade-intelligence-hub:1.0.0
ENV=staging IMAGE=ghcr.io/dataforgeconsult/trade-intelligence-hub:1.0.0 TIH_DATABASE_URL=… TIH_SECRET_KEY=… deploy/k8s/scripts/deploy.sh
```

## 4. After the first deploy
1. Open `https://<host>/health` and `/ready`.
2. `kubectl -n tih exec deploy/tih-api -- tih create-admin you@dataforgenigeria.com`.
3. Sign up a test company, load sample data from *Get started*, open every module, open `/field` on a real Android phone, record a visit in airplane mode, reconnect and check it arrives.
4. Per customer: upload products and agents, invite agents with the Field agent role, connect money webhooks, set alert channels, set emission factors.

## 5. Operations
* **Backups:** PostgreSQL point-in-time recovery. Captures pending on phones are safe on the device until they sync.
* **Keys:** losing `TIH_SECRET_KEY` / `TIH_VAULT_KEY` invalidates sessions and MFA, and the stored webhook secrets must be rotated.
* **Phones:** a phone whose clock is more than 5 minutes fast has its operations rejected (it shows "check the phone's date and time"); phones silent for 24 h are counted on Field sales, and each agent's last sync is on Agents, products & stores.
* **Models:** promotion and stockout models retrain nightly; the stockout page shows the backtest so a customer can see how well it predicts on their own shelves before relying on alerts.
* **Monitoring:** `/metrics` (Prometheus, Datadog annotation on the pod): organisations, jobs, captures, cash matches, counterfeit and stockout alerts by status.
