"""몸의 셸은 명령을 쥐고, 끝나거나 제한 시간이 지나면 돌아온다.

설계: docs/BODY_HELD_COMMANDS_DESIGN_2026_11_17.md. 계기: 에피소드 6178 — 실행자가 자기 명령 안의 `cat`에
걸려 19분을 기다렸고, 그동안 명령이 일하는 중인지 서 있는지 아는 주체가 없었다.
"""
import boot_paths  # noqa: F401
import importlib.util
import json
import os
import shlex
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from coding_store import CodingStore

PACKAGE = Path(__file__).resolve().parents[1] / 'data/packages/installed/tools/system_essentials'


@pytest.fixture
def shell(tmp_path, monkeypatch):
    """패키지의 셸 도구를 임시 저장소 위에서 부른다. 남은 프로세스는 끝에서 거둔다."""
    import process_sessions
    db = CodingStore(tmp_path / 'store')
    monkeypatch.setattr(process_sessions, 'store', lambda: db)
    spec = importlib.util.spec_from_file_location('held_essentials_command', PACKAGE / 'essentials_command.py')
    command = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(command)
    handler = SimpleNamespace(
        is_dangerous_command=lambda text: text.startswith('rm '),
        _staging_mod=lambda: SimpleNamespace(reload_forcing_violation=lambda text, root: None),
        _REPO_ROOT=None, _red_grant_active=lambda: False, _load_sibling=lambda name: None)
    work = tmp_path / 'work'
    work.mkdir()

    def run(text, **params):
        return command.execute_command(handler, {'command': text, 'shell': 'sh', **params}, str(work))

    run.db, run.work = db, work
    yield run
    for row in db.list('process_session'):
        value = process_sessions.query(row['id'], db=db)
        if value['state'] in ('queued', 'running'):
            process_sessions.query(row['id'], db=db, op='control', action='cancel', request_id='teardown',
                                   generation=value['generation'])


def test_finished_command_keeps_the_text_it_always_returned(shell):
    assert shell('echo hi') == 'hi'
    assert shell('true') == '(명령어가 출력 없이 완료됨)'
    assert shell('echo out; echo err >&2; exit 3') == 'out\n\n[stderr]\nerr\n\n[exit code: 3]'
    assert shell.db.list('process_session') == []   # 끝난 명령은 기록을 남기지 않는다


def test_timeout_brings_the_caller_back_and_leaves_the_command_running(shell):
    """제한 시간은 '넘으면 죽인다'가 아니라 '넘으면 돌아온다'다. 돌아올 때 살아 있다는 신호가 함께 온다."""
    import process_sessions
    started = time.monotonic()
    result = json.loads(shell(f'{shlex.quote(sys.executable)} -u -c "import time; print(1, flush=True); time.sleep(60)"',
                              timeout=2))
    assert time.monotonic() - started < 8
    assert result['success'] is True and result['timed_out'] is True and result['state'] == 'running'
    assert result['output'] == '1' and result['task_ref']['kind'] == 'process'
    assert result['signs']['stdin'] == 'closed' and result['signs']['processes']
    assert '[self:task]' in result['note']
    # 같은 손잡이로 이어서 본다 — 명령은 죽지 않았다
    import task_receipts
    seen = task_receipts.status(result['task_ref'])
    assert seen['state'] == 'running' and seen['progress']['signs']['running_s'] >= result['signs']['running_s']
    process_sessions.task_cancel(result['task_ref'])
    deadline = time.monotonic() + 8
    while task_receipts.status(result['task_ref'])['state'] == 'running' and time.monotonic() < deadline:
        time.sleep(0.1)
    assert task_receipts.status(result['task_ref'])['state'] == 'cancelled'


def test_reader_of_input_does_not_wait_forever(shell):
    """6178의 꼴. 입력 통로를 닫고 시작하므로 `cat`은 곧바로 지나가고 뒤의 명령이 돈다."""
    started = time.monotonic()
    assert shell('cat >> /dev/null; echo passed', timeout=30) == 'passed'
    assert time.monotonic() - started < 10


