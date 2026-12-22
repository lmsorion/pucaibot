FROM docker.1ms.run/library/python:3.11-slim-bookworm
WORKDIR /opt/pucaibot
ENV PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ENV PYTHONPATH=/opt/pucaibot/src
# author:AI_orion 依赖与源码分开。改 Python 不要重建这一层
COPY docker/requirements-service.txt /tmp/requirements-service.txt
RUN pip install --no-cache-dir -r /tmp/requirements-service.txt
CMD ["python", "-m", "pucaibot.services.iam.main"]
