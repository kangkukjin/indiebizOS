"""Real edition 2 calls through the journal and authenticated answer routes."""
from pathlib import Path

import boot_paths  # noqa: F401
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from ibl_v2_entry import handle_request
import ibl_questions as Q
import ibl_continuations as C
import task_receipts as T

FIELDS = '[{key:"선택",type:"select",required:true,options:[{value:"a",label:"첫째"}]}]'
SOURCE = f'''$q = [self:ask_user]{{title:"고르기",fields:{FIELDS}}}
$a = [self:task]{{op:"wait",ref:$q.task_ref,suspend:true}}
return $a.result.선택'''
HEADERS = {'origin': 'http://localhost', 'sec-fetch-mode': 'cors'}


@pytest.fixture(autouse=True)
def isolate(monkeypatch, tmp_path):
    import ibl_run_journal
    monkeypatch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(tmp_path))
    monkeypatch.setattr(Q, '_notify', lambda title: None)
    monkeypatch.setattr('notify_dispatch.notify_user', lambda *a, **kw: True)
    assert ibl_run_journal.runs_root().parent == tmp_path


def run(tmp_path, code=SOURCE, **options):
    return handle_request({'edition': 2, 'code': code, **options}, str(tmp_path))


def test_resume(tmp_path):
    r = run(tmp_path)
    assert r.get('suspended'), (r.get('error'), r.get('diagnostic'))
    q, = Q.opened()
    assert q['run_id'] == r['resume']['run_id']
    assert r['waiting']['task_ref'] == q['task_ref']
    Q.answer(q['task_ref'], {'선택': 'a'}, channel='local')
    assert run(tmp_path, resume=r['resume']).get('value') == 'a'
    assert not Q.opened()


def test_check(tmp_path):
    result = run(tmp_path, check=True)
    assert any(w['code'] == 'HUMAN_INPUT' for w in result.get('warnings', [])), result
    assert not run(tmp_path, SOURCE.replace('.선택', '.없는칸'), check=True)['ok']
    assert not Q.opened()


def test_http(tmp_path):
    import api_ibl
    app = FastAPI()
    app.include_router(api_ibl.router)
    with TestClient(app, base_url='http://localhost') as client:
        request = {'edition': 2, 'code': SOURCE, 'project_path': str(tmp_path)}
        first = client.post('/ibl/execute', json=request).json()
        assert first.get('suspended'), first.get('error')
        q, = client.post('/ibl/questions', headers=HEADERS).json()['items']
        body = {'task_ref': q['task_ref'], 'values': {'선택': 'a'}}
        assert client.post('/ibl/answer', json=body).status_code == 403
        assert client.post('/ibl/answer', headers=HEADERS, json={**body, 'values': {'선택': 'x'}}).status_code == 422
        assert client.post('/ibl/answer', headers=HEADERS, json=body).is_success
        assert client.post('/ibl/answer', headers=HEADERS, json=body).status_code == 409
        got = client.post('/ibl/execute', json={**request, 'resume': first['resume']}).json()
        assert got.get('value') == 'a', got.get('error')


def test_idiom(tmp_path):
    import yaml
    source = yaml.safe_load((Path(__file__).parents[1] / 'data/idioms/ask_user.yaml').read_text())['code']
    code = source + f'$r = [fn:물어받기]{{title:"선택",fields:{FIELDS}}}\nreturn $r.선택'
    r = run(tmp_path, code)
    assert r.get('suspended'), r.get('error')
    Q.answer(Q.opened()[0]['task_ref'], {'선택': 'a'}, channel='local')
    C.sweep()
    assert C.task_status(r['task_ref'])['result'] == 'a'


def test_reuse_and_cancel(tmp_path):
    first = run(tmp_path)
    q, = Q.opened()
    assert run(tmp_path)['waiting']['task_ref'] == q['task_ref']
    Q.answer(q['task_ref'], {'선택': 'a'}, channel='local')
    changed = SOURCE.replace('return $a.result.선택', 'return $a.result.answered_by')
    assert run(tmp_path, changed, resume=first['resume'])['diagnostic']['code'] == 'RESUME_CHANGED'
    result = run(tmp_path, changed, reuse=first['resume'])
    assert result.get('value') == 'owner', result.get('error')
    pending = run(tmp_path, changed.replace('첫째', '수정'), reuse=first['resume'])
    assert T.cancel(pending['waiting']['task_ref'])['state'] == 'cancelled'
    assert not Q.opened()


