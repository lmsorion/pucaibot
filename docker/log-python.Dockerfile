FROM docker.1ms.run/library/python:3.11-slim-bookworm
RUN pip install --index-url https://pypi.tuna.tsinghua.edu.cn/simple --no-cache-dir numpy==2.2.6 pandas==2.2.3 matplotlib==3.10.3 zstandard==0.23.0
ENV PYTHONDONTWRITEBYTECODE=1 HOME=/tmp MPLCONFIGDIR=/tmp/mpl
USER 10001:10001
WORKDIR /tmp
CMD ["python", "--version"]
