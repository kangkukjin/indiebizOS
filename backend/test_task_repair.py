"""원래 업무→한정 구현 수리→원래 업무의 연결과 통제 기반 변경 거절."""
import boot_paths  # noqa: F401
import json
import sqlite3
import subprocess
import sys
import shlex
import time
import threading
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
import conversation_sessions as sessions
import component_continuation as parents
import execution_turn
import repair_continuation as journal
import task_repair as repair
import red_grant
import api_repair_continuation  # noqa: F401 — 임시 경로 lambda를 소비자 import에 남기지 않는다
import model_resolver  # noqa: F401 — 임시 몸 경로를 패치하기 전에 정본 설정 경로를 결속
from thread_context import actor_context
from providers.base import turn_token_scope, ProviderMetrics, read_turn_tokens
from test_repair_staging import _make_repo, _load_handler
from test_essentials_component_repair import invoke
from test_conscious_supervisor import supervisor, verdict, finish  # noqa: F401
from test_episode3388_repairs import isolated  # noqa: F401 — 실제 턴 진입점 시험의 격리


@pytest.fixture
def env(tmp_path, monkeypatch):
    repo = _make_repo(tmp_path / 'repo')
    path = repo / 'backend/services/document_parser.py'
    path.parent.mkdir()
    path.write_text('VALUE = 1\n')
    (repo / 'backend/test_parser_behavior.py').write_text(
        'def test_parser_value():\n    import runpy\n    assert runpy.run_path("backend/services/document_parser.py")["VALUE"] == 2\n')
    boot = repo / 'backend/boot_paths.py'
    boot.write_text(boot.read_text().replace('"base", "cognition"', '"base", "cognition", "services"'))
    subprocess.run(['git', 'config', 'user.name', 'Test'], cwd=repo, check=True)
    subprocess.run(['git', 'config', 'user.email', 'test@example.test'], cwd=repo, check=True)
    (repo / '.gitignore').write_text('.worktrees/\ndata/system_ai_state/\ndata/restart_control/\nconversations.db*\n')
    subprocess.run(['git', 'add', '.'], cwd=repo, check=True)
    subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.test',
                    'commit', '-qm', 'parser fixture'], cwd=repo, check=True)
    monkeypatch.setattr('runtime_utils.get_base_path', lambda: repo)
    monkeypatch.setattr('runtime_utils.get_code_root', lambda: repo)
    monkeypatch.setattr('runtime_utils.get_source_root', lambda: repo)
    monkeypatch.setattr(journal, 'state_root', lambda: repo / 'data/system_ai_state')
    monkeypatch.setattr('runtime_work.registry', lambda: NS(generation='original'))
    monkeypatch.setattr('principal.is_owner', lambda: True)
    db = repo / 'conversations.db'
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE conversations(id INTEGER PRIMARY KEY, role TEXT, content TEXT, source TEXT)')
    store = sessions.SessionStore(db, 'conversations', 'system_ai')
    bound = store.begin(store.create()['id'])
    runner = NS(config={'_is_system_ai': True})
    controller = NS(repair_granted=False, framing={'achievement_criteria': '결과 보고서 저장'},
                    store=NS(directory=repo / 'evidence'), apply_scheduled=None)
    monkeypatch.setattr('supervision_bus.current', lambda *a, **kw: controller)
    turn = execution_turn.Binding(runner, 'system_ai', 'original', context={}, conversation=bound,
                                 request='자료를 정리해서 보고서로 저장해줘', component_repair_allowed=True)
    handler = _load_handler(); handler._REPO_ROOT = repo
    token = execution_turn._current.set(turn)
    try:
        with actor_context(agent_id='system_ai', task_id='original', origin='user'), sessions.scope(bound), \
                turn_token_scope('system_ai', 'original', hard_token_limit=1000, deadline_s=600):
            ProviderMetrics().record_request(1, 100, 20)
            yield NS(repo=repo, path=path, handler=handler, turn=turn, controller=controller, store=store)
    finally:
        red_grant.revoke_grant()
        execution_turn._current.reset(token)


def propose(e):
    result = invoke(e.handler, e.repo, 'patch_op', {'op': 'propose', 'path': str(e.path),
                     'reason': '관측한 파서 구현 결함이 자료 처리를 막음', 'content': 'VALUE = 2\n'})
    assert result.get('pending_repair'), result
    parent = journal.read(e.turn.continuation_key)
    return parent, journal.read(parent['repair_child'])


def test_propose_preserves_parent_and_stages_without_grant(env):
    parent, child = propose(env)
    assert parent['goal'] == env.turn.request
    assert parent['framing']['achievement_criteria'] == '결과 보고서 저장'
    assert parent['budget']['input'] + parent['budget']['output'] == 120
    assert parent['status'] == 'waiting_repair' and repair.pending() == parent
    assert child['task_id'] != child['resume_task_id']
    assert child['task_scope']['paths'] == ['backend/services/document_parser.py']
    assert child['framing']['_repair_policy'] == 2
    assert red_grant.active_grant(task_id='original') is None
    assert env.path.read_text() == 'VALUE = 1\n'
    candidate = env.repo / child['worktree'] / 'backend/services/document_parser.py'
    assert candidate.read_text() == 'VALUE = 2\n'
    parents.finish(env.turn, '수리 대기')
    assert journal.read(parent['task_id'])['status'] == 'waiting_repair'


def test_repair_allocation_is_cumulative_and_keeps_parent_limits():
    parent = {'budget': {'input': 100, 'output': 20, 'deadline_at': 150, 'hard_token_limit': 1000}}
    budget = repair.allocate_budget(parent, {'seconds': 90, 'tokens': 500000})
    # 접수만으로는 시계가 돌지 않는다. 수리 실행이 열릴 때 켠다.
    assert 'started_at' not in budget and not repair.budget_reason(parent, now=10 ** 10)
    repair.start_budget(parent, now=100)
    assert budget['deadline_at'] == 137.5  # 남은 50초 중 마무리 25% 보존
    assert budget['token_ceiling'] == 780
    assert repair.start_budget(parent, now=110) == budget and budget['started_at'] == 100  # 같은 몫 안의 재개
    assert repair.allocate_budget(parent, {'seconds': 9999}) == budget
    parent['budget']['input'] += 100
    repair.finish_budget(parent, now=110)
    assert budget['spent_seconds'] == 10 and budget['spent_tokens'] == 100
    repair.start_budget(parent, now=120)
    assert budget['seconds'] == 90 and budget['deadline_at'] == 140
    assert parent['budget']['deadline_at'] == 150
    assert parent['budget']['hard_token_limit'] == 1000


