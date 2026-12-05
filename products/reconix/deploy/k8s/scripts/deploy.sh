#!/usr/bin/env bash
# Deploy Reconix to one environment. Used by bitbucket-pipelines.yml; also runnable by hand.
#
#   ENV=staging IMAGE=registry.example.com/reconix:1.1.0-42-ab12cd3 ./deploy/k8s/scripts/deploy.sh
#
# Required: kubectl + kustomize on PATH, and a kubeconfig (KUBECONFIG, or KUBECONFIG_B64 = base64 kubeconfig).
# Optional secret management (MANAGE_SECRETS=true): creates/updates the Kubernetes secrets from environment
# variables so they live only in Bitbucket "secured" deployment variables:
#   reconix-secrets : RECONIX_DATABASE_URL RECONIX_API_KEYS RECONIX_SECRET_KEY RECONIX_AI_GATEWAY_API_KEY
#                     [RECONIX_SMTP_USERNAME RECONIX_SMTP_PASSWORD RECONIX_KAFKA_SASL_USERNAME RECONIX_KAFKA_SASL_PASSWORD RECONIX_LICENSE]
#   regcred         : REGISTRY, REGISTRY_USER, REGISTRY_PASSWORD (image pull secret)
# Use MANAGE_SECRETS=false when secrets come from Vault / External Secrets / Sealed Secrets.
set -euo pipefail
ENV="${ENV:?set ENV=staging|production}"
IMAGE="${IMAGE:?set IMAGE=<registry>/<repo>:<tag>}"
OVERLAY="deploy/k8s/overlays/${ENV}"
[ -d "$OVERLAY" ] || { echo "no overlay $OVERLAY"; exit 1; }
NS=$(awk '/^namespace:/{print $2}' "$OVERLAY/kustomization.yaml")

if [ -n "${KUBECONFIG_B64:-}" ]; then
  mkdir -p "$HOME/.kube"; echo "$KUBECONFIG_B64" | base64 -d > "$HOME/.kube/config"; chmod 600 "$HOME/.kube/config"
  export KUBECONFIG="$HOME/.kube/config"
fi
echo ">> cluster: $(kubectl config current-context) | namespace: $NS | image: $IMAGE"
kubectl get ns "$NS" >/dev/null 2>&1 || kubectl create ns "$NS" || true

if [ "${MANAGE_SECRETS:-true}" = "true" ]; then
  echo ">> secrets"
  args=()
  for v in RECONIX_DATABASE_URL RECONIX_API_KEYS RECONIX_SECRET_KEY RECONIX_AI_GATEWAY_API_KEY RECONIX_SMTP_USERNAME \
           RECONIX_SMTP_PASSWORD RECONIX_KAFKA_SASL_USERNAME RECONIX_KAFKA_SASL_PASSWORD RECONIX_LICENSE; do
    if [ -n "${!v:-}" ]; then args+=("--from-literal=$v=${!v}"); fi
  done
  for v in RECONIX_DATABASE_URL RECONIX_API_KEYS RECONIX_SECRET_KEY; do
    [ -n "${!v:-}" ] || { echo "missing required secret variable $v"; exit 1; }
  done
  kubectl -n "$NS" create secret generic reconix-secrets "${args[@]}" --dry-run=client -o yaml | kubectl apply -f -
  if [ -n "${REGISTRY_USER:-}" ]; then
    kubectl -n "$NS" create secret docker-registry regcred --docker-server="${REGISTRY:?}" \
      --docker-username="$REGISTRY_USER" --docker-password="${REGISTRY_PASSWORD:?}" --dry-run=client -o yaml | kubectl apply -f -
  fi
fi

echo ">> manifests"
WORK=$(mktemp -d); cp -r deploy/k8s "$WORK/"
( cd "$WORK/k8s/overlays/$ENV" && kustomize edit set image "registry.example.com/reconix=${IMAGE}" )
kustomize build "$WORK/k8s/overlays/$ENV" > "$WORK/rendered.yaml"
kubectl apply -f "$WORK/rendered.yaml"

echo ">> rollout"
kubectl -n "$NS" rollout status deploy/reconix-api --timeout="${ROLLOUT_TIMEOUT:-300s}"
kubectl -n "$NS" rollout status deploy/reconix-worker --timeout="${WORKER_ROLLOUT_TIMEOUT:-900s}"

echo ">> smoke test"
POD=$(kubectl -n "$NS" get pod -l app=reconix,component=api -o jsonpath='{.items[0].metadata.name}')
kubectl -n "$NS" exec "$POD" -- curl -fsS http://localhost:8080/health
kubectl -n "$NS" exec "$POD" -- curl -fsS http://localhost:8080/ready
if [ -n "${APP_URL:-}" ]; then curl -fsS "$APP_URL/health" && echo " (via ingress $APP_URL)"; fi
echo ">> deployed $IMAGE to $ENV"
