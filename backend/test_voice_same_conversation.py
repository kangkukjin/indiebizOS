"""음성대화는 보고 있던 대화 세션에서 그대로 이어진다(2026-12-23 사용자 결정).

시스템 AI 창과 프로젝트 창의 실제 세션 저장소에 넣어 본다. 외부 음성모델과 에이전트 실행만 대역이다."""
import shutil
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import boot_paths  # noqa: F401
import api_chat_sessions as chat_api
import api_voice_chat as voice
import chat_session_service as service
import conversation_db
import conversation_sessions as sessions
import launcher_chat_voice as live
import system_ai_memory as memory
import system_docs
from project_manager import ProjectManager

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(params=['system_ai', 'agent'])
def room(request, tmp_path, monkeypatch):
    shutil.copytree(ROOT / 'templates', tmp_path / 'templates')
    monkeypatch.setattr(system_docs, 'update_inventory_projects', lambda *_: None)
    monkeypatch.setattr(system_docs, 'log_change', lambda *_: None)
    monkeypatch.setattr(conversation_db, '_ckpt_schedule', None, raising=False)
    monkeypatch.setattr(conversation_db, '_ckpt_apply', None, raising=False)
    monkeypatch.setattr(memory, 'MEMORY_DB_PATH', tmp_path / 'system.db')
    manager = ProjectManager(base_path=tmp_path)
    monkeypatch.setattr(service, 'project_manager', manager)
    monkeypatch.setattr(service, '_running', {})
    target = {'target': 'system_ai'}
    if request.param == 'agent':
        manager.create_project('연구')
        target = {'target': 'agent', 'project_id': '연구', 'agent_id': 'agent_001'}
    else:
        memory.init_memory_db()
    store, config = service.store_for(*(target.get(k, '') for k in ('target', 'project_id', 'agent_id')))
    app = FastAPI()
    app.include_router(voice.router)
    app.include_router(chat_api.router)
    with TestClient(app) as client:
        yield target, store, config, client


def type_lines(store, config, sid, *lines):
    """글로 나눈 대화를 턴 없이 적는다 — 이어받을 작업이 없는 평범한 대화."""
    with sessions.connection(store.path) as conn:
        for i, text in enumerate(lines):
            if store.table == 'conversations':
                conn.execute("INSERT INTO conversations(role,content,session_id,timestamp) VALUES (?,?,?,'2026-12-23T06:00:00')",
                             (('user', 'assistant')[i % 2], text, sid))
                continue
            for name, kind in (('user', 'human'), (config['name'], 'ai_agent')):
                conn.execute("INSERT OR IGNORE INTO agents(name,type) VALUES (?,?)", (name, kind))
            user, agent = (conn.execute("SELECT id FROM agents WHERE name=?", (n,)).fetchone()[0]
                           for n in ('user', config['name']))
            sender, receiver = ((user, agent), (agent, user))[i % 2]
            conn.execute("INSERT INTO messages(from_agent_id,to_agent_id,content,contact_type,session_id) "
                         "VALUES (?,?,?,'gui',?)", (sender, receiver, text, sid))
        sessions.touch(conn, sid, lines[-1])


@pytest.fixture
def opened(monkeypatch):
    seen = []

    async def open_session(recent, *_, **__):
        seen.append(recent)
        return {'sdp': 'fixture'}
    monkeypatch.setattr(live, 'open_session', open_session)
    return seen


@pytest.mark.parametrize('path,extra', [('voice', {'sdp': 'v=0 fixture offer'}), ('voice-token', {})])
def test_voice_model_receives_what_was_typed_in_this_session(room, opened, path, extra):
    target, store, config, client = room
    sid = store.create()['id']
    type_lines(store, config, sid, '하나', '둘', '셋', '넷', '다섯', '여섯')
    reply = client.post(f'/chat-sessions/{sid}/{path}', json={**target, **extra, 'fresh': True})
    assert reply.status_code == 200, reply.text
    assert [(m['role'], m['text']) for m in opened[0]] == [
        ('user', '셋'), ('assistant', '넷'), ('user', '다섯'), ('assistant', '여섯')]


def test_new_conversation_starts_without_another_sessions_words(room, opened):
    target, store, config, client = room
    type_lines(store, config, store.create()['id'], '예전 질문', '예전 답')
    sid = store.create()['id']
    assert client.post(f'/chat-sessions/{sid}/voice', json={**target, 'sdp': 'v=0 fixture offer'}).status_code == 200
    assert opened == [[]]


def test_running_typed_task_is_told_to_the_voice_model(room, opened):
    target, store, config, client = room
    sid = store.create()['id']
    type_lines(store, config, sid, '하나', '둘', '셋', '넷')
    turn = store.begin(sid)
    reply = client.post(f'/chat-sessions/{sid}/voice', json={
        **target, 'sdp': 'v=0 fixture offer', 'fresh': True, 'source_turn': turn.turn_id, 'revision': 0})
    assert reply.status_code == 200, reply.text
    assert [m['text'] for m in opened[0]][:3] == ['둘', '셋', '넷']
    assert '실행 중' in opened[0][-1]['text']


def test_delegated_words_run_with_this_windows_agent_in_this_session(room, monkeypatch):
    import chat_runs
    import chat_streams
    target, store, config, client = room
    sid = store.create()['id']
    started = []
    monkeypatch.setattr(chat_runs.registry, 'start', lambda handler, run, data, *_: started.append((handler, data)))
    reply = client.post(f'/chat-sessions/{sid}/messages', json={
        **target, 'message': '아까 그 표 다시 보여 줘', 'request_id': 'voice-1', 'desktop_voice': True})
    assert reply.status_code == 202 and reply.json()['session_id'] == sid
    handler, data = started[0]
    assert data['session_id'] == sid and data['_session_binding'].session_id == sid
    if target['target'] == 'agent':
        assert handler is chat_streams.handle_chat_message_stream
        assert (data['project_id'], data['agent_name']) == ('연구', config['name'])
    else:
        assert handler is chat_streams.handle_system_ai_chat_stream
    state = client.get(f'/chat-sessions/{sid}/voice-state', params={**target, 'continuity': 'true'}).json()
    assert state['turn_id'] == reply.json()['turn_id'] and state['session_id'] == sid and state['voice_request']
