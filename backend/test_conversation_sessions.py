"""영속 세션: 원문 이전, 맥락/요약/실행 분리, 재접속·중단·다른 소유자 거절."""
import asyncio
import json
import sqlite3
from types import SimpleNamespace

import pytest
import conversation_sessions as sessions
from conversation_db import ConversationDB


@pytest.fixture
def project(tmp_path, monkeypatch):
    import conversation_db
    monkeypatch.setattr(conversation_db, '_ckpt_schedule', None)
    monkeypatch.setattr(conversation_db, '_ckpt_apply', None)
    db = ConversationDB(str(tmp_path / 'conversations.db'))
    user = db.get_or_create_agent('user', 'human')
    agent = db.get_or_create_agent('assistant')
    store = sessions.SessionStore(db.db_path, 'messages', sessions.pair_owner(user, agent))
    return db, user, agent, store


def test_sessions_alternate_and_resume_without_context_leak(project):
    db, user, agent, store = project
    old_id = db.save_message(user, agent, 'legacy original')
    a, b = store.create('A')['id'], store.create('B')['id']
    for sid, text in [(a, 'A1'), (b, 'B1'), (a, 'A2')]:
        binding = store.begin(sid)
        with sessions.scope(binding):
            assert all('legacy' not in m['content'] for m in db.get_history_for_ai(agent, user))
            db.save_message(user, agent, text)
            db.save_message(agent, user, text + ' answer')
        store.finish(binding)
    assert [m['content'] for m in store.history(a)['messages']] == ['A1','A1 answer','A2','A2 answer']
    assert [m['content'] for m in store.history(b)['messages']] == ['B1','B1 answer']
    assert db.get_history_for_ai(agent,user)[0]['content'].endswith('legacy original')
    with db.get_connection() as conn:
        assert conn.execute('SELECT content FROM messages WHERE id=?',(old_id,)).fetchone()[0] == 'legacy original'
    reopened = sessions.SessionStore(db.db_path, 'messages', store.owner)
    assert reopened.history(a) == store.history(a)


def test_title_uses_first_request_and_keeps_renames(project):
    db, user, agent, store = project
    sid = store.create()['id']
    with sessions.scope(sessions.Binding(store.path, sid, store.owner)):
        db.save_message(user, agent, '  이번 주\n회의 자료를 정리해줘  ')
        db.save_message(agent, user, '알겠습니다')
        db.save_message(user, agent, '지난주 자료도 포함해줘')
    assert next(s for s in store.list() if s['id'] == sid)['title'] == '이번 주 회의 자료를 정리해줘'
    store.update(sid, title='주간 회의')
    with sessions.scope(sessions.Binding(store.path, sid, store.owner)):
        db.save_message(user, agent, '추가 요청')
    assert next(s for s in store.list() if s['id'] == sid)['title'] == '주간 회의'


def test_new_session_api_reuses_empty_session_across_repeated_requests(project, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import api_chat_sessions as api
    db, user, agent, store = project
    monkeypatch.setattr(api, 'get_store', lambda *args: (store, None))
    app = FastAPI()
    app.include_router(api.router)
    with TestClient(app) as client:
        first = client.post('/chat-sessions', json={}).json()
        assert client.post('/chat-sessions', json={}).json()['id'] == first['id']
        assert len(store.list()) == 2  # 기존 대화 + 빈 세션 하나
        with sessions.scope(sessions.Binding(store.path, first['id'], store.owner)):
            db.save_message(user, agent, '첫 요청')
        second = client.post('/chat-sessions', json={}).json()
        assert second['id'] != first['id']


@pytest.mark.parametrize('occupied', ['message', 'running', 'failed', 'linked', 'named'])
def test_empty_reuse_preserves_sessions_with_work_or_a_name(project, occupied):
    db, user, agent, store = project
    sid = store.create()['id']
    binding = sessions.Binding(store.path, sid, store.owner)
    if occupied == 'message':
        with sessions.scope(binding):
            db.save_message(agent, user, '예약 실행 결과')
    elif occupied in ('running', 'failed'):
        binding = store.begin(sid)
        if occupied == 'failed':
            store.finish(binding, 'failed')
    elif occupied == 'linked':
        with sessions.scope(binding):
            sessions.bind_task('pending-request')
    else:
        store.update(sid, title='회의 준비')
    assert store.create(reuse_empty=True)['id'] != sid


def test_empty_reuse_is_atomic_and_scoped_to_owner(project):
    from concurrent.futures import ThreadPoolExecutor
    db, user, _, store = project
    other = sessions.SessionStore(db.db_path, 'messages', sessions.pair_owner(user, db.get_or_create_agent('other')))
    other_id = other.create(reuse_empty=True)['id']
    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(lambda _: store.create(reuse_empty=True)['id'], range(16)))
    assert len(set(ids)) == 1 and ids[0] != other_id
    assert len(store.list()) == 2


