import asyncio
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from pucaibot.pb.common.v1 import common_pb2
from pucaibot.services.has.compat import sim as sim_http
from pucaibot.services.sim_control import servicer as control
from pucaibot.services.sim_control import tags

ROOT = Path(__file__).resolve().parents[1]


class Context:
    def __init__(self, role="user"):
        self.role = role

    def invocation_metadata(self):
        return [("x-user-id", "alice"), ("x-user-role", self.role)]


def test_catalog_exposes_parallel_and_exclusive_policy(monkeypatch):
    monkeypatch.setattr(control, "_tools", lambda: [
        {"id": "mrpsproxy", "exclusive": False, "command": ["private"]},
        {"id": "hk_mqtt_alarm", "exclusive": True, "max_per_user": 1},
    ])
    monkeypatch.setattr(tags, "available", lambda: True)
    monkeypatch.setattr(tags, "catalog", lambda: {"tags": [], "by_tool": {}})
    payload = json.loads(control.SimControlServicer().ListTools(common_pb2.Empty(), Context()).payload)
    parallel, exclusive = payload["items"]
    assert parallel["exclusive"] is False
    assert parallel["max_per_user"] == 1
    assert exclusive["exclusive"] is True
    assert "command" not in parallel


@pytest.mark.parametrize("role", ["user", "admin"])
def test_overview_shows_other_occupants_without_exposing_their_tool_access(monkeypatch, role):
    rows = [
        {"id": "bob-session", "tool_id": "mrpsproxy", "owner_id": "bob", "owner_name": "Bob", "status": "running", "public_url": "http://private-bob/", "tool_access_key": "bob-secret"},
        {"id": "alice-session", "tool_id": "mrpsproxy", "owner_id": "alice", "owner_name": "Alice", "status": "running", "public_url": "http://private-alice/", "tool_access_key": "alice-secret"},
        {"id": "stopped", "tool_id": "mrpsproxy", "owner_id": "bob", "status": "stopped"},
    ]

    def exec_op(op, filters):
        assert op == "sim.sessions.list"
        return {"items": [row for row in rows if all(row.get(key) == value for key, value in filters.items())]}

    monkeypatch.setattr(control, "exec_op", exec_op)
    listed = control.SimControlServicer().ListSessions(common_pb2.Empty(), Context(role))
    data = json.loads(listed.payload)
    assert data["quota"] == {"mine": 1, "mine_limit": 3, "total": 2, "total_limit": 16}
    assert len(data["occupancy"]) == 2
    assert data["occupancy"][0]["session_id"] == ("bob-session" if role == "admin" else "")
    assert "secret" not in listed.payload
    if role == "user":
        assert [row["id"] for row in data["items"]] == ["alice-session"]
        assert "private-bob" not in listed.payload

    async def user(_request):
        return {"id": "alice", "username": "alice", "role": role}

    monkeypatch.setattr(sim_http, "_user", user)
    monkeypatch.setattr(sim_http, "sims", lambda: SimpleNamespace(ListTools="tools", ListSessions="sessions"))
    monkeypatch.setattr(sim_http, "_call", lambda method, *_args: (
        SimpleNamespace(payload=json.dumps({"items": [{"id": "mrpsproxy", "exclusive": False}]}))
        if method == "tools" else listed
    ))
    overview = json.loads(asyncio.run(sim_http.legacy_sim(None)).body)
    tool = overview["tools"][0]
    assert tool["exclusive"] is False
    assert [(owner["display_name"], owner["mine"]) for owner in tool["occupancy"]] == [("Bob", False), ("Alice", True)]