def test_member_private_question(tmp_path, monkeypatch):
    import principal
    import threading
    import member_runtime
    import member_home
    monkeypatch.setattr(member_home, '_base', lambda: tmp_path)
    actor = principal.member('reader', 1, 'device')
    with principal.narrow(actor), member_runtime.turn_scope(tmp_path/'first', 'device', 't1', threading.Event(), {}) as state:
        state['local_task_id'] = 'conversation'
        state['program_project'] = str(Q.member_project('conversation'))
        first = handle_request({'edition': 2, 'code': SOURCE}, state['program_project'], actor.key())
        assert first.get('suspended'), (first.get('error'), first.get('diagnostic'))
        assert state['input_required'] == '고르기'
        q = Q.member_waiting('conversation')
        assert not Q.member_waiting('other')
        submitted = {'run_id': q['run_id'], 'task_ref': q['task_ref'], 'values': {'선택':'a'}}
        assert not Q.allowed_task({'ref': T.ref('process', 'other')}, state['program_project'])
    assert not Q.opened()
    with principal.narrow(principal.member('stranger', 1, 'device')):
        assert not Q.member_waiting('conversation')
    C.sweep()
    with principal.narrow(actor), member_runtime.turn_scope(tmp_path/'second', 'device', 't2', threading.Event(), {}) as state:
        state['local_task_id'] = 'conversation'
        state['program_project'] = str(Q.member_project('conversation'))
        assert Q.resume_member(submitted, [])['final'] == 'a'
        assert not Q.member_waiting('conversation')


def test_parallel(tmp_path):
    code = SOURCE.replace('suspend:true}', 'suspend:true} & [self:time]{}').replace('return $a.result.선택','return "done"')
    first = run(tmp_path, code)
    assert first.get('suspended'), first.get('error')
    q, = Q.opened()
    Q.answer(q['task_ref'], {'선택': 'a'}, channel='launcher')
    Q.register()
    C.sweep()
    assert C.task_status(first['task_ref'])['result'] == 'done'


def test_expiry_fallback(tmp_path, monkeypatch):
    import time
    code = SOURCE.replace('title:', 'within:"1s",title:').replace('suspend:true}', 'suspend:true} ?? {result:{선택:"fallback"}}')
    first = run(tmp_path, code)
    q, = Q.opened()
    now = time.time()
    monkeypatch.setattr(Q.time, 'time', lambda: now+2)
    assert T.status(q['task_ref'])['failure'] == 'expired'
    assert run(tmp_path, code, resume=first['resume']).get('value') == 'fallback'


def test_fresh_process_sweep(tmp_path):
    """Drop process-local registration, interpreter and request after an unattended wait."""
    import subprocess
    import sys
    first = run(tmp_path)
    ref = Q.opened()[0]['task_ref']
    script = """
import boot_paths, ibl_questions, ibl_run_control, ibl_continuations, notify_dispatch, json
ibl_run_control.register()
notice = []
notify_dispatch.notify_user = lambda *a, **kw: notice.append(a)
q, = ibl_questions.opened()
ibl_questions.answer(q['task_ref'], {'선택':'a'}, channel='launcher')
ibl_continuations.sweep()
assert notice == [('답변 후 실행 완료', 'a')], notice
"""
    subprocess.run([sys.executable, '-c', script], check=True, cwd=Path(__file__).parent, timeout=45)
    assert T.status(ref)['state'] == 'succeeded'
    assert C.task_status(first['task_ref'])['result'] == 'a'


def test_race_and_types(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import principal
    notes = []
    monkeypatch.setattr(Q, '_notify', notes.append)
    params = {'title': '여럿', 'fields': [
        {'key': '목록', 'type': 'select', 'multiple': True, 'required': True,
         'options': [{'label': 'A', 'value': 1}, {'label': 'B', 'value': 2}]},
        {'key': '선택', 'type': 'toggle', 'required': True}, {'key': '날짜', 'type': 'date'}]}
    with principal.narrow(principal.ANONYMOUS):
        assert not Q.ask(params, tmp_path)['success']
    with ThreadPoolExecutor(4) as pool:
        refs = list(pool.map(lambda _: Q.ask(params, tmp_path)['task_ref'], range(8)))
    ref = refs[0]
    assert all(r == ref for r in refs) and notes == ['여럿']
    assert not Q.allowed_task({'ref': ref}, tmp_path / 'other')
    for bad in ({'목록': [True]}, {'목록': [1, 1]}, {'목록': [1], '날짜': '2026-02-29'},
                {'목록': [1], '추가': True}):
        with pytest.raises(ValueError):
            Q.answer(ref, {'선택': False, **bad}, channel='local')
    assert T.wait(ref, 0)['timed_out']

    def submit(i):
        try:
            Q.answer(ref, {'선택': False, '목록': [i]}, channel='local')
            return True
        except FileExistsError:
            return False
    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(submit, (1, 2))) == 1
    result = T.wait(ref, 0)['result']
    assert result['날짜'] is None and result['선택'] is False and result['목록'] in ([1], [2])


