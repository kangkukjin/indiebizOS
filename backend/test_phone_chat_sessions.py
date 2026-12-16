"""폰 자체 실행자의 세션 저장·재개·동시 실행·취소를 임시 DB에서 검증."""
import importlib.util
from pathlib import Path
import threading
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest


@pytest.mark.parametrize('version', ['pydantic', 'pydantic.v1'])
def test_phone_request_import_and_image_limit(version, monkeypatch):
    """맥 테스트 환경과 Android의 Pydantic 1.x 모두 부팅·개수 제한을 지킨다."""
    import importlib
    import sys
    pydantic = importlib.import_module(version)
    monkeypatch.setitem(sys.modules, 'pydantic', pydantic)
    path = Path(__file__).resolve().parents[1] / 'phone-companion/app/src/main/python/phone_chat_sessions.py'
    spec = importlib.util.spec_from_file_location('phone_request_compat', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.SessionRequest().images == []
    assert len(module.SessionRequest(images=['image'] * 20).images) == 20
    with pytest.raises(pydantic.ValidationError):
        module.SessionRequest(images=['image'] * 21)


@pytest.fixture
def phone(tmp_path, monkeypatch, request):
    import system_ai_memory as memory
    import chat_session_service as service
    import conversation_db
    monkeypatch.setattr(memory, 'MEMORY_DB_PATH', tmp_path / 'system.db')
    monkeypatch.setattr(conversation_db, '_ckpt_schedule', None)
    monkeypatch.setattr(conversation_db, '_ckpt_apply', None)
    monkeypatch.setattr(service, 'project_manager', None)
    memory.init_memory_db()
    (tmp_path / 'agents.yaml').write_text('agents:\n- id: a\n  name: phone agent\n')
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "phone-companion/app/src/main/python"))
    spec = importlib.util.spec_from_file_location('phone_chat_sessions', Path(__file__).resolve().parents[1] / 'phone-companion/app/src/main/python/phone_chat_sessions.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    seen, started, release = [], threading.Event(), threading.Event()

    def system(message, images, cancel_check):
        seen.append((message, memory.get_history_for_ai(limit=7)))
        memory.save_conversation('user', message, source='phone')
        if message == 'wait':
            started.set()
            while not release.wait(.01) and not cancel_check():
                pass
        if not cancel_check():
            memory.save_conversation('assistant', 'reply ' + message, source='phone-self')
        return {'response': 'reply ' + message}

    def agent(project, aid, message, history, images, cancel_check):
        seen.append((message, history))
        return module.agent_response([
            {'type': 'text', 'content': '준비 ' + message},
            {'type': 'tool_start', 'name': 'read'},
            {'type': 'tool_result', 'name': 'read'},
            {'type': 'final', 'content': 'reply ' + message}])

    class PM:
        def get_project_path(self, pid):
            return tmp_path if pid == 'p' else None
    from phone_chat_voice import voice_lifespan
    app = FastAPI(lifespan=voice_lifespan)
    app.include_router(module.create_router(PM, system, agent, getattr(request, "param", None)))
    with TestClient(app) as client:
        yield client, seen, started, release
    release.set()


def finished(client, sid, target):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        response = client.get('/chat-sessions/' + sid, params=target)
        assert response.status_code == 200
        data = response.json()
        if data.get('turn') and data['turn']['state'] != 'running':
            # 한 조회 안에서 메시지 목록을 턴 상태보다 먼저 읽는다 — 끝난 것을 본 뒤 한 번 더 읽는다
            return client.get('/chat-sessions/' + sid, params=target).json()
        time.sleep(.01)
    pytest.fail('phone turn did not finish')


@pytest.mark.parametrize('target', [{'target': 'system_ai'}, {'target': 'agent', 'project_id': 'p', 'agent_id': 'a'}])
def test_phone_sessions_are_resumable_and_context_isolated(phone, target):
    client, seen, _, _ = phone
    a = client.post('/chat-sessions', json=target).json()['id']
    assert client.post('/chat-sessions', json=target).json()['id'] == a
    assert client.post(f'/chat-sessions/{a}/messages', json={**target, 'message': 'first'}).status_code == 202
    assert finished(client, a, target)['turn']['state'] == 'completed'
    b = client.post('/chat-sessions', json=target).json()['id']
    assert b != a
    for sid, message in [(b, 'separate'), (a, 'resume')]:
        assert client.post(f'/chat-sessions/{sid}/messages', json={**target, 'message': message}).status_code == 202
        assert finished(client, sid, target)['turn']['state'] == 'completed'
    assert seen[0][1] == seen[1][1] == []
    assert any('first' in row['content'] for row in seen[2][1])
    assert all('separate' not in row['content'] for row in seen[2][1])
    rows = client.get('/chat-sessions/' + a, params=target).json()['messages']
    assert [r['content'] for r in rows] == ['first', 'reply first', 'resume', 'reply resume']
    if target['target'] == 'agent':
        assert rows[1]['interim'] == ['준비 first']
        assert rows[3]['interim'] == ['준비 resume']
    assert rows[0]['turn_id'] == rows[1]['turn_id']
    assert rows[2]['turn_id'] == rows[3]['turn_id']
    assert rows[0]['turn_id'] and rows[0]['turn_id'] != rows[2]['turn_id']
    assert client.get('/chat-sessions/' + a, params={'target': 'appmaker'}).status_code == 404


def test_phone_system_stream_keeps_only_public_interim(phone, monkeypatch):
    from types import SimpleNamespace
    import system_ai_core
    import phone_chat_sessions
    import chat_session_service
    import conversation_sessions
    store, _ = chat_session_service.store_for()
    sid = store.create()['id']
    turn = store.begin(sid)
    events = [{'type': 'text', 'content': '찾아볼게요.'},
              {'type': 'thinking', 'content': 'private'},
              {'type': 'tool_start', 'name': 'read', 'input': 'private'},
              {'type': 'final', 'content': '확인했어요.'}]
    runner = SimpleNamespace(cognitive_stream=lambda *a, **kw: iter(events),
                             ai=SimpleNamespace(get_last_tool_images=lambda: []))
    monkeypatch.setattr(system_ai_core, 'get_system_ai_runner', lambda: runner)
    with conversation_sessions.scope(turn):
        assert system_ai_core.process_system_ai_message('확인', on_event=phone_chat_sessions.chat_event)[0] == '확인했어요.'
    store.finish(turn)
    saved = chat_session_service.snapshot(store, sid)['events']
    assert saved[0]['type'] == 'interim_text' and saved[0]['content'] == '찾아볼게요.'
    assert 'private' not in str(saved)


def test_phone_cancel_does_not_cancel_other_session(phone):
    client, _, started, _ = phone
    a = client.post('/chat-sessions', json={}).json()['id']
    assert client.post(f'/chat-sessions/{a}/messages', json={'message': 'wait'}).status_code == 202
    assert started.wait(3)
    b = client.post('/chat-sessions', json={}).json()['id']
    assert b != a
    assert client.post(f'/chat-sessions/{a}/messages', json={'message': 'duplicate'}).status_code == 409
    assert client.post(f'/chat-sessions/{b}/messages', json={'message': 'other'}).status_code == 202
    assert client.post(f'/chat-sessions/{a}/cancel', json={}).json()['cancelled']
    assert finished(client, a, {})['turn']['state'] == 'cancelled'
    assert finished(client, b, {})['turn']['state'] == 'completed'


@pytest.mark.parametrize("target", [{}, {"target":"agent", "project_id":"p", "agent_id":"a"}])
def test_phone_voice_transcript_and_delegation_share_session(phone, target, monkeypatch):
    import launcher_chat_voice as live
    client, seen, _, _ = phone
    sid = client.post("/chat-sessions", json=target).json()["id"]
    root = "/chat-sessions/" + sid
    async def connect(offer, recent, instructions, model, voice):
        assert offer == "fixture offer" and recent == [] and "폰" in instructions
        assert (model, voice) == ("", "noeul")
        return {"sdp": "answer"}
    monkeypatch.setattr(live, "negotiate", connect)
    monkeypatch.setenv("OPENAI_API_KEY", "phone-key")
    assert client.post(root+"/voice", json={**target, "sdp":"fixture offer"}).json() == {"sdp":"answer"}
    for role, word in [("user","안녕"), ("assistant","반가워요")]:
        for _ in range(2):
            assert client.post(root+"/voice-transcript", json={
                **target,"segment":role,"role":role,"text":word}).is_success
    assert not seen
    message = {**target,"message":"현재 시각","request_id":"voice-fixture"}
    receipt = client.post(root+"/messages", json=message).json()
    assert client.post(root+"/messages", json=message).json()["turn_id"] == receipt["turn_id"]
    snapshot = finished(client,sid,target)
    assert [m["content"] for m in snapshot["messages"]] == ["안녕","반가워요","현재 시각","reply 현재 시각"]
    status = client.get(root+"/voice-state",params={**target,"turn_id":receipt["turn_id"]}).json()
    assert status == {"turn_id":receipt["turn_id"],"state":"completed","detail":"reply 현재 시각"}
    assert client.get(root+"/voice-state",params={**target,"turn_id":"other"}).json()["state"] == "idle"


async def phone_voice_broker(path, payload, **options):
    import httpx
    assert path == "/chat-sessions/phone-voice"
    assert payload.pop("provider") == "openai" and payload.pop("voice") == "noeul" and payload.pop("model") == ""
    assert set(payload) == {"sdp", "recent"}
    assert payload["recent"] == [{"role":"user", "text":"안녕"}]
    return httpx.Response(200, json={"sdp":"hub answer"})


@pytest.mark.parametrize("phone", [phone_voice_broker], indirect=True)
def test_phone_without_key_borrows_only_sdp_for_selected_history(phone, monkeypatch):
    client, seen, _, _ = phone
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("INDIEBIZ_MAC_URL", "https://hub.test")
    monkeypatch.setenv("INDIEBIZ_MAC_PASSWORD", "fixture")
    root = "/chat-sessions/" + client.post("/chat-sessions", json={}).json()["id"]
    assert client.post(root+"/voice-transcript", json={"segment":"a","role":"user","text":"안녕"}).is_success
    assert client.post(root+"/voice", json={"sdp":"fixture offer"}).json() == {"sdp":"hub answer"}
    monkeypatch.setenv("INDIEBIZ_MAC_URL", "http://hub.test")
    assert client.post(root+"/voice", json={"sdp":"fixture offer"}).status_code == 503
    assert seen == []


def test_phone_agent_adapter_uses_isolated_stream_runner(tmp_path, monkeypatch):
    """실제 폰 함수의 인자 계약과 우편함 중복 기동 방지를 확인한다."""
    import ast
    import sys
    from types import SimpleNamespace
    from conversation_sessions import Binding, scope
    path = Path(__file__).resolve().parents[1] / 'phone-companion/app/src/main/python/phone_api.py'
    monkeypatch.syspath_prepend(str(path.parent))
    tree = ast.parse(path.read_text())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_run_phone_agent')
    observed = {}

    class Runner:
        def __init__(self, config, common):
            observed['config'] = config
            self.ai = SimpleNamespace(process_message_stream=self.stream)
        def _init_ai(self):
            observed['initialized'] = True
        def stream(self, **kwargs):
            observed['request'] = kwargs
            yield {'type': 'final', 'content': '응답'}
        def stop(self):
            observed['stopped'] = True
    monkeypatch.setitem(sys.modules, 'agent_runner', SimpleNamespace(AgentRunner=Runner))
    monkeypatch.setitem(sys.modules, 'episode_logger', SimpleNamespace(EpisodeLogger=SimpleNamespace(start_episode=lambda *a: None, end_episode=lambda: None)))
    (tmp_path/'agents.yaml').write_text('agents:\n- id: a\n  name: 폰 에이전트\n')
    env = {'os': __import__('os'), '_phone_agent_runners': {}, '_phone_pm': lambda: SimpleNamespace(get_project_path=lambda _: tmp_path)}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(path), 'exec'), env)
    cancel = lambda: False
    with scope(Binding(str(tmp_path/'test.db'), 's', 'pair:1:2')):
        result = env['_run_phone_agent']('p', 'a', '질문', history=[{'role': 'user', 'content': '앞 대화'}], images=[], cancel_check=cancel)
    assert result == {'response': '응답'}
    assert observed['config']['_conversation_session'] == 's'
    assert observed['request']['history'][0]['content'] == '앞 대화'
    assert observed['request']['cancel_check'] is cancel
    assert observed['initialized'] and observed['stopped']
    assert env['_phone_agent_runners'] == {}


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__]))


