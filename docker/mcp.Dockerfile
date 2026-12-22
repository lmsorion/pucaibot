ARG RUNTIME_IMAGE=pucaibot/runtime:0.1.0
FROM docker.1ms.run/library/node:22-bookworm-slim AS node-runtime
FROM ${RUNTIME_IMAGE}
COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=node-runtime /usr/local/lib/node_modules /usr/local/lib/node_modules
COPY docker/requirements-mcp.txt /tmp/requirements-mcp.txt
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm && ln -s /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx && pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements-mcp.txt && node --version && npm --version
ENV NPM_CONFIG_CACHE=/var/cache/pucaibot/mcp/npm
ENV NPM_CONFIG_REGISTRY=https://registry.npmmirror.com
CMD ["python", "-m", "pucaibot.services.mcp.main"]
