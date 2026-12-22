from __future__ import annotations
import copy
import datetime as dt
import json
import os
import tomllib
from pathlib import Path

import pytest
from pucaibot.services.has import config_store as store


@pytest.fixture
def config(tmp_path, monkeypatch):
    for name in [*store._LLM_ENV, *store._RUNTIME_ENV, "REDIS_MODE", "CONFIG_WRITABLE"]:
        monkeypatch.delenv(name, raising=False)
    raw = {
        "llm": {"endpoint": "https://model.example/v1", "model": "model-a", "api_key": "llm-secret-abc", "temperature": 0.2, "vision_model": "keep-vision"},
        "storage": {"postgres": {"host": "postgres", "port": 5432, "database": "bot", "user": "bot", "password": "pg-secret-abc", "schema": "puc_aibot", "sslmode": "require"}},
        "redis": {"enabled": True, "addresses": ["unused-toml:6379"], "password": "unused-redis"},
        "ftp": {"enabled": True, "host": "ftp", "user": "bot", "password": "ftp-secret-abc", "passive": True},
        "knowledge": {"enabled": True, "backend": "milvus", "embedding_api_key": "embed-secret-abc", "milvus": {"uri": "https://vector.example", "token": "milvus-secret-abc", "collection": "chunks"}},
        "jenkins": {"enabled": True, "url": "https://unused.toml"},
        "mcp": {"enabled": True, "servers": [{"name": "remote", "url": "https://alice:mcp-password@tools.example/mcp?token=mcp-token", "args": ["--token", "mcp-arg-secret"], "env": {"TOKEN": "mcp-env-secret"}, "headers": {"Authorization": "Bearer mcp-header-secret"}, "extra": {"preserve": [1, 2]}}]},
        "unknown": {"at": dt.datetime(2026, 11, 3, tzinfo=dt.timezone.utc), "list": [{"nested": [1, True, {"with.dot": "a\nb"}]}]},
    }
    path = tmp_path / "config.toml"
    path.write_text(store._dump_toml(raw), encoding="utf-8")
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(path))
    monkeypatch.setenv("CONFIG_WRITABLE", "1")
    return path, raw


def test_public_reads_actual_file_but_never_returns_credentials(config):
    public = store.public_config()
    assert public["llm"]["model"] == "model-a"
    assert public["llm"]["api_key_set"] is True
    assert public["status"]["llm_ok"] is True
    serialized = json.dumps(public)
    for secret in ["llm-secret-abc", "pg-secret-abc", "ftp-secret-abc", "embed-secret-abc", "milvus-secret-abc", "mcp-password", "mcp-token", "mcp-arg-secret", "mcp-env-secret", "mcp-header-secret"]:
        assert secret not in serialized
    assert public["mcp"]["servers"][0]["headers"]["Authorization"] == "********"
    assert public["redis"]["enabled"] is False
    assert public["jenkins"]["enabled"] is False
    assert public["status"]["mcp_ok"] is True


def test_save_preserves_secrets_unknown_nested_tables_and_arrays(config):
    path, raw = config
    result = store.save_config({"llm": {"model": "model-b", "api_key": "********", "temperature": 0}, "postgres": {"password": ""}, "knowledge": {"embedding_api_key": "********", "milvus": {"collection": "new-chunks"}}, "ftp": {"password": ""}})
    current = tomllib.loads(path.read_text(encoding="utf-8"))
    expected = copy.deepcopy(raw)
    expected["llm"].update(model="model-b", temperature=0)
    expected["knowledge"]["milvus"]["collection"] = "new-chunks"
    assert current == expected
    assert result["llm"]["model"] == "model-b"
    assert result["llm"]["api_key_set"] is True
    assert not list(path.parent.glob(".config-*.toml"))


def test_explicit_credential_replacement_is_internal_only(config):
    path, _ = config
    result = store.save_config({"llm": {"api_key": "replacement-secret"}})
    assert store.read_config()["llm"]["api_key"] == "replacement-secret"
    assert "replacement-secret" not in json.dumps(result)