def test_no_repair_allocation_asks_owner_without_staging(env, monkeypatch):
    env.turn.repair_limits = {'seconds': 0}
    result = invoke(env.handler, env.repo, 'patch_op', {'path': str(env.path), 'reason': '파서 오류'})
    assert not result['success'] and not result['pending_repair']
    parent = journal.read(env.turn.continuation_key)
    assert parent['status'] == 'blocked' and not parent.get('repair_child')
    assert repair.pending_response() == result['reason'] and '계속할까요?' in result['reason']
    assert env.controller.apply_scheduled == {'awaiting_user': True} and env.path.read_text() == 'VALUE = 1\n'


def test_repair_clock_and_tokens_start_when_the_repair_run_opens(env):
    """접수한 턴이 닫히는 동안의 시간과 그 턴의 늦은 토큰 정산은 부모의 것이다(2026-11-20 00:23 실사건)."""
    import api_task_repair
    env.turn.repair_limits = {'tokens': 150, 'seconds': 90}
    parent, child = propose(env)
    assert 'started_at' not in parent['repair_budget']
    time.sleep(.3)                                   # 부모 턴 마무리(실사건에서는 19초)
    ProviderMetrics().record_request(1, 300, 10)     # 부모 호출이 끝나며 한꺼번에 보고되는 사용량
    parents.finish(env.turn, repair.NOTICE)
    waiting = journal.read(parent['task_id'])
    assert 'started_at' not in waiting['repair_budget'] and not repair.budget_reason(waiting)
    env.store.finish(env.turn.conversation)
    opened = time.time()
    with journal.resuming(child):
        api_task_repair.execute(child, lambda row: {})
    saved = journal.read(parent['task_id'])
    budget = saved['repair_budget']
    assert saved['budget']['input'] + saved['budget']['output'] == 430
    assert budget['token_start'] == 430 and budget['token_ceiling'] == 580
    assert budget['started_at'] >= opened and budget['deadline_at'] == budget['started_at'] + 90
    assert not repair.budget_reason(saved)


def test_child_token_stop_on_watchdog_thread_preserves_parent_usage_and_deadline(env):
    from providers.base import _turn_token_ledger
    parent, child = propose(env)
    repair.start_budget(parent)   # 수리 실행이 열린 상태
    journal.save(parent)
    original_budget = dict(parent['budget'])
    with journal.resuming(child), actor_context(agent_id='system_ai', task_id=child['resume_task_id'], origin='user'), \
            turn_token_scope('system_ai', child['resume_task_id'], hard_token_limit=2000):
        turn = execution_turn.Binding(env.turn.runner, 'system_ai', child['resume_task_id'],
                                     request=child['goal'], context={}, conversation=env.turn.conversation)
        repair.inherit_budget(turn)
        ProviderMetrics().record_request(1, 700, 0)
        results = []
        worker = threading.Thread(target=lambda: results.append(turn.cancel_check()))
        worker.start(); worker.join(timeout=2)
        assert results == [True]
        assert _turn_token_ledger.get()['hard_token_limit'] == 1000
        saved = journal.read(parent['task_id'])
        assert saved['budget']['input'] + saved['budget']['output'] == 820
        assert saved['budget']['deadline_at'] == pytest.approx(original_budget['deadline_at'], abs=.01)
        assert saved['repair_budget']['stop_reason']
        assert not journal.cancelled(saved, env.repo)


def test_expired_child_cannot_start_and_pending_publication_is_not_interrupted(env):
    import api_task_repair
    parent, child = propose(env)
    env.store.finish(env.turn.conversation)
    assert api_task_repair.ready(child, env.repo)   # 접수 뒤 얼마나 기다렸든, 아직 열지 않은 수리는 시작할 수 있다
    repair.start_budget(parent)                     # 한 번 열린 몫이 끝난 뒤의 다음 구간은 시작하지 못한다
    parent['repair_budget']['deadline_at'] = time.time() - 1
    journal.save(parent)
    with pytest.raises(TimeoutError, match='수리 몫'):
        api_task_repair.ready(child, env.repo)
    st = env.handler._staging_mod()
    session = st.read_session(str(env.repo), child['staging_task_id'])
    session['status'] = 'apply_scheduled'
    st._save_session(str(env.repo), session)
    assert api_task_repair.ready(child, env.repo)
    assert repair.advance_parent(parent, env.repo, lambda *a: (False, '아직 게시 중')) is None


def test_timeout_reaps_process_reports_once_in_original_turn_and_keeps_candidate(env, monkeypatch):
    import api_task_repair
    import api_component_continuation
    from script_process import run_process
    env.turn.repair_limits = {'seconds': .5}
    parent, child = propose(env)
    env.store.finish(env.turn.conversation)
    processes = []

    def execute(row):
        with actor_context(agent_id='system_ai', task_id=row['resume_task_id'], origin='user'), \
                turn_token_scope('system_ai', row['resume_task_id'], hard_token_limit=2000):
            turn = execution_turn.Binding(env.turn.runner, 'system_ai', row['resume_task_id'],
                                         request=row['goal'], context={}, conversation=sessions.current())
            repair.inherit_budget(turn)
            def check():
                if turn.cancel_check():
                    raise PermissionError('수리 몫 종료')
            with pytest.raises(PermissionError) as error:
                run_process([sys.executable, '-c', 'import time; time.sleep(30)'], b'', cwd=str(env.repo),
                            env=None, timeout=30, check=check, started=processes.append, terminate_descendants=True)
            assert error.value.process_result.get('cleanup')
        journal.save({**row, 'status': 'blocked', 'reason': '수리 몫 종료'}, env.repo)
        return {'response': '후보 보존'}

    with journal.resuming(child):
        api_task_repair.execute(child, execute)
    assert len(processes) == 1
    from common.platform_utils import pid_alive
    assert not pid_alive(processes[0])
    candidate = env.repo / child['worktree'] / 'backend/services/document_parser.py'
    assert candidate.read_text() == 'VALUE = 2\n' and env.path.read_text() == 'VALUE = 1\n'
    monkeypatch.setattr('repair_policy.completion', lambda *a: (False, '후보만 있고 반영하지 않음'))
    def unexpected_execution(row):
        pytest.fail('예산 소진 뒤 사용자가 요청하기 전에 실행했습니다')

    api_component_continuation.consume(journal.read(parent['task_id']), env.repo, 'same', unexpected_execution)
    paused = journal.read(parent['task_id'])
    assert paused['status'] == 'blocked' and paused['awaiting_user']
    assert '시간 한도' in paused['response'] and '계속할까요?' in paused['response']
    assert str(candidate.parent.parent.parent) in paused['response']

    def deliver(row, text, bound):
        binding = sessions.current()
        assert bound == binding == env.turn.conversation
        with sessions.connection(binding.db_path) as conn:
            conn.execute("INSERT INTO conversations(role,content,session_id,request_turn_id) VALUES ('assistant',?,?,?)",
                         (text, binding.session_id, binding.turn_id))
        raise OSError('메시지를 쓴 직후 전달 중단')

    monkeypatch.setattr(api_repair_continuation, '_save_notice', deliver)
    with sessions.scope(None):
        for _ in range(3):
            api_repair_continuation.process_pending(env.repo, 'same', unexpected_execution)
    assert not journal.read(parent['task_id']).get('delivery_pending')
    with sessions.connection(env.store.path) as conn:
        assert conn.execute('SELECT count(*) FROM conversations WHERE content=?', (paused['response'],)).fetchone()[0] == 1
        assert conn.execute('SELECT count(*) FROM conversation_turns').fetchone()[0] == 2


