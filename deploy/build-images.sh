#!/bin/bash
# author:AI_orion 在 k8s.io 里构建一份运行时镜像，再按服务名打标签。deepdoc 用 deploy/build-deepdoc.sh
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
export BUILDKIT_HOST=unix:///run/buildkit-k8s.io/buildkitd.sock
VER=${1:-0.1.0}
nerdctl -n k8s.io build -t "pucaibot/runtime:${VER}" -f docker/service.Dockerfile .
services=(
  has wsas iam agent-session knowledge-server toolpackage-server onsite-server puc-version-server
  sim-control sim-worker note-server suggestion-server agent-server
  memory-server prompt-server rag-server function-tool-server data-center
  llm-gateway database-gateway frs version-management-server authorization-server manuals-server designs-server protocols-server
)
for name in "${services[@]}"; do
  nerdctl -n k8s.io tag "pucaibot/runtime:${VER}" "pucaibot/${name}:${VER}"
done
nerdctl -n k8s.io build --build-arg "RUNTIME_IMAGE=pucaibot/runtime:${VER}" -t "pucaibot/mcp-server:${VER}" -f docker/mcp.Dockerfile .
nerdctl -n k8s.io build --build-arg "RUNTIME_IMAGE=pucaibot/runtime:${VER}" -t "pucaibot/mcp-control-server:${VER}" -f docker/mcp-control.Dockerfile .
nerdctl -n k8s.io build --build-arg "RUNTIME_IMAGE=pucaibot/runtime:${VER}" -t "pucaibot/native-tools:${VER}" -f docker/native-tools.Dockerfile .
nerdctl -n k8s.io build -t "pucaibot/pucaibot-web:${VER}" -f docker/web.Dockerfile .
nerdctl -n k8s.io images | grep '^pucaibot/'

# Author: 连茂森（AI）. Isolated Python runtime.
nerdctl -n k8s.io build -t "pucaibot/log-python:${VER}" -f docker/log-python.Dockerfile .
