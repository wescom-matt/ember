#!/bin/sh
# Apply the Ember manifest and wait until it is ready.
# On failure, print the deployment, pod events and logs so the next build
# explains itself. Never prints secret values; the manifest has none.
set -eu

ns=${1:-}
port=${2:-}
case "$ns" in
  dev|staging|prod) ;;
  *) echo "refusing namespace" >&2; exit 2 ;;
esac
case "$port" in
  30601|30602|30603) ;;
  *) echo "refusing node port" >&2; exit 2 ;;
esac
if [ -z "${IMAGE_REPO:-}" ] || [ -z "${IMAGE_TAG:-}" ]; then
  echo "IMAGE_REPO and IMAGE_TAG must be set" >&2
  exit 2
fi
case "$IMAGE_TAG" in
  *[!A-Za-z0-9._-]*) echo "refusing image tag" >&2; exit 2 ;;
esac
case "$IMAGE_REPO" in
  *[!A-Za-z0-9._:/-]*) echo "refusing image repo" >&2; exit 2 ;;
esac

# Built first, so a failed sed stops here instead of sending half a manifest.
manifest=$(sed -e "s|__IMAGE__|${IMAGE_REPO}:${IMAGE_TAG}|" -e "s|__NODEPORT__|${port}|" k8s/ember.yaml)
printf '%s\n' "$manifest" | kubectl -n "$ns" apply -f -

if kubectl -n "$ns" rollout status deployment/ember --timeout=300s; then
  exit 0
fi

echo "==== ember in ${ns} did not become ready ===="
kubectl -n "$ns" describe deployment/ember || true
kubectl -n "$ns" get pods -l app=ember -o wide || true
kubectl -n "$ns" describe pods -l app=ember || true
kubectl -n "$ns" logs -l app=ember --all-containers --tail=200 --prefix=true || true
kubectl -n "$ns" logs -l app=ember --all-containers --tail=200 --prefix=true --previous || true
exit 1
