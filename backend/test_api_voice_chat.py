"""음성 화면은 같은 대화의 턴만 제어하며 최근 다른 작업을 대신 읽거나 중단하지 않는다."""
import json
from functools import partial

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import launcher_chat_voice as live
import voice_settings
import api_voice_chat as voice
import api_chat_sessions as chat_api
import chat_session_service as service
import conversation_sessions as sessions
from chat_runs import ChatRun


@pytest.fixture
def voice_client(tmp_path, monkeypatch):
    path = tmp_path / 'voice.db'
    with sessions.connection(path) as conn:
        conn.execute('CREATE TABLE conversations(id INTEGER PRIMARY KEY, role TEXT, '
                     'content TEXT, source TEXT, timestamp TEXT)')
    stores = {owner: sessions.SessionStore(path, 'conversations', owner)
              for owner in ('system_ai', 'appmaker')}
    def store_for(target, *_):
        return stores[target], {}
    monkeypatch.setattr(voice, 'get_store', store_for)
    monkeypatch.setattr(chat_api, 'get_store', store_for)
    monkeypatch.setattr(service, '_running', {})
    monkeypatch.setattr(voice_settings, '_path', lambda: tmp_path / 'voice_settings.json')
    app = FastAPI()
    app.include_router(voice.router)
    app.include_router(voice.settings_router)
    app.include_router(chat_api.router)
    with TestClient(app) as client:
        yield stores['system_ai'], client


def test_turn_results_and_cancel_are_bound_to_the_requested_turn(voice_client):
    store, client = voice_client
    sid = store.create()['id']
    first = store.begin(sid)
    with sessions.scope(first):
        sessions.record_event({'type':'response', 'content':'재생 여부를 확인하지 못했습니다.'})
    store.finish(first)
    second = store.begin(sid)
    run = ChatRun('voice-fixture', target=('system_ai', None, second.turn_id))
    service.attach(run, second)
    try:
        root = '/chat-sessions/' + sid
        previous = client.get(root+'/voice-state', params={'turn_id':first.turn_id}).json()
        assert previous['state'] == 'completed' and previous['detail'] == '재생 여부를 확인하지 못했습니다.'
        assert client.get(root+'/voice-state').json()['turn_id'] == second.turn_id
        assert client.get(root+'/voice-state',params={'target':'appmaker'}).status_code == 404
        assert not client.post(root+'/cancel',json={'turn_id':first.turn_id}).json()['cancelled']
        assert not run.cancelled.is_set()
        assert client.post(root+'/cancel',json={'turn_id':second.turn_id}).json()['cancelled']
    finally:
        service.detach(run)


def test_missing_key_or_wrong_owner_never_opens_paid_session(voice_client, monkeypatch):
    store, client = voice_client
    sid = store.create()['id']
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    payload = {'sdp':'v=0 fixture offer'}
    url = '/chat-sessions/'+sid+'/voice'
    assert client.post(url,json={**payload,'target':'appmaker'}).status_code == 404
    assert client.post(url,json=payload).status_code == 503


@pytest.mark.parametrize('models,first_error,expected,status', [
    (['gpt-live-1', 'gpt-live-transcribe', 'gpt-live-9-preview', 'gpt-live-1.9',
      'gpt-live-1-2026-11-01', 'gpt-live-1.10'], None, ['gpt-live-1.10'], 200),
    (['gpt-live-1.1', 'gpt-live-2'], (404, {'code': 'model_not_found'}),
     ['gpt-live-2', 'gpt-live-1.1'], 200),
    (['gpt-live-1.1', 'gpt-live-2'], (400, {'param': 'session.audio.output.voice'}),
     ['gpt-live-2', 'gpt-live-1.1'], 200),
    (['gpt-live-transcribe'], None, [], 503),
    (['gpt-live-1', 'gpt-live-2'], (429, {'code': 'rate_limit_exceeded'}), ['gpt-live-2'], 502),
    (['gpt-live-1', 'gpt-live-2'], (400, {'param': 'transport.sdp'}), ['gpt-live-2'], 502),
])
def test_voice_selects_available_live_model(voice_client, monkeypatch, models, first_error, expected, status):
    store, client = voice_client
    attempted = []
    lookups = []

    def upstream(request):
        assert request.headers['Authorization'] == 'Bearer fixture'
        if request.method == 'GET':
            assert request.url.path == '/v1/models'
            lookups.append(request.url)
            return httpx.Response(200, json={'data': [{'id': model} for model in models]})
        assert request.method == 'POST' and str(request.url) == live.LIVE_URL
        payload = json.loads(request.content)
        assert payload['session']['audio']['output']['voice'] == 'noeul'
        assert payload['session']['delegation'] == {'type': 'client'}
        assert payload['transport'] == {'type': 'webrtc', 'sdp': 'v=0 fixture offer'}
        attempted.append(payload['session']['model'])
        if first_error and len(attempted) == 1:
            return httpx.Response(first_error[0], json={'error': first_error[1]})
        return httpx.Response(200, json={'transport': {'sdp': 'fixture answer'}})

    monkeypatch.setenv('OPENAI_API_KEY', 'fixture')
    monkeypatch.setattr(live.httpx, 'AsyncClient', partial(httpx.AsyncClient, transport=httpx.MockTransport(upstream)))
    response = client.post('/chat-sessions/' + store.create()['id'] + '/voice', json={'sdp': 'v=0 fixture offer'})
    assert response.status_code == status
    assert len(lookups) == 1 and attempted == expected
    if status == 200:
        assert response.json() == {'sdp': 'fixture answer'}


