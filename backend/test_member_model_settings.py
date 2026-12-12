"""중앙 설정을 따르는 회원의 실행 경로·관리 권한과 PC별 통계의 날짜 경계를 검증한다."""
import boot_paths  # noqa: F401
import copy
import json
import threading
from datetime import date, timedelta

import pytest
import model_resolver as M
import member_model_settings as settings
import member_runtime
import principal
from test_api_member_pcs import client, register, HEADERS  # noqa: F401


@pytest.fixture
def models(tmp_path, monkeypatch):
    monkeypatch.setenv('INDIEBIZ_MODEL_CONFIG_ROOT', str(tmp_path))
    monkeypatch.setattr(M, 'get_base_path', lambda: tmp_path)
    data = tmp_path / 'data'
    data.mkdir(exist_ok=True)
    gear = copy.deepcopy(M._DEFAULT_GEAR)
    gear['current_gear'] = '최대'
    gear['overrides'] = {'owner-project:agent': '경량'}
    (data / 'model_gear.json').write_text(json.dumps(gear))
    for tier, filename in gear['tiers'].items():
        (data / filename).write_text(json.dumps({'provider': 'google', 'model': 'owner-' + tier,
                                                'enabled': True, 'apiKey': ''}))
    return data


def test_member_follows_central_settings_from_next_turn(client, models, tmp_path):
    legacy = models / 'member_models.json'
    legacy.write_text('{"gear": {}, "models": {"고급":{"provider":"claude_code","model":"opus"}}}')
    original = legacy.read_bytes()
    high = models / 'system_ai_config.json'
    high.write_text(json.dumps({'provider': 'codex', 'model': 'astra:high', 'role': 'private',
                                'apiKey': 'old-secret', 'input_modalities': ['image']}))
    gear = client.get('/member-pcs', headers=HEADERS).json()['model_gear']
    assert gear['current_gear'] == '최대'
    assert gear['axes']['실행'] == {'provider': 'codex', 'model': 'astra:high', 'tier': '고급'}
    assert M.get_overrides() == {'owner-project:agent': '경량'}
    with principal.narrow(principal.member('member', None, 'pc')):
        with member_runtime.turn_scope(tmp_path / 'turn1', 'pc', 'task1', threading.Event(), {}):
            assert M.get_overrides() == {}
            assert M.resolve_agent_ai({}, 'owner-project', 'agent')['model'] == 'astra:high'
            assert M.resolve('classify')['model'] == 'owner-경량'
            assert M.resolve('execution')['input_modalities'] == ['image']
            assert 'private' not in str(settings.load()) and 'old-secret' not in str(settings.load())
            with pytest.raises(PermissionError):
                M.set_gear('절약')
            # 주인이 중앙 PC에서 모델과 기어를 바꿔도 진행 중인 턴은 유지한다.
            with settings.scope(False):
                assert M.get_gear() == '최대'
                M.write_model_config(high, {'provider': 'codex', 'model': 'new-high'})
                assert M.set_gear('균형')
                M.set_consciousness(False)
            assert M.get_gear() == '최대' and M.consciousness_enabled()
            assert M.resolve('consciousness')['model'] == 'astra:high'
            assert M.resolve_compat_model('system')['model'] == 'astra:high'
        with member_runtime.turn_scope(tmp_path / 'turn2', 'pc', 'task2', threading.Event(), {}):
            assert M.get_gear() == '균형' and not M.consciousness_enabled()
            assert M.resolve('execution')['model'] == 'owner-중급'
            assert M.resolve('evaluate')['model'] == 'owner-경량'
            assert M.resolve_compat_model('system')['model'] == 'new-high'
    assert legacy.read_bytes() == original
    assert client.get('/member-pcs/model-gear', headers=HEADERS).json()['current_gear'] == '균형'
    assert client.get('/member-pcs/models', headers=HEADERS).json()['models']['고급']['model'] == 'new-high'


