# Deployment guide

## 1. Shape of a deployment

| Component | Runs as | Notes |
|---|---|---|
| Web app + API | `dfre-api` Deployment (`dfre api`) | Stateless, HPA 2–8 replicas. Serves the React build and `/api`. |
| Worker / scheduler | `dfre-worker` Deployment (`dfre worker`), 1 replica | Ledger anchoring, nightly re-scoring / vacancy / classifier retraining, monthly index + AVM retraining, trial reminders. Takes a PostgreSQL advisory lock, so a second replica idles. |
| Database | PostgreSQL 14+ (managed or HA) | All tenants, row-scoped by `org_id`. Tables are created on start (`init-db` init container). |
| Optional | Kafka (events), SMTP relay, Paystack/Stripe, Twilio, OIDC IdP, Spark cluster (bulk entity resolution, lakehouse export), OPA, MQTT broker | Everything degrades gracefully when not configured. |

## 2. What to edit before deploying

| # | Where | Setting | How |
|---|---|---|---|
| 1 | GitHub environment secret | `DFRE_SECRET_KEY` (**required**) | `python -c "import secrets;print(secrets.token_urlsafe(48))"`. Signs sessions and derives the encryption keys for MFA secrets, the PII vault and the ledger signing key. **Never change it after go-live** without migrating; store it in your vault. Different value per environment. |
| 2 | GitHub environment secret | `DFRE_DATABASE_URL` (**required**) | `postgresql+psycopg2://dfre:<pw>@<host>:5432/dfre?sslmode=require` |
| 3 | GitHub environment secrets (recommended) | `DFRE_VAULT_KEY`, `DFRE_LEDGER_SIGNING_KEY` | Separate the PII vault key (`python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"`) and the ledger key (base64 PEM of an Ed25519 private key) from the session key so each can be rotated / escrowed independently. Set them **before** the first title or token is created. |
| 4 | `deploy/k8s/overlays/*/kustomization.yaml` + `config-patch.yaml` | Hostnames, `DFRE_BASE_URL` | Defaults: `realestate-staging.dataforgenigeria.com`, `realestate.dataforgenigeria.com`. Point DNS at the ingress. |
| 5 | `deploy/k8s/base/api.yaml` | Ingress class, TLS | nginx + cert-manager `letsencrypt` issuer by default; replace for Traefik/ALB/AGIC or your own certificate secret. |
| 6 | `config-patch.yaml` + secrets | Billing | `DFRE_BILLING_PROVIDER=manual|paystack|stripe`. Paystack: `DFRE_PAYSTACK_SECRET_KEY`, webhook URL `https://<host>/api/hooks/billing/paystack`. Stripe: `DFRE_STRIPE_SECRET_KEY`, `DFRE_STRIPE_WEBHOOK_SECRET`, webhook `…/api/hooks/billing/stripe` (event `checkout.session.completed`). |
| 7 | `backend/dataforge_re/plans.py` or `DFRE_PLANS_FILE` | **Prices, seats, quotas** | Current prices are placeholders (Starter ₦750k / $490, Growth ₦2.95m / $1,950 per month). Override with a YAML file mounted into the pod, same keys as `PLANS`. |
| 8 | `config-patch.yaml` + secrets | Email | `DFRE_SMTP_HOST/PORT/FROM`, `DFRE_SMTP_USERNAME/PASSWORD`. Without SMTP, invite links are shown in the UI and verification/reset mails are not sent. |
| 9 | `base/configmap.yaml` | `DFRE_SUPERADMIN_EMAILS` | DataForge staff who get the admin console (leads, invoices, plan overrides). Or run `dfre create-admin you@dataforgenigeria.com` once. |
| 10 | secrets | `DFRE_TWILIO_AUTH_TOKEN` | Needed to accept WhatsApp/SMS complaints (signatures are verified). Each org's webhook URL is under Maintenance → Channels. |
| 11 | secrets (Enterprise SSO) | `DFRE_OIDC_ISSUER`, `DFRE_OIDC_CLIENT_ID`, `DFRE_OIDC_CLIENT_SECRET`, `DFRE_OIDC_ALLOWED_DOMAINS` | Redirect URI `https://<host>/api/auth/sso/callback` (Entra ID, Okta, Google Workspace, Keycloak). |
| 12 | `web/src/pages/Public.tsx` (`Legal`) | Privacy notice and terms | Template text, **must be reviewed by counsel**. |
| 13 | optional | `DFRE_KAFKA_BOOTSTRAP_SERVERS`, `DFRE_NOMINATIM_URL`, `DFRE_HF_ZERO_SHOT_URL`, `DFRE_OPA_URL`, `DFRE_MQTT_URL` | Events, online geocoding, zero-shot ticket classification, external policy engine, MQTT sensor ingest. |

