"""묶음 재등록은 사람이 고른 소개 선정을 보존하고, 시드가 명시한 선정만 적용한다."""
import json
import sys
from pathlib import Path

import boot_paths  # noqa: F401
import pytest

ROOT = Path(__file__).resolve().parents[1]


def _seed_folder(tmp_path, monkeypatch, rows):
    monkeypatch.syspath_prepend(str(ROOT / 'scripts'))
    import register_webapp_idioms as registration
    folder = tmp_path / 'data/idioms'
    folder.mkdir(parents=True)
    (folder / 'fixture_seeds.json').write_text(json.dumps(rows, ensure_ascii=False))
    monkeypatch.setattr(registration, 'ROOT', tmp_path)
    return registration


@pytest.mark.parametrize('selection,expected', [(None, True), (True, True), (False, False)])
def test_seed_registration_preserves_or_explicitly_changes_selection(tmp_path, monkeypatch, selection, expected):
    import function_exposure
    import function_library
    seed = {'alias': '재등록선정', 'intent': '명시적으로 선택한 관용구 소개를 재등록할 때',
            'ibl_code': '#!ibl edition=2\n[def:재등록선정](){return 1}'}
    function_library.register(seed['alias'], seed['ibl_code'], seed['intent'])
    function_exposure.introduce(seed['alias'], topic='검증')
    if selection is not None:
        seed['always_on'] = selection
    registration = _seed_folder(tmp_path, monkeypatch, [seed])
    out = registration.register(apply=True, seed_file='fixture_seeds.json')
    assert out['added'] == [] and out['revised'] == []
    assert (seed['alias'] in out['introduced']) is expected
    assert (seed['alias'] in function_exposure.names()) is expected
    if expected:
        assert function_exposure.load()[seed['alias']]['topic'] == '검증'   # 사람이 고른 가지를 덮지 않는다


def test_new_seed_is_registered_and_introduced_only_when_the_seed_says_so(tmp_path, monkeypatch):
    import function_exposure
    import function_store
    rows = [
        {'alias': '새소개', 'intent': '시드가 소개를 명시한 새 관용구를 등록할 때', 'topic': '검증', 'always_on': True,
         'ibl_code': '#!ibl edition=2\n[def:새소개](){return 1}'},
        {'alias': '새등록만', 'intent': '소개를 명시하지 않은 새 관용구를 등록할 때',
         'ibl_code': '#!ibl edition=2\n[def:새등록만](){return 2}'},
        {'intent': '호출 예문은 검사만 한다', 'ibl_code': '#!ibl edition=2\nreturn [fn:새소개]{}'},
    ]
    registration = _seed_folder(tmp_path, monkeypatch, rows)
    assert registration.register(seed_file='fixture_seeds.json') == {'validated': 3, 'changed': False}
    assert function_store.resolve('새소개', include_inactive=True) is None      # 검사만으로는 아무것도 쓰지 않는다
    out = registration.register(apply=True, seed_file='fixture_seeds.json')
    assert out == {'added': ['새소개', '새등록만'], 'revised': [], 'introduced': ['새소개']}
    assert function_exposure.load()['새소개'] == {'topic': '검증', 'when': rows[0]['intent']}
    assert function_store.resolve('새등록만')['source'] == rows[1]['ibl_code']
    # 두 번째 적용은 아무것도 바꾸지 않는다.
    assert registration.register(apply=True, seed_file='fixture_seeds.json')['added'] == []


def test_batch_revision_checks_new_dependency_source_and_needs_an_explicit_reason(tmp_path, monkeypatch):
    import function_library
    import function_store
    old = '#!ibl edition=2\n[def:등록하위]($값){return $값}'
    function_library.register('등록하위', old)
    assert '등록하위' in function_library.definitions().interfaces
    rows = [
        {'alias': '등록하위', 'intent': '새 인자를 가진 하위 함수',
         'ibl_code': '#!ibl edition=2\n[def:등록하위]($값,$추가=0){return $값+$추가}'},
        {'alias': '등록상위', 'intent': '개정한 하위 함수의 새 인자를 쓰는 상위 함수',
         'ibl_code': '#!ibl edition=2\n[def:등록상위](){return [fn:등록하위]{값:1,추가:2}}'},
    ]
    registration = _seed_folder(tmp_path, monkeypatch, rows)
    with pytest.raises(ValueError, match='명시적 개정'):
        registration.register(seed_file='fixture_seeds.json')
    reason = '하위 함수에 선택 인자를 더함 — 기존 호출은 그대로 통과'
    # 상위 함수는 같은 묶음의 새 하위 정의로 검사된다(옛 정의로는 추가 인자가 없어 거절됐을 것).
    assert registration.register(seed_file='fixture_seeds.json', revise_reason=reason) == {'validated': 2, 'changed': False}
    assert function_library.definitions()['등록하위'] == old
    before = function_store.resolve('등록하위')
    out = registration.register(apply=True, seed_file='fixture_seeds.json', revise_reason=reason)
    assert out['revised'] == ['등록하위'] and out['added'] == ['등록상위']
    after = function_store.resolve('등록하위')
    assert after['source'] == rows[0]['ibl_code'] and after['function_id'] == before['function_id']
    # 옛 판본은 원장에 남는다.
    assert function_store.revision(before['function_id'], before['revision'])['source'] == old


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