# ── 예산이 끝나 멈춘 업무: 성공한 수리의 복귀와 사용자의 답으로 잇기 (2026-11-20) ──

def _open_repair_run(e, parent, child):
    """접수한 턴이 닫히고 수리 실행이 한 번 열린 상태(수리 몫의 시계가 돈다)."""
    import api_task_repair
    parents.finish(e.turn, repair.NOTICE)
    e.store.finish(e.turn.conversation)
    with journal.resuming(child):
        api_task_repair.execute(child, lambda row: {})
    running = journal.read(parent['task_id'])
    running['repair_budget']['deadline_at'] = time.time() - 1   # 그 사이 시간 몫이 끝났다
    return journal.save(running)


def _question_shown(e, row):
    """멈춘 업무의 질문이 원래 대화에 전달된 상태."""
    origin = row['conversation']
    with sessions.connection(e.store.path) as conn:
        conn.execute("INSERT INTO conversations(role,content,session_id,request_turn_id) VALUES ('assistant',?,?,?)",
                     (row['response'], origin['session_id'], origin['turn_id']))


def _paused_after_run(e, monkeypatch):
    """수리 실행이 돌다 시간 몫이 끝나, 원래 대화에서 사용자의 답을 기다리는 상태."""
    import api_component_continuation
    e.turn.repair_limits = {'seconds': 90}
    parent, child = propose(e)
    _open_repair_run(e, parent, child)
    journal.save({**journal.read(child['task_id']), 'status': 'blocked', 'reason': repair.TIME_LIMIT,
                  'response': '절반까지 고침'}, e.repo)
    monkeypatch.setattr('repair_policy.completion', lambda *a: (False, '정본 반영 전'))
    api_component_continuation.consume(journal.read(parent['task_id']), e.repo, 'same',
                                       lambda row: pytest.fail('답을 받기 전에 원래 업무를 실행했습니다'))
    paused = journal.read(parent['task_id'])
    assert paused['awaiting_user'] and paused['status'] == 'blocked' and '계속할까요?' in paused['response']
    _question_shown(e, paused)
    return paused, journal.read(child['task_id'])


def test_successful_repair_returns_to_the_task_even_after_its_time_limit(env, monkeypatch):
    """묻는 것은 끝나지 않은 수리를 계속할지다. 반영·검사·커밋까지 끝난 수리 뒤에는 원래 업무를 잇는다."""
    import api_component_continuation
    parent, child = propose(env)
    _open_repair_run(env, parent, child)            # 게시·재기동을 기다리는 사이 시간 한도가 지났다
    journal.save({**journal.read(child['task_id']), 'status': 'completed', 'response': '적용 완료'}, env.repo)
    monkeypatch.setattr('repair_policy.completion', lambda *a: (True, '정본 반영·검사·커밋 확인'))
    called = []

    def resume(row):
        assert row['repair_result']['success'] and not row['repair_result']['failure']
        called.append(row['task_id'])
        return {'response': '원래 업무 완료'}

    api_component_continuation.consume(journal.read(parent['task_id']), env.repo, 'same', resume)
    done = journal.read(parent['task_id'])
    assert called == [parent['task_id']] and done['status'] == 'completed' and not done.get('awaiting_user')
    assert done['repair_budget']['spent_seconds'] > 0   # 넘겨 쓴 시간도 사용량으로 남는다


def test_default_share_holds_one_ordinary_repair():
    """소유자가 따로 정하지 않았을 때의 몫. 계기 사건의 82초·약 70만 토큰짜리 턴 하나보다 작으면 안 된다."""
    parent = {'budget': {'input': 0, 'output': 0}}
    repair.allocate_budget(parent)
    seconds, tokens = repair.available(parent)
    assert seconds >= 449 and tokens >= 3_570_000   # 기록된 수리의 최장 구간, 사건에서 대신 만든 산출물의 사용량


def test_each_yes_opens_one_more_share_of_the_same_size():
    parent = {'budget': {'input': 1000, 'output': 0}}
    budget = repair.allocate_budget(parent, {'seconds': 90, 'tokens': 500000})
    budget.update(spent_seconds=120, spent_tokens=600000)   # 게시 중에는 끊지 않으므로 몫을 넘길 수 있다
    assert repair.available(parent) == (0, 0)
    budget['approvals'] = 1
    assert repair.available(parent) == (60, 400000)
    budget['approvals'] = 2
    assert repair.available(parent) == (150, 900000)
    assert budget['seconds'] == 90 and budget['tokens'] == 500000   # 소유자가 정한 한도 자체는 바뀌지 않는다


