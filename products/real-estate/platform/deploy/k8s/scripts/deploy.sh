#!/usr/bin/env bash
# Deploy one environment. Used by GitHub Actions; runnable by hand.
#   ENV=staging IMAGE=ghcr.io/dataforgeconsult/dataforge-realestate:<sha> KUBECONFIG_B64=... deploy/k8s/scripts/deploy.sh
set -euo pipefail
: "${ENV:?ENV (staging|production) required}" "${IMAGE:?IMAGE required}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
NS=$([ "$ENV" = production ] && echo dfre || echo dfre-staging)
if [ -n "${KUBECONFIG_B64:-}" ]; then
  export KUBECONFIG="$(mktemp)"; echo "$KUBECONFIG_B64" | base64 -d > "$KUBECONFIG"; chmod 600 "$KUBECONFIG"
fi
kubectl get ns "$NS" >/dev/null 2>&1 || kubectl create ns "$NS"

if [ "${MANAGE_SECRETS:-true}" = "true" ]; then
  : "${DFRE_DATABASE_URL:?}" "${DFRE_SECRET_KEY:?}"
  args=(--from-literal=DFRE_DATABASE_URL="$DFRE_DATABASE_URL" --from-literal=DFRE_SECRET_KEY="$DFRE_SECRET_KEY")
  for v in DFRE_VAULT_KEY DFRE_LEDGER_SIGNING_KEY DFRE_SMTP_USERNAME DFRE_SMTP_PASSWORD DFRE_PAYSTACK_SECRET_KEY DFRE_STRIPE_SECRET_KEY \
           DFRE_STRIPE_WEBHOOK_SECRET DFRE_TWILIO_AUTH_TOKEN DFRE_OIDC_ISSUER DFRE_OIDC_CLIENT_ID DFRE_OIDC_CLIENT_SECRET DFRE_HF_API_KEY; do
    [ -n "${!v:-}" ] && args+=(--from-literal="$v=${!v}")
  done
  kubectl -n "$NS" create secret generic dfre-secrets "${args[@]}" --dry-run=client -o yaml | kubectl apply -f -
  if [ -n "${REGISTRY_USER:-}" ]; then
    kubectl -n "$NS" create secret docker-registry regcred --docker-server="${REGISTRY:-ghcr.io}" --docker-username="$REGISTRY_USER" \
      --docker-password="$REGISTRY_PASSWORD" --dry-run=client -o yaml | kubectl apply -f -
  fi
fi

work="$(mktemp -d)"; cp -r "$ROOT/k8s" "$work/"
( cd "$work/k8s/overlays/$ENV" && kustomize edit set image "ghcr.io/dataforgeconsult/dataforge-realestate=$IMAGE" )
kustomize build "$work/k8s/overlays/$ENV" | kubectl apply -f -
kubectl -n "$NS" rollout status deploy/dfre-api --timeout=300s
kubectl -n "$NS" rollout status deploy/dfre-worker --timeout=300s
kubectl -n "$NS" exec deploy/dfre-api -- curl -fsS http://127.0.0.1:8090/ready
[ -n "${APP_URL:-}" ] && curl -fsS "$APP_URL/health" && echo
echo "deployed $IMAGE to $NS"