def test_environment_overrides_are_visible_and_cannot_be_changed(config, monkeypatch):
    monkeypatch.setenv("LLM_CHAT_MODEL", "deployed-model")
    monkeypatch.setenv("LLM_API_KEY", "env-llm-secret")
    monkeypatch.setenv("REDIS_ADDRS", "redis-0:6379, redis-1:6379")
    monkeypatch.setenv("REDIS_PASSWORD", "env-redis-secret")
    monkeypatch.setenv("JENKINS_ENABLED", "true")
    monkeypatch.setenv("JENKINS_URL", "https://jenkins.example/")
    public = store.public_config()
    assert public["llm"]["model"] == "deployed-model"
    assert public["redis"]["addresses"] == ["redis-0:6379", "redis-1:6379"]
    assert public["jenkins"]["url"] == "https://jenkins.example"
    assert "llm.model" in public["managed_fields"]
    assert "redis.addresses" in public["managed_fields"]
    assert "env-llm-secret" not in json.dumps(public)
    with pytest.raises(store.ConfigError):
        store.save_config({"llm": {"model": "new-model"}})
    store.save_config({"llm": {"model": "deployed-model", "api_key": "********"}})
    assert store.read_config()["llm"]["model"] == "model-a"


@pytest.mark.parametrize("payload", [{"redis": {"enabled": True}}, {"jenkins": {"url": "https://changed"}}, {"postgres": {"schema": "other"}}, {"knowledge": {"backend": "postgres"}}, {"ftp": {"base_path": "/changed"}}])
def test_runtime_unimplemented_controls_reject_changes(config, payload):
    with pytest.raises(store.ConfigError):
        store.save_config(payload)


def test_full_unchanged_managed_form_is_allowed(config):
    public = store.public_config()
    payload = {key: copy.deepcopy(public[key]) for key in store._DEFAULTS}
    for section in payload.values():
        for key in list(section):
            if key.endswith("_set"):
                section.pop(key)
                section[key[:-4]] = "********"
    milvus = payload["knowledge"]["milvus"]
    configured = milvus.pop("token_set", False)
    milvus["token"] = "********" if configured else ""
    store.save_config(payload)
    assert store.read_config() == config[1]


@pytest.mark.parametrize("payload", [{"llm": {"temperature": float("nan")}}, {"llm": {"temperature": 3}}, {"ftp": {"port": 0}}, {"knowledge": {"embedding_dim": 1.5}}, {"ftp": {"enabled": "false"}}, {"llm": {"unexpected": "x"}}, {"knowledge": {"milvus": {"unsupported_secret": "unknown"}}}, {"storage": {}}])
def test_invalid_input_is_rejected_without_file_changes(config, payload):
    path, _ = config
    before = path.read_bytes()
    with pytest.raises(store.ConfigError):
        store.save_config(payload)
    assert path.read_bytes() == before


def test_readonly_write_fails_instead_of_claiming_success(config, monkeypatch):
    monkeypatch.delenv("CONFIG_WRITABLE")
    assert store.public_config()["read_only"] is True
    with pytest.raises(store.ConfigError) as failure:
        store.save_config({"llm": {"model": "other"}})
    assert failure.value.status_code == 409


def test_atomic_replace_failure_keeps_original_and_removes_temporary(config, monkeypatch):
    path, _ = config
    before = path.read_bytes()
    def fail(*args):
        raise OSError("device read-only")
    monkeypatch.setattr(store.os, "replace", fail)
    with pytest.raises(store.ConfigError) as failure:
        store.save_config({"llm": {"model": "other"}})
    assert failure.value.status_code == 503
    assert path.read_bytes() == before
    assert not list(path.parent.glob(".config-*.toml"))


def test_missing_or_bad_config_never_returns_fabricated_empty_settings(config):
    path, _ = config
    path.write_text("[broken", encoding="utf-8")
    with pytest.raises(store.ConfigError):
        store.public_config()
    path.unlink()
    with pytest.raises(store.ConfigError):
        store.public_config()

@pytest.mark.parametrize("section,key", [("llm","api_key"),("ftp","password"),("knowledge","embedding_api_key")])
def test_first_secret_can_be_added(section,key,monkeypatch):
    from pucaibot.services.has import config_store as store
    monkeypatch.delenv("LLM_API_KEY",raising=False)
    result=store.merge_config({section:{key:"new-private-key"}},raw={})
    assert result[section][key]=="new-private-key"
    assert "new-private-key" not in str(store.public_config(result))


def test_milvus_token_is_masked_and_can_be_updated():
    from pucaibot.services.has import config_store as store
    original={"knowledge":{"milvus":{"token":"old-private", "password":"hidden", "database":"existing"}}}
    merged=store.merge_config({"knowledge":{"milvus":{"token":"new-private", "database":"new-db"}}},raw=original)
    assert merged["knowledge"]["milvus"]["token"]=="new-private"
    assert merged["knowledge"]["milvus"]["password"]=="hidden"
    view=store.public_config(merged)["knowledge"]["milvus"]
    assert view["token_set"] and "token" not in view and "password" not in view
    assert "private" not in str(view)
    assert store.merge_config({"knowledge":{"milvus":{"token":"********"}}},raw=merged)==merged