def test_yes_from_the_user_continues_the_same_copy_with_a_new_share(env, monkeypatch):
    import api_task_repair
    import api_component_continuation
    paused, child = _paused_after_run(env, monkeypatch)
    spent = paused['repair_budget']['spent_seconds']
    bound = env.store.begin(paused['conversation']['session_id'])   # 사용자의 다음 말
    assert repair.paused_for(bound, 'system_ai')['task_id'] == paused['task_id']
    assert repair.paused_for(bound, 'another_agent') is None
    assert repair.resume_paused(journal.read(paused['task_id']), bound) == 'child'
    parent, again = journal.read(paused['task_id']), journal.read(child['task_id'])
    assert parent['status'] == 'waiting_repair' and parent['repair_child'] == child['task_id']
    assert not parent.get('awaiting_user') and parent['repair_budget']['approvals'] == 1
    assert again['status'] == 'waiting_execution' and again['phase'] == 'execution'
    assert again['worktree'] == child['worktree'] and again['staging_task_id'] == child['staging_task_id']
    assert again['resume_task_id'] != child['resume_task_id'] and '계속' in again['next_instruction']
    assert repair.paused_for(bound, 'system_ai') is None             # 질문은 닫혔다
    assert not api_task_repair.ready(again, env.repo)                # 답한 턴이 끝난 뒤에 연다
    env.store.finish(bound)
    opened = time.time()
    with journal.resuming(again):
        api_task_repair.execute(again, lambda row: {})
    budget = journal.read(paused['task_id'])['repair_budget']
    assert budget['started_at'] >= opened
    assert budget['deadline_at'] - budget['started_at'] == pytest.approx(180 - spent, abs=.01)
    candidate = env.repo / again['worktree'] / 'backend/services/document_parser.py'
    assert candidate.read_text() == 'VALUE = 2\n' and env.path.read_text() == 'VALUE = 1\n'
    # 이어진 수리가 끝나면 원래 업무로 돌아간다.
    journal.save({**journal.read(child['task_id']), 'status': 'completed'}, env.repo)
    monkeypatch.setattr('repair_policy.completion', lambda *a: (True, '정본 반영·검사·커밋 확인'))
    called = []
    api_component_continuation.consume(journal.read(paused['task_id']), env.repo, 'same',
                                       lambda row: called.append(row['task_id']) or {'response': '원래 업무 완료'})
    assert called == [paused['task_id']] and journal.read(paused['task_id'])['status'] == 'completed'


def test_continued_repair_and_the_original_task_run_through_the_existing_consumer(env, monkeypatch):
    """답한 턴은 원장만 연다. 그 뒤의 수리 실행과 원래 업무 재개는 기존 인계 소비자의 스캔이 한다."""
    import api_task_repair
    paused, child = _paused_after_run(env, monkeypatch)
    bound = env.store.begin(paused['conversation']['session_id'])
    assert repair.resume_paused(journal.read(paused['task_id']), bound) == 'child'
    ran = []

    def execute(row):   # api_repair_continuation._execute 와 같은 갈래
        if repair.scope(row):
            def run(row):
                assert journal.read(paused['task_id'])['repair_budget'].get('started_at')   # 시계는 실행과 함께 켜졌다
                assert row['worktree'] == child['worktree'] and '계속' in row['next_instruction']
                ran.append('repair')
                return {'response': '남은 수리 완료', 'evaluation': {'goal_status': 'ACHIEVED'}}
            return api_task_repair.execute(row, run)
        assert row['repair_result']['success']
        ran.append('task')
        return {'response': '원래 업무 완료'}

    monkeypatch.setattr(api_repair_continuation, '_settle', lambda row, status, response, base: None)
    monkeypatch.setattr(api_repair_continuation, '_close_root', lambda *a, **kw: None)
    with sessions.scope(None):
        api_repair_continuation.process_pending(env.repo, 'same', execute)
        assert ran == []                                  # 답한 턴이 아직 끝나지 않았다
        env.store.finish(bound)
        api_repair_continuation.process_pending(env.repo, 'same', execute)
        assert ran == ['repair'] and journal.read(child['task_id'])['status'] == 'completed'
        monkeypatch.setattr('repair_policy.completion', lambda *a: (True, '정본 반영·검사·커밋 확인'))
        api_repair_continuation.process_pending(env.repo, 'same', execute)
    assert ran == ['repair', 'task']
    done = journal.read(paused['task_id'])
    assert done['status'] == 'completed' and done['response'] == '원래 업무 완료'


def test_pause_is_answered_only_by_the_first_user_turn_after_the_question(env, monkeypatch):
    paused, _ = _paused_after_run(env, monkeypatch)
    session = paused['conversation']['session_id']
    with sessions.connection(env.store.path) as conn:    # 질문이 아직 대화에 전달되지 않았다
        conn.execute('DELETE FROM conversations WHERE content=?', (paused['response'],))
    first = env.store.begin(session)
    assert repair.paused_for(first, 'system_ai') is None
    env.store.finish(first)                              # 그 사이 다른 요청이 한 턴 있었다
    _question_shown(env, paused)
    second = env.store.begin(session)
    assert repair.paused_for(second, 'system_ai') is None
    assert journal.read(paused['task_id'])['awaiting_user']


def test_pause_older_than_a_day_is_not_answered(env, monkeypatch):
    import os
    paused, _ = _paused_after_run(env, monkeypatch)
    bound = env.store.begin(paused['conversation']['session_id'])
    assert repair.paused_for(bound, 'system_ai')
    old = time.time() - repair.ANSWER_WINDOW_S - 60
    os.utime(journal.directory() / (journal.key(paused['task_id']) + '.json'), (old, old))
    assert repair.paused_for(bound, 'system_ai') is None


def test_yes_without_an_open_copy_resumes_the_original_task(env):
    """사본을 열기 전에 멈춘 업무는 원래 업무를 재개해 실행자가 새 몫으로 다음 수단을 고른다."""
    import api_component_continuation
    env.turn.repair_limits = {'seconds': 0}
    result = invoke(env.handler, env.repo, 'patch_op', {'path': str(env.path), 'reason': '파서 오류'})
    assert not result['success'] and repair.pending_response() == result['reason']
    parents.finish(env.turn, result['reason'])
    env.store.finish(env.turn.conversation)
    paused = journal.read(env.turn.continuation_key)
    _question_shown(env, paused)
    bound = env.store.begin(paused['conversation']['session_id'])
    assert repair.resume_paused(repair.paused_for(bound, 'system_ai'), bound) == 'parent'
    parent = journal.read(paused['task_id'])
    assert parent['status'] == 'waiting' and parent['returning_from_repair'] and not parent.get('repair_child')
    assert parent['repair_budget']['approvals'] == 1 and not parent.get('awaiting_user')
    env.store.finish(bound)
    called = []

    def resume(row):
        assert '계속하라고' in row['repair_result']['user_decision'] and row['goal'] == env.turn.request
        called.append(row['task_id'])
        return {'response': '원래 업무 완료'}

    api_component_continuation.consume(journal.read(paused['task_id']), env.repo, 'same', resume)
    assert called == [paused['task_id']] and journal.read(paused['task_id'])['status'] == 'completed'


