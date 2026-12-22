"""MCP SDK transport adapters. Credentials stay inside the MCP process."""
from __future__ import annotations
import os
import shutil
import tempfile
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import timedelta
from urllib.parse import urlsplit

class TransportFailure(RuntimeError):
    pass


def resolve_transport(config):
    forced = config.get('_transport_override')
    if forced in ('http','sse','stdio'):return forced
    transport = str(config.get('transport') or ('http' if config.get('url') else 'stdio')).lower().replace('-', '_')
    if transport in ('http','streamable_http','streamablehttp'):
        return 'sse' if urlsplit(str(config.get('url') or '')).path.rstrip('/').endswith('/sse') else 'http'
    if transport == 'sse' and urlsplit(str(config.get('url') or '')).path.rstrip('/').endswith('/mcp'):
        return 'http'
    if transport not in ('sse','stdio'):
        raise ValueError('Unsupported MCP transport')
    return transport


def child_environment(extra=None):
    allowed = ('PATH','HOME','USER','LOGNAME','SHELL','LANG','LC_ALL','TMPDIR','TMP','TEMP',
               'SYSTEMROOT','WINDIR','COMSPEC','PATHEXT','APPDATA','LOCALAPPDATA','USERPROFILE',
               'NPM_CONFIG_CACHE','NPM_CONFIG_REGISTRY','NODE_EXTRA_CA_CERTS','SSL_CERT_FILE','SSL_CERT_DIR')
    result = {name:os.environ[name] for name in allowed if name in os.environ}
    result.update({str(k):str(v) for k,v in (extra or {}).items()})
    return result


@asynccontextmanager
async def connect(config):
    from mcp import ClientSession
    from mcp.client.sse import sse_client
    from mcp.client.stdio import StdioServerParameters, stdio_client
    from mcp.client.streamable_http import streamablehttp_client
    transport = resolve_transport(config)
    async with AsyncExitStack() as stack:
        stderr = stack.enter_context(tempfile.TemporaryFile(mode='w+',encoding='utf-8',errors='replace'))
        try:
            if transport == 'stdio':
                command = str(config.get('command') or '').strip()
                env = child_environment(config.get('env'))
                if not command or not shutil.which(command,path=env.get('PATH')):
                    raise FileNotFoundError('MCP stdio executable is unavailable')
                streams = await stack.enter_async_context(stdio_client(
                    StdioServerParameters(command=command,args=list(config.get('args') or []),env=env),errlog=stderr))
            elif transport == 'sse':
                streams = await stack.enter_async_context(sse_client(
                    str(config.get('url') or ''),headers=dict(config.get('headers') or {}),timeout=10,sse_read_timeout=60))
            else:
                streams = await stack.enter_async_context(streamablehttp_client(
                    str(config.get('url') or ''),headers=dict(config.get('headers') or {}),timeout=10,sse_read_timeout=60))
            session = await stack.enter_async_context(ClientSession(streams[0],streams[1],read_timeout_seconds=timedelta(seconds=10)))
            yield session
        except Exception:
            if transport == 'stdio':
                stderr.flush(); stderr.seek(0)
                diagnostic = stderr.read()[-8192:].lower()
                if any(text in diagnostic for text in ('e404','cannot find module','module_not_found','could not determine executable','modulenotfounderror')):
                    raise TransportFailure('stdio_dependency_missing') from None
                if any(text in diagnostic for text in ('eai_again','etimedout','enotfound','network request failed')):
                    raise TransportFailure('stdio_dependency_download_failed') from None
            raise
