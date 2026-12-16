"""소개 선정(function_exposure)은 현재 활성 함수의 계약으로 전달된다."""
import sys
from pathlib import Path

import boot_paths  # noqa: F401
import pytest

import ibl_access
from test_function_support import current_source, register_fixture_dependencies

ROOT = Path(__file__).resolve().parents[1]
NAMES = {'좁혀서읽기', '주소마다읽기', '열추려보기', '정렬해추리기', '본문에서찾기', '주소별발췌'}


@pytest.fixture
def selected(tmp_path, monkeypatch):
    from function_library import register
    import runtime_utils
    import ibl_v2_adapters
    import ibl_registry

    registry = ibl_v2_adapters.load_registry()
    monkeypatch.setattr(ibl_v2_adapters, 'load_registry', lambda *a, **k: registry)
    monkeypatch.setattr(runtime_utils, 'get_base_path', lambda: tmp_path)
    monkeypatch.setattr(ibl_registry, 'code_is_own', lambda code: True)

    folder = tmp_path / 'data/idioms'
    folder.mkdir(parents=True)
    (folder / 'current_call_lessons.json').write_bytes(
        (ROOT / 'data/idioms/current_call_lessons.json').read_bytes())
    import function_exposure
    for name in sorted(NAMES):
        source = current_source(name)
        register_fixture_dependencies(source)
        register(name, source)
        function_exposure.introduce(name, topic='검증')
    monkeypatch.setattr(ibl_access, '_get_nodes_path', lambda: ROOT / 'data/ibl_nodes.yaml')
    monkeypatch.setattr(ibl_access, '_idioms_cache', {'text': None, 't': 0, 'key': None})
    return function_exposure.path()


def test_selection_reaches_environment_with_current_contracts(selected):
    before = selected.read_bytes()
    text = ibl_access.build_environment()
    assert ibl_access.exposed_idiom_names(None) == NAMES
    for name in NAMES:
        assert f'[fn:{name}]' in text
    assert '대상은 {url,pattern,context?,limit?} 목록' in text
    assert '[fn:주소별발췌]{대상:' in text
    assert selected.read_bytes() == before
    hidden = ibl_access.build_environment(expose_idioms=False)
    assert '<ibl_idioms' not in hidden and '↳ 관용구' not in hidden


def test_inactive_function_and_unselected_name_stay_hidden(selected):
    from function_library import register, retire
    retire('주소별발췌')
    register('비선정함수', '#!ibl edition=2\n[def:비선정함수](){return 1}')
    names = ibl_access.exposed_idiom_names(None)
    assert names == NAMES - {'주소별발췌'}


def test_node_scope_still_applies(selected):
    scoped = ibl_access.exposed_idiom_names({'self', 'table'})
    assert '주소마다읽기' not in scoped
    assert {'열추려보기', '정렬해추리기'} <= scoped


def test_demote_and_promote_change_selection_and_refresh_cached_map(selected, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / 'scripts'))
    import function_exposure
    import function_store
    import register_idiom

    assert '주소별발췌' in ibl_access.exposed_idiom_names(None)
    before = function_store.resolve('주소별발췌')['revision']
    assert register_idiom._promote('주소별발췌', False) == 0
    assert '주소별발췌' not in ibl_access.exposed_idiom_names(None)
    assert '주소별발췌' not in function_exposure.names()
    # 선정을 바꿔도 정의 판본은 그대로다.
    assert function_store.resolve('주소별발췌')['revision'] == before
    assert register_idiom._promote('주소별발췌', True, when='여러 주소에서 주소별 조건으로 본문을 발췌할 때', topic='검증') == 0
    assert '주소별발췌' in ibl_access.exposed_idiom_names(None)


def test_body_without_own_selection_reads_the_shipped_default(selected, monkeypatch, tmp_path):
    """한 번도 고르지 않은 몸은 배포 기본 선정을 읽고, 처음 고르는 순간 거기서 출발한 자기 파일이 생긴다."""
    import function_exposure
    selected.unlink()
    default = tmp_path / 'data/idioms/introduced.json'
    default.write_text('{"schema": 1, "names": {"열추려보기": {"topic": "기본", "when": ""}}}', encoding='utf-8')
    assert function_exposure.names() == {'열추려보기'}
    assert ibl_access.exposed_idiom_names(None) == {'열추려보기'}
    function_exposure.withdraw('없는이름')
    assert selected.exists() and function_exposure.names() == {'열추려보기'}
    function_exposure.withdraw('열추려보기')
    assert function_exposure.names() == frozenset() and ibl_access.exposed_idiom_names(None) == frozenset()


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))


@pytest.mark.parametrize("returns, expected", [
    ("Record⟨관측: items·count·source_ref⟩", "Record⟨관측⟩"),
    ("List<Record⟨관측: text·url⟩>", "List<Record⟨관측⟩>"),
    ("Record{items: List<Text>}", "Record{items: List<Text>}"),
])
def test_compact_map_preserves_shape_and_input_conditions(returns, expected):
    from ibl_signature_slot import signature_of
    source = '#!ibl edition=2\n[def:조사]($목록,$개수){return $목록}'
    signature = signature_of(source)
    row = ('실패 행을 보존하며 목록을 읽을 때', source, 17, 2, '수집', '조사', returns, signature)
    lesson = {'inputs': '개수는 0 이상. 실패·부분 결과를 보존한다.',
              'example': 'return [fn:조사]{목록:[],개수:0}'}
    lines = ibl_access._idiom_lines(row, lesson, authoring=True)
    text = '\n'.join(lines)
    assert f'→ {expected}' in text
    assert '[fn:조사]{목록: "…", 개수: "…"}' in text
    assert '언제: 실패 행을 보존하며 목록을 읽을 때' in text
    assert '연결: 앞 값 → 목록' in text
    assert lesson['inputs'] in text
    assert not any(label in text for label in ('골격:', '조합 예:', '사용 19회'))
    assert ibl_access._anchor_line(row) == '    ↳ 관용구 [fn:조사] (호출·용도: ibl_idioms)'


