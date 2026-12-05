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