def test_one_turn_per_session_and_cross_session_cancellation(project):
    _, _, _, store = project
    a, b = store.create()['id'], store.create()['id']
    ba, bb = store.begin(a), store.begin(b)
    with pytest.raises(ValueError, match='이미 실행'):
        store.begin(a)
    import chat_session_service as service
    from threading import Event
    ra = SimpleNamespace(cancelled=Event()); rb = SimpleNamespace(cancelled=Event())
    service.attach(ra,ba); service.attach(rb,bb)
    try:
        assert service.cancel(store,a)
        assert ra.cancelled.is_set() and not rb.cancelled.is_set()
    finally:
        service.detach(ra); service.detach(rb)
    store.finish(ba,'cancelled'); store.finish(bb)
    assert store.begin(a)


def test_owner_validation_and_pagination(project):
    db,user,agent,store = project
    sid = store.create()['id']
    other = sessions.SessionStore(db.db_path,'messages',sessions.pair_owner(user,db.get_or_create_agent('other')))
    with pytest.raises(ValueError): other.history(sid)
    with pytest.raises(ValueError): other.begin(sid)
    with sessions.scope(sessions.Binding(db.db_path,sid,store.owner)):
        for i in range(65): db.save_message(user,agent,str(i))
    latest = store.history(sid)
    assert latest['has_older'] and len(latest['messages']) == 50
    earlier = store.history(sid,int(latest['messages'][0]['id']))
    assert len(earlier['messages']) == 15 and not earlier['has_older']
    store.update(sid,title='renamed')
    assert store.begin(sid)


def test_old_archive_flag_does_not_hide_or_lock_saved_conversations(project):
    db, user, agent, store = project
    sid = store.create()['id']
    with sessions.scope(sessions.Binding(store.path, sid, store.owner)):
        db.save_message(user, agent, 'original question')
        db.save_message(agent, user, 'original answer')
    # 과거 DB를 그대로 열어도 원문·선택·재개를 보존한다. 복원 작업은 없다.
    with sessions.connection(store.path) as conn:
        conn.execute('ALTER TABLE conversation_sessions ADD COLUMN archived INTEGER NOT NULL DEFAULT 0')
        conn.execute('UPDATE conversation_sessions SET archived=1 WHERE id=?', (sid,))
    reopened = sessions.SessionStore(store.path, 'messages', store.owner)
    row = next(item for item in reopened.list() if item['id'] == sid)
    assert 'archived' not in row
    binding = reopened.begin(sid)
    with sessions.scope(binding):
        db.save_message(user, agent, 'continue here')
    reopened.finish(binding)
    assert [m['content'] for m in reopened.history(sid)['messages']] == [
        'original question', 'original answer', 'continue here']