def test_new_voice_session_picks_up_new_release(voice_client, monkeypatch):
    store, client = voice_client
    models = ['gpt-live-1.1']
    selected = []

    def upstream(request):
        if request.method == 'GET':
            return httpx.Response(200, json={'data': [{'id': m} for m in models]})
        selected.append(json.loads(request.content)['session']['model'])
        return httpx.Response(200, json={'transport': {'sdp': 'fixture answer'}})

    monkeypatch.setenv('OPENAI_API_KEY', 'fixture')
    monkeypatch.setattr(live.httpx, 'AsyncClient', partial(httpx.AsyncClient, transport=httpx.MockTransport(upstream)))
    url = '/chat-sessions/' + store.create()['id'] + '/voice'
    assert client.post(url, json={'sdp': 'v=0 fixture offer'}).is_success
    models.extend(['gpt-live-2', 'gpt-live-transcribe'])
    assert client.post(url, json={'sdp': 'v=0 fixture offer'}).is_success
    assert selected == ['gpt-live-1.1', 'gpt-live-2']


def test_phone_borrows_only_negotiation_through_authenticated_launcher(voice_client, monkeypatch):
    import api_launcher_web as launcher
    _, client = voice_client
    observed = []
    async def negotiate(sdp, recent, instructions, model, voice):
        assert (model, voice) == ("", "noeul")
        observed.append((sdp, recent, instructions))
        return {"sdp":"answer"}
    monkeypatch.setattr(live, "negotiate", negotiate)
    monkeypatch.setattr(launcher, "sessions", {"phone-session":{}})
    offer = {"sdp":"phone fixture offer", "recent":[{"role":"user","text":"안녕"}]}
    url = "/chat-sessions/phone-voice"
    assert client.post(url, json=offer).status_code == 401
    assert observed == []
    assert client.post(url, json=offer, headers={"X-Launcher-Session":"phone-session"}).json() == {"sdp":"answer"}
    assert observed == [(offer["sdp"],offer["recent"],live.PHONE_INSTRUCTIONS)]


def test_settings_round_trip_keeps_keys_out_of_the_settings_file(voice_client, monkeypatch, tmp_path):
    _, client = voice_client
    written = {}
    import api_config
    monkeypatch.setattr(api_config, '_write_env_value', lambda name, value: written.update({name: value}))
    monkeypatch.delenv('GEMINI_API_KEY', raising=False)
    initial = client.get('/voice-settings').json()
    assert (initial['provider'], initial['model'], initial['voice']) == ('openai', '', '')
    assert {p['id'] for p in initial['providers']} == {'openai', 'gemini'}
    saved = client.put('/voice-settings', json={'provider': 'gemini', 'model': 'gemini-4-live',
                                                'voice': 'ko-kr-assistant-7', 'api_key': 'fixture-key'}).json()
    assert written == {'GEMINI_API_KEY': 'fixture-key'}
    assert next(p for p in saved['providers'] if p['id'] == 'gemini')['has_key']
    stored = json.loads((tmp_path / 'voice_settings.json').read_text())
    assert stored == {'provider': 'gemini', 'model': 'gemini-4-live', 'voice': 'ko-kr-assistant-7'}
    assert client.put('/voice-settings', json={'provider': 'other'}).status_code == 422
    assert client.put('/voice-settings', json={'provider': 'gemini', 'voice': 'a b'}).status_code == 400


