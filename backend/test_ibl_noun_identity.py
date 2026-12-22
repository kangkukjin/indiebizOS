"""물은 번호와 원천이 준 번호가 달라도 한 사물이다 · 원천이 모르는 대상은 0건과 다르다 (설계서 §17)."""
import importlib.util
from dataclasses import replace
from pathlib import Path

import pytest

import boot_paths  # noqa: F401
import noun_observations as ledger
from ibl_v2_adapters import load_registry
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime
from test_ibl_noun_sources import WORK

SPEC = load_registry()['sense:paper']
ROWS = [('10.1/a', 'W1', ['A1', 'A2']), ('10.1/b', 'W2', ['A2'])]


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(tmp_path))
    state = {'speaks': True, 'calls': []}

    def search(runtime, args, **_):
        listed = lambda key: None if args.get(key) is None else [args[key]] if isinstance(args[key], str) else args[key]
        papers, authors = listed('paper_id'), listed('author_id')
        state['calls'].append((papers, authors))
        real = {**{w: p for p, w, _ in ROWS}, **{p: p for p, _, _ in ROWS}}
        wanted = None if papers is None else {real.get(p.lower() if p.startswith('10.') else p) for p in papers}
        items = [{'paper_id': p, 'title': p, 'author_refs': [{'id': a, 'name': a} for a in refs]} for p, _, refs in ROWS
                 if (wanted is None or p in wanted) and (authors is None or set(refs) & set(authors))]
        told = {}
        if papers:
            told['paper_id'] = {p: real.get(p.lower() if p.startswith('10.') else p) for p in papers}
        if authors:
            told['author_id'] = {a: a if a in ('A1', 'A2', 'A3') else None for a in authors}
        return {'success': True, 'items': items, 'count': len(items), **({'identified': told} if state['speaks'] else {})}

    def run(code, prelude=WORK):
        plan = compile_program(prelude + code, {'sense:paper': replace(SPEC, run=search)}, definitions={})
        assert not plan.issues, plan.issues
        run.out = out = Runtime(plan).run()
        return out['value'] if out['success'] else out['diagnostic']['code']
    run.state = state
    return run


def count(role, kind, ident, out):
    return f'$r=[noun:저작]{{{role}:thing("{kind}","{ident}")}}.{out}; return [len($r.items),$r.source_complete]'


@pytest.mark.parametrize('ident', ['10.1/a', '10.1/A', 'W1'])
def test_every_spelling_of_one_thing_gives_one_answer(world, ident):
    assert world(count('논문', '논문', ident, '저자')) == [2, True] and 'not_found' not in world.out


def test_no_relation_and_no_such_thing_are_different_answers(world):
    assert world(count('저자', '사람', 'A3', '논문')) == [0, True] and 'not_found' not in world.out
    assert world(count('논문', '논문', '10.9/none', '저자')) == [0, False]
    assert world.out['not_found']['items'] == [{'kind': '논문', 'id': '10.9/none', 'action': 'sense:paper', 'found': False}]
    assert world('return [noun:저작]{저자:none([noun:저작]{논문:thing("논문","W9")}.저자),논문:thing("논문","W1")}.논문') == 'INCOMPLETE_NONE'
    assert world.out['not_found']['count'] == 1      # 멈춘 답에도 까닭이 실린다


def test_a_source_that_does_not_say_is_not_taken_as_none(world):
    world.state['speaks'] = False
    assert world(count('저자', '사람', 'A3', '논문')) == [0, False]
    assert world.out['not_found']['items'][0]['found'] is None
    ledger.record('저작', ('논문', '저자'), [{'논문': {'kind': '논문', 'id': 'x'}, '저자': {'kind': '사람', 'id': 'A3'}}], action='t')
    assert world(count('저자', '사람', 'A3', '논문')) == [0, True]        # 이 원천에서 본 적이 있다


def test_a_typed_spelling_is_the_same_thing_everywhere_it_is_compared(world):
    p = '$p=thing("논문","W1"); $a=[noun:저작]{논문:$p}; '
    assert world(p + 'return [$a.items[0].논문 == $p, $a.items[0].논문 != $p, $p in $a.논문]') == [True, False, True]
    assert world(p + 'return map(difference([noun:저작]{저자:$a.저자}.논문,$p).items,($t)=>$t.id)') == ['10.1/b']
    assert world(p + 'return [len(why($a,$p)),len(why($a.저자,thing("사람","A1")))]') == [2, 1]
    assert world('return map([noun:저작]{논문:every([thing("논문","W1"),thing("논문","10.1/a"),thing("논문","W2")])}.저자.items,($t)=>$t.id)') == ['A2']
    assert world('return map([noun:저작]{논문:atleast(1,thing("논문","W1"))}.저자.items,($t)=>$t.id)') == ['A1', 'A2']


