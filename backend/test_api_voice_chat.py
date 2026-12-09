"""음성 화면은 같은 대화의 턴만 제어하며 최근 다른 작업을 대신 읽거나 중단하지 않는다."""
import json
from functools import partial

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import launcher_chat_voice as live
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
    app = FastAPI()
    app.include_router(voice.router)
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
    async def negotiate(sdp, recent, instructions):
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