## 3. CI/CD with GitHub Actions

The workflow is `.github/workflows/realestate.yml` in this folder. GitHub only runs workflows from the repository root, so it is also committed as `/.github/workflows/realestate.yml` in `dataforge_products` (if your token lacks the *workflows* permission, copy it there yourself).

Flow: pull request → tests + web build. Push to `develop` → build image `ghcr.io/dataforgeconsult/dataforge-realestate:<branch>-<sha>` → deploy **staging**. Push to `main` → staging → **production** (add *required reviewers* to the `production` environment so it waits for approval). *Run workflow* with `image_tag` = rollback to any earlier image.

### One-time setup
1. **Cluster access (per namespace):**
   ```bash
   kubectl create ns dfre-staging && kubectl create ns dfre
   kubectl apply -n dfre-staging -f deploy/k8s/ci-rbac.yaml
   kubectl apply -n dfre -f deploy/k8s/ci-rbac.yaml
   NS=dfre-staging
   SERVER=$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')
   CA=$(kubectl config view --raw --minify -o jsonpath='{.clusters[0].cluster.certificate-authority-data}')
   TOKEN=$(kubectl -n $NS get secret dfre-deployer-token -o jsonpath='{.data.token}' | base64 -d)
   cat > kc <<EOF
   apiVersion: v1
   kind: Config
   clusters: [{name: c, cluster: {server: $SERVER, certificate-authority-data: $CA}}]
   users: [{name: dfre-deployer, user: {token: $TOKEN}}]
   contexts: [{name: d, context: {cluster: c, user: dfre-deployer, namespace: $NS}}]
   current-context: d
   EOF
   base64 -w0 kc   # -> GitHub: Settings > Environments > staging > secret KUBECONFIG_B64 ; repeat for production (NS=dfre)
   rm kc
   ```
2. **GitHub → Settings → Environments:** create `staging` and `production`. In each add secrets `KUBECONFIG_B64`, `DFRE_DATABASE_URL`, `DFRE_SECRET_KEY` (+ any from §2) and variable `APP_URL`. Add required reviewers to `production`.
3. **Image pulls:** GHCR packages are private by default. Create a read-only PAT (`read:packages`) and set `GHCR_PULL_USER` / `GHCR_PULL_TOKEN` secrets, or make the package public.
4. **Private clusters:** GitHub-hosted runners can't reach an API server on a private network. Use a [self-hosted runner](https://docs.github.com/actions/hosting-your-own-runners) inside the network (`runs-on: [self-hosted, linux]`).

### Manual deploy (no CI)
```bash
docker build -f deploy/docker/Dockerfile -t ghcr.io/dataforgeconsult/dataforge-realestate:1.0.0 . && docker push …
ENV=staging IMAGE=ghcr.io/dataforgeconsult/dataforge-realestate:1.0.0 DFRE_DATABASE_URL=… DFRE_SECRET_KEY=… deploy/k8s/scripts/deploy.sh
```

## 4. After the first deploy
1. Open `https://<host>/health` and `/ready`.
2. `kubectl -n dfre exec deploy/dfre-api -- dfre create-admin you@dataforgenigeria.com` (or rely on `DFRE_SUPERADMIN_EMAILS` + sign-up).
3. Sign up a test organisation, load sample data from *Get started*, check every solution, raise and mark-paid an invoice from the admin console.
4. Configure payment and Twilio webhooks (§2).

## 5. Operations
* **Backups:** PostgreSQL point-in-time recovery. Everything (models, ledger, vault) lives in the database.
* **Keys:** losing `DFRE_SECRET_KEY` / `DFRE_VAULT_KEY` makes tokenised PII and MFA secrets unrecoverable; escrow them.
* **Scaling:** API is stateless (rate limiting is per pod; put a shared limiter at the ingress for strict global limits). Large entity-resolution loads: `spark-submit -m dataforge_re.spark.entity_resolution_job --org <id> --jdbc-url … --out s3a://lake/realestate`. Lakehouse export for BI: `dataforge_re.spark.lakehouse_export` (Parquet or Delta).
* **Monitoring:** `/metrics` (Prometheus; the pod carries a Datadog OpenMetrics annotation), structured request logs with request IDs, Kafka events per action.
* **Data retention / DSAR:** Privacy → data-subject requests have a 30-day due date; erasure crypto-shreds vault entries.