@pytest.mark.parametrize('verdict', ['CONTINUE', 'NEW', 'error'])
def test_reply_to_the_pause_is_judged_and_reopens_the_ledger_only_when_continuing(env, monkeypatch, verdict):
    import repair_resume
    paused, _ = _paused_after_run(env, monkeypatch)
    seen = []

    def judge(previous, message, **kw):
        seen.append((previous['message'], message, kw.get('strict')))
        if verdict == 'error':
            raise ValueError('판정 실패')
        return verdict

    monkeypatch.setattr(repair_resume, 'judge_resume', judge)
    bound = env.store.begin(paused['conversation']['session_id'])
    history = [{'role': 'assistant', 'content': paused['response']}]
    with sessions.scope(bound), actor_context(agent_id='system_ai', task_id='reply', origin='user'):
        assert repair_resume.answer_pause(env.turn.runner, '아무 말', []) is None   # 이력이 없으면 판정하지 않는다
        answer = repair_resume.answer_pause(env.turn.runner, '응, 계속해', history)
    row = journal.read(paused['task_id'])
    assert seen == [(env.turn.request, '응, 계속해', True)]
    if verdict == 'CONTINUE':
        assert answer == repair.RESUMED['child'] and row['status'] == 'waiting_repair'
    elif verdict == 'NEW':
        assert answer is None and row['status'] == 'blocked' and not row.get('awaiting_user')
        assert repair.paused_for(bound, 'system_ai') is None
    else:
        assert answer is None and row['awaiting_user']   # 판정하지 못하면 질문을 열어 둔다


def test_reply_to_a_pause_after_the_whole_limit_is_told_so(env, monkeypatch):
    import repair_resume
    paused, _ = _paused_after_run(env, monkeypatch)
    row = journal.read(paused['task_id'])
    row['budget']['deadline_at'] = time.time() - 1      # 답을 기다리는 사이 원래 업무의 전체 기한이 지났다
    journal.save(row)
    monkeypatch.setattr(repair_resume, 'judge_resume', lambda *a, **kw: 'CONTINUE')
    bound = env.store.begin(paused['conversation']['session_id'])
    with sessions.scope(bound), actor_context(agent_id='system_ai', task_id='reply', origin='user'):
        answer = repair_resume.answer_pause(env.turn.runner, '계속해', [{'role': 'assistant', 'content': paused['response']}])
    after = journal.read(paused['task_id'])
    assert answer == repair.WHOLE_LIMIT and after['status'] == 'blocked' and not after.get('awaiting_user')


def test_continuing_reply_closes_the_turn_without_running_the_executor(tmp_path, monkeypatch, isolated):
    """실제 턴 진입점: 답이면 원장만 다시 열고 이 턴은 통지로 닫는다. 수리는 인계 소비자가 잇는다."""
    from test_episode3388_repairs import Runner
    ran = []

    def stream(**kw):
        ran.append(kw)
        yield {'type': 'final', 'content': '실행됨'}

    asked = []
    monkeypatch.setattr('repair_resume.answer_pause',
                        lambda runner, message, history: asked.append(message) or repair.RESUMED['child'])
    events = list(Runner(tmp_path, stream).cognitive_stream('응, 계속해', [{'role': 'assistant', 'content': '계속할까요?'}]))
    assert asked == ['응, 계속해'] and not ran
    assert [e['content'] for e in events if e['type'] == 'final'] == [repair.RESUMED['child']]


@pytest.mark.parametrize('case', ['valid', 'missing_agent', 'unknown_task', 'nonuser', 'cancelled'])
def test_http_reentry_can_stage_repair_for_registered_user_execution(env, monkeypatch, case):
    """HTTP worker → real patch handler → durable parent/child; no model or live writes."""
    from concurrent.futures import ThreadPoolExecutor
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import api_ibl

    token = execution_turn.enter(env.turn.runner, component_repair=True, request=env.turn.request)
    turn = execution_turn.current()
    if case == 'cancelled':
        turn.cancel_check = lambda: True
    env.controller.run_tool = lambda name, payload, call: call()
    env.controller.cancelled = lambda: False
    env.controller.enabled = False
    payload = {'op': 'propose', 'path': str(env.path),
               'reason': '관측한 파서 결함', 'content': 'VALUE = 2\n'}

    def execute(*args, **kwargs):
        assert execution_turn.current() is (None if case in {'missing_agent', 'unknown_task'} else turn)
        return invoke(env.handler, env.repo, 'patch_op', payload)

    monkeypatch.setattr('system_tools._execute_ibl_unified', execute)
    app = FastAPI()
    app.include_router(api_ibl.router)

    def request():
        assert execution_turn.current() is None
        with TestClient(app) as client:
            response = client.post('/ibl/execute', json={
                'code': 'return 1', 'agent_id': None if case == 'missing_agent' else 'system_ai',
                'task_id': 'unknown' if case == 'unknown_task' else 'original',
                'project_path': str(env.repo), 'origin': 'scheduler' if case == 'nonuser' else 'user'})
        assert response.status_code == 200, response.text
        assert execution_turn.current() is None
        return response.json()

    try:
        with ThreadPoolExecutor(1) as pool:
            result = pool.submit(request).result()
        if case != 'valid':
            assert not result.get('success'), result
            assert not turn.continuation_key
            assert env.controller.apply_scheduled is None
            assert env.path.read_text() == 'VALUE = 1\n'
            return
        assert result.get('pending_repair'), result
        parent = journal.read(turn.continuation_key)
        child = journal.read(parent['repair_child'])
        assert parent['goal'] == turn.request
        assert parent['conversation']['turn_id'] == turn.conversation.turn_id
        assert parent['budget']['input'] + parent['budget']['output'] == 120
        assert parent['status'] == 'waiting_repair'
        assert child['task_scope']['paths'] == ['backend/services/document_parser.py']
        assert env.path.read_text() == 'VALUE = 1\n'
        assert (env.repo / child['worktree'] / 'backend/services/document_parser.py').read_text() == 'VALUE = 2\n'
        assert not env.controller.repair_granted
    finally:
        execution_turn.leave(token)


def test_ordinary_task_can_request_script_repair_without_core_grant(env):
    path = env.repo / 'data/scripts/reader.py'
    path.parent.mkdir(parents=True)
    path.write_text('VALUE = 1\n')
    subprocess.run(['git', 'add', 'data/scripts/reader.py'], cwd=env.repo, check=True)
    subprocess.run(['git', 'commit', '-qm', 'existing script'], cwd=env.repo, check=True)
    env.path = path
    parent, child = propose(env)
    assert child['task_scope']['paths'] == ['data/scripts/reader.py']
    assert parent['goal'] == env.turn.request
    assert path.read_text() == 'VALUE = 1\n'
    assert (env.repo / child['worktree'] / 'data/scripts/reader.py').read_text() == 'VALUE = 2\n'
    assert red_grant.active_grant(task_id='original') is None