async def phone_gemini_broker(path, payload, **options):
    import httpx
    assert path == "/chat-sessions/phone-voice"
    # no SDP: the hub mints a Gemini token for the phone's own choice
    assert payload == {"recent": [], "provider": "gemini", "model": "gemini-3.8-live", "voice": "Kore"}
    return httpx.Response(200, json={"provider": "gemini", "token": "auth_tokens/x", "url": "wss://live",
                                     "model": "gemini-3.8-live", "key": "never forwarded"})


@pytest.mark.parametrize("phone", [phone_gemini_broker], indirect=True)
def test_phone_owns_its_voice_settings_and_calls_the_model_directly(phone, monkeypatch, tmp_path):
    """폰 조종실의 음성 설정은 폰 것이다. 키가 있으면 폰이 직접 열고, 없을 때만 허브 키를 빌린다."""
    import launcher_chat_voice as live
    client, _, _, _ = phone
    base = tmp_path / "files" / "indiebiz_base"
    monkeypatch.setenv("INDIEBIZ_BASE_PATH", str(base))
    monkeypatch.setenv("INDIEBIZ_USERDATA", str(tmp_path / "files" / "userdata"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    root = "/chat-sessions/" + client.post("/chat-sessions", json={}).json()["id"]
    assert client.get("/voice-settings").json()["provider"] == "openai"
    assert client.get(root+"/voice-config").json() == {"provider": "openai"}
    saved = client.put("/voice-settings", json={"provider": "gemini", "model": "gemini-3.8-live"}).json()
    assert saved["provider"] == "gemini" and not saved["providers"][1]["has_key"]
    assert (tmp_path / "files/userdata/voice_settings.json").exists()  # 앱 갱신에 지워지지 않는 자리
    assert client.get(root+"/voice-config").json() == {"provider": "gemini"}
    # 키 없음 + 허브 연결 없음 → 무엇을 해야 하는지 말한다
    monkeypatch.setenv("INDIEBIZ_MAC_URL", "")
    missing = client.post(root+"/voice-token", json={})
    assert missing.status_code == 503 and "키" in missing.json()["detail"]
    # 키 없음 + 허브 → 폰의 선택으로 빌린다. 허브 키는 오지 않는다.
    monkeypatch.setenv("INDIEBIZ_MAC_URL", "https://hub.test")
    monkeypatch.setenv("INDIEBIZ_MAC_PASSWORD", "fixture")
    assert client.post(root+"/voice-token", json={}).json() == {
        "provider": "gemini", "token": "auth_tokens/x", "url": "wss://live", "model": "gemini-3.8-live"}
    # 폰에 키를 넣으면 폰이 직접 연다
    opened = []
    async def own(recent, instructions, model, voice):
        opened.append((model, voice, "폰" in instructions))
        return {"provider": "gemini", "token": "auth_tokens/own", "url": "wss://live", "model": model}
    monkeypatch.setattr(live, "gemini_session", own)
    saved = client.put("/voice-settings", json={"provider": "gemini", "model": "gemini-3.8-live",
                                                "api_key": "phone-gemini"}).json()
    assert saved["providers"][1]["has_key"] and "phone-gemini" not in str(saved)
    keys = __import__("json").loads((tmp_path / "files/secrets/keys.json").read_text())
    assert keys == {"GEMINI_API_KEY": "phone-gemini"}
    assert client.post(root+"/voice-token", json={}).json()["token"] == "auth_tokens/own"
    assert opened == [("gemini-3.8-live", "Kore", True)]
    # 연결 종류가 설정과 다르면 돈이 드는 세션을 열지 않는다
    assert client.post(root+"/voice", json={"sdp": "fixture offer"}).status_code == 409
    assert client.put("/voice-settings", json={"provider": "gemini", "voice": "x y"}).status_code == 400
    assert client.put("/voice-settings", json={"provider": "gemini", "api_key": "a b"}).status_code == 400
    assert keys == __import__("json").loads((tmp_path / "files/secrets/keys.json").read_text())

@pytest.mark.parametrize("provider", ["openai", "gemini"])
def test_phone_uses_shared_prepared_catalogue_for_first_connection(phone, monkeypatch, provider):
    from functools import partial
    import httpx
    import launcher_chat_voice as live
    import voice_settings
    calls = []
    settings = {"provider": provider, "model": "", "voice": "Kore" if provider == "gemini" else "noeul"}
    monkeypatch.setattr(voice_settings, "load", lambda: settings)
    monkeypatch.setenv("OPENAI_API_KEY" if provider == "openai" else "GEMINI_API_KEY", "phone-key")
    def upstream(request):
        calls.append(request.method)
        if provider == "openai":
            assert request.headers["Authorization"] == "Bearer phone-key"
            body = {"data": [{"id": "gpt-live-1"}]} if request.method == "GET" else {"transport": {"sdp": "answer"}}
        else:
            assert request.headers["x-goog-api-key"] == "phone-key"
            body = ({"models": [{"name": "models/gemini-4-live", "supportedGenerationMethods": ["bidiGenerateContent"]}]}
                    if request.method == "GET" else {"name": "token"})
        return httpx.Response(200, json=body)
    monkeypatch.setattr(live.httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(upstream)))
    client = phone[0]
    root = "/chat-sessions/" + client.post("/chat-sessions", json={}).json()["id"]
    for _ in range(2):
        assert client.get(root + "/voice-config").json() == {"provider": provider}
    assert calls == ["GET"]
    endpoint = "/voice" if provider == "openai" else "/voice-token"
    body = {"sdp": "fixture offer"} if provider == "openai" else {}
    assert client.post(root + endpoint, json=body).is_success
    assert calls == ["GET", "POST"]


async def phone_prepare_broker(path, payload, **options):
    assert path == "/chat-sessions/phone-voice-config"
    assert payload == {"provider": "openai"}
    import httpx
    return httpx.Response(200, json={"provider": "openai"})


@pytest.mark.parametrize("phone", [phone_prepare_broker], indirect=True)
def test_phone_without_key_prepares_on_registered_hub(phone, monkeypatch):
    import voice_settings
    monkeypatch.setattr(voice_settings, "load", lambda: {"provider": "openai", "model": "", "voice": "noeul"})
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("INDIEBIZ_MAC_URL", "https://hub.test")
    monkeypatch.setenv("INDIEBIZ_MAC_PASSWORD", "fixture")
    seen = []
    import launcher_chat_voice as live
    config = live.connection_config
    def observe(background_tasks, **kwargs):
        result = config(background_tasks, **kwargs)
        seen.extend(t.func for t in background_tasks.tasks)
        return result
    monkeypatch.setattr(live, "connection_config", observe)
    client = phone[0]
    sid = client.post("/chat-sessions", json={}).json()["id"]
    assert client.get("/chat-sessions/" + sid + "/voice-config").is_success
    assert len(seen) == 1


@pytest.mark.parametrize("target", [{"target": "system_ai"},
                                     {"target": "agent", "project_id": "p", "agent_id": "a"}])
def test_phone_answers_pending_question_once(phone, tmp_path, target):
    import json
    client, seen, _, _ = phone
    sid = client.post('/chat-sessions', json=target).json()['id']
    root = '/chat-sessions/' + sid
    path = tmp_path / 'conversation_state' / sid / 'question_state.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    panel = dict(status='pending', questions=[{'question': '어느 쪽?'}], created_at='now')
    path.write_text(json.dumps(panel))
    assert client.get(root, params=target).json()['panels']['question'] == panel
    answer = dict(target, panel_action='answer', message='왼쪽', request_id='question-now',
                  question_created_at='now')
    assert client.post(root+'/messages', json=dict(answer, after_turn_id='old')).status_code == 409
    response = client.post(root+'/messages', json=answer)
    assert response.status_code == 202
    state = finished(client, sid, target)['panels']['question']
    assert state['status'] == 'answered' and state['answer'] == '왼쪽'
    assert client.post(root+'/messages', json=answer).json()['replayed']
    assert client.post(root+'/messages', json=dict(answer, message='오른쪽')).status_code == 409
    assert [message for message, _ in seen] == ['왼쪽']
