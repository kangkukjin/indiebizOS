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
    (['gpt-live-1.1', 'gpt-live-1'], (404, {'code': 'model_not_found'}),
     ['gpt-live-1.1', 'gpt-live-1'], 200),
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
        instructions = payload['session']['instructions']
        assert "Delegation policy" in instructions
        assert "질문·부탁·지시는 모두 첫 요청부터" in instructions
        assert "답이나 행동을 요청하지 않은 말에만 직접 호응" in instructions
        assert ("<|SpawnThinking|>" in instructions) == (payload['session']['model'] == 'gpt-live-1')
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


@pytest.mark.parametrize("change", ["same", "retired", "key_rotated"])
def test_prepared_catalogue_is_scoped_and_recoverable(voice_client, monkeypatch, change):
    store, client = voice_client
    monkeypatch.setenv("OPENAI_API_KEY", "first")
    monkeypatch.setattr(voice_settings, "load", lambda: {"provider": "openai", "model": "", "voice": "noeul"})
    calls = []

    def upstream(request):
        key = request.headers["Authorization"]
        if request.method == "GET":
            version = "gpt-live-1" if not calls else "gpt-live-2"
            calls.append(("list", key, version))
            return httpx.Response(200, json={"data": [{"id": version}]})
        model = json.loads(request.content)["session"]["model"]
        calls.append(("session", key, model))
        if change == "retired" and model == "gpt-live-1":
            return httpx.Response(404, json={"error": {"code": "model_not_found"}})
        return httpx.Response(200, json={"transport": {"sdp": "answer"}})

    monkeypatch.setattr(live.httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(upstream)))
    url = "/chat-sessions/" + store.create()["id"]
    assert client.get(url + "/voice-config").is_success
    assert client.get(url + "/voice-config").is_success
    assert calls == [("list", "Bearer first", "gpt-live-1")]
    if change == "key_rotated":
        monkeypatch.setenv("OPENAI_API_KEY", "second")
    assert client.post(url + "/voice", json={"sdp": "v=0 fixture offer"}).json() == {"sdp": "answer"}
    if change == "same":
        assert calls[1:] == [("session", "Bearer first", "gpt-live-1")]
    elif change == "retired":
        assert [r[0] for r in calls] == ["list", "session", "list", "session"]
        assert calls[-1][2] == "gpt-live-2"
    else:
        assert calls[1:] == [("list", "Bearer second", "gpt-live-2"), ("session", "Bearer second", "gpt-live-2")]


def test_known_catalogue_opens_the_session_while_its_refresh_is_in_flight(monkeypatch):
    """누를 때마다 목록을 다시 받되 연결은 그것을 기다리지 않는다(2026-12-12 — 목록 조회 약 1초가
    누른 뒤의 연결 앞에 서 있었다). 갱신된 목록은 다음 연결부터 쓰인다."""
    import asyncio

    async def scenario():
        gate, served = asyncio.Event(), []

        async def models(client, headers=None):
            served.append(headers["Authorization"])
            if len(served) == 2:
                await gate.wait()
            return ["gpt-live-" + str(len(served))]

        monkeypatch.setattr(live, "_live_models", models)
        listing = live._ModelListing("openai")
        try:
            listing.prepare("key")
            assert await listing.ready("key") == ["gpt-live-1"]      # 처음에는 받을 때까지 기다린다
            listing.until = 0                                        # 30초 뒤에 다시 누름
            assert await listing.ready("key") is None                # 준비 없이 온 연결은 스스로 조회한다
            listing.prepare("key")
            assert await asyncio.wait_for(listing.ready("key"), 1) == ["gpt-live-1"]
            gate.set()
            await listing.task
            assert await listing.ready("key") == ["gpt-live-2"]
            assert await listing.ready("other") is None
            listing.prepare("other")                                 # 다른 키의 목록은 넘겨받지 않는다
            assert listing.known is None
            assert await listing.ready("other") == ["gpt-live-3"]
        finally:
            await listing.client.aclose()

    asyncio.run(scenario())