def test_boundary_query_is_not_intercepted_by_a_component_session(env):
    env.turn.component_session = 'existing-component'
    result = invoke(env.handler, env.repo, 'patch_op',
                    {'op': 'status', 'path': 'backend/base/program_boundary.py'})
    assert result['success'] and result['items'][0]['kind'] == 'core'
    assert env.turn.component_session == 'existing-component'
    assert not env.turn.continuation_key


def test_invalid_candidate_reports_error_without_arming_parent(env):
    result = invoke(env.handler, env.repo, 'patch_op', {'op': 'propose', 'path': str(env.path),
                    'reason': '파서 결함', 'content': 'def broken(:'})
    assert not result['success'] and '구문' in result['error']
    assert not env.turn.continuation_key
    assert env.path.read_text() == 'VALUE = 1\n'


@pytest.mark.parametrize('path', ['backend/cognition/agent_pipeline.py', 'backend/datastore/red_grant.py',
    'data/common_prompts/consciousness_prompt.md', 'data/ibl_nodes_src/self.yaml',
    'backend/base/program_boundary.py', 'backend/base/repair_process.py',
    'backend/ibl/../ibl/ibl_v2_parser.py'])
def test_control_contract_is_not_an_automatic_repair_target(path):
    assert not repair.eligible(path)


@pytest.mark.parametrize('path', [
    'data/packages/installed/tools/web/tests/test_handler.py', 'backend/test_ibl_v2_parser.py',
    'data/packages/installed/tools/system_essentials/tool_fake.py',
    'backend/base/future_program.py', 'data/packages/installed/tools/web/handler.py',
    'data/packages/installed/tools/web/parsers/news.py', 'backend/services/document_scanner.py',
    'data/scripts/development_checks.py', 'data/ibl_nodes_src/sense.yaml',
])
def test_related_runtime_implementations_can_be_repaired(path):
    assert repair.eligible(path)


@pytest.mark.parametrize('path', [
    'backend/common/completion_contract.py', 'backend/datastore/restart_red.py'])
def test_runtime_ownership_does_not_include_authority_and_completion(path):
    assert not repair.eligible(path)


@pytest.mark.parametrize('path', [
    'backend/boot_paths.py', 'backend/base/component_registry.py',
    'backend/datastore/repair_root.py', 'backend/cognition/cognitive_consciousness.py',
    'backend/cognition/consciousness_agent.py', 'backend/cognition/prompt_builder.py',
    'backend/cognition/reframe.py', 'backend/cognition/framing_record.py'])
def test_host_implementation_can_be_repaired_through_restart(path):
    from program_boundary import describe
    assert repair.eligible(path)
    assert describe(path)['activation'] == 'generation-restart'


def test_diagnostic_request_keeps_original_bytes_and_allows_declared_sibling(env):
    sibling = env.repo / 'backend/services/document_scanner.py'
    sibling.write_text('VALUE = 1\n')
    paths = ['backend/services/document_parser.py', 'backend/services/document_scanner.py']
    result = invoke(env.handler, env.repo, 'patch_op', {
        'op': 'propose', 'path': str(env.path), 'paths': paths,
        'reason': '입력 처리가 실패하여 파서와 스캐너의 원인 진단 필요'})
    assert result.get('pending_repair'), result
    child = journal.read(result['key'])
    assert child['task_scope']['paths'] == paths
    assert '"diagnose_first": true' in child['goal']
    st = env.handler._staging_mod()
    session = st.read_session(str(env.repo), child['staging_task_id'])
    assert session['files'] == {}
    candidate = env.repo / child['worktree']
    for rel in paths:
        assert (candidate / rel).read_text() == 'VALUE = 1\n'
        (candidate / rel).write_text('VALUE = 2\n')
    st._candidate.collect(str(env.repo), session)
    assert {r['rel'] for r in session['files'].values()} == set(paths)
    assert env.path.read_text() == sibling.read_text() == 'VALUE = 1\n'


@pytest.mark.parametrize('paths', [[], 'backend/services/document_parser.py',
    ['backend/services/document_scanner.py'], ['backend/services/document_parser.py'] * 2,
    ['backend/services/document_parser.py', 'backend/base/program_boundary.py'],
    ['backend/services/document_parser.py', 'backend/common/completion_contract.py']])
def test_diagnostic_scope_cannot_mix_units_or_add_governance(env, paths):
    result = invoke(env.handler, env.repo, 'patch_op', {'path': str(env.path), 'paths': paths, 'reason': '실패'})
    assert not result['success'] and 'paths' in result['error']
    assert not env.turn.continuation_key


def test_child_budget_grant_and_candidate_cannot_change_parent_criteria(env, monkeypatch):
    parent, child = propose(env)
    with journal.resuming(child), actor_context(agent_id='system_ai', task_id=child['resume_task_id'], origin='user'), \
            turn_token_scope('system_ai', child['resume_task_id'], hard_token_limit=2000):
        turn = execution_turn.Binding(env.turn.runner, 'system_ai', child['resume_task_id'],
                                    request=child['goal'], context={}, conversation=env.turn.conversation)
        repair.inherit_budget(turn)
        assert read_turn_tokens() == 120
        env.controller.framing = {'achievement_criteria': '子 수리 기준'}
        ProviderMetrics().record_request(1, 30, 5)
        assert journal.read(parent['task_id'])['budget']['input'] == 130
        assert journal.read(parent['task_id'])['framing'] == parent['framing']
        grant = red_grant.issue_grant('system_ai', child['resume_task_id'])
        assert grant['task_scope'] == child['task_scope']
        with pytest.raises(PermissionError, match='다른 세션'):
            repair.check_delta({}, ['backend/services/document_parser.py'])
        switched = invoke(env.handler, env.repo, 'patch_op', {'op': 'apply', 'proposal_id': 'unscoped'})
        assert not switched['success'] and '다른 제안' in switched['error']
        denied = invoke(env.handler, env.repo, 'write_file',
                        {'path': 'backend/cognition/victim.py', 'content': 'CHANGED = True'})
        assert not denied['success'] and '범위 밖' in denied['error']
        st = env.handler._staging_mod()
        sess = st.read_session(str(env.repo), child['staging_task_id'])
        (env.repo / sess['worktree'] / 'backend/cognition/victim.py').write_text('CHANGED = True')
        with pytest.raises(PermissionError, match='범위 밖'):
            st._candidate.collect(str(env.repo), sess)


