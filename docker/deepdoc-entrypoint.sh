#!/bin/sh
# author:AI_orion 模型目录挂在节点上。已有文件则跳过下载
set -e
MODEL_DIR="${DEEPDOC_MODEL_DIR:-/opt/pucaibot/rag/res/deepdoc}"
mkdir -p "$MODEL_DIR"
python /opt/pucaibot/src/pucaibot/services/deepdoc/download_deps.py "$MODEL_DIR"
exec python -m pucaibot.services.deepdoc.main