UI_HARNESS = r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(process.argv[1], 'utf8');
const flush = async () => { for (let i = 0; i < 8; i++) await new Promise(setImmediate); };
const owner = (id, name) => ({ user_id: id, display_name: name, session_id: id + '-session' });
async function setup({ admin = false, exclusive = false, owners = [], manageTags, manageSessions } = {}) {
  const requests = [], confirmations = [], alerts = [];
  const tool = { id: 'mrpsproxy', name: 'mrpsproxy', tags: [], docs: [], exclusive, occupancy: owners };
  const data = { enabled: true, worker: { ok: true }, tag_store: 'db',
    me: { user_id: 'alice', is_admin: admin, can_manage_tags: manageTags, can_manage_sessions: manageSessions }, tools: [tool],
    sessions: owners.map(o => ({ id: o.session_id, tool_id: tool.id, status: 'running', owner: o, access_url: '/' + o.user_id + '/tool/' })) };
  const card = { innerHTML: '', querySelector: () => null, querySelectorAll(selector) {
    const key = selector.slice(1, -1);
    if (this.parsedHtml !== this.innerHTML) {
      this.parsedHtml = this.innerHTML;
      this.buttons = [...this.innerHTML.matchAll(/<button\b([^>]*)>/g)].map(match => {
        const attrs = Object.fromEntries([...match[1].matchAll(/([\w-]+)="([^"]*)"/g)].map(a => [a[1], a[2].replace(/&quot;/g, '"').replace(/&amp;/g, '&')]));
        return { getAttribute: name => attrs[name] ?? null, attrs };
      });
    }
    return this.buttons.filter(button => key in button.attrs);
  } };
  const frame = { style: {}, attrs: {}, getAttribute(name) { return this.attrs[name]; },
    setAttribute(name, value) { this.attrs[name] = value; }, removeAttribute(name) { delete this.attrs[name]; } };
  const empty = { style: {}, textContent: '' };
  const elements = { toolCards: card, simFrame: frame, simEmpty: empty, linkedDocs: { querySelectorAll: () => [] } };
  const context = vm.createContext({ URLSearchParams, console,
    document: { getElementById: id => elements[id] || null, querySelector: () => null, addEventListener() {} },
    location: { search: '?tool=mrpsproxy' }, navigator: { sendBeacon() {} },
    window: { addEventListener() {}, confirm(message) { confirmations.push(message); return context.allowConfirm; } },
    allowConfirm: false, setInterval: () => 1, clearInterval() {}, alert: message => alerts.push(message),
    fetch: async (url, options = {}) => {
      requests.push({ url, options });
      let body = data;
      if (url === '/api/sim/sessions' && options.method === 'POST') {
        assert.equal(JSON.parse(options.body).tool_id, tool.id);
        const mine = owner('alice', 'Alice');
        tool.occupancy.push(mine);
        const session = { id: mine.session_id, tool_id: tool.id, owner: mine, status: 'running', access_url: '/alice/tool/' };
        data.sessions.push(session);
        body = { session };
      } else if (options.method === 'DELETE') {
        const sid = url.split('/').at(-1);
        tool.occupancy = tool.occupancy.filter(o => o.session_id !== sid);
        data.sessions = data.sessions.filter(s => s.id !== sid);
        body = {};
      }
      return { ok: true, json: async () => body };
    }
  });
  vm.runInContext(source, context);
  await flush();
  assert.deepEqual(alerts, []);
  return { card, frame, empty, context, requests, confirmations, alerts, tool };
}
'''


def run_ui(body):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for simulation page regression tests")
    result = subprocess.run(
        [node, "-e", UI_HARNESS + "\n(async () => {\n" + body + "\n})().catch(e => { console.error(e); process.exitCode = 1; });", str(ROOT / "web/static/sim.js")],
        capture_output=True, encoding="utf-8", errors="replace", timeout=15,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_other_users_do_not_block_parallel_start_for_users_or_admins():
    run_ui(r'''
    for (const admin of [false, true]) {
      const ui = await setup({ admin, owners: [owner('bob', 'Bob')] });
      assert.match(ui.card.innerHTML, /多人并行/);
      assert.match(ui.card.innerHTML, /Bob.*支持同时开启/);
      assert.doesNotMatch(ui.card.innerHTML, /disabled/);
      const start = ui.card.querySelectorAll('[data-start]')[0];
      assert.ok(start);
      await start.onclick();
      await flush();
      assert.equal(ui.frame.src.startsWith('/alice/tool/'), true);
      assert.equal(ui.card.querySelectorAll('[data-stop]')[0].getAttribute('data-stop'), 'alice-session');
      assert.equal(ui.tool.occupancy.length, 2);
      assert.deepEqual(ui.alerts, []);
    }
    ''')


def test_close_targets_own_session_even_when_another_user_started_first():
    run_ui(r'''
    const ui = await setup({ owners: [owner('bob', 'Bob'), owner('alice', 'Alice')] });
    const close = ui.card.querySelectorAll('[data-stop]')[0];
    assert.equal(close.getAttribute('data-stop'), 'alice-session');
    await close.onclick();
    await flush();
    assert.equal(ui.requests.filter(r => r.options.method === 'DELETE')[0].url, '/api/sim/sessions/alice-session');
    assert.equal(ui.tool.occupancy.length, 1);
    assert.equal(ui.tool.occupancy[0].user_id, 'bob');
    assert.ok(ui.card.querySelectorAll('[data-start]')[0]);
    ''')


def test_exclusive_wait_and_admin_force_close_require_named_confirmation():
    run_ui(r'''
    const waiting = await setup({ exclusive: true, owners: [owner('bob', 'Bob')] });
    assert.equal(waiting.card.querySelectorAll('[data-start]').length, 0);
    assert.match(waiting.card.innerHTML, /独占使用中，等待关闭/);
    assert.match(waiting.empty.textContent, /独占模式.*Bob/);
    const ui = await setup({ admin: true, owners: [owner('bob', 'Bob'), owner('alice', 'Alice'), owner('carol', 'Carol')] });
    assert.match(ui.card.innerHTML, /管理其他实例（2）/);
    const originalFrame = ui.frame.src;
    const force = ui.card.querySelectorAll('[data-stop]').find(b => b.getAttribute('data-stop') === 'carol-session');
    await force.onclick();
    await flush();
    assert.equal(ui.requests.filter(r => r.options.method === 'DELETE').length, 0);
    assert.match(ui.confirmations[0], /Carol.*中断/);
    ui.context.allowConfirm = true;
    await force.onclick();
    await flush();
    assert.equal(ui.requests.filter(r => r.options.method === 'DELETE')[0].url, '/api/sim/sessions/carol-session');
    assert.equal(ui.frame.src, originalFrame);
    assert.equal(ui.tool.occupancy.length, 2);
    ''')


def test_delegated_tag_and_session_controls_are_independent():
    run_ui(r'''
    const occupants = [owner('bob', 'Bob')];
    const tagsOnly = await setup({ owners: occupants, manageTags: true, manageSessions: false });
    assert.equal(tagsOnly.card.querySelectorAll('[data-tags]').length, 1);
    assert.equal(tagsOnly.card.querySelectorAll('[data-stop]').length, 0);
    const sessionsOnly = await setup({ owners: occupants, manageTags: false, manageSessions: true });
    assert.equal(sessionsOnly.card.querySelectorAll('[data-tags]').length, 0);
    assert.equal(sessionsOnly.card.querySelectorAll('[data-stop]')[0].getAttribute('data-stop'), 'bob-session');
    ''')
