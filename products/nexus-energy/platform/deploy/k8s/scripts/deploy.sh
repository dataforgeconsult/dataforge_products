#!/usr/bin/env bash
# Deploy one environment. Used by GitHub Actions; runnable by hand.
#   ENV=staging IMAGE=ghcr.io/dataforgeconsult/nexus-energy:<sha> KUBECONFIG_B64=... deploy/k8s/scripts/deploy.sh
set -euo pipefail
: "${ENV:?ENV (staging|production) required}" "${IMAGE:?IMAGE required}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
NS=$([ "$ENV" = production ] && echo nxe || echo nxe-staging)
if [ -n "${KUBECONFIG_B64:-}" ]; then
  export KUBECONFIG="$(mktemp)"; echo "$KUBECONFIG_B64" | base64 -d > "$KUBECONFIG"; chmod 600 "$KUBECONFIG"
fi
kubectl get ns "$NS" >/dev/null 2>&1 || kubectl create ns "$NS"

if [ "${MANAGE_SECRETS:-true}" = "true" ]; then
  : "${NXE_DATABASE_URL:?}" "${NXE_SECRET_KEY:?}"
  args=(--from-literal=NXE_DATABASE_URL="$NXE_DATABASE_URL" --from-literal=NXE_SECRET_KEY="$NXE_SECRET_KEY")
  for v in NXE_SMTP_USERNAME NXE_SMTP_PASSWORD NXE_PAYSTACK_SECRET_KEY NXE_STRIPE_SECRET_KEY \
           NXE_STRIPE_WEBHOOK_SECRET NXE_OIDC_ISSUER NXE_OIDC_CLIENT_ID NXE_OIDC_CLIENT_SECRET; do
    [ -n "${!v:-}" ] && args+=(--from-literal="$v=${!v}")
  done
  kubectl -n "$NS" create secret generic nxe-secrets "${args[@]}" --dry-run=client -o yaml | kubectl apply -f -
  if [ -n "${REGISTRY_USER:-}" ]; then
    kubectl -n "$NS" create secret docker-registry regcred --docker-server="${REGISTRY:-ghcr.io}" --docker-username="$REGISTRY_USER" \
      --docker-password="$REGISTRY_PASSWORD" --dry-run=client -o yaml | kubectl apply -f -
  fi
fi

work="$(mktemp -d)"; cp -r "$ROOT/k8s" "$work/"
( cd "$work/k8s/overlays/$ENV" && kustomize edit set image "ghcr.io/dataforgeconsult/nexus-energy=$IMAGE" )
kustomize build "$work/k8s/overlays/$ENV" | kubectl apply -f -
kubectl -n "$NS" rollout status deploy/nxe-api --timeout=300s
kubectl -n "$NS" rollout status deploy/nxe-worker --timeout=300s
kubectl -n "$NS" exec deploy/nxe-api -- curl -fsS http://127.0.0.1:8093/ready
[ -n "${APP_URL:-}" ] && curl -fsS "$APP_URL/health" && echo
echo "deployed $IMAGE to $NS"
