"""本地把全部 gRPC 服务和页面放到一个进程组里。集群部署仍按各容器拆开。"""
from __future__ import annotations

import json
import os
from pathlib import Path

import uvicorn
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from pucaibot.common.app import serve_background


def _ports() -> dict[str, int]:
    names = [
        "database-gateway", "data-center", "llm-gateway", "prompt-server", "rag-server",
        "function-tool-server", "memory-server", "mcp-server", "sim-worker", "sim-control",
        "knowledge-server", "onsite-server", "puc-version-server", "note-server",
        "suggestion-server", "agent-server", "agent-session", "iam", "wsas", "frs",
    ]
    return {name: 50100 + index for index, name in enumerate(names)}


_SERVERS = []


def configure_sim() -> None:
    # author:AI_orion 本地站点使用同级模拟工具目录，显式配置仍优先。
    source_tools = Path(__file__).resolve().parents[3] / "sim" / "tools"
    if source_tools.is_dir():
        os.environ.setdefault("SIM_TOOLS_DIR", str(source_tools))
    os.environ.setdefault(
        "SIM_TOOLS_JSON",
        json.dumps(
            [
                {"id": "shjw_gps", "name": "山海经纬 GPS 模拟", "summary": "按山海经纬 2.0/2.2 组 UDP 定位包，周期发给 3rdgps", "exclusive": False, "max_per_user": 1},
                {"id": "smartbadge_recording", "name": "智能工牌录音推送", "summary": "模拟设备直传录音，上传 MP3 到智能工牌网关的 /recvRecording", "exclusive": False, "max_per_user": 1},
                {"id": "fcr1400_device", "name": "1400 设备图传模拟", "summary": "注册、心跳及人脸/车牌图传压测；输出第一跳结果与抓拍 ID", "exclusive": False, "max_per_user": 1},
                {"id": "fcr1400_viewer", "name": "1400 视图库接收模拟", "summary": "接收订阅通知，统计人脸、车牌、图片和重复 ID", "exclusive": False, "max_per_user": 1},
                {"id": "bd_serial", "name": "北斗对接模拟", "summary": "模拟北斗终端连接 serialdata，上发短信、PWI 和原始语句，并收回下行", "exclusive": False, "max_per_user": 1},
                {"id": "ims_drone", "name": "IMS 无人机上报", "summary": "模拟 IMS 平台：SIP 注册应答，WebSocket /frsws 周期上报无人机位置", "exclusive": False, "max_per_user": 1},
                {"id": "cdrail_alias", "name": "成都铁路别名", "summary": "模拟 3rddata 设备别名服务：登录、设备列表、单设备别名", "exclusive": False, "max_per_user": 1},
                {"id": "pgis_parse", "name": "山海经纬 PGIS 抓包解析", "summary": "解析 pcap/pcapng 或十六进制里的山海经纬定位包", "exclusive": False, "max_per_user": 1},
                {"id": "cctcq_parse", "name": "北斗 CCTCQ 解析", "summary": "解析 serialdata 下发的 CCTCQ 短信", "exclusive": False, "max_per_user": 1},
                {"id": "dfgx_recv", "name": "东方国信接收", "summary": "监听 TCP，解析东方国信 GPS XML", "exclusive": False, "max_per_user": 1},
                {"id": "kafka_broker", "name": "Kafka broker", "summary": "明文 Kafka 服务端，打印 Produce 的消息", "exclusive": False, "max_per_user": 1},
                {"id": "mqtt_broker", "name": "MQTT 服务端", "summary": "明文 MQTT 3.1.1 服务端，打印并转发消息", "exclusive": False, "max_per_user": 1},
                {"id": "puc_rabbitmq", "name": "puc_rabbitmq模拟工具", "summary": "连接 PUC RabbitMQ，检测巡检 IP 连通性，自定义消息发送，不同用户各自开启独立模拟源", "exclusive": False, "max_per_user": 1},
                {"id": "hk_mqtt_alarm", "name": "海康 MQTT 告警", "summary": "模拟海康人脸/车牌布控预警 MQTT，并提供抓拍/底库图 HTTP，供 FCR FakeDataMake 拉图。全库同时只允许一路。", "exclusive": True, "max_per_user": 1},
                {"id": "mrpsproxy", "name": "mrpsproxy", "summary": "全局 REST 会话统一测试 MRPS 配置、记录报表、录音回放和下载", "exclusive": False, "max_per_user": 1},
            ],
            ensure_ascii=False,
        ),
    )


def main() -> None:
    os.environ.setdefault("IAM_ORION_PASSWORD", "orion")
    os.environ.setdefault("PUBLIC_HOST", "127.0.0.1")
    configure_sim()
    ports = _ports()
    for name, port in ports.items():
        os.environ["PUCAIBOT_" + name.upper().replace("-", "_") + "_ADDR"] = f"127.0.0.1:{port}"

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
    from pucaibot.services.wsas.http import websocket_endpoint
    from pucaibot.services.wsas.servicer import register as reg_ws

    mapping = {
        "database-gateway": reg_gw,
        "data-center": reg_dc,
        "llm-gateway": reg_llm,
        "prompt-server": reg_prompt,
        "rag-server": reg_rag,
        "function-tool-server": reg_fn,
        "memory-server": register_memory,
        "mcp-server": register_mcp,
        "sim-worker": reg_worker,
        "sim-control": reg_sim,
        "knowledge-server": reg_kn,
        "onsite-server": reg_on,
        "puc-version-server": reg_ver,
        "note-server": reg_note,
        "suggestion-server": reg_sg,
        "agent-server": reg_agent,
        "agent-session": reg_session,
        "iam": reg_iam,
        "wsas": reg_ws,
        "frs": reg_frs,
    }
    global _SERVERS
    _SERVERS = []
    for name, register in mapping.items():
        _SERVERS.append(serve_background(register, ports[name]))
    ensure_orion()
    ensure_system()

    from pucaibot.services.authorization.routes import router as authorization_router
    from pucaibot.services.designs.routes import router as designs_router
    from pucaibot.services.has.app import app
    from pucaibot.services.manuals.routes import router as manuals_router
    from pucaibot.services.version_management.app import router as version_management_router

    app.include_router(authorization_router)
    app.include_router(designs_router)
    app.include_router(manuals_router)
    app.include_router(version_management_router)
    app.add_api_websocket_route("/ws", websocket_endpoint)
    web = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "web", "static"))

    @app.get("/")
    def home_page():
        # author:AI_orion 入口与现网一致，先到功能选择页
        return FileResponse(os.path.join(web, "home.html"))

    app.mount("/", StaticFiles(directory=web, html=False), name="web")
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PUCAIBOT_HTTP_PORT", "8080")), log_level="warning")


if __name__ == "__main__":
    main()
