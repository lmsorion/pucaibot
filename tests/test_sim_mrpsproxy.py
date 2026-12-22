from __future__ import annotations

import json
import os
import tempfile
import threading
import tomllib
import unittest
import urllib.error
import urllib.request
from concurrent import futures
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import grpc
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from pucaibot import site
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.sim_control.v1 import sim_control_pb2
from pucaibot.pb.sim_worker.v1 import sim_worker_pb2_grpc
from pucaibot.services.sim_control import servicer as control
from pucaibot.services.sim_control import tags
from pucaibot.services.sim_worker import process
from pucaibot.services.sim_worker.servicer import SimWorkerServicer
from pucaibot.services.has.compat import sim as sim_http

ROOT = Path(__file__).resolve().parents[1]


class RestFixture(BaseHTTPRequestHandler):
    def do_POST(self):
        params = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        account = self.headers.get("Authorization", "").removeprefix("Bearer rest-")
        if self.path.endswith("/auth/login"):
            result = {"code": 0, "data": {"client_token": "rest-" + params["user_id"]}}
        elif self.path.endswith("/auth/logout"):
            result = {"code": 0}
        elif self.path.endswith("/getCallList") and account in ("dispatch-a", "dispatch-b"):
            result = {"code": 0, "result": [{"id": account}]}
        else:
            self.send_error(401)
            return
        body = json.dumps(result).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class Context:
    def __init__(self, user_id="mrps-test-user", role="user"):
        self.user_id = user_id
        self.role = role

    def invocation_metadata(self):
        return [('x-user-id', self.user_id), ('x-user-role', self.role)]

    def abort(self, code, message):
        raise AssertionError(f'{code}: {message}')


