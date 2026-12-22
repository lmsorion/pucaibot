FROM docker.1ms.run/library/python:3.11-slim-bookworm
WORKDIR /opt/pucaibot
ENV PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ENV PYTHONPATH=/opt/pucaibot/src
ENV DEEPDOC_MODEL_DIR=/opt/pucaibot/rag/res/deepdoc
RUN apt-get update && apt-get install -y --no-install-recommends \
        libglib2.0-0 libgl1 libgomp1 \
    && apt-get clean
# author:AI_orion 依赖与源码分开。改 Python 不要重建这一层。xgboost 的 GPU 包不参与 CPU 识别
COPY docker/requirements-deepdoc.txt /tmp/requirements-deepdoc.txt
RUN pip install --no-cache-dir -r /tmp/requirements-deepdoc.txt \
    && pip install --no-cache-dir --no-deps "xgboost==3.0.5"
