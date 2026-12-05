"""도구 결과 기록의 이음매 (2026-11-14, docs/MEMORY_REPAIR_PLAN_2026_11_14.md R0).

재현한 결함: 10-31 부터 MCP 가 도구 응답 뒤에 '실행 상황' 블록을 덧붙였고(`mcp_server.py`), CLI 공급자가
그 문자열을 그대로 기록했다. 결과를 JSON 으로 읽는 소비자(지도 봉투 등)가 조용히 전부 놓쳤다.
API 공급자는 화면 미리보기(3000자 절단)를 기록해 같은 꼴.
여기서는 **기록되는 결과가 결과만 담는가**를 잠근다.

실행: .venv/bin/python -m pytest backend/test_result_record_seam_2026_11_14.py -q
"""
import boot_paths  # noqa: F401
import json

import pytest

from situation_delivery import PREFIX, render, split_result

DELIVERY = {'delivery_id': 'd' * 32, 'mode': 'baseline', 'observations': [
    {'latest': {'value': {'success': False, 'error': 'earlier failure'}}}]}
RESULT = {'success': True, 'executed': True, 'source_complete': True, 'value': {'items': [{'n': 1}]}}


@pytest.mark.parametrize('joint', [' ', '\n'])
def test_appended_delivery_is_split_from_result(joint):
    """붙이는 쪽(render)과 떼는 쪽(split_result)의 왕복 — 형식이 바뀌면 여기서 깨진다."""
    text = json.dumps(RESULT, ensure_ascii=False) + joint + render(DELIVERY)
    result, delivery = split_result(text)
    assert json.loads(result) == RESULT
    assert delivery['delivery_id'] == DELIVERY['delivery_id']


def test_result_without_delivery_is_untouched():
    for text in (json.dumps(RESULT), '', 'plain output', None, {'already': 'object'}):
        assert split_result(text) == (text, None)


def test_prefix_inside_the_result_is_result_data():
    quoted = {'success': True, 'value': {'text': 'log line ' + PREFIX + '{"mode": "baseline"}'}}
    text = json.dumps(quoted, ensure_ascii=False)
    assert split_result(text) == (text, None)
    plain = 'cat of a log\n' + PREFIX + 'not a delivery object\nmore output'
    assert split_result(plain) == (plain, None)
    both, delivery = split_result(text + '\n' + render(DELIVERY))
    assert json.loads(both) == quoted and delivery['mode'] == 'baseline'


def test_cut_delivery_after_a_whole_result_is_still_not_result():
    text = json.dumps(RESULT) + '\n' + render(DELIVERY)[:-20]
    result, delivery = split_result(text)
    assert json.loads(result) == RESULT and delivery == {}


def _tool_result_events(translated):
    return [event for event, _ in translated if event.get('type') == 'tool_result']


def test_claude_code_event_carries_the_result_only():
    """Claude CLI 는 text 조각을 공백으로 이어 준다 — 옛 '\\n' 분리는 이 꼴을 못 뗐다."""
    from providers import get_provider
    provider = get_provider('claude_code', api_key='', model='opus', system_prompt='')
    block = {'type': 'tool_result', 'tool_use_id': 'toolu_1', 'content': [
        {'type': 'text', 'text': json.dumps(RESULT, ensure_ascii=False)},
        {'type': 'text', 'text': render(DELIVERY)}]}
    events = _tool_result_events(provider._translate_stream_event(
        {'type': 'user', 'message': {'content': [block]}}, '', 0.0))
    assert len(events) == 1
    assert json.loads(events[0]['result']) == RESULT
    assert events[0]['situation_delivery_id'] == DELIVERY['delivery_id']


def test_codex_event_carries_the_result_only(monkeypatch, tmp_path):
    import episode_logger as el
    from providers import get_provider
    monkeypatch.setenv('CODEX_HOME', str(tmp_path))
    monkeypatch.setattr(el, 'record_trajectory_event', lambda *a, **kw: None)
    provider = get_provider('codex', api_key='', model='m', system_prompt='')
    item = {'id': 'item_1', 'type': 'mcp_tool_call', 'server': 'indiebizos', 'tool': 'execute_ibl',
            'arguments': {'code': '#!ibl edition=2\nreturn 1'}, 'status': 'completed',
            'result': {'content': [{'type': 'text', 'text': json.dumps(RESULT, ensure_ascii=False)},
                                   {'type': 'text', 'text': render(DELIVERY)}], 'isError': False}}
    events = _tool_result_events(provider._translate_stream_event(
        {'type': 'item.completed', 'item': item}, '', 0.0))
    assert len(events) == 1
    assert json.loads(events[0]['result']) == RESULT
    assert events[0]['situation_delivery_id'] == DELIVERY['delivery_id']


from test_unified_distill_2026_09_21 import env, candidate, deep_section  # noqa: E402,F401


@pytest.mark.parametrize('relation', ['SAME', 'NEW'])
def test_meeting_the_same_fact_again_raises_its_confirmation_time(env, relation):
    """R2: 통합 증류가 같은 사실을 다시 만나면 '마지막으로 확인된 때'(used_at)가 올라간다.

    통합 증류로 옮긴 뒤 이 갱신이 빠져 used_at 이 2026-09-14 에 멈춰 있었다(10~11월 생성 28행 전부 빈 값)."""
    from distill_memory_adapters import apply_deep, _version
    project, agent = env.job['project_path'], env.job['agent_id']
    ident = env.db.save(project, agent, env.job['user_message'], node='문체')
    row = env.db.read(project, agent, ident, touch=False)
    assert not row['used_at']
    row['version'] = _version(row)
    section = deep_section(env)
    section['known'] = [row]
    extra = {'relation': 'SAME', 'existing_id': ident, 'existing_version': row['version']} if relation == 'SAME' else {}
    assert apply_deep(env.job, section, candidate(**extra), 'again-1')['status'] == 'same'
    assert env.db.read(project, agent, ident, touch=False)['used_at']


def test_model_result_rides_only_when_the_screen_preview_differs():
    from ibl_result_transport import with_model_result
    whole = json.dumps({'success': True, 'value': 'x' * 4000})
    preview = whole[:3000] + '...'
    with pytest.raises(ValueError):
        json.loads(preview)
    event = with_model_result({'type': 'tool_result', 'result': preview}, whole)
    assert json.loads(event['model_result'])['success'] is True
    same = with_model_result({'type': 'tool_result', 'result': whole}, whole)
    assert 'model_result' not in same