def gemini_upstream(seen, models=('gemini-2.5-flash-native-audio-latest', 'gemini-4-live', 'gemini-4-live-translate',
                                  'gemini-3.8-live', 'gemini-3.5-transcribe-live')):
    def upstream(request):
        assert request.headers['x-goog-api-key'] == 'fixture'
        if request.method == 'GET':
            return httpx.Response(200, json={'models': [
                {'name': 'models/' + m, 'supportedGenerationMethods': ['bidiGenerateContent']} for m in models] + [
                {'name': 'models/gemini-4-pro', 'supportedGenerationMethods': ['generateContent']}]})
        assert str(request.url) == live.GEMINI_TOKEN_URL
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={'name': 'auth_tokens/fixture'})
    return upstream


def test_gemini_session_locks_voice_tools_and_history_into_a_single_use_token(voice_client, monkeypatch):
    store, client = voice_client
    seen = []
    monkeypatch.setenv('GEMINI_API_KEY', 'fixture')
    monkeypatch.setattr(live.httpx, 'AsyncClient', partial(httpx.AsyncClient, transport=httpx.MockTransport(gemini_upstream(seen))))
    voice_settings.save('gemini')
    sid = store.create()['id']
    with sessions.connection(store.path) as conn:
        conn.execute("INSERT INTO conversations(role,content,source,session_id,timestamp) VALUES "
                     "('user','어제 산 책 이름이 뭐였지',NULL,?, '2026-12-09')", (sid,))
    root = '/chat-sessions/' + sid
    assert client.get(root + '/voice-config').json() == {'provider': 'gemini'}
    assert client.get(root + '/voice-config', params={'target': 'appmaker'}).status_code == 404
    # A client that opened WebRTC for an old setting never gets a paid session.
    assert client.post(root + '/voice', json={'sdp': 'v=0 fixture offer'}).status_code == 409
    assert seen == []
    result = client.post(root + '/voice-token', json={}).json()
    assert result == {'provider': 'gemini', 'url': live.GEMINI_LIVE_URL, 'token': 'auth_tokens/fixture',
                      'model': 'gemini-4-live'}
    body = seen[0]
    assert body['uses'] == 1 and body['expireTime'] > body['newSessionExpireTime']
    setup = body['bidiGenerateContentSetup']
    assert setup['model'] == 'models/gemini-4-live'
    assert setup['generationConfig']['speechConfig']['voiceConfig']['prebuiltVoiceConfig']['voiceName'] == 'Kore'
    tool = setup['tools'][0]['functionDeclarations'][0]
    assert tool['name'] == 'delegate' and tool['behavior'] == 'NON_BLOCKING'
    instruction = setup['systemInstruction']['parts'][0]['text']
    assert '존댓말' in instruction and '어제 산 책 이름이 뭐였지' in instruction
    assert setup['inputAudioTranscription'] == {} and setup['outputAudioTranscription'] == {}


def test_gemini_uses_the_configured_model_and_voice_and_explains_rejections(voice_client, monkeypatch):
    store, client = voice_client
    seen = []
    monkeypatch.setenv('GEMINI_API_KEY', 'fixture')
    monkeypatch.setattr(live.httpx, 'AsyncClient', partial(httpx.AsyncClient, transport=httpx.MockTransport(gemini_upstream(seen))))
    voice_settings.save('gemini', 'gemini-3.1-flash-live-preview', 'Puck')
    root = '/chat-sessions/' + store.create()['id']
    assert client.post(root + '/voice-token', json={}).json()['model'] == 'gemini-3.1-flash-live-preview'
    setup = seen[0]['bidiGenerateContentSetup']
    assert setup['generationConfig']['speechConfig']['voiceConfig']['prebuiltVoiceConfig']['voiceName'] == 'Puck'
    assert 'behavior' not in setup['tools'][0]['functionDeclarations'][0]  # sync-only model
    monkeypatch.setattr(live.httpx, 'AsyncClient', partial(httpx.AsyncClient, transport=httpx.MockTransport(
        lambda request: httpx.Response(400, json={'error': {'message': 'bad voice'}}))))
    rejected = client.post(root + '/voice-token', json={})
    assert rejected.status_code == 502 and '목소리' in rejected.json()['detail']
    monkeypatch.delenv('GEMINI_API_KEY')
    assert client.post(root + '/voice-token', json={}).status_code == 503


def test_openai_uses_the_configured_model_only(voice_client, monkeypatch):
    store, client = voice_client
    attempted = []

    def upstream(request):
        assert request.method == 'POST'  # a configured model skips the model listing
        payload = json.loads(request.content)
        attempted.append((payload['session']['model'], payload['session']['audio']['output']['voice']))
        return httpx.Response(404, json={'error': {'code': 'model_not_found'}})

    monkeypatch.setenv('OPENAI_API_KEY', 'fixture')
    monkeypatch.setattr(live.httpx, 'AsyncClient', partial(httpx.AsyncClient, transport=httpx.MockTransport(upstream)))
    voice_settings.save('openai', 'gpt-live-1', 'marin')
    response = client.post('/chat-sessions/' + store.create()['id'] + '/voice', json={'sdp': 'v=0 fixture offer'})
    assert response.status_code == 503 and 'gpt-live-1' in response.json()['detail']
    assert attempted == [('gpt-live-1', 'marin')]


