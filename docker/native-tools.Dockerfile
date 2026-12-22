ARG RUNTIME_IMAGE=pucaibot/runtime:0.1.0
FROM ${RUNTIME_IMAGE}
ENV PYTHONUNBUFFERED=1
EXPOSE 8090
CMD ["python", "-m", "pucaibot.services.native_tools.main"]
