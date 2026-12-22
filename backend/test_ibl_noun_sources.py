"""명사의 원천 — 동사가 내놓는 행, 관측 원장, 같음, 지난 시점, 동사가 받는 사물 (설계서 §4·§7.1)."""
from dataclasses import replace

import pytest

import boot_paths  # noqa: F401
import noun_observations as ledger
from ibl_noun_yields import argument_problems, missing_fields, problems, rows_of
from ibl_v2_adapters import load_registry
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime

SPEC = load_registry()['sense:paper']
PAPERS = [
    ('p1', '첫 글', [('A1', '김철수', 'O-1'), ('A2', '이영희', None)]),
    ('p2', '둘째 글', [('A3', 'Chulsoo Kim', 'O-1')]),
    ('p3', '셋째 글', [('A2', '이영희', None), (None, '번호 없는 이', None)]),
    ('p4', '넷째 글', [('A9', '김철수', None)]),
]
WORK = '''[noun:저작]($논문:"논문"=null,$저자:"사람"=null):{needs:"논문|저자"} {
  return [sense:paper]{op:"search", paper_id:$논문, author_id:$저자, limit:100}.저작
}
'''


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(tmp_path))
    calls = []

    def search(runtime, args, **_):
        calls.append({k: v for k, v in args.items() if k in ('paper_id', 'author_id', 'query')})
        wanted = lambda key: None if args.get(key) is None else \
            set(args[key] if isinstance(args[key], list) else [args[key]])
        papers, authors = wanted('paper_id'), wanted('author_id')
        items = [{'paper_id': p, 'title': t, 'published': '2026-12-01',
                  'author_refs': [{'id': i, 'name': n, 'orcid': o, 'order': k} for k, (i, n, o) in enumerate(refs, 1)]}
                 for p, t, refs in PAPERS if (papers is None or p in papers)
                 and (authors is None or authors & {i for i, _, _ in refs})]
        return {'success': True, 'items': items, 'count': len(items)}
    registry = {'sense:paper': replace(SPEC, run=search)}

    def run(code, prelude=WORK):
        plan = compile_program(prelude + code, registry, definitions={})
        if plan.issues:
            return plan.issues[0]['code']
        out = Runtime(plan).run()
        return out['value'] if out['success'] else out['diagnostic']['code']
    run.calls, run.registry = calls, registry
    return run


def names(value):
    return sorted(t['id'] for t in value['items'])


def test_a_search_hands_its_rows_to_the_noun(world):
    assert names(world('return [noun:저작]{논문:thing("논문","p1")}.저자')) == ['A1', 'A2']
    assert world.calls == [{'paper_id': ['p1']}]        # 비어 있는 역할은 주지 않은 인자다
    # 결과를 그냥 받는 프로그램에는 칸이 붙지 않는다 — 모든 검색의 글자가 두 배가 되지 않게.
    assert '저작' not in world('return [sense:paper]{query:"x"}', '')
    assert len(world('return [sense:paper]{query:"x"}.논문')) == 4


def test_a_name_never_stands_in_for_an_identity(world):
    out = world('$r=[noun:저작]{논문:thing("논문","p3")}; return [$r.저자,$r.source_complete]')
    assert names(out[0]) == ['A2'] and out[1] is False   # 뺀 사람이 있다고 말한다
    assert world('return [noun:저작]{저자:none(thing("사람","A2")),논문:thing("논문","p3")}.논문') == 'INCOMPLETE_NONE'


def test_only_defined_nouns_are_observed_and_the_same_row_is_kept_once(world):
    world('return [noun:저작]{논문:thing("논문","p1")}.저자')
    first = ledger.known('저작')
    world('return [noun:저작]{논문:thing("논문","p1")}.저자')
    assert len(first) == len(ledger.known('저작')) == 2
    assert ledger.known('논문') == []                    # 정의하지 않은 명사


def test_sources_that_share_an_outside_identity_become_one(world):
    assert names(world('return [noun:저작]{저자:thing("사람","A1")}.논문')) == ['p1']
    world('return [noun:저작]{논문:thing("논문","p2")}.저자')          # 원천이 같은 ORCID 를 주었다
    both = 'return [noun:저작]{저자:thing("사람","A3")}'
    assert names(world(both + '.논문')) == ['p1', 'p2']
    assert set(world.calls[-1]['author_id']) == {'A1', 'A3'}         # 물을 때는 전원의 번호로
    assert names(world(both + '.저자')) == ['A1']
    assert len(world(f'$q=[noun:저작]{{저자:thing("사람","A3")}}.논문; return why($q,thing("논문","p2"))')) == 1


def test_a_shared_name_joins_only_when_someone_says_so_and_can_be_undone(world):
    mine = lambda: names(world('return [noun:저작]{저자:thing("사람","A1")}.논문'))
    assert mine() == ['p1']
    ledger.join('사람', ['A1', 'A9'], said_by='주인', basis='본인이 확인')
    assert ledger.join('사람', ['A9', 'A1'], said_by='주인', basis='또') == 0
    assert mine() == ['p1', 'p4']
    assert ledger.split('사람', ['A9']) == 1
    assert mine() == ['p1']


