# author:AI_orion RabbitMQ 工具目录、用户权限、不同用户独立实例及真实 worker 进程集成验证。
import json
from concurrent import futures

import grpc
import pytest
import yaml
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from pucaibot import site
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.sim_control.v1 import sim_control_pb2
from pucaibot.pb.sim_worker.v1 import sim_worker_pb2_grpc
from pucaibot.services.has.compat import sim as sim_http
from pucaibot.services.sim_control import servicer as control
from pucaibot.services.sim_worker import process
from pucaibot.services.sim_worker.servicer import SimWorkerServicer
from test_sim_parallel import UI_HARNESS, ROOT
import shutil
import subprocess


class Context:
    def __init__(self, user='alice', role='user'):
        self.user, self.role = user, role

    def invocation_metadata(self):
        return [('x-user-id', self.user), ('x-user-role', self.role)]

    def abort(self, code, message):
        raise RuntimeError(message)


def test_catalog_and_actual_worker_sessions(monkeypatch, tmp_path):
    monkeypatch.delenv('SIM_TOOLS_JSON', raising=False)
    monkeypatch.delenv('SIM_TOOLS_DIR', raising=False)
    site.configure_sim()
    tool = next(t for t in control._tools() if t['id'] == 'puc_rabbitmq')
    config = yaml.safe_load((ROOT / 'deploy/k8s/config/common.example.yaml').read_text(encoding='utf-8'))
    assert next(t for t in json.loads(config['data']['SIM_TOOLS_JSON']) if t['id'] == 'puc_rabbitmq') == tool
    assert tool['max_per_user'] == 1 and tool['exclusive'] is False
    rows = {}

    def exec_op(op, data=None):
        data = data or {}
        if op == 'sim.sessions.list':
            return {'items': [row for row in rows.values() if all(row.get(k) == v for k, v in data.items())]}
        if op == 'sim.sessions.allocate':
            rows[data['id']] = dict(data)
            return rows[data['id']]
        if op == 'sim.sessions.get':
            return rows.get(data['id'])
        if op == 'sim.sessions.update':
            rows[data['id']].update(data['fields'])
            return rows[data['id']]
        raise AssertionError(op)

    monkeypatch.setattr(control, 'exec_op', exec_op)
    monkeypatch.setattr(sim_http, 'exec_op', exec_op)
    monkeypatch.setenv('SIM_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('PUBLIC_HOST', '127.0.0.1')
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    sim_worker_pb2_grpc.add_SimWorkerServicer_to_server(SimWorkerServicer(), server)
    port = server.add_insecure_port('127.0.0.1:0')
    monkeypatch.setenv('PUCAIBOT_SIM_WORKER_ADDR', f'127.0.0.1:{port}')
    server.start()
    app = FastAPI()
    app.include_router(sim_http.router)

    async def user(request):
        name = request.headers.get('x-test-user')
        if not name:
            raise HTTPException(401, 'login')
        return {'id': name, 'role': 'user'}

    monkeypatch.setattr(sim_http, '_user', user)
    service = control.SimControlServicer()
    try:
        for user_id in ('alice', 'bob', 'carol'):
            service.StartSession(sim_control_pb2.StartSessionRequest(tool_id='puc_rabbitmq'), Context(user_id))
        ids = list(rows)
        assert len({r['tool_access_key'] for r in rows.values()}) == 3
        assert len({r['port'] for r in rows.values()}) == 3
        with pytest.raises(RuntimeError, match='已经开启'):
            service.StartSession(sim_control_pb2.StartSessionRequest(tool_id='puc_rabbitmq'), Context())
        with TestClient(app) as http:
            url = rows[ids[0]]['public_url']
            assert http.get(url).status_code == 401
            assert http.get(url, headers={'x-test-user': 'bob'}).status_code == 404
            headers = {'x-test-user': 'alice'}
            page = http.get(url, headers=headers)
            assert page.status_code == 200
            assert 'id="vhost"' not in page.text and 'id="heartbeat"' not in page.text
            assert http.get(url + 'api/status', headers=headers).json()['status'] == 'disconnected'
            assert http.post(url + 'api/publish', headers=headers, json={'routing_key': 'q'}).status_code == 409
            assert http.post(url + 'api/request', headers=headers, json={}).status_code == 404
            history_path = url + 'api/history/body'
            assert http.post(history_path, json={'id': 'unknown'}).status_code == 401
            assert http.post(history_path, headers={'x-test-user': 'bob'}, json={'id': 'unknown'}).status_code == 404
            unavailable = http.post(history_path, headers=headers, json={'id': 'unknown'})
            assert unavailable.status_code == 404 and '已过期' in unavailable.json()['error']
            assert http.get(history_path, headers=headers).status_code == 404
            clear_path = url + 'api/history/clear'
            assert http.post(clear_path, json={}).status_code == 401
            assert http.post(clear_path, headers={'x-test-user': 'bob'}, json={}).status_code == 404
            assert http.get(clear_path, headers=headers).status_code == 404
            cleared = http.post(clear_path, headers=headers, json={})
            assert cleared.status_code == 200
            assert cleared.json()['history_controls'] is True
            assert (cleared.json()['sent'], cleared.json()['failed'], cleared.json()['history']) == (0, 0, [])
            defaults = http.get(url + 'api/defaults', headers=headers).json()
            assert defaults['port'] == 30023
            assert 'password' not in defaults
            with pytest.raises(RuntimeError, match='只能关闭自己的'):
                service.StopSession(common_pb2.IdRequest(id=ids[0]), Context('bob'))
            service.StopSession(common_pb2.IdRequest(id=ids[0]), Context('boss', 'admin'))
            assert ids[0] not in process._PROCS
            assert http.get(url, headers=headers).status_code == 404
            assert http.get(rows[ids[1]]['public_url'] + 'api/status', headers={'x-test-user': 'bob'}).status_code == 200
    finally:
        for sid in rows:
            process.stop(sid)
        server.stop(0).wait()


def test_rabbitmq_ui_multiuser_and_patrol_bridge():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node.js required')
    harness = UI_HARNESS.replace("const requests = [], confirmations = [], alerts = [];", "const requests = [], confirmations = [], alerts = [], timers = [], listeners = {};")
    harness = harness.replace("id: 'mrpsproxy', name: 'mrpsproxy'", "id: 'puc_rabbitmq', name: 'RabbitMQ', max_per_user: 1")
    harness = harness.replace("const context = vm.createContext({ URLSearchParams, console,", "frame.contentWindow = {postMessage: (data, origin) => requests.push({data, origin})};\n  const context = vm.createContext({ URLSearchParams, URL, console,")
    harness = harness.replace("location: { search: '?tool=mrpsproxy' }", "location: { search: '?tool=puc_rabbitmq', href: 'http://platform/sim.html' }")
    harness = harness.replace("window: { addEventListener() {},", "window: { addEventListener(type, callback) { listeners[type] = callback; },")
    harness = harness.replace("setInterval: () => 1", "setInterval: fn => {timers.push(fn); return 1;}")
    harness = harness.replace("const mine = owner('alice', 'Alice');", "const mine = {...owner('alice', 'Alice'), session_id: 'alice-' + data.sessions.length};")
    harness = harness.replace("access_url: '/alice/tool/'", "access_url: '/alice/tool/' + mine.session_id + '/'")
    harness = harness.replace("let body = data;", "let body = url === '/api/puc-version/servers' ? {servers: [{ip: '127.0.0.1', name: 'PUC', password: 'hidden'}]} : data;")
    harness = harness.replace("alerts, tool };", "alerts, tool, timers, listeners, data };")
    body = r'''
(async () => {
  const ui = await setup({owners: [owner('bob', 'Bob')]});
  await ui.card.querySelectorAll('[data-start]')[0].onclick(); await flush();
  assert.equal(ui.card.querySelectorAll('[data-start]').length, 0);
  assert.equal(ui.card.querySelectorAll('[data-instance]').length, 0);
  assert.doesNotMatch(ui.card.innerHTML, /客户端 1|再开一个客户端/);
  const own = ui.tool.occupancy.filter(o => o.user_id === 'alice');
  assert.equal(own.length, 1);
  assert.ok(ui.frame.src.includes(own[0].session_id));
  ui.timers.at(-1)(); await flush();
  const beats = ui.requests.filter(r => r.url && r.url.endsWith('/heartbeat'));
  assert.equal(beats.length, 1);
  assert.ok(beats.every(r => !r.url.includes('bob')));
  await ui.listeners.message({source: ui.frame.contentWindow, origin: 'http://platform', data: {type: 'puc-rabbitmq.servers.request', id: 'read-ips'}});
  const reply = ui.requests.find(r => r.data);
  assert.equal(reply.data.servers[0].ip, '127.0.0.1');
  assert.equal(JSON.stringify(reply).includes('hidden'), false);
  const count = ui.requests.length;
  await ui.listeners.message({source: {}, origin: 'http://platform', data: {type: 'puc-rabbitmq.servers.request', id: 'other'}});
  await ui.listeners.message({source: ui.frame.contentWindow, origin: 'http://evil', data: {type: 'puc-rabbitmq.servers.request', id: 'other'}});
  assert.equal(ui.requests.length, count);
  const admin = await setup({admin: true, owners: [owner('bob', 'Bob')]});
  admin.context.allowConfirm = true;
  await admin.card.querySelectorAll('[data-stop]')[0].onclick(); await flush();
  assert.ok(admin.requests.some(r => r.url === '/api/sim/sessions/bob-session' && r.options.method === 'DELETE'));
})().catch(e => {console.error(e); process.exitCode = 1;});
'''
    result = subprocess.run([node, '-e', harness + body, str(ROOT / 'web/static/sim.js')], capture_output=True, encoding='utf-8', errors='replace', timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