def test_answer_is_not_approval(tmp_path, monkeypatch):
    import ibl_routing
    calls = []
    monkeypatch.setattr(ibl_routing, 'system_capability', lambda name: lambda params: calls.append(name))
    code = SOURCE.replace('return $a.result.선택', '[self:trash]{op:"empty"}')
    first = run(tmp_path, code)
    Q.answer(first['waiting']['task_ref'], {'선택': 'a'}, channel='local')
    resumed = run(tmp_path, code, resume=first['resume'])
    assert resumed['diagnostic']['code'] == 'APPROVAL_REQUIRED'
    assert not calls


def test_automatic_delivery_to_original_conversation(tmp_path, installed_functions):
    import conversation_sessions as sessions
    import sqlite3
    path = tmp_path / 'conversation.db'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE conversations(id INTEGER PRIMARY KEY, role TEXT, content TEXT, source TEXT)')
    store = sessions.SessionStore(path, 'conversations', 'system_ai')
    binding = store.begin(store.create()['id'])
    with sessions.scope(binding):
        first = run(tmp_path, f'return [fn:물어받기]{{title:"제목",fields:{FIELDS}}}')
    store.finish(binding)
    q, = Q.opened()
    assert q['session_id'] == binding.session_id
    Q.answer(q['task_ref'], {'선택': 'a'}, channel='launcher')
    C.sweep()
    C.sweep()
    with sqlite3.connect(path) as db:
        rows = db.execute('SELECT key,session_id,turn_id FROM conversation_late_results').fetchall()
    assert rows == [('continuation:' + first['resume']['run_id'], binding.session_id, binding.turn_id)]


def test_phone_question(tmp_path):
    import importlib.util
    path = Path(__file__).parents[1] / 'phone-companion/app/src/main/python/phone_execution_routes.py'
    spec = importlib.util.spec_from_file_location('phone_question_test', path)
    routes = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(routes)
    app = FastAPI()
    routes.install(app, lambda: str(tmp_path), lambda value: value)
    with TestClient(app, base_url='http://localhost', client=('127.0.0.1', 13456)) as client:
        request = {'edition': 2, 'code': SOURCE, 'surface': 'web'}
        first = client.post('/ibl/execute', json=request).json()
        assert first.get('suspended'), first.get('error')
        q, = client.post('/ibl/questions', headers=HEADERS).json()['items']
        body = {'task_ref': q['task_ref'], 'values': {'선택': 'a'}}
        with TestClient(app, base_url='http://localhost', client=('192.168.1.3', 13456)) as peer:
            assert peer.post('/ibl/answer', headers=HEADERS, json=body).status_code == 403
        assert client.post('/ibl/answer', headers=HEADERS, json=body).is_success
        got = client.post('/ibl/execute', json={**request, 'resume': first['resume']}).json()
        assert got.get('value') == 'a', got.get('error')


def test_scheduled_question(tmp_path, monkeypatch, installed_functions):
    from calendar_actions import CalendarActionsMixin
    import trigger_engine
    import notification_manager
    from types import SimpleNamespace

    host = CalendarActionsMixin()
    host._log = lambda message: None
    host._owner_run_path = lambda owner: str(tmp_path)
    history, notifications = [], []
    monkeypatch.setattr(trigger_engine, 'add_history', lambda **kw: history.append(kw))
    monkeypatch.setattr(notification_manager, 'get_notification_manager', lambda: SimpleNamespace(
        success=lambda **kw: notifications.append(kw), warning=lambda **kw: notifications.append(kw)))
    monkeypatch.setattr('notify_dispatch.notify_user', lambda *a, **kw: notifications.append(a))
    task = {'title': '고르기', 'action_params': {'edition': 2, 'trigger_id': 'test',
            'pipeline': f'$r = [fn:물어받기]{{title:"선택",fields:{FIELDS}}}\nreturn $r.선택'}}
    first = host._action_run_pipeline(task)
    assert first.get('suspended'), first.get('error')
    assert not notifications and 'failure_notice' not in task
    assert history[0]['result_summary'] == '답변 대기 중' and not history[0]['error']
    Q.answer(Q.opened()[0]['task_ref'], {'선택': 'a'}, channel='launcher')
    C.sweep()
    assert notifications == [('답변 후 실행 완료', 'a')]
    from thread_context import actor_context
    with actor_context(agent_id='system_ai'):
        status = C.task_status(first['task_ref'])
        assert status['result'] == 'a', status


