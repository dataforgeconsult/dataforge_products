#!/usr/bin/env bash
# Deploy one environment. Used by GitHub Actions; runnable by hand.
#   ENV=staging IMAGE=ghcr.io/dataforgeconsult/trade-intelligence-hub:<sha> KUBECONFIG_B64=... deploy/k8s/scripts/deploy.sh
set -euo pipefail
: "${ENV:?ENV (staging|production) required}" "${IMAGE:?IMAGE required}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
NS=$([ "$ENV" = production ] && echo tih || echo tih-staging)
if [ -n "${KUBECONFIG_B64:-}" ]; then
  export KUBECONFIG="$(mktemp)"; echo "$KUBECONFIG_B64" | base64 -d > "$KUBECONFIG"; chmod 600 "$KUBECONFIG"
fi
kubectl get ns "$NS" >/dev/null 2>&1 || kubectl create ns "$NS"

if [ "${MANAGE_SECRETS:-true}" = "true" ]; then
  : "${TIH_DATABASE_URL:?}" "${TIH_SECRET_KEY:?}"
  args=(--from-literal=TIH_DATABASE_URL="$TIH_DATABASE_URL" --from-literal=TIH_SECRET_KEY="$TIH_SECRET_KEY")
  for v in TIH_VAULT_KEY TIH_SMTP_USERNAME TIH_SMTP_PASSWORD TIH_PAYSTACK_SECRET_KEY TIH_STRIPE_SECRET_KEY \
           TIH_STRIPE_WEBHOOK_SECRET TIH_OIDC_ISSUER TIH_OIDC_CLIENT_ID TIH_OIDC_CLIENT_SECRET; do
    [ -n "${!v:-}" ] && args+=(--from-literal="$v=${!v}")
  done
  kubectl -n "$NS" create secret generic tih-secrets "${args[@]}" --dry-run=client -o yaml | kubectl apply -f -
  if [ -n "${REGISTRY_USER:-}" ]; then
    kubectl -n "$NS" create secret docker-registry regcred --docker-server="${REGISTRY:-ghcr.io}" --docker-username="$REGISTRY_USER" \
      --docker-password="$REGISTRY_PASSWORD" --dry-run=client -o yaml | kubectl apply -f -
  fi
fi

work="$(mktemp -d)"; cp -r "$ROOT/k8s" "$work/"
( cd "$work/k8s/overlays/$ENV" && kustomize edit set image "ghcr.io/dataforgeconsult/trade-intelligence-hub=$IMAGE" )
kustomize build "$work/k8s/overlays/$ENV" | kubectl apply -f -
kubectl -n "$NS" rollout status deploy/tih-api --timeout=300s
kubectl -n "$NS" rollout status deploy/tih-worker --timeout=300s
kubectl -n "$NS" exec deploy/tih-api -- curl -fsS http://127.0.0.1:8092/ready
[ -n "${APP_URL:-}" ] && curl -fsS "$APP_URL/health" && echo
echo "deployed $IMAGE to $NS"