def test_known_at_answers_from_what_was_seen_by_then(world):
    row = lambda paper, order: {'논문': {'kind': '논문', 'id': paper, 'label': paper},
                                '저자': {'kind': '사람', 'id': 'A2', 'label': '이영희'}, '순서': order}
    roles = ('논문', '저자')
    ledger.record('저작', roles, [row('p1', 1)], action='t', at='2026-10-01T09:00:00')
    ledger.record('저작', roles, [row('p1', 2), row('p3', 1)], action='t', at='2026-11-20T09:00:00')
    ask = lambda at: world(f'return map([noun:저작]{{저자:thing("사람","A2"),known_at:"{at}"}}.items,($r)=>[$r.논문.id,$r.순서])')
    assert ask('2026-09-30') == [] and ask('2026-10-01') == [['p1', 1]]
    assert sorted(ask('2026-12-01')) == [['p1', 2], ['p3', 1]] and not world.calls
    new = 'return difference([noun:저작]{저자:$a}.논문,[noun:저작]{저자:$a,known_at:"2026-10-31"}.논문)'
    assert names(world('$a=thing("사람","A2"); ' + new)) == ['p3']


def test_known_at_refuses_what_cannot_be_recalled(world):
    searched = '[noun:찾은글]($논문:"논문"=null) { return [sense:paper]{query:"x"}.논문 } '
    assert world(searched + 'return [noun:찾은글]{known_at:"2026-12-31"}', '') == 'NO_HISTORY'
    assert world('return [noun:저작]{논문:thing("논문","p1"),known_at:"작년"}') == 'NO_HISTORY'
    # 원천에 이력이 있는 명사는 그 시점을 제 인자로 받는다 — 안쪽 명사까지 이어진다.
    own = '''[noun:열람]($자료:"논문"=null,$known_at="9999") {
      return filter([{자료:thing("논문","p1"),날짜:"2026-10-01"},{자료:thing("논문","p2"),날짜:"2026-12-01"}],($r)=>$r.날짜 <= $known_at) }
    [noun:본것]($자료:"논문"=null) { return [noun:열람]{자료:$자료} } '''
    assert names(world(own + 'return [noun:본것]{known_at:"2026-11-01"}.자료', '')) == ['p1']


def test_a_verb_takes_the_kind_it_declares_before_running(world):
    assert world('return [sense:paper]{author_id:thing("논문","p1")}.count') == 'KIND'
    assert world('return [sense:paper]{author_id:[noun:저작]{논문:thing("논문","p1")}.논문}.count') == 'KIND'
    assert not world.calls
    assert world('return [sense:paper]{author_id:[noun:저작]{논문:thing("논문","p2")}.저자}.count') == 1
    assert world('return [sense:paper]{author_id:"A2"}.count') == 2


def test_declarations_are_checked_by_the_builder():
    good = {'params': {'q': 'string'}, 'ops': {'values': {'s': ''}},
            'yields': {'s': [{'noun': '글', 'roles': {'글': {'id': 'k'}}}, {'noun': '씀', 'each': 'w', 'roles': {'글': '^글', '이': {'id': 'i'}}}]}}
    assert not list(problems(good))
    for change in ({'nope': []}, {'s': [{'noun': '글', 'roles': {'글': {}}}]}, {'s': [{'noun': '씀', 'roles': {'글': '^글'}}]},
                   {'s': [{'noun': '글', 'roles': {'글': {'id': 'k'}}, 'asks': {'없음': '글'}}]}):
        assert list(problems({**good, 'yields': change}))
    assert list(argument_problems({**good, 'thing_args': {'없음': {'kind': '글'}}}))
    assert not list(argument_problems({**good, 'thing_args': {'q': {'kind': ['글', '쪽']}}}))
    assert missing_fields(good, 's', {'items': [{'k': 1, 'w': [{'x': 1}]}]}) == ['씀: i']
    assert rows_of(good['yields']['s'], {'items': [{'k': 0, 'w': [{'i': 'a'}]}]})['씀'][0][0]['글']['id'] == '0'


def test_a_registered_script_hands_rows_to_the_noun_it_declares(tmp_path, monkeypatch):
    monkeypatch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(tmp_path))
    import capability_changes
    rows = [{'noun': '강의', 'roles': {'강의': {'kind': '강의', 'id': 'no', 'label': 'name'},
                                     '교수': {'kind': '사람', 'id': 'prof'}}, 'values': {'학점': 'credit'}}]
    monkeypatch.setattr(capability_changes, 'read_registry', lambda root: {'수강편람': {'yields': rows}, '그냥': {}})
    spec = load_registry()['self:script']
    run = lambda runtime, args, **_: {'items': [{'no': 1, 'name': '뇌와 언어', 'prof': 'P9', 'credit': 3}], 'success': True}
    def ask(code):
        plan = compile_program(code, {'self:script': replace(spec, run=run, dependency=None)}, definitions={})
        return plan.issues[0]['code'] if plan.issues else Runtime(plan).run()
    out = ask('$r=[self:script]{id:"수강편람",args:{}}; return $r.강의')
    row = out['value']['items'][0]
    assert out['success'] and (row['교수']['kind'], row['교수']['id'], row['학점']) == ('사람', 'P9', 3)
    assert ask('$r=[self:script]{id:"수강편람",args:{}}; return $r.강의.교수')['value']['items'][0]['id'] == 'P9'
    plain = ask('$r=[self:script]{id:"그냥",args:{}}; return $r')
    assert '강의' not in str(plain['value'])


def test_a_script_declaration_is_checked_before_it_is_registered():
    from ibl_noun_yields import script_problems
    assert script_problems([{'noun': '강의', 'roles': {'강의': {'kind': '강의'}}}])
    assert not script_problems([{'noun': '강의', 'roles': {'강의': {'id': 'no'}}}])
