"""Codex 실행자도 몸의 셸을 쓴다 — 자기 셸은 프로그램 원천의 쓰기 경계를 지나지 않는다."""
import json

import pytest

import boot_paths  # noqa: F401
from providers.codex import CodexProvider


def _command(monkeypatch, *, door='body', supervised=True, role='execution', bridge='http', tools_mode=None):
    monkeypatch.setattr('research_context.library_only', lambda: False)
    monkeypatch.setattr('supervision_bus.current', lambda *a, **kw: object() if supervised else None)
    monkeypatch.setattr(CodexProvider, 'shell_door', classmethod(lambda cls: door))
    provider = CodexProvider(api_key='', model='', system_prompt='test')
    provider._binary_path, provider.agent_role, provider.agent_id = 'codex', role, 'worker'
    return provider, provider._build_command(mcp_config_path=bridge, tools_mode=tools_mode)


def test_the_body_shell_replaces_the_native_one_and_editing_stays(monkeypatch):
    provider, cmd = _command(monkeypatch)
    assert 'features.shell_tool=false' in cmd and 'features.unified_exec=false' in cmd
    assert not any('disabled_tools' in part for part in cmd)
    assert not any('apply_patch' in part for part in cmd)
    policy = provider._prompt_tool_policy()
    assert 'mcp__indiebizos__run_command' in policy and '편집 도구로 고친다' in policy


@pytest.mark.parametrize('case', [
    {'door': 'native'}, {'supervised': False}, {'role': 'consciousness'},
    {'bridge': None}, {'tools_mode': 'none'},
])
def test_the_native_shell_stays_where_the_body_shell_cannot_serve(monkeypatch, case):
    """몸의 셸이 닿지 않는 턴에서 자기 셸까지 끄면 셸이 하나도 없다."""
    _, cmd = _command(monkeypatch, **case)
    assert 'features.shell_tool=false' not in cmd


@pytest.mark.parametrize('case', [{'door': 'native'}, {'supervised': False}])
def test_never_two_shells(monkeypatch, case):
    provider, cmd = _command(monkeypatch, **case)
    assert any('disabled_tools=["run_command"]' in part for part in cmd)
    assert 'mcp__indiebizos__run_command' not in provider._prompt_tool_policy()


def test_changing_the_door_starts_a_fresh_thread(monkeypatch):
    body = _command(monkeypatch)[0]._get_session_key()
    assert _command(monkeypatch, door='native')[0]._get_session_key() != body


def test_each_provider_reads_its_own_setting(tmp_path, monkeypatch):
    import world_pulse
    from types import SimpleNamespace
    from providers.claude_code import ClaudeCodeProvider
    from providers.shell_door import door_of
    path = tmp_path / 'world_pulse_config.json'
    monkeypatch.setattr(world_pulse, 'PULSE_CONFIG_PATH', path)
    path.write_text(json.dumps({'executor': {'codex_shell': 'native'}}))
    assert CodexProvider.shell_door() == 'native' and ClaudeCodeProvider.shell_door() == 'body'
    turn = lambda provider: SimpleNamespace(runner=SimpleNamespace(ai=SimpleNamespace(_provider=provider)))
    assert door_of(turn(CodexProvider(api_key='', model='', system_prompt=''))) == 'native'
    assert door_of(None) == 'body'