def test_phone_borrows_only_negotiation_through_authenticated_launcher(voice_client, monkeypatch, launcher_token):
    _, client = voice_client
    observed = []
    async def negotiate(sdp, recent, instructions, model, voice):
        assert (model, voice) == ("", "noeul")
        observed.append((sdp, recent, instructions))
        return {"sdp":"answer"}
    monkeypatch.setattr(live, "negotiate", negotiate)
    offer = {"sdp":"phone fixture offer", "recent":[{"role":"user","text":"안녕"}]}
    url = "/chat-sessions/phone-voice"
    assert client.post(url, json=offer).status_code == 401
    assert observed == []
    assert client.post(url, json=offer, headers={"X-Launcher-Session":launcher_token}).json() == {"sdp":"answer"}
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
    assert '질문·부탁·지시와 후속 답변' in tool['description']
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


def test_phone_gets_gemini_token_only_without_sdp_and_through_a_session(voice_client, monkeypatch, launcher_token):
    _, client = voice_client
    seen = []
    monkeypatch.setenv('GEMINI_API_KEY', 'fixture')
    monkeypatch.setattr(live.httpx, 'AsyncClient', partial(httpx.AsyncClient, transport=httpx.MockTransport(gemini_upstream(seen))))
    voice_settings.save('gemini')
    auth = {'X-Launcher-Session': launcher_token}
    recent = [{'role': 'user', 'text': '안녕'}]
    assert client.post('/chat-sessions/phone-voice', json={'recent': recent}).status_code == 401
    old_phone = client.post('/chat-sessions/phone-voice', json={'sdp': 'v=0 old phone', 'recent': recent}, headers=auth)
    assert old_phone.status_code == 409 and '업데이트' in old_phone.json()['detail']
    token = client.post('/chat-sessions/phone-voice', json={'recent': recent}, headers=auth).json()
    assert token['token'] == 'auth_tokens/fixture' and len(seen) == 1
    assert '폰' in seen[0]['bidiGenerateContentSetup']['systemInstruction']['parts'][0]['text']


def test_phone_without_its_own_key_borrows_the_hub_key_for_its_own_choice(voice_client, monkeypatch, launcher_token):
    """폰이 고른 공급자·모델·목소리로 허브가 연결을 연다 — 허브 설정이 달라도 폰의 선택이 이긴다."""
    _, client = voice_client
    seen = []
    monkeypatch.setenv('GEMINI_API_KEY', 'fixture')
    monkeypatch.setattr(live.httpx, 'AsyncClient', partial(httpx.AsyncClient, transport=httpx.MockTransport(gemini_upstream(seen))))
    voice_settings.save('openai', 'gpt-live-1', 'marin')  # 허브 자신은 OpenAI
    auth = {'X-Launcher-Session': launcher_token}
    assert client.post('/chat-sessions/phone-voice-config', json={'provider':'gemini'}).status_code == 401
    assert client.post('/chat-sessions/phone-voice-config', json={'provider':'gemini'}, headers=auth).json() == {'provider':'gemini'}
    assert seen == []  # preparing the catalogue must not mint a token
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


@pytest.mark.parametrize("utterance", ["그때 서울에 가는 것도 같이 남겨 줘", "다음에 물으면 알려 줘", "거기는 몇 시에 열지?"])
def test_delegated_message_keeps_the_actual_dialogue_without_a_model_selected_quote(monkeypatch, utterance):
    import asyncio
    import consciousness_agent
    monkeypatch.setattr(consciousness_agent, "oneshot_ai_call",
                        lambda *a, **k: '{"kind":"new","voice_quote":"없는 사실"}')
    history = "사용자 모임 기념일은 3월 20일이야.\nAI 그렇군요.\n사용자 그날 서울에 가."
    context = history + "\n음성모델이 정리한 요청: 날짜는 6월이다."
    decision = asyncio.run(live.classify(utterance, context, ""))
    assert decision == {"kind": "new", "message":
                        f"[직전 음성대화 — 이번 요청의 참고 자료]\n{history}\n[이번 사용자 발화] {utterance}"}


