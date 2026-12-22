"""항상 보이는 명사 사전 — 고른 명사만 서고, 선 이름은 빠지지 않는다 (설계서 §5·§20)."""
import pytest

import boot_paths  # noqa: F401
from noun_catalog import render


def rows(count, note=60):
    return [{'name': f'명사{n}', 'roles': {'앞': ['논문'], '뒤': ['사람']}, 'gives': {'앞': ['논문'], '뒤': ['사람']},
             'needs': [], 'either': False, 'params': ['일수=30'], 'columns': ['날짜'], 'note': '설' * note} for n in range(count)]


def test_every_name_stays_when_the_block_is_too_long():
    text = render(rows(150), {}, {})
    assert all(f'명사{n}(' in text for n in range(150))
    assert text.count('설' * 60) < 150 and '줄' in text          # 줄였다고 말한다


def test_descriptions_go_before_ordinary_arguments():
    text = render(rows(60), {}, {}, budget=4000)
    assert '설' * 60 not in text or '일수=30' in text
    assert '명사59(' in text


def test_what_can_be_done_with_a_kind_is_shown_even_without_nouns():
    assert 'sense:crawl' in render([], {'웹문서': ['sense:crawl{url}']}, {})


def test_nouns_are_on_every_surface(monkeypatch):
    import ibl_access
    import noun_catalog
    monkeypatch.setattr(noun_catalog, 'nouns_map', lambda *a, **k: '<ibl_nouns>열람(자료:문서)</ibl_nouns>')
    for compact in (True, False):
        for idioms in (True, False):
            assert '열람(자료:문서)' in ibl_access.build_environment(compact=compact, expose_idioms=idioms)
    assert '열람(자료:문서)' in ibl_access.build_planning_environment(expose_idioms=False)
    for planning in (True, False):
        assert '열람' in ibl_access.planning_catalog(planning=planning, expose_idioms=False)['available_nouns']


def test_shipped_nouns_say_what_they_cover():
    """배포 명사는 어느 기록을 어디까지 담는지 사전에 보인다. 없으면 모델이 범위를 확인하러 원장을 뒤진다(2026-12-22 예행)."""
    import json
    from pathlib import Path
    from function_install import installed_sources
    root = Path(__file__).resolve().parents[1]
    shipped = {e['name']: e for e in installed_sources(root) if e['name'].startswith('noun:')}
    assert shipped and len(shipped) == sum(k.startswith('noun:') for k in json.loads((root / 'data/idioms/installed.json').read_text()))
    assert not [name for name, entry in shipped.items() if not entry['description']]


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    import function_store
    import workflow_store
    home = tmp_path / 'workflows'
    home.mkdir()
    monkeypatch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setattr(function_store, '_root_provider', lambda for_write=False: home)
    monkeypatch.setattr(workflow_store, '_get_workflows_path', lambda: home)
    return home


SAVED = '[noun:업무말]($자료:"논문"=null):{뜻:"한 업무의 명사"} { return [{자료:thing("논문","a")}] }'


def test_a_saved_noun_is_callable_but_not_listed_until_chosen(ledger):
    """저장은 노출이 아니다 — 사람이 고른 이름만 모든 대화의 사전에 선다."""
    import function_exposure
    from ibl_v2_store import action, describe
    from noun_catalog import nouns_map
    out = action('save', {'code': SAVED}, '.')
    assert out['success'] and '가이드' in out['exposure']
    assert '업무말(' not in nouns_map() and 'callable_contract' in describe('noun:업무말')
    function_exposure.introduce('noun:업무말')
    assert '업무말(' in nouns_map()
    assert 'exposure' not in action('save', {'code': SAVED.replace('한 업무의', '어느 일의')}, '.')
    function_exposure.withdraw('noun:업무말')
    assert '업무말(' not in nouns_map()


def test_choosing_nouns_and_idioms_does_not_disturb_the_other(ledger):
    import function_exposure as chosen
    shipped = chosen.noun_names()
    assert shipped                                        # 고른 적 없는 몸은 배포 기본 선정을 읽는다
    before = chosen.names()
    chosen.introduce('새관용구', when='시험')
    assert chosen.noun_names() == shipped                 # 관용구만 고른 몸도 명사는 기본 선정이다
    chosen.introduce('noun:업무말')
    assert chosen.noun_names() == shipped | {'업무말'} and chosen.names() == before | {'새관용구'}
    chosen.withdraw('새관용구')
    assert chosen.noun_names() == shipped | {'업무말'}
    for name in chosen.noun_names():
        chosen.withdraw('noun:' + name)
    assert chosen.noun_names() == frozenset()             # 모두 내린 것은 고르지 않은 것과 다르다


def test_every_shipped_noun_is_listed_or_named_in_a_guide():
    """상시 사전에 없는 배포 명사는 어느 가이드가 이름을 대야 한다. 아니면 아무도 있는 줄 모른다."""
    import json
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    shipped = {k[5:] for k in json.loads((root / 'data/idioms/installed.json').read_text()) if k.startswith('noun:')}
    listed = set(json.loads((root / 'data/idioms/introduced.json').read_text())['nouns'])
    named = {n for g in (root / 'data/guides').glob('*.md') if g.name != 'ibl_nouns.md'
             for n in re.findall(r'\[noun:([^\]@]+)\]', g.read_text())}
    assert listed <= shipped and not shipped - listed - named
