#!/bin/bash
# author:AI_orion 只向 namespace pucaibot 提交资源，拒绝清单里出现 aibot 或 puc
set -euo pipefail
ROOT=$(cd "$(dirname "$0")" && pwd)
cd "$ROOT"
rendered=$(kubectl kustomize k8s)
if echo "$rendered" | grep -E 'namespace:[[:space:]]+(aibot|puc)([[:space:]]|$)'; then
  echo "refuse: manifest names aibot or puc" >&2
  exit 1
fi
namespaces=$(echo "$rendered" | awk '/^[[:space:]]*namespace:/{print $2}' | sort -u)
if [[ "$namespaces" != "pucaibot" ]]; then
  echo "refuse: namespaces are [$namespaces]" >&2
  exit 1
fi
kubectl apply -f k8s/namespace.yaml
kubectl apply -k k8s --dry-run=server
kubectl apply -k k8s
kubectl -n pucaibot get deploy,svc,pods