def test_migrate_original_rows_idempotently(project):
    db,user,agent,store = project
    with db.get_connection() as conn:
        conn.execute('INSERT INTO messages(from_agent_id,to_agent_id,content) VALUES (?,?,?)',(user,agent,'original'))
        conn.commit()
    for _ in range(2): sessions.SessionStore(db.db_path,'messages',store.owner)
    with db.get_connection() as conn:
        rows = conn.execute('SELECT content,session_id FROM messages').fetchall()
        assert len(rows) == 1 and rows[0]['content'] == 'original' and rows[0]['session_id'].startswith('legacy-')
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute('INSERT INTO messages(content,session_id) VALUES (?,?)',('bad','unknown'))
        conn.rollback()


@pytest.mark.parametrize('table', ['messages', 'conversations'])
def test_migrate_legacy_turn_schema_preserves_rows_and_events(tmp_path, table):
    path = tmp_path / 'legacy.db'
    with sessions.connection(path) as conn:
        conn.execute(f'CREATE TABLE {table} (id INTEGER PRIMARY KEY, content TEXT)')
        conn.execute('''CREATE TABLE conversation_turns (
            id TEXT PRIMARY KEY, session_id TEXT NOT NULL, state TEXT NOT NULL,
            process TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT, error TEXT)''')
        original = ('old-turn', 'old-session', 'failed', 'old-process', 'start', 'end', 'old error')
        conn.execute('INSERT INTO conversation_turns VALUES (?,?,?,?,?,?,?)', original)
        sessions.ensure_schema(conn, table)
        conn.execute('INSERT INTO conversation_sessions(id,owner,title,created_at,updated_at) '
                     'VALUES (?,?,?,?,?)', ('old-session', 'owner', 'original', 'start', 'end'))
        conn.execute('INSERT INTO conversation_events(session_id,turn_id,created_at,payload) '
                     'VALUES (?,?,?,?)', ('old-session', 'old-turn', 'start', '{"type":"start"}'))
        sessions.ensure_schema(conn, table)
        row = conn.execute('SELECT * FROM conversation_turns').fetchone()
        assert tuple(row) == (*original, '', '')   # stream_content · progress (2026-10-26)
    with sessions.scope(sessions.Binding(str(path), 'old-session', 'owner', 'old-turn')):
        sessions.record_event({'type': 'stream_chunk', 'content': 'resumed draft'})
        with sessions.connection(path) as conn:
            sessions.ensure_schema(conn, table)
            assert conn.execute('SELECT stream_content FROM conversation_turns').fetchone()[0] == 'resumed draft'
        sessions.record_event({'type': 'response', 'content': 'final answer'})
    with sessions.connection(path) as conn:
        assert conn.execute('SELECT stream_content FROM conversation_turns').fetchone()[0] == ''
        events = [json.loads(r[0]) for r in conn.execute('SELECT payload FROM conversation_events ORDER BY id')]
        assert events == [{'type': 'start'}, {'type': 'response', 'content': 'final answer'}]


def test_system_ai_sessions_and_checkpoint_isolation(tmp_path, monkeypatch):
    import system_ai_memory as memory
    import history_checkpoint as hc
    monkeypatch.setattr(memory,'MEMORY_DB_PATH',tmp_path/'system.db')
    monkeypatch.setattr(memory,'_ckpt_schedule',None)
    monkeypatch.setattr(memory,'_ckpt_apply',hc._apply_system)
    memory.init_memory_db()
    store = sessions.SessionStore(memory.MEMORY_DB_PATH,'conversations','system_ai')
    a,b = store.create()['id'],store.create()['id']
    for sid in (a,b):
        with sessions.scope(sessions.Binding(store.path,sid,store.owner)):
            for i in range(12): memory.save_conversation('user',f'{sid}:{i}')
            def summary(prev, rows):
                assert all(sid in content for _,content in rows)
                return f'only {sid}'
            monkeypatch.setattr(hc,'_summarize',summary)
            assert hc._update(store.path,'session:'+sid,7,hc._fetch_system('system_ai',sid)) == 'updated'
            history = memory.get_history_for_ai()
            assert all((b if sid == a else a) not in row['content'] for row in history)
            assert f'only {sid}' in history[0]['content']
    assert memory.get_history_for_ai() == []
    with sessions.connection(store.path) as conn:
        assert conn.execute('SELECT COUNT(*) FROM history_checkpoint_versions').fetchone()[0] == 2


