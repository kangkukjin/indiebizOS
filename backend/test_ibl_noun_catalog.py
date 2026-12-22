"""항상 보이는 명사 사전 — 이름은 하나도 빠지지 않는다 (설계서 §5)."""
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
