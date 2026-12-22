"""Read-only settings connection checks. Never return credentials or remote error bodies."""
from __future__ import annotations
import ftplib
from urllib.parse import urlsplit
import httpx

class CheckFailed(ValueError):
    pass

def _url(value):
    value = str(value or '').strip().rstrip('/')
    parsed = urlsplit(value)
    if parsed.scheme not in {'http','https'} or not parsed.hostname or parsed.username or parsed.password:
        raise CheckFailed('Invalid HTTP/HTTPS endpoint; URL credentials are not allowed')
    return value

def _post(url, payload, token=''):
    headers = {'Authorization':'Bearer '+token} if token else {}
    with httpx.Client(timeout=httpx.Timeout(45,connect=8),follow_redirects=False) as client:
        response = client.post(_url(url),json=payload,headers=headers)
    if not response.is_success:
        raise CheckFailed(f'HTTP {response.status_code}; check endpoint, permission and model')
    try:
        result = response.json()
    except ValueError as exc:
        raise CheckFailed('Endpoint returned non-JSON data') from exc
    if not isinstance(result,dict):
        raise CheckFailed('Invalid JSON response')
    return result

def llm(raw):
    cfg=raw.get('llm') or {}
    endpoint=_url(cfg.get('endpoint'))
    key=str(cfg.get('api_key') or '').strip()
    model=str(cfg.get('model') or '').strip()
    if not key or not model:
        raise CheckFailed('Model or API Key is missing')
    if 'compatible-mode' in endpoint.lower() and not endpoint.lower().endswith('/v1'):
        endpoint+='/v1'
    payload={'model':model,'messages':[{'role':'user','content':'Reply OK.'}],'stream':False}
    if cfg.get('temperature') is not None:
        payload['temperature']=cfg['temperature']
    result=_post(endpoint+'/chat/completions',payload,key)
    choices=result.get('choices') or []
    msg=choices[0].get('message') if choices and isinstance(choices[0],dict) else None
    if not isinstance(msg,dict) or not (msg.get('content') or msg.get('reasoning_content')):
        raise CheckFailed('The model did not return a valid answer')
    return '模型连接正常：已实际返回回答；测试未保存配置'

def postgres(raw):
    import psycopg
    cfg=(raw.get('storage') or {}).get('postgres') or {}
    if not all(cfg.get(k) for k in ('host','database','user')):
        raise CheckFailed('PostgreSQL Host/Database/User is missing')
    with psycopg.connect(host=cfg['host'],port=int(cfg.get('port') or 5432),dbname=cfg['database'],user=cfg['user'],password=cfg.get('password') or '',sslmode=cfg.get('sslmode') or 'disable',connect_timeout=8,options='-c statement_timeout=8000') as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT 1, EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name=%s)',(cfg.get('schema') or 'puc_aibot',))
            row=cur.fetchone()
            if not row or row[0]!=1:
                raise CheckFailed('SELECT 1 did not return a valid result')
            if not row[1]:
                raise CheckFailed('Connected, but the configured Schema does not exist')
    return '数据库连接正常：SELECT 1 及 Schema 检查通过，未写入数据'

def redis(raw):
    import redis as redis_lib
    cfg=raw.get('redis') or {}
    if not cfg.get('enabled'):
        raise CheckFailed('Redis is disabled')
    addresses=cfg.get('addresses') or []
    if isinstance(addresses,str):
        addresses=[v.strip() for v in addresses.replace(';',',').split(',') if v.strip()]
    if not addresses:
        raise CheckFailed('Redis addresses are missing')
    nodes=[]
    for address in addresses:
        parsed=urlsplit(address if '://' in address else 'redis://'+address)
        if not parsed.hostname:
            raise CheckFailed('Invalid Redis address')
        nodes.append({'host':parsed.hostname,'port':parsed.port or 6379})
    options={'password':cfg.get('password') or None,'socket_connect_timeout':8,'socket_timeout':8}
    if str(cfg.get('mode') or '').lower()=='cluster' or len(nodes)>1:
        if int(cfg.get('db') or 0)!=0:
            raise CheckFailed('Redis Cluster only supports DB 0')
        from redis.cluster import ClusterNode,RedisCluster
        client=RedisCluster(startup_nodes=[ClusterNode(**v) for v in nodes],**options)
    else:
        client=redis_lib.Redis(**nodes[0],db=int(cfg.get('db') or 0),**options)
    try:
        if not client.ping():
            raise CheckFailed('Redis PING failed')
    finally:
        client.close()
    return 'Redis 连接正常：PING 通过，未写入数据'