def test_compact_map_does_not_guess_unknown_signature():
    row = ('용도', '', 0, 0, '기타', '미상', '', None)
    text = '\n'.join(ibl_access._idiom_lines(row))
    assert '[fn:미상] — 서명 미상, describe로 인자 확인' in text
    assert '연결:' not in text


def _contract(code):
    from ibl_v2_compile import compile_program
    from ibl_v2_types import describe_type
    plan = compile_program('#!ibl edition=2\n' + code)
    assert not plan.issues, plan.issues
    return describe_type(plan.result_type)


def test_result_shape_reads_keys_and_row_columns_from_the_definition():
    """본문이 글자로 정한 결과 키와 목록 필드의 행 열 — 12-11 [fn:검색묶음추리기] queries 행의 꼴."""
    keys, rows, partial = ibl_access.result_shape(_contract(
        'return {ok:true,items:[{title:"t",url:"u",dates:{date:null}}],'
        'queries:[{query:{source:"s",query:"q"},ok:true,received:1}],failed:0}'))
    assert keys == ['ok', 'items', 'queries', 'failed']
    assert rows == {'items': ['title', 'url', 'dates'], 'queries': ['query', 'ok', 'received']}
    assert partial == set()


def test_result_shape_merges_branches_and_skips_rows_the_definition_does_not_know():
    union = {'type': 'Union', 'alternatives': [
        {'type': 'Record', 'open': False, 'fields': {
            'ok': {'type': 'Bool'},
            'items': {'type': 'List', 'item': {'type': 'Unknown'}},
            'sources': {'type': 'List', 'item': {'type': 'Record', 'open': True, 'fields': {'url': {'type': 'Text'}}}}}},
        {'type': 'Record', 'open': True, 'fields': {'ok': {'type': 'Bool'}, 'error': {'type': 'Text'}}}]}
    keys, rows, partial = ibl_access.result_shape(union)
    assert keys == ['ok', 'items', 'sources', 'error']
    assert rows == {'sources': ['url']}          # 스크립트가 만든 items 행은 본문이 모른다 → 싣지 않는다
    assert partial == {None, 'sources'}
    assert ibl_access.result_shape({'type': 'Unknown'}) == ([], {}, set())
    assert ibl_access.result_shape(None) == ([], {}, set())
    assert ibl_access.result_shape(_contract('return [{a:1,b:2}]')) == ([], {'': ['a', 'b']}, set())


def test_idiom_line_carries_declared_keys_and_rows_instead_of_the_observed_mark():
    from ibl_signature_slot import signature_of
    source = '#!ibl edition=2\n[def:조사]($목록,$개수){return $목록}'
    row = ('뜻', source, 3, 0, '수집', '조사', 'Record⟨관측: ok·items⟩', signature_of(source))
    declared = (['ok', 'items', 'queries'], {'items': ['title', 'url'], 'queries': ['query', 'ok']}, {None})
    text = '\n'.join(ibl_access._idiom_lines(row, {'inputs': '입력 조건'}, authoring=True, declared=declared))
    assert '→ Record⟨키: ok·items·queries…⟩' in text and '⟨관측' not in text
    assert '  행: items⟨열: title·url⟩ · queries⟨열: query·ok⟩' in text
    assert text.index('  행:') < text.index('  입력: 입력 조건')
    listed = '\n'.join(ibl_access._idiom_lines(row, declared=([], {'': ['a', 'b']}, {''})))
    assert '→ List<Record⟨열: a·b…⟩>' in listed and '  행:' not in listed
    # 본문이 정한 것이 없으면 종전대로 관측 표지만 남긴다.
    assert '→ Record⟨관측⟩' in '\n'.join(ibl_access._idiom_lines(row))


def test_map_derives_shape_from_the_registered_definition(selected):
    """등록된 정의에서 바로 뽑는다 — 실행 실적이 없어도, 교재가 열을 말하지 않아도 지도에 실린다."""
    import function_exposure
    from function_library import register
    import hashlib
    import json
    import runtime_utils
    source = '#!ibl edition=2\n[def:모양시험]($목록){return {ok:true,queries:[{query:$목록,shown:1}]}}'
    register('모양시험', source, '모양 시험')
    path = runtime_utils.get_base_path() / 'data/idioms/current_call_lessons.json'
    lessons = json.loads(path.read_text())
    lessons['idioms'].append({'name': '모양시험', 'source_edition': 2, 'inputs': '목록',
                              'source_sha256': hashlib.sha256(source.strip().encode()).hexdigest()})
    path.write_text(json.dumps(lessons, ensure_ascii=False))
    function_exposure.introduce('모양시험', topic='시험')
    ibl_access._idioms_cache.update(t=0.0, key=None)
    text = ibl_access.idioms_map(None)
    assert '[fn:모양시험]{목록: "…"} → Record⟨키: ok·queries⟩' in text
    assert '  행: queries⟨열: query·shown⟩' in text
