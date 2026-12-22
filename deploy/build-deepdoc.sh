#!/bin/bash
# author:AI_orion deepdoc 镜像带 ONNX 和 PDF 解析，不能复用 runtime 标签
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
export BUILDKIT_HOST=unix:///run/buildkit-k8s.io/buildkitd.sock
VER=${1:-0.1.0}
nerdctl -n k8s.io build -t "pucaibot/deepdoc:${VER}" -f docker/deepdoc.Dockerfile .
nerdctl -n k8s.io images | grep 'pucaibot/deepdoc'