def test_interactive_session_is_chosen_by_input_not_by_duration(shell):
    receipt = json.loads(shell('cat', mode='session', yield_ms=200))
    assert receipt['state'] == 'running' and receipt['capabilities']['input'] is True
    assert receipt['signs']['stdin'] == 'open'


def test_syntax_error_and_dangerous_command_never_start_a_process(shell):
    rejected = json.loads(shell('if then'))
    assert rejected['executed'] is False and not rejected.get('accepted')
    assert shell('rm -rf nothing') == '__REQUIRES_APPROVAL__:rm -rf nothing'
    assert shell.db.list('process_session') == []


def test_cli_door_runs_in_the_users_shell_environment(shell, monkeypatch):
    import process_sessions
    monkeypatch.setattr(process_sessions, '_USER_SHELL', {'value': ('sh', {
        'PATH': '/indiebiz-user-bin:/usr/bin:/bin', 'JAVA_HOME': '/users/own/jdk'})})
    assert json.loads(shell('echo "$PATH|$JAVA_HOME"', _door='cli'))['output'] == '/indiebiz-user-bin:/usr/bin:/bin|/users/own/jdk'
    assert '/indiebiz-user-bin' not in shell('echo "$PATH"')      # API 실행자의 문은 그대로다


def test_member_cannot_reach_the_owner_shell(shell):
    """회원의 셸은 회원 기기로 가는 다른 길이다. 이 문은 주인 전용이고, 거절은 프로세스가 뜨기 전에 난다."""
    import principal as P
    with P.narrow(P.member('A', 4, 'devA')):
        result = shell('echo should-not-run > leaked.txt')
    assert result.startswith('Error: 명령어 실행 실패') and '소유자' in result
    assert not (shell.work / 'leaked.txt').exists() and shell.db.list('process_session') == []


def test_cli_door_gets_an_envelope_and_the_bridge_unfolds_it_into_shell_text(shell):
    """CLI 실행자의 길: 감독 작업대는 봉투를 읽고, MCP 다리는 실행자에게 셸이 낸 글자 그대로 보인다."""
    import mcp_server
    ok = shell('printf "a\\nb\\n"', _door='cli')
    assert json.loads(ok) == {'shape': 'command', 'success': True, 'executed': True, 'state': 'succeeded',
                              'exit_code': 0, 'output': 'a\nb'}
    assert mcp_server._command_text(ok) == ('a\nb', False)
    assert mcp_server._command_text(shell('true', _door='cli')) == ('(명령어가 출력 없이 완료됨)', False)
    bad = shell('echo no; exit 4', _door='cli')
    assert json.loads(bad)['success'] is False
    assert mcp_server._command_text(bad) == ('no\n[exit code: 4]', True)
    running = shell(f'{shlex.quote(sys.executable)} -u -c "import time; print(7, flush=True); time.sleep(60)"',
                    _door='cli', timeout=2)
    text, failed = mcp_server._command_text(running)
    assert failed is False and text.startswith('7\n\n[아직 실행 중] ')
    status = json.loads(text.split('[아직 실행 중] ', 1)[1])
    assert status['state'] == 'running' and status['task_ref']['kind'] == 'process' and status['signs']['processes']
    # 다른 봉투(수리 명령의 결과, 지시 전달)는 다리가 손대지 않는다
    assert mcp_server._command_text('{"success": false, "not_executed": true}') is None
    assert mcp_server._command_text('plain text') is None


