"""폰 조종실의 '기어 모델 설정' — 폰 몸 자신의 세 등급 모델(2026-12-09)."""
import importlib.util
import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

MODULE = Path(__file__).resolve().parents[1] / 'phone-companion/app/src/main/python/phone_model_settings.py'


@pytest.fixture
def phone(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('phone_model_settings', MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    live = tmp_path / 'indiebiz_base' / 'data'
    live.mkdir(parents=True)
    monkeypatch.setattr(module, '_live_dir', lambda: live)
    monkeypatch.setenv('INDIEBIZ_USERDATA', str(tmp_path / 'userdata'))
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'fixture-deepseek')
    monkeypatch.delenv('GEMINI_API_KEY', raising=False)
    listed = []

    def models(provider):
        listed.append(provider)
        return {'deepseek_http': ['deepseek-flash', 'deepseek-v4-pro'], 'gemini_http': []}[provider]
    monkeypatch.setattr(module, '_fetch_models', models)
    for name, model in (('system_ai_config.json', 'deepseek-v4-pro'), ('midtier_ai_config.json', 'deepseek-v4-flash'),
                        ('lightweight_ai_config.json', 'deepseek-v4-flash')):
        (live / name).write_text(json.dumps({'enabled': True, 'provider': 'deepseek_http', 'model': model,
                                             'apiKey': '', **({'role': '역할'} if name.startswith('system') else {})}))
    resets = []
    app = FastAPI()
    module.install(app, lambda: resets.append(1))
    return module, TestClient(app), live, tmp_path / 'userdata' / 'model_tiers', resets, listed


def test_phone_offers_only_its_own_providers_and_never_returns_keys(phone):
    _, client, _, _, resets, listed = phone
    data = client.get('/system-ai').json()
    assert data['config']['provider'] == 'deepseek_http' and data['config']['model'] == 'deepseek-v4-pro'
    assert data['config']['apiKey'] == '' and 'fixture-deepseek' not in json.dumps(data)
    assert data['config']['providerHasApiKey'] == {'deepseek_http': True, 'gemini_http': False}
    assert [(p['id'], p['hasKey'], p['models']) for p in data['providers']] == [
        ('deepseek_http', True, ['deepseek-flash', 'deepseek-v4-pro']), ('gemini_http', False, [])]
    client.get('/midtier-ai')
    assert listed == ['deepseek_http', 'gemini_http']  # 목록은 캐시 — 등급마다 다시 묻지 않는다
    reply = client.put('/midtier-ai', json={'provider': 'codex', 'model': 'x', 'enabled': True})
    assert reply.status_code == 400 and 'DeepSeek' in reply.json()['detail']
    assert client.put('/midtier-ai', json={'provider': 'gemini_http', 'model': ' ', 'enabled': True}).status_code == 400
    assert resets == []


def test_choice_takes_effect_now_and_survives_an_app_update(phone):
    module, client, live, saved, resets, _ = phone
    reply = client.put('/system-ai', json={'provider': 'gemini_http', 'model': 'gemini-3.5-flash', 'enabled': True})
    assert reply.json()['config']['model'] == 'gemini-3.5-flash' and resets == [1]
    config = json.loads((live / 'system_ai_config.json').read_text())
    assert (config['provider'], config['model'], config['role']) == ('gemini_http', 'gemini-3.5-flash', '역할')
    assert config['providerModels'] == {'deepseek_http': 'deepseek-v4-pro', 'gemini_http': 'gemini-3.5-flash'}
    # 앱 갱신 = 엔진 트리가 새로 풀려 기본값으로 돌아간 상태. 부팅이 사용자 선택을 다시 얹는다.
    (live / 'system_ai_config.json').write_text(json.dumps({'enabled': True, 'provider': 'deepseek_http',
                                                           'model': 'deepseek-v4-pro', 'apiKey': '', 'role': '역할'}))
    assert module.restore() == ['system_ai_config.json']
    config = json.loads((live / 'system_ai_config.json').read_text())
    assert (config['provider'], config['model'], config['role']) == ('gemini_http', 'gemini-3.5-flash', '역할')
    assert module.restore() == []  # 이미 같으면 손대지 않는다
    assert json.loads((saved / 'system_ai_config.json').read_text())['model'] == 'gemini-3.5-flash'
    assert not (saved / 'midtier_ai_config.json').exists()
    # 기억해 둔 모델로 제공자를 되돌린다.
    assert client.get('/system-ai').json()['config']['providerModels']['deepseek_http'] == 'deepseek-v4-pro'


def test_retired_flash_name_moves_to_the_name_deepseek_still_serves(phone):
    """DeepSeek 가 deepseek-v4-flash 를 목록에서 내리고 V4.1 을 deepseek-flash 로 낸다(2026-12-09)."""
    module, client, live, saved, _, _ = phone
    assert module.TIERS['/midtier-ai'][1] == module.TIERS['/lightweight-ai'][1] == 'deepseek-flash'
    saved.mkdir(parents=True, exist_ok=True)
    (saved / 'midtier_ai_config.json').write_text(json.dumps(
        {'enabled': True, 'provider': 'deepseek_http', 'model': 'deepseek-v4-flash'}))
    assert 'midtier_ai_config.json' in module.restore()
    assert json.loads((live / 'midtier_ai_config.json').read_text())['model'] == 'deepseek-flash'
    assert client.get('/midtier-ai').json()['config']['model'] == 'deepseek-flash'
