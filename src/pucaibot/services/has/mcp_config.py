"""Validate MCP edits and preserve redacted credentials across form round trips."""
import copy,re
from urllib.parse import urlsplit
MASK='********'
SECRET_FLAGS={'--token','--api-key','--apikey','--password','--secret','--authorization','--auth','-c','-e','--eval','-H','--headers','--header'}

def masked(value):return isinstance(value,str) and bool(value) and set(value)<={'*','●','•'}

def _url_public(value):
    try:
        p=urlsplit(value)
        return MASK if p.username or p.password or p.query or p.fragment else value
    except ValueError:return MASK

def _args_public(values):
    result=[];hide=False
    for value in values:
        text=str(value)
        sensitive=hide or bool(re.search(r'(?i)(token|password|api[-_]?key|secret|authorization)\s*[:=]',text))
        result.append(MASK if sensitive else _url_public(text))
        hide=text.lower() in SECRET_FLAGS
    return result

def public_mcp(raw):
    src=raw.get('mcp') or {}
    result={'enabled':bool(src.get('enabled',False)),'default_target_host':str(src.get('default_target_host') or ''),'servers':[]}
    for server in src.get('servers') or []:
        if not isinstance(server,dict):continue
        result['servers'].append({'name':str(server.get('name') or ''),'enabled':server.get('enabled',True),
            'transport':str(server.get('transport') or server.get('type') or ('http' if server.get('url') else 'stdio')),
            'url':_url_public(str(server.get('url') or '')),'command':str(server.get('command') or ''),
            'args':_args_public(server.get('args') or []),
            'env':{str(k):MASK for k in (server.get('env') or {})},
            'headers':{str(k):MASK for k in (server.get('headers') or server.get('header') or {})}})
    return result

def _text(value,limit=8192):
    if not isinstance(value,str) or len(value)>limit or '\x00' in value:raise ValueError('MCP 配置文本格式无效或过长')
    return value

def _secret_map(incoming,previous,remove,kind):
    if not isinstance(incoming,dict) or len(incoming)>128:raise ValueError('MCP Headers/Env 必须是 JSON 对象，最多128项')
    result=copy.deepcopy(previous)
    seen=set()
    for k,v in incoming.items():
        if not isinstance(k,str) or not re.fullmatch(r"[A-Za-z0-9_!#$%&'*+.^`|~-]{1,128}",k):raise ValueError('MCP Headers/Env 键名无效')
        name=k.lower() if kind=="headers" else k
        if name in seen:raise ValueError("MCP Header 名称重复（不区分大小写）")
        seen.add(name)
        prior_key=next((old for old in previous if old.lower()==k.lower()),None) if kind=="headers" else k if k in previous else None
        value=_text(v)
        if '\r' in value or '\n' in value:raise ValueError('MCP Headers/Env 值不能包含换行')
        if not value or masked(value):
            if prior_key is None and masked(value):raise ValueError('新 MCP 凭据不能使用掩码，请填写真实值')
            continue
        if kind=="headers" and k.lower()=="authorization" and re.fullmatch(r"pucut_[A-Za-z0-9_-]+",value.strip()):
            value="Bearer "+value.strip()
        if kind=="headers":
            for old in list(result):
                if old.lower()==k.lower() and old!=k:result.pop(old)
        result[k]=value
    if not isinstance(remove,list) or not all(isinstance(k,str) for k in remove):raise ValueError('MCP 删除凭据键列表无效')
    for key in remove:result.pop(key,None)
    return result

def merge_mcp(payload,raw):
    if not isinstance(payload,dict):raise ValueError('MCP 配置必须是对象')
    if set(payload)-{'enabled','default_target_host','servers'}:raise ValueError('不支持的 MCP 配置项')
    result=copy.deepcopy(raw.get('mcp') or {})
    if 'enabled' in payload:
        if not isinstance(payload['enabled'],bool):raise ValueError('MCP 启用必须为布尔值')
        result['enabled']=payload['enabled']
    if 'default_target_host' in payload:
        host=_text(payload['default_target_host'],253).strip()
        if host and (any(c.isspace() for c in host) or any(c in host for c in '/?#@')):raise ValueError('默认 Lab 必须是主机名或 IP')
        if host or 'default_target_host' in result:result['default_target_host']=host
    if 'servers' not in payload:return result
    servers=payload['servers']
    if not isinstance(servers,list) or len(servers)>64:raise ValueError('MCP Servers 必须是数组，最多64个')
    old={s.get('name'):s for s in result.get('servers') or [] if isinstance(s,dict)}
    merged=[];names=set()
    for item in servers:
        if not isinstance(item,dict):raise ValueError('MCP Server 必须是对象')
        allowed={'name','enabled','transport','type','url','command','args','env','headers','header','__remove_headers','__remove_env'}
        if set(item)-allowed:raise ValueError('不支持的 MCP Server 配置项')
        name=_text(item.get('name',''),128).strip()
        if not name or name in names or any(c in name for c in '\r\n\t'):raise ValueError('MCP Server 名称为空或重复')
        names.add(name);previous=old.get(name,{})
        server=copy.deepcopy(previous);server['name']=name
        if 'enabled' in item:
            if not isinstance(item['enabled'],bool):raise ValueError('MCP Server 启用必须为布尔值')
            server['enabled']=item['enabled']
        if 'transport' in item or 'type' in item:server['transport']=_text(item.get('transport') or item.get('type')).lower().replace('-','_')
        transport=server.get('transport') or ('http' if item.get('url') or server.get('url') else 'stdio')
        if transport in ('streamable_http','streamablehttp'):transport='http'
        if transport not in ('http','sse','stdio'):raise ValueError('MCP 传输类型仅支持 HTTP、SSE、stdio')
        server['transport']=transport
        for field in ('url','command'):
            if field not in item:continue
            value=_text(item[field]).strip()
            if masked(value):
                if not previous.get(field):raise ValueError('新增 MCP 地址或命令不能使用掩码')
                value=previous[field]
            server[field]=value
        if 'args' in item:
            args=item['args']
            if not isinstance(args,list) or len(args)>256:raise ValueError('MCP args 必须是字符串数组')
            values=[]
            for i,v in enumerate(args):
                value=_text(v)
                if masked(value):
                    if i>=len(previous.get('args') or []):raise ValueError('新增 MCP 参数不能使用掩码')
                    value=previous['args'][i]
                values.append(value)
            server['args']=values
        for field in ('headers','env'):
            alias='header' if field=='headers' else field
            prior=previous.get(field) or previous.get(alias) or {}
            if field in item or alias in item or '__remove_'+field in item:
                server[field]=_secret_map(item.get(field,item.get(alias,{})),prior,item.get('__remove_'+field,[]),field)
                if field=='headers':server.pop('header',None)
        if transport=='stdio':
            if not str(server.get('command') or '').strip():raise ValueError('stdio MCP 必须填写命令')
        else:
            try:p=urlsplit(server.get('url') or '')
            except ValueError:raise ValueError('MCP HTTP/SSE 地址无效') from None
            if p.scheme not in ('http','https') or not p.hostname or any(c in server.get('url','') for c in '\r\n'):raise ValueError('MCP HTTP/SSE 必须填写有效的 http/https 地址')
        if previous:
            for key,default in (('command',''),('url',''),('args',[]),('env',{}),('headers',{}),('enabled',True)):
                if key not in previous and server.get(key)==default:server.pop(key,None)
            implied=previous.get('type') or ('http' if previous.get('url') else 'stdio')
            if 'transport' not in previous and server.get('transport')==implied:server.pop('transport',None)
        merged.append(server)
    result['servers']=merged
    return result
