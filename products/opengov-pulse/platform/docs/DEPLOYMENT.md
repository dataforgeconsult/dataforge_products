# Deployment guide

## 1. Shape of a deployment

| Component | Runs as | Notes |
|---|---|---|
| Web app + API | `ogp-api` Deployment (`ogp api`) | Stateless, HPA 2–8 replicas. Serves the React build, the console API (`/api/c`), the public portal API (`/api/public/<slug>`) and the open-data API (`/api/v1/<slug>`). |
| Worker / scheduler | `ogp-worker` Deployment (`ogp worker`), 1 replica | Daily 02:00 UTC: re-run anomaly detection and publish changed datasets onto the integrity chain. Hourly: escalate overdue grievances. Every 15 min: trial reminders. Takes a PostgreSQL advisory lock, so a second replica idles. |
| Database | PostgreSQL 14+ (managed or HA) | All tenants, row-scoped by `org_id`. Tables are created on start (`init-db` init container). |
| Optional | SMTP relay, Paystack/Stripe, OIDC IdP, USSD/SMS aggregator (Africa's Talking or similar), Kafka, external anchoring service | Everything degrades gracefully when not configured. |

## 2. What to edit before deploying

| # | Where | Setting | How |
|---|---|---|---|
| 1 | GitHub environment secret | `OGP_SECRET_KEY` (**required**) | `python -c "import secrets;print(secrets.token_urlsafe(48))"`. Signs sessions and derives the keys that encrypt MFA secrets and grievance contact details. **Never change it after go-live** without migrating; escrow it. Different value per environment. |
| 2 | GitHub environment secret | `OGP_DATABASE_URL` (**required**) | `postgresql+psycopg2://ogp:<pw>@<host>:5432/ogp?sslmode=require` |
| 3 | GitHub environment secret (recommended) | `OGP_VAULT_KEY` | Separate Fernet key for citizen contact details: `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"`. Set it **before** the first grievance is filed. |
| 4 | `deploy/k8s/overlays/*/kustomization.yaml` + `config-patch.yaml` | Hostnames, `OGP_BASE_URL` | Defaults: `ogp-staging.dataforgenigeria.com`, `opengov.dataforgenigeria.com`. Point DNS at the ingress. Customer portals live under the same host at `/p/<slug>`. |
| 5 | `deploy/k8s/base/api.yaml` | Ingress class, TLS | nginx + cert-manager `letsencrypt` issuer by default; replace for Traefik/ALB/AGIC or your own certificate. |
| 6 | `config-patch.yaml` + secrets | Billing | `OGP_BILLING_PROVIDER=manual\|paystack\|stripe`. Paystack: `OGP_PAYSTACK_SECRET_KEY`, webhook `https://<host>/api/hooks/billing/paystack`. Stripe: `OGP_STRIPE_SECRET_KEY`, `OGP_STRIPE_WEBHOOK_SECRET`, webhook `…/api/hooks/billing/stripe` (event `checkout.session.completed`). Public-sector customers usually pay by invoice: keep `manual` and mark invoices paid in the admin console. |
| 7 | `backend/opengov_pulse/plans.py` or `OGP_PLANS_FILE` | **Prices, seats, quotas** | **The prices are placeholders:** Civic Pilot ₦1.5m / $1,000 per month (₦15m / $10,000 per year), National ₦12m / $8,000 per month (₦120m / $80,000 per year). Prices in `plans.py` are in minor units (kobo / cents). Sovereign has no list price (sales-led). Replace them with your commercial terms, or mount a YAML file with the same keys as `PLANS` and point `OGP_PLANS_FILE` at it. |
| 8 | `config-patch.yaml` + secrets | Email | `OGP_SMTP_HOST/PORT/FROM`, `OGP_SMTP_USERNAME/PASSWORD`. Without SMTP, invite links are shown in the UI and verification/reset mails are not sent. |
| 9 | `base/configmap.yaml` | `OGP_SUPERADMIN_EMAILS` | DataForge staff who get the admin console (organisations, leads, invoices, plan overrides). Or run `ogp create-admin you@dataforgenigeria.com` once. |
| 10 | secrets (Sovereign) | `OGP_USSD_SHARED_SECRET`, `OGP_SMS_SHARED_SECRET` | Long random strings. Give your aggregator the callback URLs `https://<host>/api/public/<slug>/ussd?key=<USSD secret>` and `…/sms?key=<SMS secret>` (or send the secret in an `X-Gateway-Key` header). Callbacks use the Africa's Talking form fields (`sessionId`, `phoneNumber`, `text`; SMS `from`, `text`; Twilio-style `From`/`Body` also work). Reserve the shortcode with the telco through the aggregator; that takes weeks, so start early. |
| 11 | secrets (National / Sovereign SSO) | `OGP_OIDC_ISSUER`, `OGP_OIDC_CLIENT_ID`, `OGP_OIDC_CLIENT_SECRET`, `OGP_OIDC_ALLOWED_DOMAINS` | Redirect URI `https://<host>/api/auth/sso/callback` (Entra ID, Okta, Google Workspace, Keycloak). |
| 12 | `config-patch.yaml` | `OGP_PUBLIC_RATE_PER_MINUTE` | Per-IP limit for the portal and keyless open API (default 120). Newsrooms and researchers get API keys for higher limits. Put a CDN in front of `/p/*` and `/api/v1/*` for national launches. |
| 13 | `web/src/pages/Public.tsx` (`Legal`) | Privacy notice and terms | Template text; **must be reviewed by counsel** against NDPA 2023 / GDPR and the customer's freedom-of-information law. |
| 14 | optional | `OGP_KAFKA_BOOTSTRAP_SERVERS`, `OGP_ANCHOR_URL` | Event stream for downstream systems; external anchoring of the open-data chain head (e.g. a timestamping service or public ledger). |

## 3. CI/CD with GitHub Actions

The workflow is `.github/workflows/opengov.yml` in this folder. GitHub only runs workflows from the repository root, so copy it to `/.github/workflows/opengov.yml` in `dataforge_products` (a token with the *workflows* permission is needed to push it).

Flow: pull request → tests + web build. Push to `develop` → build `ghcr.io/dataforgeconsult/opengov-pulse:<branch>-<sha>` → deploy **staging**. Push to `main` → staging → **production** (add *required reviewers* to the `production` environment). *Run workflow* with `image_tag` = roll back to any earlier image.

### One-time setup
1. **Cluster access (per namespace):**
   ```bash
   kubectl create ns ogp-staging && kubectl create ns ogp
   kubectl apply -n ogp-staging -f deploy/k8s/ci-rbac.yaml
   kubectl apply -n ogp -f deploy/k8s/ci-rbac.yaml
   NS=ogp-staging
   SERVER=$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')
   CA=$(kubectl config view --raw --minify -o jsonpath='{.clusters[0].cluster.certificate-authority-data}')
   TOKEN=$(kubectl -n $NS get secret ogp-deployer-token -o jsonpath='{.data.token}' | base64 -d)
   cat > kc <<EOF
   apiVersion: v1
   kind: Config
   clusters: [{name: c, cluster: {server: $SERVER, certificate-authority-data: $CA}}]
   users: [{name: ogp-deployer, user: {token: $TOKEN}}]
   contexts: [{name: d, context: {cluster: c, user: ogp-deployer, namespace: $NS}}]
   current-context: d
   EOF
   base64 -w0 kc   # -> GitHub: Settings > Environments > staging > secret KUBECONFIG_B64 ; repeat for production (NS=ogp)
   rm kc
   ```
2. **GitHub → Settings → Environments:** create `staging` and `production`. In each add secrets `KUBECONFIG_B64`, `OGP_DATABASE_URL`, `OGP_SECRET_KEY` (+ any from §2) and variable `APP_URL`. Add required reviewers to `production`.
3. **Image pulls:** GHCR packages are private by default. Create a read-only PAT (`read:packages`) and set `GHCR_PULL_USER` / `GHCR_PULL_TOKEN`, or make the package public.
4. **Private clusters / data residency:** government customers often require in-country hosting. GitHub-hosted runners can't reach a private API server; use a [self-hosted runner](https://docs.github.com/actions/hosting-your-own-runners) inside the network (`runs-on: [self-hosted, linux]`).

### Manual deploy (no CI)
```bash
docker build -f deploy/docker/Dockerfile -t ghcr.io/dataforgeconsult/opengov-pulse:1.0.0 . && docker push ghcr.io/dataforgeconsult/opengov-pulse:1.0.0
ENV=staging IMAGE=ghcr.io/dataforgeconsult/opengov-pulse:1.0.0 OGP_DATABASE_URL=… OGP_SECRET_KEY=… deploy/k8s/scripts/deploy.sh
```

## 4. After the first deploy
1. Open `https://<host>/health` and `/ready`.
2. `kubectl -n ogp exec deploy/ogp-api -- ogp create-admin you@dataforgenigeria.com` (or rely on `OGP_SUPERADMIN_EMAILS` + sign-up).
3. Sign up a test organisation, load sample data from *Get started*, open every module and the public portal, raise and mark-paid an invoice from the admin console.
4. For each customer: an owner sets up the **whistleblower channel key** (Whistleblower page) before the portal is announced. The passphrase cannot be recovered by DataForge; the customer must store it in their own vault.
5. Configure payment webhooks and, for Sovereign customers, the USSD/SMS callbacks (§2).

## 5. Operations
* **Backups:** PostgreSQL point-in-time recovery. Whistleblower reports are ciphertext in the database; without the customer's passphrase they cannot be read by anyone, including from backups.
* **Keys:** losing `OGP_SECRET_KEY` / `OGP_VAULT_KEY` makes MFA secrets and grievance contact details unrecoverable; escrow them.
* **Integrity:** `GET /api/v1/<slug>/verify/<dataset>` re-hashes the live data and compares it with the published version; the console's Open data page shows the chain status. A broken chain means someone edited published rows directly in the database: investigate before republishing.
* **Logs:** request logs carry request IDs; paths containing `/whistle` are never logged. Keep ingress/CDN access logs for those paths disabled too (nginx: a `location ~ /whistle` block with `access_log off`).
* **Scaling:** the API is stateless (rate limiting is per pod; add a shared limiter or CDN rate rules for strict global limits).
* **Monitoring:** `/metrics` (Prometheus; the pod has a Datadog OpenMetrics annotation): organisations, jobs, grievances, signals.