def test_bridge_keeps_the_supervisor_notice_attached_to_a_command(shell):
    """감독은 조언을 직전에 끝난 도구의 결과 봉투에 붙여 전달한다. 다리가 출력만 펴면 조언은 '전달됨'으로 적히고도
    실행자에게 닿지 않는다(에피소드 7996: 조언 둘 모두 셸 명령 뒤에 전달돼 실행자의 요청 기록에 없었다)."""
    import mcp_server
    done = json.loads(shell('echo out', _door='cli'))
    assert mcp_server._command_notice(json.dumps(done)) == ''
    notice = {'id': 'n1', 'source': 'supervisor', 'advisory_only': True, 'instruction': '[감독 조언] 첫 줄\n둘째 줄'}
    attached = json.dumps({**done, 'supervisor_instruction': notice, 'already_executed': True}, ensure_ascii=False)
    assert mcp_server._command_text(attached) == ('out', False)
    assert mcp_server._command_notice(attached) == '\n\n[supervisor_instruction · 위 명령은 이미 실행됨]\n[감독 조언] 첫 줄\n둘째 줄'
    # 글로 된 통지(종료·중단)와 본문 없는 통지도 떨어지지 않는다
    assert mcp_server._command_notice(json.dumps({**done, 'supervisor_instruction': '중단됐습니다'},
                                                 ensure_ascii=False)).endswith('[supervisor_instruction]\n중단됐습니다')
    assert '"id": "n2"' in mcp_server._command_notice(json.dumps({**done, 'supervisor_instruction': {'id': 'n2'}}))
    assert mcp_server._command_notice('plain text') == '' and mcp_server._command_notice('[1]') == ''
    # 출력이 전달 한도를 넘어 접혀도 통지는 그대로 남는다
    import anyio
    long = json.dumps({**done, 'output': 'x' * 200000, 'supervisor_instruction': notice, 'already_executed': True},
                      ensure_ascii=False)
    import unittest.mock as mock
    with mock.patch.object(mcp_server, '_post_backend', return_value=long), \
            mock.patch.object(mcp_server, '_http_identity', return_value=('a', None, 't', None)):
        shown = anyio.run(lambda: mcp_server.run_command('echo out')).content[0].text
    assert shown.endswith('[감독 조언] 첫 줄\n둘째 줄') and len(shown) < 100000


def test_bridge_shows_command_output_up_to_the_display_window(shell):
    """셸 출력도 IBL 결과처럼 모델의 창에 맞춘 첫 표시까지 그대로 간다(2026-12-24).

    경계는 다른 프로세스라 창을 모른다. 몸이 명령 봉투에 한도를 적지 않으면 셸 출력만 16,000자에서 파일 참조로
    바뀌고, 실행자는 같은 글을 다른 도구로 다시 읽는다(한 턴의 셸 38건 가운데 9건)."""
    import mcp_server
    from types import SimpleNamespace
    from api_supervision import _with_display_window
    from model_context import active_window
    done = json.loads(shell('echo out', _door='cli'))
    text = '가' * 45000
    unknown = json.dumps({**done, 'output': text}, ensure_ascii=False)
    assert '_trimmed' in mcp_server._trim_command(text, unknown)                 # 한도를 모르면 액션 하나의 예산
    with active_window(SimpleNamespace(context_window_tokens=1_000_000)):
        stamped = _with_display_window(done)
    assert stamped['_display'] == {'max_chars': 50000}                           # IBL 산문 표시와 같은 값
    windowed = json.dumps({**stamped, 'output': text}, ensure_ascii=False)
    assert mcp_server._trim_command(text, windowed) == text
    assert '_trimmed' in mcp_server._trim_command('가' * 60000, windowed)         # 한도 위는 여전히 접힌다
    assert mcp_server._command_text(windowed) == (text, False)                   # 한도 칸은 출력에 섞이지 않는다
    # 창을 모르는 호출은 정책 하한을 적고, 경계는 제 예산보다 작은 한도로 줄이지 않는다
    assert _with_display_window(done)['_display'] == {'max_chars': 12000}
    assert mcp_server._trim_command('가' * 15000, json.dumps(_with_display_window(done))) == '가' * 15000
    assert '_display' not in _with_display_window({'success': False, 'error': 'x'})


def test_both_doors_say_which_children_ended_with_the_command(shell):
    """명령이 백그라운드로 띄워 둔 하위 프로세스는 명령과 함께 끝난다. 두 문 모두 결과에 그 사실을 적는다
    (에피소드 6192: `( 평가 & ); 다른 명령` 뒤 결과가 평범한 성공이라 실행자가 죽은 평가를 280초 기다렸다)."""
    import mcp_server
    if not hasattr(os, 'killpg'):
        pytest.skip('프로세스 무리를 물을 수 없는 몸')
    sleeper = f'( {shlex.quote(sys.executable)} -c "import time; time.sleep(60)" & ) ; sleep 0.5; echo started'
    plain = shell(sleeper)
    assert plain.startswith('started\n[몸은 명령이 끝나면') and '1개(' in plain and '함께 끝났습니다' in plain
    envelope = shell(sleeper, _door='cli')
    value = json.loads(envelope)
    assert value['success'] is True and value['output'] == 'started' and value['left_behind']['count'] == 1
    text, failed = mcp_server._command_text(envelope)
    assert failed is False and text == 'started\n[' + value['left_behind']['note'] + ']'
    # 남긴 것이 없으면 지금까지의 글자 그대로다
    assert shell('echo alone') == 'alone' and 'left_behind' not in json.loads(shell('echo alone', _door='cli'))


