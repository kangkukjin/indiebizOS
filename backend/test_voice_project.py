"""음성대화 전용 '대화' 프로젝트 — 음성 연결마다 새 세션, 직전 말 4개만 이어받는다(2026-12-09)."""
import asyncio
import shutil
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import boot_paths  # noqa: F401
import chat_session_service as service
import conversation_db
import launcher_chat_voice
import system_docs
import voice_project
from project_manager import ProjectManager, agent_settings

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def pm(tmp_path, monkeypatch):
    shutil.copytree(ROOT / 'templates', tmp_path / 'templates')
    monkeypatch.setattr(system_docs, 'update_inventory_projects', lambda *_: None)
    monkeypatch.setattr(system_docs, 'log_change', lambda *_: None)
    monkeypatch.setattr(conversation_db, '_ckpt_schedule', None, raising=False)
    monkeypatch.setattr(conversation_db, '_ckpt_apply', None, raising=False)
    manager = ProjectManager(base_path=tmp_path)
    monkeypatch.setattr(service, 'project_manager', manager)
    return manager


def say(store, sid, *lines):
    """사용자·에이전트 말을 번갈아 세션에 적는다."""
    import conversation_sessions as sessions
    with sessions.connection(store.path) as conn:
        user, agent = (conn.execute("SELECT id FROM agents WHERE name=?", (name,)).fetchone()[0]
                       for name in ('user', voice_project.AGENT))
        for i, text in enumerate(lines):
            sender, receiver = (user, agent) if i % 2 == 0 else (agent, user)
            conn.execute("INSERT INTO messages(from_agent_id,to_agent_id,content,contact_type,session_id) "
                         "VALUES (?,?,?,'gui',?)", (sender, receiver, text, sid))
        sessions.touch(conn, sid, lines[-1])


def test_voice_project_is_made_once_with_its_own_agent(pm):
    assert voice_project.ensure(pm) == ('대화', 'agent_001')
    path = pm.get_project_path('대화')
    agents = agent_settings(path)['agents']
    assert [(a['id'], a['name'], a['allowed_nodes']) for a in agents] == [('agent_001', '대화', [])]
    assert (path / 'agent_대화_role.txt').read_text(encoding='utf-8').startswith('당신은 사용자와 음성으로')
    # 사용자가 고친 것은 다시 덮어쓰지 않는다
    (path / 'agent_대화_role.txt').write_text('내가 고친 역할', encoding='utf-8')
    assert voice_project.ensure(pm) == ('대화', 'agent_001')
    assert (path / 'agent_대화_role.txt').read_text(encoding='utf-8') == '내가 고친 역할'
    assert [p['id'] for p in pm.list_projects()].count('대화') == 1


def test_each_voice_connection_gets_a_new_session_and_carries_only_the_last_four_lines(pm):
    first = voice_project.open_session(pm)
    assert first['target'] == 'agent' and first['project_id'] == '대화'
    # 아무 말 없이 끝난 빈 세션은 다시 쓴다(열기만 해서는 쌓이지 않는다)
    assert voice_project.open_session(pm)['session']['id'] == first['session']['id']
    store, _ = service.store_for('agent', '대화', first['agent_id'])
    old = first['session']['id']
    say(store, old, '하나', '둘', '셋', '넷', '다섯', '여섯')
    store.list()  # 목록을 읽으면 옛 기록용 빈 세션이 생길 수 있다 — 직전 세션으로 잡지 않는다
    store.create('빈 세션')
    second = voice_project.open_session(pm)['session']['id']
    assert second != old
    recent = asyncio.run(launcher_chat_voice.recent_messages(store, second))
    assert [m['text'] for m in recent] == ['셋', '넷', '다섯', '여섯']
    assert [m['role'] for m in recent] == ['user', 'assistant', 'user', 'assistant']
    say(store, second, '일곱', '여덟')
    recent = asyncio.run(launcher_chat_voice.recent_messages(store, second))
    assert [m['text'] for m in recent] == ['다섯', '여섯', '일곱', '여덟']


def test_other_conversations_never_borrow_a_previous_session(pm, tmp_path):
    project = pm.create_project('연구')
    store, config = service.store_for('agent', '연구', 'agent_001')
    old = store.create()['id']
    import conversation_sessions as sessions
    with sessions.connection(store.path) as conn:
        user, agent = (conn.execute("SELECT id FROM agents WHERE name=?", (n,)).fetchone()[0]
                       for n in ('user', config['name']))
        conn.execute("INSERT INTO messages(from_agent_id,to_agent_id,content,contact_type,session_id) "
                     "VALUES (?,?,'예전 이야기','gui',?)", (user, agent, old))
        sessions.touch(conn, old, '예전 이야기')
    fresh = store.create()['id']
    assert asyncio.run(launcher_chat_voice.recent_messages(store, fresh)) == []
    assert project['id'] == '연구'


def test_hub_route_opens_the_voice_project(pm):
    import api_voice_chat
    app = FastAPI()
    app.include_router(api_voice_chat.router)
    with TestClient(app) as client:
        room = client.post('/chat-sessions/voice-start', json={'target': 'system_ai'}).json()
    assert room['project_id'] == '대화' and room['agent_id'] == 'agent_001'
    assert room['session']['id'] and room['session']['title'] == '새 세션'


def test_unregistered_folder_named_like_the_project_is_not_taken_over(pm):
    pm.get_project_path('대화').mkdir()
    with pytest.raises(ValueError, match='등록되어 있지 않습니다'):
        voice_project.ensure(pm)


def test_phone_route_opens_the_phones_own_voice_project(pm, monkeypatch, tmp_path):
    import importlib.util
    import system_ai_memory as memory
    monkeypatch.setattr(memory, 'MEMORY_DB_PATH', tmp_path / 'system.db')
    phone_dir = ROOT / 'phone-companion/app/src/main/python'
    monkeypatch.syspath_prepend(str(phone_dir))
    spec = importlib.util.spec_from_file_location('phone_chat_sessions_voice', phone_dir / 'phone_chat_sessions.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(service, 'project_manager', None)
    app = FastAPI()
    app.include_router(module.create_router(lambda: pm, lambda *a: {}, lambda *a: {}))
    with TestClient(app) as client:
        room = client.post('/chat-sessions/voice-start', json={}).json()
        listed = client.get('/chat-sessions', params={'target': 'agent', 'project_id': '대화',
                                                       'agent_id': room['agent_id']}).json()
    assert room['project_id'] == '대화' and room['session']['id'] in [s['id'] for s in listed['sessions']]