def test_pending_apply_preserves_scope_without_self_cycle_and_parent_returns(env, monkeypatch):
    import api_task_repair
    import api_component_continuation
    from conversation_handoff import Handoff
    from situation_evidence import attach
    from recovery_observation import configure, pending
    from supervision_store import TurnStore
    spill = env.repo / 'spill'
    monkeypatch.setattr('common.spill.spill_dir', lambda: spill)
    attach(env.turn, TurnStore(spill / 'supervision' / 'original'))
    configure(env.turn.situation)
    env.turn.situation.tool_started('parse', 'parse_document', {})
    env.turn.situation.tool_finished('parse', {'success': False, 'error': 'parser'}, error=True)
    incident = env.turn.situation.recovery.view()[0]['incident_ref']
    parent, child = propose(env)
    assert parent['recovery_checkpoint']['task'] == 'original'
    Handoff().finish(True, repair.NOTICE)
    env.store.finish(env.turn.conversation)

    def execute(row):
        bound = sessions.current()
        assert bound.session_id == env.turn.conversation.session_id
        task = row['resume_task_id']
        st = env.handler._staging_mod()
        sess = st.read_session(str(env.repo), task)
        sess['status'] = 'apply_scheduled'; st._save_session(str(env.repo), sess)
        (env.repo / 'data/system_ai_state/repair_sessions' / (task + '.apply.json')).write_text(
            json.dumps({'task_id': task, 'scheduled_at': 'now'}))
        c = NS(repair_granted=True, cancelled=lambda: False, task=task, runner=env.turn.runner,
               message=child['goal'], framing=child['framing'], delivery=NS(manifest=lambda: []),
               verifications=NS(records=[]), store=env.controller.store, owner='system_ai', episode_id=None,
               evaluation_enabled=False)
        pending = journal.defer(c, '적용 예약', env.repo)
        assert pending['task_scope'] == child['task_scope']
        assert pending['framing']['independent_review'] is False
        assert journal.read(child['task_id'])['child_task_id'] == task != child['task_id']
        journal.save({**pending, 'status': 'completed', 'response': '수리 완료'})
        return {'response': '수리 완료'}

    with journal.resuming(child):
        api_task_repair.execute(child, execute)
    monkeypatch.setattr('repair_policy.completion', lambda *a: (True, '활성·커밋 영수증'))
    called = []

    def resume(row):
        assert row['goal'] == parent['goal'] and row['repair_result']['success']
        assert row['framing'] == parent['framing']
        assert sessions.current().session_id == env.turn.conversation.session_id
        assert red_grant.active_grant(task_id=row['resume_task_id']) is None
        turn = execution_turn.Binding(env.turn.runner, 'system_ai', row['resume_task_id'],
                                     context={}, conversation=sessions.current(), request=row['goal'])
        with journal.resuming(row):
            parents.attach(turn)
        attach(turn, TurnStore(spill / 'supervision' / 'resumed'))
        configure(turn.situation)
        # Implementation repair has not yet completed the original report.
        assert [r['incident_ref'] for r in pending(turn.situation.recovery_view())] == [incident]
        (env.repo / 'report.txt').write_text('recovered report')
        called.append(row['goal'])
        return {'response': '보고서 저장 완료'}

    parent = journal.read(parent['task_id'])
    api_component_continuation.consume(parent, env.repo, 'after-apply', resume)
    assert called == [parent['goal']]
    assert journal.read(parent['task_id'])['attempt'] == 0
    assert journal.read(parent['task_id'])['status'] == 'completed'
    assert (env.repo / 'report.txt').read_text() == 'recovered report'


def test_child_waits_for_parent_segment_to_finish(env):
    import api_task_repair
    parent, child = propose(env)
    assert not api_task_repair.ready(child)
    with pytest.raises(RuntimeError, match='아직 끝나지'):
        api_task_repair.execute(child, lambda row: pytest.fail('부모와 동시 실행'))
    env.store.finish(env.turn.conversation)
    assert api_task_repair.ready(child)


def test_failed_child_returns_evidence_and_repeated_candidate_is_rejected(env):
    parent, child = propose(env)
    journal.save({**child, 'status': 'blocked', 'reason': '범위 밖 원인'})
    resumed = repair.advance_parent(parent, env.repo, lambda *a: (False, '반영되지 않음'))
    assert resumed['status'] == 'waiting'
    assert resumed['repair_result']['failure'] == '범위 밖 원인'
    result = invoke(env.handler, env.repo, 'patch_op', {'op': 'propose', 'path': str(env.path),
                    'reason': '반복', 'content': 'VALUE = 2\n'})
    assert not result['success'] and '같은 수정' in result['error']


@pytest.mark.parametrize('reason', ['cancel', 'conversation_cancel', 'new_request', 'budget'])
def test_child_is_stopped_when_parent_no_longer_authorizes_it(env, monkeypatch, reason):
    parent, child = propose(env)
    if reason == 'cancel':
        journal.cancel_pending('', 'system_ai', env.repo)
    elif reason == 'conversation_cancel':
        env.store.finish(env.turn.conversation, 'cancelled')
    elif reason == 'new_request':
        env.store.finish(env.turn.conversation)
        env.store.begin(env.turn.conversation.session_id)
    else:
        parent['budget']['hard_token_limit'] = 120
        journal.save(parent)
    with pytest.raises(PermissionError):
        repair.parent_of(child)


@pytest.mark.parametrize('stage', ['initial', 'adoption'])
def test_pipeline_yields_pending_instead_of_claiming_original_work_complete(env, monkeypatch, stage):
    from agent_pipeline import CognitivePipelineMixin
    from cognitive_consciousness import CognitiveConsciousnessMixin
    from test_execution_history import AI
    from thread_context import get_goal_eval_outcome

    class Runner(CognitivePipelineMixin, CognitiveConsciousnessMixin):
        pass

    if stage == 'initial':
        propose(env)
    else:
        def submit_repair(*args, **kwargs):
            with monkeypatch.context() as patch:
                patch.setattr('supervision_bus.current', lambda *a, **kw: env.controller)
                propose(env)
            yield from ()
            return '원래 업무까지 완료했습니다'
        monkeypatch.setattr('capability_guard.adopt_response', submit_repair)
    r = Runner(); r.config = {'_is_system_ai': True}
    r.ai = AI([[{'type': 'final', 'content': '원래 업무까지 완료했습니다'}]])
    r._associate = lambda *a, **kw: None
    r._decide_request_type = lambda *a, **kw: ('EXECUTE', None)
    r._load_role = lambda: 'role'
    r._build_system_ai_prompt_split = lambda *a, **kw: ('System structure + IBL + rules', '')
    r._after_response_async = lambda *a, **kw: None
    monkeypatch.setattr('supervision_bus.current', lambda *a, **kw: None)
    monkeypatch.setattr('unified_distill.capture_model', lambda *a: None)
    with r.turn_ai_scope():
        events = list(r._cognitive_stream_body(env.turn.request, []))
    assert [e['content'] for e in events if e['type'] == 'final'] == [repair.NOTICE], events
    assert get_goal_eval_outcome()['status'] == 'PENDING_REPAIR'
    assert len(r.ai.calls) == 1


