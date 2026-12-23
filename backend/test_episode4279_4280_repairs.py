"""CLI 승인/전송 경계와 검색 행 단위의 실제 실패를 재현한다."""
import asyncio
import json
import time

import pytest
import boot_paths  # noqa: F401
from test_conscious_supervisor import supervisor  # noqa: F401
from test_grep_counts import GREP
from providers.codex import CodexProvider


@pytest.mark.parametrize('transport', ['http', 'stdio'])
@pytest.mark.parametrize('resume', [None, 'previous-session'])
def test_codex_executor_has_one_tool_surface_whatever_it_edits(monkeypatch, transport, resume):
    """실행자의 도구 표면은 하나다 — 프로그램을 고치는 턴이라고 샌드박스·승인·안내가 달라지지 않는다."""
    monkeypatch.setattr('providers.codex._stdio_bridge_command', lambda: ['python', 'mcp_server.py'])
    provider = CodexProvider(api_key='', model='test', system_prompt='test')
    provider._binary_path = 'codex'
    cmd = provider._build_command(mcp_config_path=transport, resume_session_id=resume)
    assert provider.TOOL_POLICY in provider._build_prompt_with_history('normal', [])
    assert not any(arg.startswith('developer_instructions=') for arg in cmd)
    assert not any('.tools.execute_ibl.approval_mode=' in arg for arg in cmd)
    assert 'mcp_servers.indiebizos.disabled_tools=["run_command"]' in cmd
    assert not hasattr(provider, 'REPAIR_BRIDGE_POLICY')


def test_client_mcp_rejection_retains_reason_and_is_counted_once(supervisor):
    provider = CodexProvider(api_key='', model='test', system_prompt='test')
    reason = 'MCP tool call requires approval, but approval policy is never'
    item = {'id': 'rejected', 'type': 'mcp_tool_call', 'server': 'indiebizos',
            'tool': 'execute_ibl', 'arguments': {'code': 'return 1'},
            'status': 'failed', 'error': {'message': reason}}
    events = [e for e, _ in provider._translate_stream_event(
        {'type': 'item.completed', 'item': item}, '', time.time())]
    assert [e['type'] for e in events] == ['tool_start', 'tool_result']
    assert reason in events[-1]['result']
    assert events[-1]['is_error'] and events[-1]['transport_error']
    for e in events:
        supervisor.observe_native(e)
    assert supervisor.store.cost['execution_calls'] == 1
    assert supervisor.store.cost['execution_failures'] == 1
    assert reason in supervisor.store.read_evidence(supervisor.store.tool_index()[0]['result']['id'])['text']
    # 서버에 도달한 업무 실패는 서버가 이미 기록하며 CLI가 재집계하지 않는다.
    supervisor.run_tool('execute_ibl', {'code': 'bad'}, lambda: '{"success":false,"error":"bad"}')
    supervisor.observe_native({'type': 'tool_start', 'id': 'server', 'name': 'mcp__indiebizos__execute_ibl', 'input': {}})
    supervisor.observe_native({'type': 'tool_result', 'id': 'server', 'name': 'mcp__indiebizos__execute_ibl',
                               'is_error': True, 'result': '{"success":false}', 'transport_error': False})
    assert supervisor.store.cost['execution_calls'] == 2
    assert supervisor.store.cost['execution_failures'] == 2
    assert not supervisor._bridge_pending


@pytest.mark.parametrize('use_rg', [True, False])
@pytest.mark.parametrize('mode', ['count', 'files_with_matches'])
def test_grep_summary_units_and_no_unnecessary_content_scan(tmp_path, monkeypatch, use_rg, mode):
    if use_rg and not GREP._RG_BIN:
        pytest.skip('ripgrep unavailable')
    if not use_rg:
        monkeypatch.setattr(GREP, '_RG_BIN', None)
    else:
        monkeypatch.setattr(GREP, '_rg_grep', lambda *a: pytest.fail('summary must not read match bodies'))
    (tmp_path / 'a.txt').write_text('needle\nneedle ' + 'x' * 800 + '\n')
    (tmp_path / 'b.txt').write_text('needle\n')
    result = json.loads(GREP.run({'path': str(tmp_path), 'pattern': 'needle', 'output_mode': mode}, str(tmp_path)))
    assert result['total'] == result['total_files'] == len(result['items']) == 2
    assert result['total_matches'] == 3
    assert result['total_complete'] is True
    assert result['truncated'] is False
    assert result['truncations'] == []
    if mode == 'count':
        assert sum(item['매칭 수'] for item in result['items']) == 3


