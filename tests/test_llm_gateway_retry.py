"""作者：连茂森（AI）。模型网关有限重试与总超时预算，不调用真实模型。"""
from datetime import datetime, timezone
from email.message import Message
from email.utils import format_datetime
import io
import json
import socket
import urllib.error

import pytest

from pucaibot.common.errors import AppError
from pucaibot.services.llm_gateway import chat
from pucaibot.services.llm_gateway.settings import LlmSettings


class Response:
    def __init__(self, body=None):
        self.body = body if body is not None else {'choices':[{'message':{'content':'ready'}}]}
    def read(self):
        return self.body if isinstance(self.body, bytes) else json.dumps(self.body).encode()
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False


@pytest.fixture
def clock(monkeypatch):
    value=[100.0]
    sleeps=[]
    monkeypatch.setattr(chat.time,'monotonic',lambda:value[0])
    def sleep(delay):
        sleeps.append(delay);value[0]+=delay
    monkeypatch.setattr(chat.time,'sleep',sleep)
    return value,sleeps


def settings(timeout=20):
    return LlmSettings('https://example.invalid/v1?secret=endpoint-token','secret-api-key','test-model','',timeout,None)


def invoke(timeout=20):
    return chat.post_chat(settings(timeout),'test-model',[{'role':'user','text':'private-log-text'}])


def http_error(status,retry_after=None):
    headers=Message()
    if retry_after is not None:headers['Retry-After']=retry_after
    return urllib.error.HTTPError('https://example.invalid/private',status,'private-upstream-message',headers,io.BytesIO(b'secret-upstream-response'))


def test_two_fast_timeouts_then_success_share_one_budget(monkeypatch,clock,caplog):
    now,sleeps=clock;timeouts=[]
    errors=iter([socket.timeout('secret-network-detail'),urllib.error.URLError(TimeoutError('secret-network-detail')),Response()])
    def open_request(request,timeout):
        timeouts.append(timeout);next_item=next(errors)
        if isinstance(next_item,Exception):raise next_item
        return next_item
    monkeypatch.setattr(chat.urllib.request,'urlopen',open_request)
    assert invoke()=='ready'
    assert sleeps==[1.0,2.0] and timeouts==[20.0,19.0,17.0]
    assert 'attempt=1' in caplog.text and 'attempt=2' in caplog.text
    for secret in ('private-log-text','secret-api-key','secret-upstream-response','endpoint-token','secret-network-detail'):
        assert secret not in caplog.text


@pytest.mark.parametrize('status',[401,403,400,404,413,500])
def test_permanent_http_failures_are_not_retried(monkeypatch,clock,status):
    attempts=[]
    def fail(request,timeout):
        attempts.append(timeout);raise http_error(status)
    monkeypatch.setattr(chat.urllib.request,'urlopen',fail)
    with pytest.raises(AppError) as caught:invoke()
    assert len(attempts)==1 and clock[1]==[]
    assert str(status) in caught.value.message
    assert 'secret' not in caught.value.message
    if status in (401,403):assert '鉴权' in caught.value.message
    if status==400:assert '参数' in caught.value.message


@pytest.mark.parametrize('status',[429,502,503,504])
def test_transient_http_statuses_retry_at_most_three_times(monkeypatch,clock,status):
    calls=[]
    def fail(request,timeout):
        calls.append(timeout);raise http_error(status)
    monkeypatch.setattr(chat.urllib.request,'urlopen',fail)
    with pytest.raises(AppError) as caught:invoke()
    assert len(calls)==3 and clock[1]==[1.0,2.0]
    assert caught.value.name=='bad_gateway'
    assert str(status) in caught.value.message and '3 次' in caught.value.message


@pytest.mark.parametrize('failure',[urllib.error.URLError('private-connection-detail'),ConnectionResetError('private-reset'),OSError('private-io')])
def test_network_errors_return_safe_connection_message(monkeypatch,clock,failure):
    calls=[]
    def fail(request,timeout):calls.append(timeout);raise failure
    monkeypatch.setattr(chat.urllib.request,'urlopen',fail)
    with pytest.raises(AppError) as caught:invoke()
    assert len(calls)==3 and '网络连接失败' in caught.value.message
    assert 'private' not in caught.value.message
    assert caught.value.name=='bad_gateway'


def test_retry_after_is_capped_and_counted_in_total_budget(monkeypatch,clock):
    calls=[]
    def open_request(request,timeout):
        calls.append(timeout)
        if len(calls)==1:raise http_error(429,'600')
        return Response()
    monkeypatch.setattr(chat.urllib.request,'urlopen',open_request)
    assert invoke()=='ready'
    assert clock[1]==[5.0] and calls==[20.0,15.0]


def test_retry_after_http_date_is_supported(monkeypatch,clock):
    monkeypatch.setattr(chat.time,'time',lambda:1000)
    headers=Message();headers['Retry-After']=format_datetime(datetime.fromtimestamp(1003,timezone.utc),usegmt=True)
    assert chat._retry_after(headers,1)==3
    headers.replace_header('Retry-After','malformed')
    assert chat._retry_after(headers,2)==2


def test_attempt_consuming_deadline_does_not_retry_or_sleep(monkeypatch,clock):
    now,sleeps=clock;calls=[]
    def fail(request,timeout):
        calls.append(timeout);now[0]+=timeout;raise socket.timeout('private-timeout')
    monkeypatch.setattr(chat.urllib.request,'urlopen',fail)
    with pytest.raises(AppError) as caught:invoke(4)
    assert calls==[4.0] and not sleeps
    assert '超时' in caught.value.message


def test_backoff_cannot_extend_remaining_budget(monkeypatch,clock):
    now,sleeps=clock;calls=[]
    def fail(request,timeout):
        calls.append(timeout);now[0]+=0.5;raise http_error(503,'5')
    monkeypatch.setattr(chat.urllib.request,'urlopen',fail)
    with pytest.raises(AppError):invoke(2)
    assert calls==[2.0] and sleeps==[] and now[0]==100.5


def test_late_success_is_not_accepted_after_total_budget(monkeypatch,clock):
    now,sleeps=clock
    def late(request,timeout):now[0]+=timeout+1;return Response()
    monkeypatch.setattr(chat.urllib.request,'urlopen',late)
    with pytest.raises(AppError) as caught:invoke(3)
    assert '超时' in caught.value.message and not sleeps


@pytest.mark.parametrize('body',[b'not json',{'choices':{'unexpected':'value'}},{'choices':['invalid']},{'choices':[]},{'choices':[{'message':{'content':''}}]},{'choices':[{'message':{'content':None}}]}])
def test_invalid_or_empty_response_does_not_retry(monkeypatch,clock,body):
    calls=[]
    def respond(request,timeout):calls.append(timeout);return Response(body)
    monkeypatch.setattr(chat.urllib.request,'urlopen',respond)
    with pytest.raises(AppError) as caught:invoke()
    assert len(calls)==1 and clock[1]==[]
    assert caught.value.name=='bad_gateway'


@pytest.mark.parametrize('timeout',[0,-1,float('nan'),float('inf')])
def test_invalid_timeout_cannot_disable_bound(monkeypatch,clock,timeout):
    def forbidden(*args,**kwargs):raise AssertionError('No network call for invalid timeout')
    monkeypatch.setattr(chat.urllib.request,'urlopen',forbidden)
    with pytest.raises(AppError) as caught:invoke(timeout)
    assert '超时配置' in caught.value.message
