# author:AI_orion 验证断库和配置挂载异常时，自定义标签不会被默认分类替换。
import json
import grpc
import pytest
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.services.sim_control import servicer as control
from pucaibot.services.sim_control import tags


class CatalogUnavailable(Exception):
    pass


class Context:
    def abort(self, code, message):
        raise CatalogUnavailable(code, message)


@pytest.fixture
def catalog(monkeypatch):
    monkeypatch.setattr(control, '_tools', lambda: [
        {'id': 'shjw_gps', 'tags': ['定位', 'GPS']},
        {'id': 'hk_mqtt_alarm', 'tags': ['消息', 'MQTT', '告警']},
        {'id': 'mrpsproxy', 'tags': ['MRPS', '报表', 'REST']},
        {'id': 'puc_rabbitmq', 'tags': []},
    ])
    monkeypatch.setenv('LEGACY_AIBOT_CONFIG', '/configured/config.toml')
    monkeypatch.setattr(tags, 'available', lambda: True)
    saved = {'tags': [{'id': 13, 'name': '3rdgps', 'tool_ids': ['shjw_gps']},
                      {'id': 14, 'name': '人脸识别FCR', 'tool_ids': ['hk_mqtt_alarm']},
                      {'id': 16, 'name': 'bizproxy', 'tool_ids': ['mrpsproxy']}],
             'by_tool': {'shjw_gps': ['3rdgps'], 'hk_mqtt_alarm': ['人脸识别FCR'], 'mrpsproxy': ['bizproxy']}}
    monkeypatch.setattr(tags, 'catalog', lambda: saved)
    return control.SimControlServicer(), saved


def read(service):
    return json.loads(service.ListTools(common_pb2.Empty(), Context()).payload)


def unavailable():
    raise tags.LegacyKnowledgeError('temporary database outage')


def test_outage_keeps_saved_names_and_tool_links(catalog, monkeypatch):
    service, saved = catalog
    first = read(service)
    monkeypatch.setattr(tags, 'catalog', unavailable)
    cached = read(service)
    assert first['tag_store'] == 'db' and cached['tag_store'] == 'cached'
    assert cached['items'] == first['items'] and cached['tag_catalog'] == saved['tags']
    assert cached['items'][-1]['tags'] == []


@pytest.mark.parametrize('mount_present', [True, False])
def test_cold_outage_does_not_publish_default_labels(catalog, monkeypatch, mount_present):
    service, _ = catalog
    monkeypatch.setattr(tags, 'available', lambda: mount_present)
    monkeypatch.setattr(tags, 'catalog', unavailable)
    with pytest.raises(CatalogUnavailable) as error:
        read(service)
    assert error.value.args[0] == grpc.StatusCode.UNAVAILABLE
    assert '标签库暂时不可用' in error.value.args[1]


def test_mount_loss_and_recovery_preserve_custom_tags(catalog, monkeypatch):
    service, saved = catalog
    first = read(service)
    monkeypatch.setattr(tags, 'available', lambda: False)
    assert read(service)['items'] == first['items']
    saved['tags'][0]['name'] = 'new user label'
    saved['by_tool']['shjw_gps'] = ['new user label']
    monkeypatch.setattr(tags, 'available', lambda: True)
    recovered = read(service)
    assert recovered['tag_store'] == 'db'
    assert recovered['items'][0]['tags'] == ['new user label']


def test_no_config_file_never_uses_legacy_labels(catalog, monkeypatch):
    service, _ = catalog
    monkeypatch.delenv('LEGACY_AIBOT_CONFIG')
    monkeypatch.setattr(tags, 'available', lambda: False)
    with pytest.raises(CatalogUnavailable):
        read(service)


def test_empty_store_stays_empty_and_config_labels_are_ignored(catalog, monkeypatch):
    service, _ = catalog
    monkeypatch.setattr(tags, 'catalog', lambda: {'tags': [], 'by_tool': {}})
    result = read(service)
    assert result['tag_catalog'] == []
    assert all(tool['tags'] == [] for tool in result['items'])
    detail = json.loads(service.GetTool(common_pb2.IdRequest(id='shjw_gps'), Context()).payload)
    assert detail['tags'] == []


def test_detail_and_list_use_the_same_saved_labels(catalog):
    service, _ = catalog
    listed = read(service)
    for tool in listed['items']:
        detail = json.loads(service.GetTool(common_pb2.IdRequest(id=tool['id']), Context()).payload)
        assert detail['tags'] == tool['tags']