def test_events_survive_without_a_connected_window(project):
    _,_,_,store=project
    binding=store.begin(store.create()['id'])
    from websocket_manager import WebSocketManager
    manager=WebSocketManager()
    async def emit():
        with sessions.scope(binding):
            await manager.send_message('no-window',{'type':'stream_chunk','content':'working'})
            await manager.send_message('no-window',{'type':'tool_start','id':'call1','name':'read'})
            await manager.send_message('no-window',{'type':'tool_result','id':'call1','name':'read','result':'ok'})
    asyncio.run(emit())
    from chat_session_service import snapshot
    result=snapshot(store,binding.session_id)
    # 도구 호출 앞의 초안('working')은 interim_text 사건으로 남는다 — 최종 응답이 지우지 않는다(2026-10-26).
    assert [e['type'] for e in result['events']] == ['interim_text','tool_start','tool_result']
    assert result['events'][0]['content'] == 'working'
    assert result['turn']['stream_content'] == ''
    assert result['turn']['progress'] is None


def test_interim_display_stays_with_its_answer_across_turns_and_pages(project):
    from chat_session_service import snapshot
    db, user, agent, store = project
    sid = store.create()['id']
    for text in ('첫째', '둘째'):
        binding = store.begin(sid)
        with sessions.scope(binding):
            db.save_message(user, agent, text)
            sessions.record_event({'type': 'thinking', 'content': '비공개'})
            for piece in (text + ' 준비', text + ' 준비', '진행 중', '완료'):
                sessions.record_event({'type': 'stream_chunk', 'content': piece})
                sessions.record_event({'type': 'tool_start', 'name': 'read'})
            db.save_message(agent, user, text + ' 완료')
        store.finish(binding)
    rows = snapshot(store, sid)['messages']
    assert len(rows) == 4 and 'interim' not in rows[0]
    assert rows[1]['interim'] == ['첫째 준비', '진행 중']
    assert rows[3]['interim'] == ['둘째 준비', '진행 중']
    assert snapshot(store, sid, before=rows[2]['id'])['messages'] == rows[:2]
    with sessions.scope(sessions.Binding(store.path, sid, store.owner)):
        assert '준비' not in str(db.get_history_for_ai(agent, user))


def test_cli_keys_separate_sessions_and_return_to_original(project):
    from providers.cli_provider import CliSubprocessProvider
    provider=object.__new__(CliSubprocessProvider)
    provider.agent_id='agent';provider.agent_name='Agent'
    _,_,_,store=project
    keys=[]
    a,b=store.create()['id'],store.create()['id']
    for sid in (a,b,a):
        with sessions.scope(sessions.Binding(store.path,sid,store.owner)):
            keys.append(provider._get_session_key())
    assert keys[0] == keys[2] and keys[0] != keys[1]


def test_http_turn_runs_after_response_and_keeps_origin(project,monkeypatch):
    _,_,_,store=project
    import api_chat_sessions as api
    import chat_session_service as service
    import chat_streams
    from chat_runs import registry
    from websocket_manager import manager
    monkeypatch.setattr(api,'get_store',lambda *args:(store,{}))
    monkeypatch.setattr(service,'from_data',lambda data:store)
    gate=asyncio.Event()
    async def fake(client_id,data):
        await gate.wait()
        await manager.send_message(client_id,{'type':'response','content':'finished'})
    monkeypatch.setattr(chat_streams,'handle_system_ai_chat_stream',fake)
    sid=store.create()['id']
    async def run():
        reply=await api.send(sid,api.Message(message='go'))
        assert reply['session_id'] == sid
        await asyncio.sleep(0)
        assert store.list()[0]['running'] or any(s['running'] for s in store.list())
        with pytest.raises(Exception) as exc: await api.send(sid,api.Message(message='duplicate'))
        assert exc.value.status_code == 409
        gate.set()
        await asyncio.gather(*list(registry.background))
        assert service.snapshot(store,sid)['turn']['state'] == 'completed'
    asyncio.run(run())