class MRPSIntegrationTests(unittest.TestCase):
    def configure(self):
        for key in ('SIM_TOOLS_JSON', 'SIM_TOOLS_DIR'):
            os.environ.pop(key, None)
        site.configure_sim()
        return next(tool for tool in control._tools() if tool['id'] == 'mrpsproxy')

    def test_local_catalog_lists_tool_and_keeps_external_settings(self):
        with patch.dict(os.environ):
            tool = self.configure()
            manifest = tomllib.loads((process.tools_dir() / 'mrpsproxy' / 'tool.toml').read_text(encoding='utf-8'))
            self.assertEqual(tool['name'], manifest['name'])
            self.assertEqual(tool['max_per_user'], 1)
            self.assertNotIn('tags', tool)
            with patch.object(tags, 'available', return_value=True), patch.object(tags, 'catalog', return_value={'tags': [], 'by_tool': {}}):
                response = control.SimControlServicer().ListTools(common_pb2.Empty(), Context())
            found = [row for row in json.loads(response.payload)['items'] if row['id'] == 'mrpsproxy']
            self.assertEqual(len(found), 1)
            self.assertNotIn('command', found[0])
            external = '[{"id":"external","name":"custom"}]'
            os.environ['SIM_TOOLS_JSON'] = external
            os.environ['SIM_TOOLS_DIR'] = 'configured-tools'
            site.configure_sim()
            self.assertEqual(os.environ['SIM_TOOLS_JSON'], external)
            self.assertEqual(str(process.tools_dir()), 'configured-tools')

    def test_cluster_catalog_registers_same_tool(self):
        import yaml
        config = yaml.safe_load((ROOT / 'deploy/k8s/config/common.example.yaml').read_text(encoding='utf-8'))
        entries = json.loads(config['data']['SIM_TOOLS_JSON'])
        matches = [tool for tool in entries if tool['id'] == 'mrpsproxy']
        self.assertEqual(len(matches), 1)
        with patch.dict(os.environ):
            self.assertEqual(matches[0], self.configure())
        worker = (ROOT / 'deploy/k8s/apps/sim-worker.yaml').read_text(encoding='utf-8')
        self.assertIn('mountPath: ' + config['data']['SIM_TOOLS_DIR'], worker)

    def test_control_session_starts_mrpsproxy_through_real_worker(self):
        rows = {}
        def exec_op(op, payload=None):
            payload = payload or {}
            if op == 'sim.sessions.list':
                return {'items': [row for row in rows.values() if all(row.get(k) == v for k, v in payload.items())]}
            if op == 'sim.sessions.allocate':
                rows[payload['id']] = dict(payload)
                return rows[payload['id']]
            if op == 'sim.sessions.get':
                return rows.get(payload['id'])
            if op == 'sim.sessions.update':
                rows[payload['id']].update(payload['fields'])
                return rows[payload['id']]
            raise AssertionError(op)
        server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
        sim_worker_pb2_grpc.add_SimWorkerServicer_to_server(SimWorkerServicer(), server)
        port = server.add_insecure_port('127.0.0.1:0')
        server.start()
        sessions = []

        async def user(request):
            account = request.headers.get("X-Test-Account")
            if not account:
                raise HTTPException(401)
            return {"id": account}

        app = FastAPI()
        app.include_router(sim_http.router)
        try:
            with tempfile.TemporaryDirectory(prefix='pucaibot-mrps-') as work, patch.dict(os.environ), grpc.insecure_channel(f'127.0.0.1:{port}') as channel, ExitStack() as cleanup:
                self.configure()
                os.environ['SIM_DATA_DIR'] = work
                os.environ['PUBLIC_HOST'] = '127.0.0.1'
                os.environ['PUCAIBOT_SIM_WORKER_ADDR'] = f'127.0.0.1:{port}'
                with (
                    patch.object(control, 'exec_op', side_effect=exec_op),
                    patch.object(control, 'channel', return_value=channel),
                    patch.object(sim_http, 'exec_op', side_effect=exec_op),
                    patch.object(sim_http, '_user', side_effect=user),
                    TestClient(app) as client,
                ):
                    service = control.SimControlServicer()
                    start = sim_control_pb2.StartSessionRequest(tool_id='mrpsproxy')
                    with futures.ThreadPoolExecutor(max_workers=2) as pool:
                        for response in pool.map(lambda account: service.StartSession(start, Context(account)), ("alice", "bob")):
                            row = json.loads(response.payload)
                            sessions.append(row)
                            cleanup.callback(process.stop, row["id"])
                    row, other = sessions
                    session_id, access_url = row['id'], row['public_url']
                    alice = {"X-Test-Account": "alice"}
                    bob = {"X-Test-Account": "bob"}
                    self.assertEqual(row['tool_id'], 'mrpsproxy')
                    self.assertEqual(row['status'], 'running')
                    self.assertIn(session_id, process._PROCS)
                    self.assertNotEqual(row['port'], other['port'])
                    self.assertNotEqual(rows[session_id]['tool_access_key'], rows[other['id']]['tool_access_key'])
                    self.assertNotIn('tool_access_key', row)
                    listed = json.loads(service.ListSessions(common_pb2.Empty(), Context('alice')).payload)
                    self.assertEqual(listed['items'], [row])
                    beat = json.loads(service.Heartbeat(common_pb2.IdRequest(id=session_id), Context('alice')).payload)
                    self.assertNotIn('tool_access_key', beat)
                    with self.assertRaisesRegex(AssertionError, "PERMISSION_DENIED"):
                        service.StopSession(common_pb2.IdRequest(id=session_id), Context('bob'))
                    self.assertEqual(client.get(access_url).status_code, 401)
                    self.assertEqual(client.get(access_url, headers=bob).status_code, 404)
                    self.assertEqual(client.get(other['public_url'], headers=alice).status_code, 404)
                    self.assertEqual(client.get(other['public_url'], headers=bob).status_code, 200)
                    self.assertEqual(client.post(access_url + 'api/request', headers=bob, json={}).status_code, 404)
                    self.assertEqual(client.get(access_url + 'api/files/known-key', headers=bob).status_code, 404)
                    self.assertEqual(client.get(access_url + 'api/stream/known-key', headers=bob).status_code, 404)
                    direct = f"http://127.0.0.1:{row['port']}/"
                    for path in ('', 'api/catalog', 'api/files/known-key', 'api/stream/known-key'):
                        with self.assertRaises(urllib.error.HTTPError) as forbidden:
                            urllib.request.urlopen(direct + path, timeout=5)
                        self.assertEqual(forbidden.exception.code, 403)
                    response = client.get(access_url + 'api/catalog', headers=alice)
                    self.assertEqual(len(response.json()['actions']), 22)
                    html = client.get(access_url, headers=alice).text
                    self.assertIn('全局 REST 配置', html)
                    self.assertNotIn('id="mode"', html)
                    self.assertNotIn('id="cfgToken"', html)
                    self.assertNotIn('value="demo"', html)
                    self.assertNotIn('/*__APP_', html)
                    request = client.post(access_url + 'api/request', headers=alice, json={"action": "config"})
                    self.assertEqual(request.status_code, 401)
                    upstream = cleanup.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), RestFixture))
                    threading.Thread(target=upstream.serve_forever, daemon=True).start()
                    cleanup.callback(upstream.shutdown)
                    for session, headers, account in ((row, alice, "dispatch-a"), (other, bob, "dispatch-b")):
                        cleanup.callback(process.stop, session["id"])
                        login = client.post(session["public_url"] + "api/connect", headers=headers, json={
                            "base": f"http://127.0.0.1:{upstream.server_port}",
                            "user_id": account, "realm": "puc.com", "password": "test", "login_id": account,
                        })
                        self.assertTrue(login.json()["ok"])

                    def query(args):
                        session, headers, account = args
                        return client.post(session["public_url"] + "api/request", headers=headers, json={
                            "action": "getCallList", "mrps_id": "same-source", "login_id": account,
                        }).json()

                    with futures.ThreadPoolExecutor(max_workers=2) as pool:
                        results = list(pool.map(query, ((row, alice, "dispatch-a"), (other, bob, "dispatch-b"))))
                    self.assertEqual(
                        [result["data"]["result"] for result in results],
                        [[{"id": "dispatch-a"}], [{"id": "dispatch-b"}]],
                    )
                    stopped = json.loads(service.StopSession(common_pb2.IdRequest(id=session_id), Context('alice')).payload)
                    self.assertEqual(stopped['status'], 'stopped')
                    self.assertNotIn('tool_access_key', stopped)
                    self.assertNotIn(session_id, process._PROCS)
                    self.assertEqual(client.get(access_url, headers=alice).status_code, 404)
                    self.assertEqual(client.get(other['public_url'], headers=bob).status_code, 200)
        finally:
            for row in sessions:
                process.stop(row['id'])
            server.stop(0).wait()


if __name__ == '__main__':
    unittest.main()