def test_gemini_model_listing_keeps_dialogue_models_newest_first(monkeypatch):
    import asyncio
    seen = []
    transport = httpx.MockTransport(gemini_upstream(seen))
    async def listed():
        async with httpx.AsyncClient(transport=transport, headers={'x-goog-api-key': 'fixture'}) as c:
            return await voice_settings.gemini_models(c)
    assert asyncio.run(listed()) == ['gemini-4-live', 'gemini-3.8-live', 'gemini-2.5-flash-native-audio-latest']


def test_phone_gets_gemini_token_only_without_sdp_and_through_a_session(voice_client, monkeypatch):
    import api_launcher_web as launcher
    _, client = voice_client
    seen = []
    monkeypatch.setenv('GEMINI_API_KEY', 'fixture')
    monkeypatch.setattr(live.httpx, 'AsyncClient', partial(httpx.AsyncClient, transport=httpx.MockTransport(gemini_upstream(seen))))
    monkeypatch.setattr(launcher, 'sessions', {'phone-session': {}})
    voice_settings.save('gemini')
    auth = {'X-Launcher-Session': 'phone-session'}
    recent = [{'role': 'user', 'text': '안녕'}]
    assert client.post('/chat-sessions/phone-voice', json={'recent': recent}).status_code == 401
    old_phone = client.post('/chat-sessions/phone-voice', json={'sdp': 'v=0 old phone', 'recent': recent}, headers=auth)
    assert old_phone.status_code == 409 and '업데이트' in old_phone.json()['detail']
    token = client.post('/chat-sessions/phone-voice', json={'recent': recent}, headers=auth).json()
    assert token['token'] == 'auth_tokens/fixture' and len(seen) == 1
    assert '폰' in seen[0]['bidiGenerateContentSetup']['systemInstruction']['parts'][0]['text']


def test_phone_without_its_own_key_borrows_the_hub_key_for_its_own_choice(voice_client, monkeypatch):
    """폰이 고른 공급자·모델·목소리로 허브가 연결을 연다 — 허브 설정이 달라도 폰의 선택이 이긴다."""
    import api_launcher_web as launcher
    _, client = voice_client
    seen = []
    monkeypatch.setenv('GEMINI_API_KEY', 'fixture')
    monkeypatch.setattr(live.httpx, 'AsyncClient', partial(httpx.AsyncClient, transport=httpx.MockTransport(gemini_upstream(seen))))
    monkeypatch.setattr(launcher, 'sessions', {'phone-session': {}})
    voice_settings.save('openai', 'gpt-live-1', 'marin')  # 허브 자신은 OpenAI
    auth = {'X-Launcher-Session': 'phone-session'}
    body = {'recent': [], 'provider': 'gemini', 'model': 'gemini-3.8-live', 'voice': 'ko-kr-assistant-7'}
    token = client.post('/chat-sessions/phone-voice', json=body, headers=auth).json()
    assert token['model'] == 'gemini-3.8-live' and set(token) == {'provider', 'url', 'token', 'model'}
    setup = seen[0]['bidiGenerateContentSetup']
    assert setup['generationConfig']['speechConfig']['voiceConfig']['prebuiltVoiceConfig']['voiceName'] == 'ko-kr-assistant-7'
    assert voice_settings.load()['provider'] == 'openai'  # 허브 설정은 그대로
    bad = client.post('/chat-sessions/phone-voice', json={**body, 'voice': 'x y'}, headers=auth)
    assert bad.status_code == 422 and len(seen) == 1


def test_a_correction_after_the_task_ended_is_a_new_request(monkeypatch):
    """2026-12-09 폰 사고: 끝난 작업에 대한 정정('부산이 아니라 오송')이 steer 로 분류돼 버려졌다."""
    import asyncio
    import consciousness_agent
    monkeypatch.setattr(consciousness_agent, 'oneshot_ai_call',
                        lambda *a, **k: '{"kind":"steer","message":"오송 중국집을 알려줘"}')
    assert asyncio.run(live.classify('아니 오송이라니까', '', '')) == {'kind': 'new', 'message': '오송 중국집을 알려줘'}
    assert asyncio.run(live.classify('아니 오송이라니까', '', 'turn-1'))['kind'] == 'steer'