def test_research_messages_are_not_migrated_into_general_sessions(project):
    db,user,agent,store=project
    mid=db.save_message(user,agent,'research source',contact_type='research')
    db.save_message(user,agent,'ordinary source')
    sessions.SessionStore(db.db_path,'messages',store.owner)
    with db.get_connection() as conn:
        row=conn.execute('SELECT content,contact_type,session_id FROM messages WHERE id=?',(mid,)).fetchone()
        assert tuple(row) == ('research source','research',None)
    assert all('research source' != m['content'] for s in store.list() for m in store.history(s['id'])['messages'])


@pytest.mark.parametrize('target',['system_ai','agent'])
@pytest.mark.parametrize('legacy_schema', [False, True])
def test_real_stream_adapter_preserves_session_history(tmp_path,monkeypatch,target,legacy_schema):
    import system_ai_memory as memory
    import system_ai_core as core
    import chat_session_service as service
    import chat_streams
    import api_chat_sessions as api
    from chat_runs import registry
    monkeypatch.setattr(memory,'MEMORY_DB_PATH',tmp_path/'system.db')
    monkeypatch.setattr(memory,'_ckpt_schedule',None)
    monkeypatch.setattr(memory,'_ckpt_apply',None)
    memory.init_memory_db()
    (tmp_path/'agents.yaml').write_text('agents:\n  - id: writer\n    name: Writer\n')
    pm=SimpleNamespace(get_project_path=lambda _id:tmp_path)
    monkeypatch.setattr(service,'project_manager',pm)
    monkeypatch.setattr(chat_streams,'project_manager',pm)
    histories=[]
    class Runner:
        ai=SimpleNamespace(get_last_tool_images=lambda:[])
        def cognitive_stream(self,message,history,**kwargs):
            histories.append((sessions.current().session_id,history))
            yield {'type':'stream_chunk','content':'draft'}
            yield {'type':'final','content':'answer '+message}
    monkeypatch.setattr(core,'_resolve_system_ai_config',lambda:{'provider':'ollama','api_key':''})
    monkeypatch.setattr(core,'get_system_ai_runner',lambda:Runner())
    monkeypatch.setattr(chat_streams,'_ensure_agent_runner',lambda *args:{'runner':Runner()})
    params={'target':target,'project_id':'p' if target=='agent' else '', 'agent_id':'writer' if target=='agent' else ''}
    store,_=service.store_for(**params)
    a,b=store.create('A')['id'],store.create('B')['id']
    if legacy_schema:
        with sessions.connection(store.path) as conn:
            conn.execute('ALTER TABLE conversation_turns DROP COLUMN stream_content')
    async def run():
        for sid,text in [(a,'A1'),(b,'B1'),(a,'A2')]:
            await api.send(sid,api.Message(**params,message=text))
            await asyncio.gather(*list(registry.background))
            result=service.snapshot(store,sid)
            assert result['turn']['state']=='completed',result
    asyncio.run(run())
    assert histories[0][1] == [] and histories[1][1] == []
    assert 'A1' in str(histories[2][1]) and 'B1' not in str(histories[2][1])
    assert [m['content'] for m in store.history(a)['messages']] == ['A1','answer A1','A2','answer A2']
    assert [m['content'] for m in store.history(b)['messages']] == ['B1','answer B1']


