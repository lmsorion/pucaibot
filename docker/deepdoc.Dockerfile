FROM pucaibot/deepdoc-deps:0.1.0
WORKDIR /opt/pucaibot
ENV PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ENV PYTHONPATH=/opt/pucaibot/src
ENV DEEPDOC_MODEL_DIR=/opt/pucaibot/rag/res/deepdoc
# author:AI_orion 依赖镜像里还没有数据库客户端。这一层与源码无关，只在首次构建时安装
RUN pip install --no-cache-dir "psycopg[binary]"
COPY src ./src
COPY scripts/gen_proto.py scripts/gen_proto.py
COPY docker/deepdoc-entrypoint.sh /opt/pucaibot/deepdoc-entrypoint.sh
RUN python scripts/gen_proto.py && chmod +x /opt/pucaibot/deepdoc-entrypoint.sh
EXPOSE 50051 19090
ENTRYPOINT ["/opt/pucaibot/deepdoc-entrypoint.sh"]
