"""마법책 선택도 현재 describe 계약·권한을 소비한다."""
import json
import xml.etree.ElementTree as ET

import boot_paths  # noqa: F401
import pytest

from ibl_usage_rag import build_execution_memory_from_hint
from model_result_view import describe_actions


@pytest.mark.parametrize('name', ['table:filter', 'table:select', 'table:compute', 'table:each', 'self:write'])
def test_selected_action_uses_current_description_and_contract(name):
    xml, score, code = build_execution_memory_from_hint(name, {'table', 'self'})
    selected = ET.fromstring(xml).find('user_selected_action')
    assert selected.attrib['edition'] == '2'
    assert score == 1.0 and code == '[' + name + ']'
    taught = json.loads(selected.attrib['contract'])
    current = describe_actions([name], {'table', 'self'}, edition=2)['actions'][0]['definition']
    assert taught == {key: current[key] for key in taught}
    assert taught['callable_contract'] == current['callable_contract']
    assert taught['target_description']
    assert '$return' not in xml
    assert '반환 목록은 자동으로 합쳐진다' not in xml
    assert '기본 20' not in xml
    if name == 'table:filter':
        assert 'context:' not in json.dumps(taught, ensure_ascii=False)
        assert taught['callable_contract']['params']['where'] == 'Callable'
    if name == 'self:write':
        assert taught['callable_contract']['params']['content'] == 'Text|List<Record>'
        assert '$문서.text' in taught['target_description']
        assert '$본.items' not in xml and 'message 있으면 산문' not in xml


@pytest.mark.parametrize('name', ['', 'invalid', 'missing:action', 'sense:search'])
def test_unavailable_hint_falls_back_without_injecting_raw_metadata(name):
    assert build_execution_memory_from_hint(name, {'self'}) == ('', 0.0, '')


def test_inactive_action_is_not_taught(monkeypatch):
    import ibl_registry
    monkeypatch.setattr(ibl_registry, 'self_can_run', lambda *a: False)
    assert build_execution_memory_from_hint('table:filter', {'table'}) == ('', 0.0, '')


def test_hint_xml_preserves_contract_text(monkeypatch):
    import model_result_view
    expected = {'description': 'A & B < C "인용"', 'target_description': "x's text",
                'callable_contract': {'params': {'x': 'Text'}}}
    monkeypatch.setattr(model_result_view, 'describe_actions',
                        lambda *a, **kw: {'actions': [{'definition': expected}]})
    xml, _, _ = build_execution_memory_from_hint('test:action')
    assert json.loads(ET.fromstring(xml).find('user_selected_action').attrib['contract']) == expected


def test_selected_action_keeps_call_example_observation_and_guide(monkeypatch):
    import model_result_view
    definition = {'callable_contract': {'params': {'request': 'Record'}},
                  'authoring_examples': ['[self:demo]{request:{mode:"read"}}'],
                  'observed_returns': {'keys': ['actual']}, 'observed_note': '관측이며 보장 아님'}
    briefs = [{'file': 'demo.md', 'content_hash': 'edition',
               'text': '입력 <요청> & 결과 확인. 모호한 변경은 재전송하지 않는다.'}]
    monkeypatch.setattr(model_result_view, 'describe_actions', lambda *a, **kw: {
        'actions': [{'definition': definition}], 'control_briefs': briefs})
    xml, _, _ = build_execution_memory_from_hint('self:demo')
    taught = json.loads(ET.fromstring(xml).find('user_selected_action').attrib['contract'])
    assert taught == {**definition, 'control_briefs': briefs}
    assert '빠진 인수·조건만 추가 조회' in ET.fromstring(xml).attrib['note']


def test_denied_selected_action_does_not_expose_a_guide(monkeypatch):
    import model_result_view
    monkeypatch.setattr(model_result_view, 'describe_actions', lambda *a, **kw: {
        'actions': [{'error': 'denied'}], 'control_briefs': [{'text': 'must not be shown'}]})
    assert build_execution_memory_from_hint('self:demo') == ('', 0.0, '')


def test_browser_selection_keeps_current_published_call_brief():
    described = describe_actions(['limbs:browser'], {'limbs'}, edition=2)
    xml, _, _ = build_execution_memory_from_hint('limbs:browser', {'limbs'})
    taught = json.loads(ET.fromstring(xml).find('user_selected_action').attrib['contract'])
    assert taught['control_briefs'] == described['control_briefs']
    assert any(b['file'] == 'browser_action.md' for b in taught['control_briefs'])


@pytest.mark.parametrize('think', [False, True])
def test_explicit_choice_change_cancel_and_permission_survive_executor_refresh(monkeypatch, think):
    from types import SimpleNamespace
    import associative_recall as recall
    import ibl_usage_rag
    from agent_pipeline import CognitivePipelineMixin
    runner = SimpleNamespace(config={}, ai=SimpleNamespace(_provider=None), _load_role=lambda: '')
    runner._build_system_prompt_split = lambda role, framing, memory: ('stable', memory)
    monkeypatch.setattr(recall, '_allowed_set', lambda _: {'table'})
    monkeypatch.setattr(recall, 'HIPPOCAMPUS_AUTO', True)   # 2026-11-29부터 꺼져 있다 — 고르지 않은 턴의 회상도 함께 본다
    monkeypatch.setattr(ibl_usage_rag, 'build_execution_memory_detail', lambda *a, **kw: {
        'xml': '', 'top_score': 0, 'top_code': '', 'presented': []})
    framing = {'task_framing': '사용자 선택 실행', 'capability_focus': {
        'highlight_actions': ['sense:unselected_marker'], 'hint': ''}} if think else None
    for selected in ['table:select', 'table:filter', None, 'sense:search', 'table:missing']:
        req = recall.RecallRequest(runner, '이걸로 처리해줘', [], action_hint=selected)
        block = recall._hippocampus(req, recall.Recall(req))
        result = CognitivePipelineMixin._refresh_execution_prompt(runner, req.message, framing, block.text)
        assert 'sense:unselected_marker' not in result
        if selected in ('table:select', 'table:filter'):
            assert f'action="[{selected}]"' in result and 'callable_contract' in result
        else:
            assert 'user_selected_action' not in result


if __name__ == '__main__':
    import sys
    raise SystemExit(pytest.main([__file__] + sys.argv[1:]))


@pytest.mark.parametrize('channel', ['words', 'phrases'])
def test_reference_identity_survives_both_recall_channels(channel):
    from types import SimpleNamespace
    from ibl_usage_rag import _exec_detail
    ref = {'scope_id': 'scope', 'function_id': 'function', 'revision': 'revision'}
    row = SimpleNamespace(id=1, ibl_code='[fn:value]{}', alias='value',
                          provenance=json.dumps({'function_ref': ref}))
    detail = _exec_detail('', 0, '', **{channel: [row]})
    assert detail['presented'][0]['function_ref'] == ref