def test_member_follows_central_tier_mapping_and_presets(models):
    gear_path = models / 'model_gear.json'
    gear = json.loads(gear_path.read_text())
    gear['tiers']['고급'] = 'central-high.json'
    gear['presets']['최대']['평가'] = '고급'
    gear_path.write_text(json.dumps(gear))
    (models / 'central-high.json').write_text('{"provider":"codex","model":"shared"}')
    (models / 'lightweight_ai_config.json').rename(models / 'unconscious_ai_config.json')
    with settings.scope():
        assert M.resolve('evaluate')['model'] == 'shared'
        assert M.resolve('classify')['model'] == 'owner-경량'
    assert not (models / 'member_models.json').exists()


def test_member_config_read_only_and_owner_only(client, models):
    original = {p.name: p.read_bytes() for p in models.iterdir() if p.suffix == '.json'}
    payload = client.get('/member-pcs/models', headers=HEADERS).json()
    payload['models']['고급']['apiKey'] = 'fake-test-key'
    routes = [('/models', 'GET', None), ('/models', 'PUT', payload),
              ('/model-gear', 'GET', None), ('/model-gear', 'PUT', {'gear': '절약'}),
              ('/model-gear/presets', 'PUT', {'presets': M.get_presets()}),
              ('/model-gear/consciousness', 'PUT', {'enabled': False})]
    for path, method, body in routes:
        url = '/member-pcs' + path
        assert client.request(method, url, json=body).status_code == 403
        with principal.narrow(principal.member('member', None, 'pc')):
            assert client.request(method, url, headers=HEADERS, json=body).status_code == 403
        response = client.request(method, url, headers=HEADERS, json=body)
        assert response.status_code == (200 if method == 'GET' else 409)
        assert 'fake-test-key' not in response.text
    assert not (models.parent / '.env').exists()
    assert {p.name: p.read_bytes() for p in models.iterdir() if p.suffix == '.json'} == original


def test_statistics_month_boundary_history_and_pc_isolation(client, tmp_path):
    import member_activity as activity
    first = register(client)
    second = register(client, name='다른 PC')
    today = date.today()
    days = {(today - timedelta(days=age)).isoformat(): {'tokens': tokens, 'turns': 1}
            for age, tokens in ((0, 120000), (29, 80000), (30, 50000), (-1, 90000))}
    (tmp_path / 'data/member_usage.json').write_text(json.dumps({first['device_id']: days}))
    for i in range(52):
        key = f'task-{i:03}'
        activity.begin(tmp_path, key, first['device_id'], first['device_id'], '업무 PC', key, f'작업 {i}')
        activity.finish(tmp_path, key, 'failed' if i == 51 else 'completed', i * 1000, [])
    activity.begin(tmp_path, 'other', second['device_id'], second['device_id'], '다른 PC', 'other', '다른 사람 요청')
    # 회원 신원이 같아도 다른 기기의 상세는 노출하지 않는다.
    activity.begin(tmp_path, 'wrong-device', first['device_id'], 'wrong-device', '별도 기기', '', '보이지 않아야 함')
    url = f"/member-pcs/{first['device_id']}/statistics"
    assert client.get(url).status_code == 403
    with principal.narrow(principal.member(first['device_id'], None, first['device_id'])):
        assert client.get(url, headers=HEADERS).status_code == 403
    result = client.get(url, headers=HEADERS).json()
    assert result['tokens_month'] == 200000 and result['turns_month'] == 2
    assert result['period_start'] == (today - timedelta(days=29)).isoformat()
    assert len(result['tasks']) == 50 and result['next_offset'] == 50
    assert result['tasks'][0]['status'] == 'failed' and result['tasks'][0]['tokens'] == 51000
    rest = client.get(url + '?offset=50', headers=HEADERS).json()
    assert len(rest['tasks']) == 2 and rest['next_offset'] is None
    assert not {t['id'] for t in result['tasks']} & {t['id'] for t in rest['tasks']}
    assert client.get(url + '?offset=-1', headers=HEADERS).status_code == 400
    empty = client.get(f"/member-pcs/{second['device_id']}/statistics", headers=HEADERS).json()
    assert empty['tokens_month'] == 0 and len(empty['tasks']) == 1
    (tmp_path / 'data/member_usage.json').write_text('broken')
    assert client.get(url, headers=HEADERS).status_code == 503


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__]))