def test_session_panels_and_late_task_callbacks_keep_their_owner(project, monkeypatch):
    import sys
    from pathlib import Path
    from thread_context import set_current_task_id
    from chat_session_service import respond_panel
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'data/packages/installed/tools/system_essentials'))
    from essentials_state_paths import get_state_paths
    _, _, _, store = project
    a, b = store.create()['id'], store.create()['id']
    binding = sessions.Binding(store.path, a, store.owner, 'panel-turn')
    with sessions.scope(binding):
        sessions.bind_task('fixture-panel-task')
        paths = get_state_paths(str(Path(store.path).parent), 'agent')
        paths['question'].write_text(json.dumps({'status':'pending','questions':[{'question':'continue?'}]}))
    with sessions.scope(sessions.Binding(store.path, b, store.owner)):
        assert not get_state_paths(str(Path(store.path).parent), 'agent')['question'].exists()
    respond_panel(binding, 'answer', 'yes')
    assert json.loads(paths['question'].read_text())['status'] == 'answered'
    set_current_task_id('fixture-panel-task')
    try:
        assert sessions.current() == binding
        assert get_state_paths(str(Path(store.path).parent), 'agent') == paths
        with sessions.scope(None):
            default = get_state_paths(str(Path(store.path).parent), 'agent')
            assert default['question'].parent == Path(store.path).parent
            assert default['question'].name == 'agent_agent_question_state.json'
    finally:
        set_current_task_id(None)


def test_history_invalid_page_size_is_explicit(project):
    store = project[3]
    sid = store.create()['id']
    for limit in (0, 101):
        with pytest.raises(ValueError, match='1~100'):
            store.history(sid, limit=limit)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))


def test_late_project_report_preserves_owner_visibility_and_receipt(project, monkeypatch):
    import late_results
    from websocket_manager import manager
    db, user, agent, store = project
    target = store.begin(store.create()['id'])
    with sessions.scope(target):
        original = db.save_message(user, agent, '원래 요청')
    store.finish(target, 'failed', '시간 초과')
    destination = dict(db_path=store.path, owner=store.owner, session_id=target.session_id, turn_id=target.turn_id)
    pushed = []
    monkeypatch.setattr(manager, 'push_late', lambda owner, payload: pushed.append((owner, payload)))
    with sessions.connection(store.path) as conn:
        conn.execute('INSERT INTO conversation_hidden_messages VALUES (?,?)', (target.session_id, original))
    saved = late_results.deliver(destination, 'child:123', '늦은 결과', kind='delegation')
    assert saved['hidden'] and not pushed
    replay = late_results.deliver(destination, 'child:123', '늦은 결과', kind='delegation')
    assert replay['delivered_before'] and replay['message_id'] == saved['message_id']
    for key in ('child:123', 'another'):
        with pytest.raises(PermissionError):
            late_results.deliver({**destination, 'owner': 'system_ai'}, key, '오배달', kind='delegation')
    assert store.history(target.session_id)['messages'] == []
    store.finish(target, 'failed', '시간 초과')
    with sessions.connection(store.path) as conn:
        assert conn.execute('SELECT state FROM conversation_turns WHERE id=?', (target.turn_id,)).fetchone()[0] == 'completed'
        events = conn.execute('SELECT payload FROM conversation_events WHERE turn_id=?', (target.turn_id,)).fetchall()
    assert [json.loads(row[0])['message_id'] for row in events if json.loads(row[0]).get('late')] == [saved['message_id']]


