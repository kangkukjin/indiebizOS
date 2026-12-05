"""Current calls must see their resolved contract, not old same-name evidence."""
import boot_paths  # noqa: F401
import hashlib
import json
from pathlib import Path

import pytest
import ibl_access
from test_ibl_v2_assets import memory  # noqa: F401 — isolated DB/FTS/vector fixture
from ibl_v2_compile import compile_program

ROOT = Path(__file__).resolve().parents[1]
LESSONS = json.loads((ROOT / 'data/idioms/current_call_lessons.json').read_text())['idioms']


def test_revised_definition_does_not_inherit_earlier_success():
    """실적은 판본마다 따로 쌓인다 — 개정한 본문에 옛 본문의 성공을 옮기지 않는다."""
    import function_exposure
    from capability_history import record_function_call
    from function_library import register
    from function_store import reference, resolve
    first = '#!ibl edition=2\n[def:f]($목록){return $목록}'
    register('f', first, '옛 뜻')
    record_function_call(reference(resolve('f')), 'earlier-success', 'call', success=True,
                         dependency_revision='fixture', source_complete=True)
    function_exposure.introduce('f', topic='목록')
    assert ibl_access._current_idiom_rows(function_exposure.load())[0][2:4] == (1, 0)
    second = '#!ibl edition=2\n[def:f]($목록){return [$목록]}'
    register('f', second, '현재 뜻', expected_revision=resolve('f')['revision'], reason='시험 개정')
    row = ibl_access._current_idiom_rows(function_exposure.load())[0]
    assert row[0] == '현재 뜻' and row[1] == second and row[2:4] == (0, 0)


def test_current_pipe_slot_disallows_duplicate_argument():
    code = '#!ibl edition=2\n[def:f]($목록,$개수){return $목록}'
    assert '목록' in ibl_access._authoring_pipe_note(code)
    assert '동시 명시 금지' in ibl_access._authoring_pipe_note(code)
    plan = compile_program(code + '\n[] >> [fn:f]{목록:[],개수:0}')
    assert any(i['code'] == 'PIPE_COLLISION' for i in plan.issues)


def test_changed_definition_hides_stale_lesson():
    source = '#!ibl edition=2\n[def:f]($목록){return $목록}'
    lesson = {'source_edition': 2, 'source_sha256': hashlib.sha256(source.encode()).hexdigest()}
    assert ibl_access._current_lesson(lesson, source) == lesson
    assert ibl_access._current_lesson(lesson, source + '\n') == lesson
    assert ibl_access._current_lesson(lesson, source + '; [self:read]{path:"x"}') == {}


def test_map_keeps_input_contract_without_inlining_example():
    source = '#!ibl edition=2\n[def:f]($목록){return $목록}'
    r = ('뜻', source, 0, 0, '목록', 'f', 'List', '목록')
    lines = ibl_access._idiom_lines(r, {'inputs': '목록', 'example': '#!ibl edition=2\nreturn [fn:f]{목록:[]}'}, authoring=True)
    assert '  입력: 목록' in lines
    assert not any('조합 예:' in line or '#!ibl' in line for line in lines)


@pytest.mark.parametrize('lesson', LESSONS, ids=lambda x: x['name'])
def test_current_call_examples_compile_against_current_definitions(lesson):
    from test_function_support import current_source
    from ibl_v2_adapters import load_registry
    source=current_source(lesson['name'])
    assert lesson['source_edition']==2
    assert hashlib.sha256(source.strip().encode()).hexdigest()==lesson['source_sha256']
    plan=compile_program(lesson['example'],load_registry(),definitions={name:current_source(name) for name in ('위치마다읽기','본문에서찾기',lesson['name'])})
    assert not plan.issues,plan.report()


def test_native_body_returns_matches_and_separates_execution_evidence(memory,tmp_path):
    from ibl_v2_entry import handle_request
    from test_function_support import current_source
    from function_library import register
    lesson=next(row for row in LESSONS if row['name']=='본문에서찾기')
    register('본문에서찾기',current_source('본문에서찾기'))
    result=handle_request({'edition':2,'code':lesson['example']},str(tmp_path))
    assert result['success'],result
    value=result['value']
    assert [r['text'] for r in value['items']]==['앞 문단','핵심 근거']
    assert all(r['url']=='https://example.com/' for r in value['items'])
    assert 'match_info' in value and 'results' not in value
    assert any(e['kind']=='function_result' for e in result['evidence'])
    assert any(e['kind']=='invoke' and e.get('action')=='self:script' for e in result['evidence'])


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__]))