def test_grep_incomplete_fallback_never_claims_complete_summary(tmp_path, monkeypatch):
    """rg 없는 길의 count — 다 훑었으면 limit 과 무관하게 전수이고(2026-12-23: rg 길과 같게), 시간에 끊기면 완전하다고 하지 않는다."""
    monkeypatch.setattr(GREP, '_RG_BIN', None)
    for name in ('a.txt', 'b.txt'):
        (tmp_path / name).write_text('needle\n' * 5)
    call = {'path': str(tmp_path), 'pattern': 'needle', 'output_mode': 'count', 'limit': 1}
    whole = json.loads(GREP.run(call, str(tmp_path)))
    assert whole['total_complete'] is True and whole['total'] == 2 and whole['total_matches'] == 10
    monkeypatch.setattr(GREP, '_DEADLINE_S', -1)
    cut = json.loads(GREP.run(call, str(tmp_path)))
    assert cut['total_complete'] is False
    assert cut['truncated'] is True
    assert cut['truncations'][0]['scope'] == 'source'


def test_mcp_command_carries_identity_and_failure(monkeypatch):
    import mcp_server as m
    seen = []
    monkeypatch.setattr(m, '_http_identity', lambda ctx: ('worker', '/untrusted', 'repair-task', ''))
    def post(path, payload, timeout):
        seen.append((path, payload, timeout))
        return '{"success":false,"error":"no repair grant"}'
    monkeypatch.setattr(m, '_post_backend', post)
    result = asyncio.run(m.run_command('node --test tests.mjs', timeout=120))
    assert result.isError
    assert 'no repair grant' in result.content[0].text
    # 돌려주는 시간(timeout) + 남은 출력을 거두는 여유. 명령은 timeout에 죽지 않고, 기다리던 쪽만 돌아온다.
    assert seen == [('/ibl/command', {'agent_id': 'worker', 'task_id': 'repair-task',
                    'payload': {'command': 'node --test tests.mjs', 'timeout': 120, 'approved': False}}, 160)]


def test_body_shell_command_requires_the_turn_owner_and_preserves_context(supervisor, monkeypatch):
    import api_supervision
    import thread_context as tc
    calls = []
    def execute(name, payload, path, **kw):
        calls.append((name, payload, path, tc.get_current_agent_id(), tc.get_current_task_id()))
        return '{"success":true,"verification":{"status":"passed"}}'
    monkeypatch.setattr('system_tools.execute_tool', execute)
    # 셸의 문이 native면 몸의 셸은 닫혀 있다. 자료실 전용 조사도 거절.
    from providers.claude_code import ClaudeCodeProvider
    monkeypatch.setattr(ClaudeCodeProvider, 'shell_door', classmethod(lambda cls: 'native'))
    assert not api_supervision.dispatch('worker', supervisor.task, {'command': 'test'}, command=True)['success']
    monkeypatch.setattr(ClaudeCodeProvider, 'shell_door', classmethod(lambda cls: 'body'))
    monkeypatch.setattr('research_context.library_only', lambda: True)
    assert not api_supervision.dispatch('worker', supervisor.task, {'command': 'test'}, command=True)['success']
    monkeypatch.setattr('research_context.library_only', lambda: False)
    assert not calls
    # 감독 자신·모르는 호출자는 이 턴의 셸을 쓰지 못한다.
    assert not api_supervision.dispatch(supervisor.supervisor_id, supervisor.task, {'command': 'test'}, command=True)['success']
    assert not api_supervision.dispatch('unknown', supervisor.task, {'command': 'test'}, command=True)['success']
    assert not calls
    # 문이 body면 실행자의 셸이다(2026-11-17). 자기 Bash와 같은 범위: 승인 절차를 걸지 않고 사용자의 셸로 돈다.
    before = tc.snapshot()
    assert api_supervision.dispatch('worker', supervisor.task, {'command': 'test'}, command=True)['success']
    assert calls == [('run_command', {'command': 'test', 'approved': True, '_door': 'cli'},
                      supervisor.project_path, 'worker', supervisor.task)]
    assert supervisor.store.cost['execution_calls'] == 1
    assert tc.snapshot() == before


def test_trigger_channel_config_validates_on_create_and_update(monkeypatch):
    from api_ibl import validate_code
    import trigger_engine
    payload = '[self:trigger]{op:"create", type:"channel", name:"fixture", config:{repeat:"source-rule"}, do:"[self:time]{}"}'
    assert validate_code('#!ibl edition=2\n' + payload)['valid']
    monkeypatch.setattr(trigger_engine, 'load_triggers', lambda: {'triggers': [
        {'id': 'fixture', 'type': 'channel', 'pipeline': '#!ibl edition=2\n[self:time]{}'}]})
    assert validate_code('#!ibl edition=2\n[self:trigger]{op:"update", id:"fixture", config:{repeat:"source-rule"}}')['valid']


if __name__ == "__main__":
    import sys
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
