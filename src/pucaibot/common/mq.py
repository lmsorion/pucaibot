"""author:AI_orion 命名空间内 RabbitMQ。没配主机时不连接，调用方改走进程内处理。"""
from __future__ import annotations

import json
import logging
import os
import threading
import time

_log = logging.getLogger("pucaibot.mq")


def enabled() -> bool:
    return bool(os.environ.get("RABBITMQ_HOST", "").strip())


def publish(queue: str, body: dict) -> None:
    if not enabled():
        raise RuntimeError("没有 RabbitMQ")
    import pika

    from pucaibot.common.config import rabbitmq_url

    params = pika.URLParameters(rabbitmq_url())
    params.heartbeat = 30
    params.blocked_connection_timeout = 30
    conn = pika.BlockingConnection(params)
    try:
        channel = conn.channel()
        channel.queue_declare(queue=queue, durable=True)
        channel.basic_publish(
            exchange="",
            routing_key=queue,
            body=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            properties=pika.BasicProperties(content_type="application/json", delivery_mode=2),
        )
    finally:
        conn.close()


def consume(queue: str, handler) -> None:
    # author:AI_orion 消费线程断开后自己重连，不挡住 gRPC 端口
    if not enabled():
        return

    def loop() -> None:
        while True:
            try:
                _run(queue, handler)
            except Exception:
                _log.exception("queue %s stopped", queue)
                time.sleep(2)

    threading.Thread(target=loop, name="mq-" + queue, daemon=True).start()


def _run(queue: str, handler) -> None:
    import pika

    from pucaibot.common.config import rabbitmq_url

    params = pika.URLParameters(rabbitmq_url())
    params.heartbeat = 30
    conn = pika.BlockingConnection(params)
    try:
        channel = conn.channel()
        channel.queue_declare(queue=queue, durable=True)
        channel.basic_qos(prefetch_count=1)

        def on_message(ch, method, _props, raw) -> None:
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                ch.basic_ack(method.delivery_tag)
                return
            if not isinstance(payload, dict):
                ch.basic_ack(method.delivery_tag)
                return
            try:
                handler(payload)
            except Exception:
                _log.exception("queue %s handler failed", queue)
            ch.basic_ack(method.delivery_tag)

        channel.basic_consume(queue=queue, on_message_callback=on_message)
        channel.start_consuming()
    finally:
        try:
            conn.close()
        except Exception:
            return