def test_final_comparison_does_not_start_a_repair_request(supervisor, monkeypatch):
    rounds, requested = [], []

    def evaluate(controller, *args, **kwargs):
        rounds.append(1)
        return verdict(controller, 'REWORK', instruction='도구 결함 확인')

    def revise(prompt, **kwargs):
        requested.append(True)
        yield {'type': 'final', 'content': '수리 요청을 접수했습니다'}

    supervisor.runner.ai.process_message_stream = revise
    monkeypatch.setattr('final_evaluator.invoke', evaluate)
    monkeypatch.setattr(repair, 'pending_response', lambda: repair.NOTICE if requested else None)
    events = finish(supervisor, '첫 방법 실패')
    assert rounds == [1]
    assert events[-1]['content'] == '첫 방법 실패' and not requested


@pytest.mark.system
@pytest.mark.parametrize('diagnostic', [False, True])
def test_scoped_candidate_real_check_and_component_apply(env, monkeypatch, diagnostic):
    """별도 적용 프로세스가 허용 델타만 각인한다. 실제 백엔드 재기동은 기존 프로세스 배터리 담당."""
    import repair_policy
    from repair_policy import direct_framing
    from conversation_handoff import Handoff
    paths = ['backend/services/document_parser.py']
    if diagnostic:
        paths.append('backend/services/document_scanner.py')
        (env.repo / paths[1]).write_text('VALUE = 1\n')
        with (env.repo / 'backend/test_parser_behavior.py').open('a') as f:
            f.write('    assert runpy.run_path("backend/services/document_scanner.py")["VALUE"] == 2\n')
        subprocess.run(['git', 'add', '.'], cwd=env.repo, check=True)
        subprocess.run(['git', 'commit', '-qm', 'related implementation fixture'], cwd=env.repo, check=True)
        result = invoke(env.handler, env.repo, 'patch_op', {
            'path': str(env.path), 'paths': paths, 'reason': '입력 처리가 실패하여 관련 구현 진단 필요'})
        assert result.get('pending_repair'), result
        parent = journal.read(env.turn.continuation_key)
        child = journal.read(result['key'])
    else:
        parent, child = propose(env)
    st = env.handler._staging_mod()
    monkeypatch.setenv('INDIEBIZ_REPAIR_NO_SPAWN', '1')
    controller = NS(repair_granted=True, cancelled=lambda: False, message=child['goal'],
                    framing=direct_framing(child['goal']), _final_criteria_contract=None,
                    store=NS(tool_index=lambda **kw: [], evidence=lambda value: {'id': 'check', 'chars': 1}),
                    log=lambda *a, **kw: None)
    controller.prepare_repair = lambda repo, sess, verify, candidate: repair_policy.prepare(controller, repo, sess, verify, candidate)
    monkeypatch.setattr('supervision_bus.current', lambda *a, **kw: controller)
    command = shlex.quote(sys.executable) + ' -m pytest backend/test_parser_behavior.py'
    session = st.read_session(str(env.repo), child['staging_task_id'])
    candidate_path = env.repo / session['worktree'] / 'backend/services/document_parser.py'
    candidate_path.write_text('VALUE = 1\n')
    from repair_check_runner import execute
    if not diagnostic:
        failed = execute(str(env.repo), session, st._candidate, command, controller)
        assert failed['status'] == 'failed', failed
    st._save_session(str(env.repo), session)
    candidate_path.write_text('VALUE = 2\n')
    if diagnostic:
        (env.repo / session['worktree'] / paths[1]).write_text('VALUE = 2\n')
    with journal.resuming(child), actor_context(agent_id='system_ai', task_id=child['resume_task_id'], origin='user'):
        red_grant.issue_grant('system_ai', child['resume_task_id'])
        result = st.op_apply({'_repo_root': str(env.repo), '_grant_key': child['resume_task_id'],
                             'verification_plan': [{'command': command}]})
    assert result.get('applied') and result.get('activated') and not result.get('restart_required'), result
    Handoff().finish(True, repair.NOTICE)
    env.store.finish(env.turn.conversation)
    assert env.path.read_text() == 'VALUE = 2\n'
    session = st.read_session(str(env.repo), child['staging_task_id'])
    committed = st._candidate.commit(str(env.repo), session, env.handler._load_sibling('body_ops'))
    assert committed['success'], committed
    session['commit'] = committed; st._save_session(str(env.repo), session)
    assert set(session['sealed']) == set(paths)
    # 수정 전 실패·후 통과를 실제 검사기가 남긴 영수증으로 완료 판정한다.
    monkeypatch.setattr('red_apply._load_handler', lambda *a: env.handler)
    passed, reason = repair_policy.completion(session, child, env.repo)
    assert passed, reason
    journal.save({**child, 'status': 'completed', 'response': '구현 검사·반영 완료'})
    resumed = repair.advance_parent(journal.read(parent['task_id']), env.repo, repair_policy.completion)
    assert resumed['goal'] == env.turn.request and resumed['repair_result']['success']
    assert resumed['framing'] == parent['framing']
    import api_component_continuation
    calls = []
    def resume_work(row):
        assert row['goal'] == env.turn.request and row['repair_result']['success']
        assert sessions.current().session_id == env.turn.conversation.session_id
        (env.repo / 'report.txt').write_text('원래 업무 완료')
        calls.append(row['goal'])
        return {'response': '보고서 저장 완료'}
    api_component_continuation.consume(resumed, env.repo, 'after-apply', resume_work)
    assert calls == [parent['goal']]
    assert journal.read(parent['task_id'])['status'] == 'completed'
    assert (env.repo / 'report.txt').read_text() == '원래 업무 완료'


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__]))


def test_scoped_repair_can_maintain_tests_without_expanding_implementation_scope(monkeypatch):
    monkeypatch.setattr(journal, 'current', lambda: None)
    path = 'backend/services/document_parser.py'
    session = {'task_scope': {'paths': [path]}, 'baseline': {'backend/test_existing.py': {'sha': 'old'}}}
    repair.check_delta(session, [path, 'backend/test_new_regression.py', 'backend/test_existing.py'])
    for forbidden in ('backend/conftest.py',
                      'backend/services/unrelated.py', 'data/scripts/registry.yaml'):
        with pytest.raises(PermissionError, match='범위 밖'):
            repair.check_delta(session, [path, forbidden])