from test_conscious_supervisor import supervisor  # noqa: E402,F401


def test_ordinary_executor_reaches_a_real_process_through_the_workbench(supervisor, tmp_path, monkeypatch):
    """MCP 다리 뒤의 실제 길: 감독 작업대 → 셸 도구 → 몸이 쥔 프로세스. 호출은 몸의 기록에 남는다."""
    import api_supervision
    import process_sessions
    from providers.claude_code import ClaudeCodeProvider
    db = CodingStore(tmp_path / 'held-store')
    monkeypatch.setattr(process_sessions, 'store', lambda: db)
    monkeypatch.setattr(process_sessions, '_USER_SHELL', {'value': ('sh', {'PATH': '/usr/bin:/bin'})})
    monkeypatch.setattr(ClaudeCodeProvider, 'shell_door', classmethod(lambda cls: 'body'))
    monkeypatch.setattr('research_context.library_only', lambda: False)
    done = api_supervision.dispatch('worker', supervisor.task, {'command': 'echo through', 'timeout': 10},
                                    command=True)
    # 창을 모르는 호출이라 표시 한도는 정책 하한이다 — 경계는 이 칸을 예산으로만 읽고 출력에 섞지 않는다.
    assert done == {'shape': 'command', 'success': True, 'executed': True, 'state': 'succeeded',
                    'exit_code': 0, 'output': 'through', '_display': {'max_chars': 12000}}, done
    failed = api_supervision.dispatch('worker', supervisor.task, {'command': 'exit 9', 'timeout': 10},
                                      command=True)
    assert failed['success'] is False and failed['exit_code'] == 9
    cost = supervisor.store.cost
    assert cost['execution_calls'] == 2 and cost['execution_failures'] == 1
    assert [row['name'] for row in supervisor.store.tool_index(limit=5)] == ['run_command', 'run_command']


def test_command_left_running_ends_with_its_turn(supervisor, tmp_path, monkeypatch):
    """제한 시간이 지나도 죽이지 않는 대신, 실행자가 두고 간 명령은 턴이 끝날 때 함께 끝난다."""
    import api_supervision
    import process_sessions
    from providers.claude_code import ClaudeCodeProvider
    db = CodingStore(tmp_path / 'held-store')
    monkeypatch.setattr(process_sessions, 'store', lambda: db)
    monkeypatch.setattr(process_sessions, '_USER_SHELL', {'value': ('sh', {'PATH': '/usr/bin:/bin'})})
    monkeypatch.setattr(ClaudeCodeProvider, 'shell_door', classmethod(lambda cls: 'body'))
    monkeypatch.setattr('research_context.library_only', lambda: False)
    left = api_supervision.dispatch('worker', supervisor.task, {
        'command': f'{shlex.quote(sys.executable)} -c "import time; time.sleep(120)"', 'timeout': 1}, command=True)
    kept = api_supervision.dispatch('worker', supervisor.task, {
        'command': f'{shlex.quote(sys.executable)} -c "import time; time.sleep(120)"', 'timeout': 1,
        'lifetime': 'session'}, command=True)
    assert left['state'] == kept['state'] == 'running' and left['timed_out'] is True
    try:
        supervisor.close()
        deadline = time.monotonic() + 10
        state = lambda value: process_sessions.query(value['task_ref']['task_id'], db=db)['state']
        while state(left) == 'running' and time.monotonic() < deadline:
            time.sleep(0.1)
        assert state(left) == 'cancelled'
        assert state(kept) == 'running'          # 세션 수명으로 시작한 것은 턴을 넘겨 산다
    finally:
        process_sessions.task_cancel(kept['task_ref'])