def test_time_to_ready_leaves_a_trace(voice_client, capsys):
    """음성대화 시작을 누른 때부터 연결까지 화면이 잰 구간별 시간이 허브 로그에 남는다(2026-12-12)."""
    store, client = voice_client
    sid = store.create()["id"]
    ready = client.post(f"/chat-sessions/{sid}/voice-ready", json={"target": "system_ai", "took": {
        "config": 180, "mic": 420, "offer": 510, "answer": 2630, "on": 3540, "unknown": 7}})
    assert ready.json() == {"ok": True}
    assert (f"[음성대화] system_ai({sid}) 음성 준비 3.5초 "
            "(누른 뒤 설정 0.2 · 마이크 0.4 · 연결 제안 0.5 · 허브 응답 2.6 · 연결 3.5)") in capsys.readouterr().out
    assert client.post(f"/chat-sessions/{sid}/voice-ready", json={"target": "system_ai", "took": {"on": "x"}}).status_code == 422


def test_spoken_words_and_delegations_leave_a_trace(voice_client, monkeypatch, capsys):
    """음성모델이 에이전트에게 맡기지 않고 직접 답한 말도, 맡긴 말의 분류도 허브 로그에서 찾는다(2026-12-10 —
    기록해 둔 것을 물었는데 음성모델이 직접 "알 수 없다"고 답했고 서버에는 그 흔적이 없었다)."""
    store, client = voice_client
    sid = store.create()["id"]
    said = lambda **body: client.post(f"/chat-sessions/{sid}/voice-said", json={"target": "system_ai", **body})
    assert said(role="user", text="아버지 제삿날이 언제지?").json() == {"ok": True}
    assert said(role="assistant", text="제가 알 수 없어요.").status_code == 200
    assert said(role="system", text="x").status_code == 422 and said(role="user", text="").status_code == 422
    assert client.post("/chat-sessions/없는대화/voice-said", json={"target": "system_ai", "role": "user", "text": "x"}).status_code == 404
    # 당시 분류기가 실제로 반환했던 되물음조차 원래 사용자 말로 에이전트에 전달한다.
    import consciousness_agent
    monkeypatch.setattr(consciousness_agent, 'oneshot_ai_call',
                        lambda *a, **k: '{"kind":"clarify","message":"제삿날을 알려드릴까요?"}')
    intent = client.post(f"/chat-sessions/{sid}/voice-intent",
                         json={"target": "system_ai", "utterance": "아버지 제삿날이 언제지?"}).json()
    assert intent == {"kind": "new", "message": "아버지 제삿날이 언제지?"}
    out = capsys.readouterr().out
    assert f"[음성대화] system_ai({sid}) 음성 말 사용자 — '아버지 제삿날이 언제지?'" in out
    assert "음성 말 음성모델 — '제가 알 수 없어요.'" in out and "음성 분류 new" in out
    assert out.count("음성 말") == 2                                 # 거절된 요청은 흔적을 남기지 않는다
    with sessions.connection(store.path) as conn:                   # 기록만 한다 — 대화에 저장하지 않는다
        assert conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 0


def test_voice_model_is_told_where_the_users_records_are():
    """음성모델이 받는 사실: 사용자가 말해 둔 것·기록은 백엔드에 있고 음성모델에는 없다 — 주인·폰·회원이 같은 문장을 받는다."""
    import api_member_talk
    assert "그 답은 백엔드에 있다" in live.VOICE_INSTRUCTIONS and "당신에게는 그 기록이 없다" in live.VOICE_INSTRUCTIONS
    assert "그 답은 백엔드에 있다" not in api_member_talk.MEMBER_INSTRUCTIONS + live.PHONE_INSTRUCTIONS   # 한 곳에만 적는다
    setup = live.gemini_setup("gemini-live", "Kore", [], api_member_talk.MEMBER_INSTRUCTIONS)
    text = setup["systemInstruction"]["parts"][0]["text"]
    assert "그 답은 백엔드에 있다" in text and "여기서 사용자는 회원이다" in text
    assert "질문·부탁·지시는 모두 첫 요청부터" in text and "실행 가능 여부는 에이전트가 판단" in text
    assert "회원에게 허용된 도구로 질문에 답하고 작업을 수행" in text