@pytest.mark.parametrize('target', ['system_ai', 'agent'])
@pytest.mark.parametrize('fail', [False, True])
def test_silence_does_not_end_session_before_worker(tmp_path, monkeypatch, target, fail):
    import threading
    import chat_session_service as service
    import chat_streams
    import system_ai_core as core
    import system_ai_memory as memory
    from websocket_manager import WebSocketManager

    monkeypatch.setattr(memory, 'MEMORY_DB_PATH', tmp_path / 'system.db')
    monkeypatch.setattr(memory, '_ckpt_schedule', None)
    monkeypatch.setattr(memory, '_ckpt_apply', None)
    (tmp_path / 'agents.yaml').write_text('agents:\n  - id: writer\n    name: Writer\n')
    pm = SimpleNamespace(get_project_path=lambda _: tmp_path)
    monkeypatch.setattr(service, 'project_manager', pm)
    monkeypatch.setattr(chat_streams, 'project_manager', pm)
    monkeypatch.setattr(chat_streams, '_STREAM_SILENCE_SECONDS', .03)
    manager = WebSocketManager()
    monkeypatch.setattr(chat_streams, 'manager', manager)
    release = threading.Event()
    reason = 'Codex 무응답 마감 (idle_deadline)'

    class Runner:
        ai = SimpleNamespace(get_last_tool_images=lambda: [])

        def cognitive_stream(self, *args, **kwargs):
            assert release.wait(5)
            if fail:
                yield {'type': 'error', 'content': reason}
            else:
                yield {'type': 'final', 'content': '늦은 본문'}

    monkeypatch.setattr(core, '_resolve_system_ai_config', lambda: {'provider': 'ollama'})
    monkeypatch.setattr(core, 'get_system_ai_runner', Runner)
    monkeypatch.setattr(chat_streams, '_ensure_agent_runner', lambda *a: {'runner': Runner()})
    data = {'message': '질문'}
    handler = chat_streams.handle_system_ai_chat_stream
    if target == 'agent':
        data.update(project_id='p', agent_name='Writer')
        handler = chat_streams.handle_chat_message_stream
    store = service.from_data(data)
    sid = data['session_id'] = store.create()['id']
    sent = []
    send = manager.send_message

    async def capture(client, payload):
        sent.append(payload)
        result = await send(client, payload)  # disconnected, still persisted
        if payload['type'] == 'progress':
            assert service.snapshot(store, sid)['turn']['state'] == 'running'
            release.set()
        return result

    monkeypatch.setattr(manager, 'send_message', capture)
    asyncio.run(asyncio.wait_for(handler('test-delay', data), 8))
    snapshot = service.snapshot(store, sid)
    assert release.is_set()
    assert snapshot['turn']['state'] == ('failed' if fail else 'completed')
    assert snapshot['turn']['error'] == (reason if fail else None)
    assert [e['message'] for e in snapshot['events'] if e['type'] == 'error'] == ([reason] if fail else [])
    assert sum(e.get('content') == '늦은 본문' for e in sent) == (0 if fail else 1)


def test_worker_setup_exception_still_terminates_stream():
    import chat_streams

    def broken():
        raise RuntimeError('작업 초기화 실패')

    async def run():
        queue = asyncio.Queue()
        chat_streams._start_stream_worker('test-init', broken, queue, asyncio.get_running_loop())
        assert await queue.get() == {'type': 'error', 'content': '작업 초기화 실패'}
        assert await queue.get() is None

    asyncio.run(asyncio.wait_for(run(), 3))


def test_pending_question_from_previous_login_only_accepts_its_own_answer(project, monkeypatch):
    import api_chat_sessions as api
    import chat_session_service as service
    from chat_runs import registry
    store = project[3]
    sid = store.create()['id']
    path = sessions.state_directory(sessions.Binding(store.path, sid, store.owner)) / 'question_state.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    panel = dict(status='pending', questions=[{'question': '어느 쪽?'}], created_at='first')
    path.write_text(json.dumps(panel))
    monkeypatch.setattr(api, 'get_store', lambda *args: (store, {}))
    calls = []

    def start(handler, client, data, *args):
        calls.append(data['message'])
        store.finish(data['_session_binding'], 'completed')

    monkeypatch.setattr(registry, 'start', start)
    request = api.Message(message='왼쪽', panel_action='answer', request_id='question-first',
                          question_created_at='first')
    assert not api._start(sid, request).get('replayed')
    assert service.snapshot(store, sid)['panels']['question']['status'] == 'answered'
    panel['created_at'] = 'second'
    path.write_text(json.dumps(panel))
    assert api._start(sid, request)['replayed']
    for key in ['question-first', 'other-client']:
        with pytest.raises(api.HTTPException) as exc:
            api._start(sid, request.model_copy(update={'request_id': key, 'message': '다른 답'}))
        assert exc.value.status_code == 409
    assert service.snapshot(store, sid)['panels']['question'] == panel
    assert calls == ['왼쪽']
