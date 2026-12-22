from __future__ import annotations

import asyncio
import json

from fastapi import FastAPI, WebSocket

from pucaibot.common.rpc import channel
from pucaibot.pb.iam.v1 import iam_pb2, iam_pb2_grpc
from pucaibot.services.wsas import hub

app = FastAPI()


@app.get("/health")
def health():
    return {"ok": True}


@app.websocket("/ws")
async def websocket_endpoint(socket: WebSocket):
    hub.LOOP = asyncio.get_running_loop()
    await socket.accept()
    try:
        raw = await asyncio.wait_for(socket.receive_text(), timeout=5)
        frame = json.loads(raw)
    except Exception:
        await socket.close(code=4408)
        return
    token = frame.get("token") or socket.cookies.get("aibot_session") or ""
    if frame.get("type") != "auth" or not token:
        await socket.close(code=4408)
        return
    conn_id = hub.new_conn_id()
    try:
        stub = iam_pb2_grpc.IamStub(channel("iam"))
        if frame.get("watch"):
            # author:AI_orion 只订消息，不替换登录连接，避免巡检页把上传页的 socket 踢掉
            user_id = stub.Introspect(iam_pb2.TokenRequest(token=token)).id
        else:
            user_id = stub.BindConnection(
                iam_pb2.BindConnectionRequest(token=token, conn_id=conn_id)
            ).id
    except Exception:
        await socket.close(code=4401)
        return
    hub.HUB.add(conn_id, user_id, socket)
    await socket.send_json({"type": "auth.ok", "user_id": user_id})
    try:
        while True:
            await socket.receive_text()
    except Exception:
        hub.HUB.drop(conn_id)
