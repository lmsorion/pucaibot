# Public MCP Server and control plane

This service is the inbound MCP Server. It authenticates external clients with
personal bearer tokens, applies tool permissions, and records audit logs. It
does not connect to external MCP servers.

The existing `pucaibot.services.mcp` service remains the outbound MCP Client.
It connects to configured stdio, SSE, and Streamable HTTP MCP servers. The two
services communicate through the internal pucaibot adapter endpoints.

Set `MCP_DATABASE_URL` to a PostgreSQL connection string, then run:

```powershell
python -m pucaibot.services.mcp_server.main
```

The service listens on port 18080. Tokens are returned only when created and are stored as SHA-256 hashes. Build the image with `docker build -f docker/mcp-control.Dockerfile .`.

Set `PUCAIBOT_TOOL_BACKEND_URL` to the native-tools HTTP service that exposes
`/internal/tools` and `/internal/tools/call`. These endpoints
are intended for service-to-service traffic and receive the authenticated
user identity in `X-Pucaibot-*` headers.