def _change_language(monkeypatch, mark='changed'):
    """컴파일러·실행기 소스가 바뀐 것과 같은 효과 — 재개 신원과 영수증 재사용 열쇠가 함께 달라진다."""
    import ibl_v2_compile
    old = ibl_v2_compile._code_identity
    monkeypatch.setattr(ibl_v2_compile, '_code_identity', lambda: {**old(), 'core': mark})


def test_answer_survives_language_change(tmp_path, monkeypatch):
    """재개가 거절돼도 reuse 로 이어 달리면 답한 물음을 다시 묻지 않는다(영수증 열쇠가 아니라 물음의 내용으로 찾는다)."""
    first = run(tmp_path)
    q, = Q.opened()
    Q.answer(q['task_ref'], {'선택': 'a'}, channel='local')
    _change_language(monkeypatch)
    assert run(tmp_path, resume=first['resume'])['diagnostic']['code'] == 'RESUME_CHANGED'
    second = run(tmp_path, reuse=first['resume'])
    assert second.get('value') == 'a', second.get('error')
    assert not Q.opened()
    # 이어 달린 실행을 다시 이어 달려도 같은 답이다.
    _change_language(monkeypatch, 'changed again')
    third = run(tmp_path, reuse={'run_id': second['task_ref']['task_id']})
    assert third.get('value') == 'a', third.get('error')
    # reuse 없이 새로 돌리면 새 물음이다.
    assert run(tmp_path).get('suspended') and len(Q.opened()) == 1


def test_declined_question_is_asked_again_on_reuse(tmp_path, monkeypatch):
    first = run(tmp_path)
    q, = Q.opened()
    Q.answer(q['task_ref'], None, decline=True, channel='local')
    _change_language(monkeypatch)
    again = run(tmp_path, reuse=first['resume'])
    assert again.get('suspended'), again
    assert Q.opened()[0]['task_ref'] != q['task_ref']


def test_sweep_reruns_rejected_resume(tmp_path, monkeypatch):
    """답을 준 사람이 자리에 없는 자동 재개: 거절되면 쓴 것이 없을 때 reuse 로 한 번 다시 돈다."""
    notice = []
    monkeypatch.setattr('notify_dispatch.notify_user', lambda *a, **kw: notice.append(a))
    first = run(tmp_path)
    Q.answer(Q.opened()[0]['task_ref'], {'선택': 'a'}, channel='launcher')
    _change_language(monkeypatch)
    C.sweep()
    assert notice == [('답변 후 실행 완료', 'a')], notice
    assert not Q.opened()
    assert C.task_status(first['task_ref'])['state'] == 'failed'   # 원 실행의 거절은 기록에 남는다
    C.sweep()
    assert len(notice) == 1


def test_sweep_does_not_rerun_after_a_write(tmp_path, monkeypatch):
    notice = []
    monkeypatch.setattr('notify_dispatch.notify_user', lambda *a, **kw: notice.append(a))
    code = '[self:write]{path:"기록.txt",content:"한 번"}\n' + SOURCE
    first = run(tmp_path, code)
    assert first.get('suspended'), first.get('error')
    journals = sorted(p.name for p in Path(Q.journal_root(str(tmp_path))).glob('*.sqlite'))
    Q.answer(Q.opened()[0]['task_ref'], {'선택': 'a'}, channel='launcher')
    _change_language(monkeypatch)
    C.sweep()
    assert len(notice) == 1 and notice[0][0] == '답변 후 실행 실패', notice
    assert 'reuse:{run_id:"%s"}' % first['resume']['run_id'] in notice[0][1]
    assert sorted(p.name for p in Path(Q.journal_root(str(tmp_path))).glob('*.sqlite')) == journals
    # 사람이 직접 이어 돌리면 답은 그대로 읽힌다.
    assert run(tmp_path, code, reuse=first['resume']).get('value') == 'a'


def test_sweep_resumes_a_run_started_with_reuse(tmp_path, monkeypatch):
    """reuse 로 시작한 실행이 새 물음에서 다시 멈춰도 답이 오면 자동 재개된다(저장된 요청의 reuse 는 재개에 싣지 않는다)."""
    notice = []
    monkeypatch.setattr('notify_dispatch.notify_user', lambda *a, **kw: notice.append(a))
    first = run(tmp_path)
    Q.answer(Q.opened()[0]['task_ref'], {'선택': 'a'}, channel='launcher')
    assert run(tmp_path, resume=first['resume']).get('value') == 'a'
    second = run(tmp_path, SOURCE.replace('고르기', '다시 고르기'), reuse=first['resume'])
    assert second.get('suspended'), second.get('error')
    Q.answer(Q.opened()[0]['task_ref'], {'선택': 'a'}, channel='launcher')
    notice.clear()
    C.sweep()
    assert notice == [('답변 후 실행 완료', 'a')], notice
