import os
import time

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("IAM_ORION_PASSWORD", "orion")
os.environ.setdefault("SIM_TOOLS_JSON", '[{"id":"echo","name":"回声探针","summary":"本地回声"}]')

PORTS = {
    "database-gateway": 51100,
    "data-center": 51101,
    "llm-gateway": 51102,
    "prompt-server": 51103,
    "rag-server": 51104,
    "function-tool-server": 51105,
    "memory-server": 51106,
    "mcp-server": 51107,
    "sim-worker": 51108,
    "sim-control": 51109,
    "knowledge-server": 51110,
    "onsite-server": 51111,
    "puc-version-server": 51112,
    "note-server": 51113,
    "suggestion-server": 51114,
    "agent-server": 51115,
    "agent-session": 51116,
    "iam": 51117,
    "wsas": 51118,
    "frs": 51119,
}
for name, port in PORTS.items():
    os.environ["PUCAIBOT_" + name.upper().replace("-", "_") + "_ADDR"] = f"127.0.0.1:{port}"
os.environ["RAG_HTTP_PORT"] = "18083"

from pucaibot.common.app import serve_background
from pucaibot.services.agent.servicer import register as reg_agent
from pucaibot.services.agent_session.servicer import register as reg_session
from pucaibot.services.data_center.servicer import register as reg_dc
from pucaibot.services.database_gateway.servicer import register as reg_gw
from pucaibot.services.frs.servicer import register as reg_frs
from pucaibot.services.function_tool.servicer import register as reg_fn
from pucaibot.services.iam.service import ensure_orion
from pucaibot.services.iam.servicer import register as reg_iam
from pucaibot.services.knowledge.servicer import register as reg_kn
from pucaibot.services.llm_gateway.servicer import register as reg_llm
from pucaibot.services.memory.servicer import register_mcp, register_memory
from pucaibot.services.note.servicer import ensure_system, register as reg_note
from pucaibot.services.onsite.servicer import register as reg_on
from pucaibot.services.prompt.servicer import register as reg_prompt
from pucaibot.services.puc_version.servicer import register as reg_ver
from pucaibot.services.rag.servicer import register as reg_rag
from pucaibot.services.sim_control.servicer import register as reg_sim
from pucaibot.services.sim_worker.servicer import register as reg_worker
from pucaibot.services.suggestion.servicer import register as reg_sg
from pucaibot.services.wsas.servicer import register as reg_ws
from pucaibot.services.has.app import app


_SERVERS = []


@pytest.fixture(scope="session", autouse=True)
def authorization_database(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("AUTHORIZATION_DB", str(tmp_path_factory.mktemp("authorization") / "grants.sqlite3"))
        yield


@pytest.fixture(scope="session")
def client():
    mapping = {
        "database-gateway": reg_gw, "data-center": reg_dc, "llm-gateway": reg_llm,
        "prompt-server": reg_prompt, "rag-server": reg_rag, "function-tool-server": reg_fn,
        "memory-server": register_memory, "mcp-server": register_mcp, "sim-worker": reg_worker,
        "sim-control": reg_sim, "knowledge-server": reg_kn, "onsite-server": reg_on,
        "puc-version-server": reg_ver, "note-server": reg_note, "suggestion-server": reg_sg,
        "agent-server": reg_agent, "agent-session": reg_session,         "iam": reg_iam, "wsas": reg_ws, "frs": reg_frs,
    }
    global _SERVERS
    _SERVERS = []
    for name, register in mapping.items():
        _SERVERS.append(serve_background(register, PORTS[name]))
    time.sleep(0.3)
    ensure_orion()
    ensure_system()
    return TestClient(app)
