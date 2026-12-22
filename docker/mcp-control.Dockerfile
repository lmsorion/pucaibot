ARG RUNTIME_IMAGE=pucaibot/runtime:0.1.0
FROM ${RUNTIME_IMAGE}
ENV PYTHONUNBUFFERED=1
EXPOSE 18080
CMD ["python", "-m", "pucaibot.services.mcp_server.main"]
