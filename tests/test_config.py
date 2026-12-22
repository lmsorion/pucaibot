from pucaibot.common import config


def test_rabbitmq_url_uses_explicit_value(monkeypatch):
    monkeypatch.setenv("RABBITMQ_URL", "amqp://pucaibot:synthetic-broker-password@rabbitmq:5672/%2F")
    assert config.rabbitmq_url() == "amqp://pucaibot:synthetic-broker-password@rabbitmq:5672/%2F"


def test_rabbitmq_url_builds_from_parts(monkeypatch):
    monkeypatch.delenv("RABBITMQ_URL", raising=False)
    monkeypatch.setenv("RABBITMQ_HOST", "rabbitmq")
    monkeypatch.setenv("RABBITMQ_PORT", "5672")
    monkeypatch.setenv("RABBITMQ_USER", "pucaibot")
    monkeypatch.setenv("RABBITMQ_PASSWORD", "synthetic-broker-password")
    monkeypatch.setenv("RABBITMQ_VHOST", "/")
    assert config.rabbitmq_host() == "rabbitmq"
    assert config.rabbitmq_port() == 5672
    assert config.rabbitmq_url() == "amqp://pucaibot:synthetic-broker-password@rabbitmq:5672/%2F"
