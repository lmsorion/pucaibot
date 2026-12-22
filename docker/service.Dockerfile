FROM pucaibot/runtime-deps:0.1.0
WORKDIR /opt/pucaibot
COPY docker/requirements-monitor.txt /tmp/requirements-monitor.txt
ENV PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
RUN pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements-monitor.txt
ENV PYTHONPATH=/opt/pucaibot/src
# author:AI_orion 依赖已在 runtime-deps 里。这里只换源码并重新生成桩
COPY src ./src
COPY scripts/gen_proto.py scripts/gen_proto.py
RUN python scripts/gen_proto.py
CMD ["python", "-m", "pucaibot.services.iam.main"]