def test_what_was_learned_holds_in_the_next_run_and_in_the_past(world):
    world(count('논문', '논문', 'W1', '저자'))
    world.state['calls'].clear()
    assert world('return len([noun:저작]{논문:thing("논문","W1"),known_at:"2099-01-01"}.items)') == 2 and not world.state['calls']
    world(count('논문', '논문', 'W1', '저자'))
    assert world.state['calls'] == [(['10.1/a'], None)]              # 다음에는 원천의 식별자로 묻는다
    assert world('[suppose:{저작:{remove:[{논문:thing("논문","W1")}]}}]{ return len([noun:저작]{논문:thing("논문","10.1/a")}.items) }') == 0


def test_a_spelling_is_a_name_not_another_thing(world):
    ledger.spell('논문', {'W1': '10.1/a', '10.1/A': '10.1/a'}, action='t')
    assert ledger.groups()['논문', 'W1'] == ('10.1/a', ['10.1/a'])
    ledger.join('논문', ['W1', '10.1/z'], said_by='주인', basis='같은 글')
    assert ledger.groups()['논문', '10.1/A'] == ('10.1/a', ['10.1/a', '10.1/z'])
    assert ledger.links('논문')[0]['a'] == '10.1/a'                    # 사람이 어느 꼴로 말했든 원천의 식별자에 적는다
    assert ledger.split('논문', ['10.1/A', '10.1/z']) == 1
    assert ledger.groups()['논문', '10.1/A'] == ('10.1/a', ['10.1/a'])


def test_someone_with_no_ledger_still_gets_one_answer(world, monkeypatch):
    monkeypatch.setattr(ledger, 'path', lambda: None)
    assert world(count('논문', '논문', 'W1', '저자')) == [2, True]


# ── 논문 도구: 물은 번호를 알아보았는가 ───────────────────────────────────────
@pytest.fixture
def study(monkeypatch):
    place = Path(__file__).resolve().parents[1] / 'data/packages/installed/tools/study/handler.py'
    spec = importlib.util.spec_from_file_location('study_identity_probe', place)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    work = {'id': 'https://openalex.org/W1', 'doi': 'https://doi.org/10.1/A', 'ids': {'pmid': 'https://pubmed.ncbi.nlm.nih.gov/7'}, 'title': 't',
            'authorships': [{'author': {'id': 'https://openalex.org/A1', 'display_name': '갑'}}]}
    asked = []

    def page(url, params):
        asked.append((url.rsplit('/', 1)[-1], params['filter']))
        if url.endswith('/authors'):
            return {'results': [{'id': 'https://openalex.org/A3'}] if 'A3' in params['filter'] else []}, None
        hit = any(x in params['filter'] for x in ('W1', '10.1/a', 'pmid:7', 'A1')) and 'A3' not in params['filter'] and 'year' not in params['filter']
        return {'results': [work] if hit else [], 'meta': {'count': int(hit)}}, None
    monkeypatch.setattr(module, '_openalex_page', page)
    module.asked = asked
    return module


def test_the_paper_tool_says_which_number_is_which(study):
    told = lambda **given: study._search_openalex(given).get('identified')
    assert told(paper_id='10.1/a') is None                              # 물은 그대로면 적을 것이 없다
    for ident in ('W1', 'https://openalex.org/W1', 'https://doi.org/10.1/A', 'pmid:7'):
        assert told(paper_id=ident) == {'paper_id': {ident: '10.1/a'}}
    assert told(paper_id=['W1', '10.9/x']) == {'paper_id': {'W1': '10.1/a', '10.9/x': None}}
    assert told(author_id='https://openalex.org/A1') == {'author_id': {'https://openalex.org/A1': 'A1'}}
    assert told(author_id='A8') == {'author_id': {'A8': None}}


def test_a_condition_that_hides_a_paper_does_not_make_it_unknown(study):
    out = study._search_openalex({'paper_id': ['W1', '10.9/x'], 'year_from': 2030})
    assert out['items'] == [] and out['identified'] == {'paper_id': {'W1': '10.1/a', '10.9/x': None}}
    out = study._search_openalex({'paper_id': '10.1/a', 'author_id': 'A3'})
    assert out['identified'] == {'paper_id': {'10.1/a': '10.1/a'}, 'author_id': {'A3': 'A3'}}


def test_when_the_tool_cannot_tell_it_does_not_answer_none(study, monkeypatch):
    real = study._openalex_page
    monkeypatch.setattr(study, '_openalex_page', lambda url, params: (None, {'success': False}) if 'publication_year' not in params['filter'] else real(url, params))
    assert 'identified' not in study._search_openalex({'paper_id': 'W1', 'year_from': 2030})
