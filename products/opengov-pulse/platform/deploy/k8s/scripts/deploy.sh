#!/usr/bin/env bash
# Deploy one environment. Used by GitHub Actions; runnable by hand.
#   ENV=staging IMAGE=ghcr.io/dataforgeconsult/opengov-pulse:<sha> KUBECONFIG_B64=... deploy/k8s/scripts/deploy.sh
set -euo pipefail
: "${ENV:?ENV (staging|production) required}" "${IMAGE:?IMAGE required}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
NS=$([ "$ENV" = production ] && echo ogp || echo ogp-staging)
if [ -n "${KUBECONFIG_B64:-}" ]; then
  export KUBECONFIG="$(mktemp)"; echo "$KUBECONFIG_B64" | base64 -d > "$KUBECONFIG"; chmod 600 "$KUBECONFIG"
fi
kubectl get ns "$NS" >/dev/null 2>&1 || kubectl create ns "$NS"

if [ "${MANAGE_SECRETS:-true}" = "true" ]; then
  : "${OGP_DATABASE_URL:?}" "${OGP_SECRET_KEY:?}"
  args=(--from-literal=OGP_DATABASE_URL="$OGP_DATABASE_URL" --from-literal=OGP_SECRET_KEY="$OGP_SECRET_KEY")
  for v in OGP_VAULT_KEY OGP_USSD_SHARED_SECRET OGP_SMS_SHARED_SECRET OGP_SMTP_USERNAME OGP_SMTP_PASSWORD OGP_PAYSTACK_SECRET_KEY OGP_STRIPE_SECRET_KEY \
           OGP_STRIPE_WEBHOOK_SECRET OGP_OIDC_ISSUER OGP_OIDC_CLIENT_ID OGP_OIDC_CLIENT_SECRET; do
    [ -n "${!v:-}" ] && args+=(--from-literal="$v=${!v}")
  done
  kubectl -n "$NS" create secret generic ogp-secrets "${args[@]}" --dry-run=client -o yaml | kubectl apply -f -
  if [ -n "${REGISTRY_USER:-}" ]; then
    kubectl -n "$NS" create secret docker-registry regcred --docker-server="${REGISTRY:-ghcr.io}" --docker-username="$REGISTRY_USER" \
      --docker-password="$REGISTRY_PASSWORD" --dry-run=client -o yaml | kubectl apply -f -
  fi
fi

work="$(mktemp -d)"; cp -r "$ROOT/k8s" "$work/"
( cd "$work/k8s/overlays/$ENV" && kustomize edit set image "ghcr.io/dataforgeconsult/opengov-pulse=$IMAGE" )
kustomize build "$work/k8s/overlays/$ENV" | kubectl apply -f -
kubectl -n "$NS" rollout status deploy/ogp-api --timeout=300s
kubectl -n "$NS" rollout status deploy/ogp-worker --timeout=300s
kubectl -n "$NS" exec deploy/ogp-api -- curl -fsS http://127.0.0.1:8091/ready
[ -n "${APP_URL:-}" ] && curl -fsS "$APP_URL/health" && echo
echo "deployed $IMAGE to $NS"