def ftp(raw):
    cfg=raw.get('ftp') or {}
    if not cfg.get('enabled') or not cfg.get('host') or not cfg.get('user'):
        raise CheckFailed('FTP is disabled or Host/User is missing')
    with ftplib.FTP(timeout=8) as client:
        client.connect(str(cfg['host']),int(cfg.get('port') or 21))
        client.login(str(cfg['user']),str(cfg.get('password') or ''))
        client.set_pasv(bool(cfg.get('passive',True)))
        client.voidcmd('NOOP')
        client.pwd()
    return 'FTP 连接正常：登录、NOOP、PWD 通过，未上传或删除文件'

def jenkins(raw):
    cfg=raw.get('jenkins') or {}
    if not cfg.get('enabled'):
        raise CheckFailed('Jenkins login is disabled')
    endpoint=_url(cfg.get('url'))
    with httpx.Client(timeout=8,follow_redirects=False) as client:
        response=client.get(endpoint+'/api/json?tree=mode')
    if response.status_code in (401,403):
        if not response.headers.get('X-Jenkins'):
            raise CheckFailed(f'HTTP {response.status_code}; unable to verify this is a Jenkins endpoint')
        return 'Jenkins 地址可达并要求身份验证；工号、密码及 Folder 权限在登录时校验'
    if not response.is_success or not response.headers.get('X-Jenkins'):
        raise CheckFailed(f'Jenkins API check failed: HTTP {response.status_code}')
    return 'Jenkins API 地址可达；工号、密码及 Folder 权限在登录时校验'

def knowledge(raw):
    from pucaibot.services.knowledge.live import _vector_settings
    cfg=_vector_settings(raw)
    if not cfg:
        raise CheckFailed('Embedding/Milvus 配置不完整，请填写服务地址和访问凭据')
    endpoint=_url(cfg['endpoint'])
    if 'compatible-mode' in endpoint.lower() and not endpoint.lower().endswith('/v1'):
        endpoint+='/v1'
    try:
        embedded=_post(endpoint+'/embeddings',{'model':cfg['model'],'input':'connection test','dimensions':cfg['dim']},cfg['key'])
    except CheckFailed as exc:
        raise CheckFailed('Embedding API: '+str(exc)) from exc
    records=embedded.get('data') or []
    vector=records[0].get('embedding') if records and isinstance(records[0],dict) else None
    if not isinstance(vector,list) or len(vector)!=cfg['dim']:
        raise CheckFailed('Embedding dimension differs from the configuration')
    from pucaibot.services.knowledge.milvus_client import MilvusReadError, describe
    try:
        description = describe(cfg)
    except MilvusReadError as exc:
        raise CheckFailed(str(exc)) from None
    for field in description.get('fields') or []:
        if isinstance(field,dict) and field.get('name') == 'embedding':
            params = field.get('params') or {}
            dim = params.get('dim') if isinstance(params,dict) else None
            if dim is not None and str(dim) != str(cfg['dim']):
                raise CheckFailed('Milvus embedding 字段维度与 Embedding 配置不一致')
    return '知识库连接正常：Embedding 维度正确，Milvus SDK 已读取集合结构，未写入向量'

CHECKS={name:globals()[name] for name in ('llm','postgres','redis','ftp','knowledge','jenkins')}

def check(name,raw):
    if name not in CHECKS:
        return {'ok':False,'message':'不支持该连接测试'}
    try:
        return {'ok':True,'message':CHECKS[name](raw)}
    except CheckFailed as exc:
        return {'ok':False,'message':str(exc)}
    except (httpx.TimeoutException,TimeoutError):
        return {'ok':False,'message':'连接超时，请检查地址、网络及服务状态'}
    except Exception as exc:
        return {'ok':False,'message':f'连接失败（{type(exc).__name__}），请检查网络、地址及凭据'}
