import pytest
from pucaibot.services.knowledge import live,milvus_client as sdk
from pucaibot.services.has import config_checks
SETTINGS={'uri':'https://cluster.example','token':'private-token','database':'db','collection':'chunks','endpoint':'https://embed.example/v1','key':'private-embed','model':'embedding','dim':2}
class Client:
    def __init__(self):self.calls=[];self.closed=False
    def close(self):self.closed=True
    def has_collection(self, *args, **kwargs):return False
    def describe_collection(self,**kwargs):
        self.calls.append(('describe',kwargs));return {'fields':[{'name':'embedding','params':{'dim':2}}]}
    def search(self,**kwargs):
        self.calls.append(('search',kwargs));return [[{'distance':0.2,'entity':{'doc_id':'id','filename':'guide','ordinal':2,'text':'passage','image_path':'knowledge/id/media/1.png'}}]]
@pytest.fixture
def client(monkeypatch):
    seen=[];clients=[]
    def factory(**kwargs):
        seen.append(kwargs);value=Client();clients.append(value);return value
    monkeypatch.setattr(sdk,'_client_factory',factory)
    return seen,clients

def test_describe_uses_sdk_credentials_database_timeout_and_closes(client):
    seen,clients=client
    assert sdk.describe(SETTINGS)['fields']
    assert seen==[{'uri':SETTINGS['uri'],'token':'private-token','db_name':'db','timeout':8}]
    assert clients[0].calls==[('describe',{'collection_name':'chunks','timeout':8})]
    assert clients[0].closed

def test_changed_credentials_create_fresh_client(client):
    seen,clients=client
    sdk.describe(SETTINGS);sdk.describe({**SETTINGS,'token':'changed-token'})
    assert len(clients)==2 and all(c.closed for c in clients)
    assert [c['token'] for c in seen]==['private-token','changed-token']

def test_search_only_read_operations_and_closes(client):
    seen,clients=client
    assert sdk.search(SETTINGS,[1,2],3)[0][0]['entity']['doc_id']=='id'
    name,kwargs=clients[0].calls[0]
    assert name=='search' and kwargs['timeout']==8 and kwargs['anns_field']=='embedding'
    assert kwargs['limit']==3 and kwargs['data']==[[1.,2.]]
    assert clients[0].closed

def test_failed_search_closes_and_sanitizes(monkeypatch):
    value=Client()
    def fail(**kwargs):raise RuntimeError('private-token and user:password')
    value.search=fail;monkeypatch.setattr(sdk,'_client_factory',lambda **kwargs:value)
    with pytest.raises(sdk.MilvusReadError) as error:sdk.search(SETTINGS,[1,2],1)
    assert 'private' not in str(error.value) and 'password' not in str(error.value)
    assert value.closed

def test_constructor_failure_is_sanitized(monkeypatch):
    def fail(**kwargs):raise RuntimeError('private-token')
    monkeypatch.setattr(sdk,'_client_factory',fail)
    with pytest.raises(sdk.MilvusReadError) as error:sdk.describe(SETTINGS)
    assert 'private' not in str(error.value)

def test_missing_sdk_is_actionable(monkeypatch):
    def fail(**kwargs):raise ImportError('missing')
    monkeypatch.setattr(sdk,'_client_factory',fail)
    with pytest.raises(sdk.MilvusReadError) as error:sdk.describe(SETTINGS)
    assert 'SDK' in str(error.value)

def test_network_sdk_uri_and_token_priority():
    raw={'knowledge':{'milvus':{'uri':'http://127.0.0.1:19530','token':'token','user':'user','password':'password'},'embedding_endpoint':'https://e.test/v1','embedding_api_key':'key'}}
    assert live._vector_settings(raw)['uri']=='http://127.0.0.1:19530'
    assert live._vector_settings(raw)['token']=='token'
    raw['knowledge']['milvus']['token']=''
    assert live._vector_settings(raw)['token']=='user:password'

def test_live_retrieval_uses_sdk_and_preserves_source(monkeypatch,client):
    monkeypatch.setattr(live,'_config_data',lambda:{})
    monkeypatch.setattr(live,'_vector_settings',lambda raw:SETTINGS)
    monkeypatch.setattr(live,'_embed_texts',lambda settings,texts:[[1,2]])
    monkeypatch.setattr(live,'_post_json',lambda *args,**kwargs:pytest.fail('Milvus must use SDK'))
    hits=live._search_vector_rows('query',2)
    assert hits[0]['doc_id']=='id' and hits[0]['source']=='vector' and hits[0]['image_path'].endswith('1.png')

def test_vector_failure_sanitizes_logs_and_allows_lexical_fallback(monkeypatch,caplog):
    monkeypatch.setattr(live,'_config_data',lambda:{})
    monkeypatch.setattr(live,'_vector_settings',lambda raw:SETTINGS)
    monkeypatch.setattr(live,'_embed_texts',lambda settings,texts:[[1,2]])
    def fail(*args):raise RuntimeError('private-token')
    monkeypatch.setattr(sdk,'search',fail)
    assert live._search_vector_rows('query',2)==[]
    assert 'RuntimeError' in caplog.text and 'private' not in caplog.text

def test_check_embedding_and_sdk_collection(monkeypatch,client):
    monkeypatch.setattr(live,'_vector_settings',lambda raw:SETTINGS)
    requests=[]
    monkeypatch.setattr(config_checks,'_post',lambda *args:requests.append(args) or {'data':[{'embedding':[1,2]}]})
    assert config_checks.check('knowledge',{})['ok']
    assert len(requests)==1 and requests[0][0].endswith('/embeddings') and client[1][0].closed

def test_collection_dimension_mismatch(monkeypatch):
    monkeypatch.setattr(live,'_vector_settings',lambda raw:SETTINGS)
    monkeypatch.setattr(config_checks,'_post',lambda *args:{'data':[{'embedding':[1,2]}]})
    monkeypatch.setattr(sdk,'describe',lambda settings:{'fields':[{'name':'embedding','params':{'dim':3}}]})
    assert not config_checks.check('knowledge',{})['ok']


@pytest.mark.parametrize("uri",["local.db","file:///tmp/local.db","https://user:password@example.test"])
def test_local_db_and_embedded_credentials_rejected_before_sdk(uri,monkeypatch):
    monkeypatch.setattr(sdk,"_client_factory",lambda **kwargs:pytest.fail("must not create local database"))
    with pytest.raises(sdk.MilvusReadError):sdk.describe({**SETTINGS,"uri":uri})
