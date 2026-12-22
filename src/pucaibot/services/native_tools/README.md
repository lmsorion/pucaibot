# pucaibot native tools

This service owns the catalog and execution of tools implemented by pucaibot.
The public MCP Server delegates to this service after authentication and
permission checks. It does not accept public traffic.

The first native tool is `knowledge_search`. Additions should register a tool
in `TOOLS` and implement its dispatch in `main.py`, with the downstream call
made through an existing pucaibot gRPC service.
