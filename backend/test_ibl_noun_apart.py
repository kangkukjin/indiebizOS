"""한 번호를 둘이 쓸 때 — 같음(same)에 다름(apart)을 적기 (docs/IBL_SAME_APART_DESIGN_2026_12_22.md)."""
import sqlite3

import pytest

import boot_paths  # noqa: F401
import noun_catalog
import noun_library
import noun_observations as ledger
from test_ibl_noun_sources import WORK, names, world  # noqa: F401


def person(ident):
    return {'kind': '사람', 'id': ident, 'label': '이영희'}


def paper(ident):
    return {'kind': '논문', 'id': ident, 'label': ident}


def tell(one, *papers, **more):
    return noun_library.same({'things': [person(one)], 'apart': [paper(p) for p in papers], 'basis': '주인이 동명이인이라고 함', **more})


@pytest.fixture
def ask(world):  # noqa: F811
    def by(ident):
        return names(world(f'return [noun:저작]{{저자:thing("사람","{ident}")}}.논문'))

    def of(ident):
        return names(world(f'return [noun:저작]{{논문:thing("논문","{ident}")}}.저자'))
    by.of, by.world = of, world
    assert by('A2') == ['p1', 'p3']
    return by


def test_the_one_in_that_paper_becomes_someone_else(ask):
    out = tell('A2', 'p3')
    assert out['recorded'] == 1 and out['other'] == {'kind': '사람', 'id': 'A2~1', 'label': '이영희'}
    assert (out['remaining']['count'], out['remaining']['examples']) == (1, ['첫 글'])   # 나머지는 확인된 적이 없다
    assert ask('A2') == ['p1'] and ask('A2~1') == ['p3']
    assert ask.of('p1') == ['A1', 'A2'] and ask.of('p3') == ['A2~1']
    assert {i for c in ask.world.calls for i in c.get('author_id') or []} == {'A2'}      # 원천은 ~1 을 모른다
    assert {r['저자']['id'] for r in ledger.known('저작') if r['논문']['id'] == 'p3'} == {'A2'}  # 관측은 원천 그대로
    assert tell('A2', 'p3')['recorded'] == 0
    assert tell('A2', 'p3', undo=True)['undone'] == 1 and ask('A2') == ['p1', 'p3']
    assert tell('A2', 'p3')['other']['id'] == 'A2~2'                                     # 번호는 다시 쓰지 않는다


def test_it_holds_through_nested_nouns_quantifiers_evidence_and_the_past(ask):
    tell('A2', 'p3')
    wrap = WORK + '[noun:글쓴이]($논문:"논문"=null,$저자:"사람"=null):{needs:"논문|저자"}{ return [noun:저작]{논문:$논문,저자:$저자} } '
    assert names(ask.world('return [noun:글쓴이]{저자:thing("사람","A2~1")}.논문', wrap)) == ['p3']
    assert names(ask.world('$a=[noun:저작]{논문:thing("논문","p1")}.저자; return [noun:저작]{저자:$a}.논문')) == ['p1']
    both = '논문:[thing("논문","p1"),thing("논문","p3")]'
    assert names(ask.world(f'return [noun:저작]{{저자:atleast(1,thing("사람","A2~1")),{both}}}.논문')) == ['p3']
    assert len(ask.world('$q=[noun:저작]{저자:thing("사람","A2~1")}.논문; return why($q,thing("논문","p3"))')) == 1
    assert names(ask.world('return [noun:저작]{저자:thing("사람","A2~1"),known_at:"2099-01-01"}.논문')) == ['p3']
    # 명사를 거치지 않고 동사 결과에 붙은 칸을 읽어도 같다.
    assert ask.world('return map(filter([sense:paper]{query:"x"}.저작,($r)=>$r.논문.id == "p3"),($r)=>$r.저자.id)') == ['A2~1']
    assert ask.world('return [sense:paper]{author_id:thing("사람","A2~1")}.count') == 2


def test_apart_and_same_work_together(ask):
    tell('A2', 'p3')
    ledger.join('사람', ['A2~1', 'A9'], said_by='주인', basis='본인')
    assert ask('A9') == ask('A2~1') == ['p3', 'p4'] and ask('A2') == ['p1']
    # 답에 보이는 대표로 말해도 같은 기록을 가리킨다.
    ledger.join('사람', ['A0', 'A2'], said_by='주인', basis='본인')
    assert tell('A0', 'p3')['recorded'] == 0 and ask('A0') == ['p1']
    assert tell('A0', 'p3', undo=True)['undone'] == 1 and ask('A0') == ['p1', 'p3']


def test_said_of_the_representative(ask):
    ledger.join('사람', ['A0', 'A2'], said_by='주인', basis='본인')
    assert tell('A0', 'p3')['other']['id'] == 'A0~1'
    assert ask('A0') == ask('A2') == ['p1'] and ask('A0~1') == ['p3']


def test_the_other_one_can_be_parted_again_and_joining_back_ends(ask):
    tell('A2', 'p1', 'p3')
    assert ask('A2') == [] and ask('A2~1') == ['p1', 'p3']
    assert tell('A2~1', 'p3')['other']['id'] == 'A2~1~1'
    assert ask('A2~1') == ['p1'] and ask('A2~1~1') == ['p3']
    ledger.join('사람', ['A2', 'A2~1~1'], said_by='주인', basis='다시 보니 본인')
    assert ask('A2') == ['p3']


def test_a_row_that_points_at_two_different_ones_stops(ask):
    from common.expression_nouns import Apart
    from common.expression_things import Thing
    from ibl_v2_ir import Fault
    tell('A2', 'p3')
    noun_library.same({'things': [person('A2')], 'apart': [{'kind': '학회', 'id': 'c1', 'label': 'c1'}], 'basis': 'x'})
    row = {'저자': Thing('사람', 'A2'), '논문': Thing('논문', 'p3'), '학회': Thing('학회', 'c1')}
    with pytest.raises(Fault) as caught:
        Apart(ledger.parts(), ledger.groups()).row(row)
    assert caught.value.code == 'APART_CONFLICT'
    ledger.join('사람', ['A2~1', 'A2~2'], said_by='주인', basis='한 사람')
    assert Apart(ledger.parts(), ledger.groups()).row(row)['저자']['id'] in ('A2~1', 'A2~2')


def test_what_cannot_be_recorded_is_refused(ask):
    for bad in ({'things': [person('A1'), person('A2')]}, {'apart': [person('A1')]}, {'apart': ['p3']}, {'basis': ' '}):
        out = noun_library.same({'things': [person('A2')], 'apart': [paper('p3')], 'basis': 'x', **bad})
        assert out['success'] is False and out['error']
    assert ledger.parts() == []


def test_an_undone_join_stays_undone_until_a_person_joins_again(world):  # noqa: F811
    read = lambda: world('return [noun:저작]{논문:[thing("논문","p1"),thing("논문","p2")]}.저자')
    mine = lambda: names(world('return [noun:저작]{저자:thing("사람","A3")}.논문'))
    read()                                          # 원천이 A1 과 A3 에 같은 ORCID 를 주었다
    assert mine() == ['p1', 'p2']
    assert noun_library.same({'things': [person('A1'), person('A3')], 'undo': True})['undone'] == 1
    assert mine() == ['p2']
    read()
    assert mine() == ['p2']
    ledger.join('사람', ['A1', 'A3'], said_by='주인', basis='본인')
    assert mine() == ['p1', 'p2']


def test_an_old_ledger_opens_and_ids_may_sort_after_the_outside_mark(tmp_path, monkeypatch):
    monkeypatch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(tmp_path))
    with sqlite3.connect(tmp_path / 'noun_observations.db') as conn:
        conn.executescript(ledger._DDL.split('CREATE TABLE IF NOT EXISTS apart')[0])
    assert ledger.parts() == []
    for one in ('하나', '힘'):
        ledger.join('사람', [ledger.EXTERNAL + 'P', one], said_by=ledger.SOURCE, basis='x')
    assert ledger.groups() and ledger.split('사람', ['하나', '힘']) == 1 and not ledger.groups()


def test_the_list_shows_what_people_said_and_only_counts_the_source(world):  # noqa: F811
    world('return [noun:저작]{논문:[thing("논문","p1"),thing("논문","p2")]}.저자')
    ledger.join('사람', ['A1', 'A9'], said_by='주인', basis='본인')
    tell('A2', 'p3')
    out = noun_library.same({})
    assert [r['relation'] for r in out['items']] == ['같음', '다름'] and out['joined_by_source'] == 2
    assert 'A2' in noun_library.same({'things': [person('A2~1')], 'undo': True})['hint']


def test_describing_a_noun_shows_what_people_confirmed_about_its_kinds(ask):
    assert noun_library.confirmed({'사람'}) == {}               # 원천이 이은 것은 싣지 않는다
    tell('A2', 'p3')
    ledger.join('논문', ['p1', 'p9'], said_by='주인', basis='같은 글')
    (one,) = noun_library.confirmed({'사람'})['confirmed']['items']
    assert '이영희(A2)' in one and '셋째 글(p3)' in one and 'A2~1' in one and '주인이 동명이인' in one
    assert len(noun_library.confirmed({'사람', '논문'})['confirmed']['items']) == 2 and not noun_library.confirmed({'곡'})


def test_reading_the_source_past_the_noun_is_told_about_the_confirmation(ask):
    from ibl_v2_compile import compile_program
    from ibl_v2_runtime import Runtime

    def notes(code):
        plan = compile_program(WORK + code, ask.world.registry, definitions={})
        assert not plan.issues, plan.issues
        out = Runtime(plan).run()
        return out['success'], (out.get('confirmed') or {}).get('items', [])
    raw = 'return map([sense:paper]{author_id:["A2"]}.items,($p)=>$p.paper_id)'
    assert notes(raw) == (True, [])
    tell('A2', 'p3')
    ok, (one,) = notes(raw)
    assert ok and '셋째 글(p3)' in one and 'A2~1' in one
    assert notes('return [noun:저작]{저자:thing("사람","A2")}.논문') == (True, [])      # 명사로 읽으면 이미 입혀졌다
    assert notes('return [sense:paper]{paper_id:["p1"]}.count') == (True, [])           # 닿지 않은 확인은 말하지 않는다
    ledger.join('사람', ['A1', 'A9'], said_by='주인', basis='본인')
    assert ['A9' in t for t in notes('return [sense:paper]{paper_id:["p1"]}.count')[1]] == [True]


def test_the_dictionary_always_says_where_to_write_it_down():
    text = noun_catalog.nouns_map()
    assert noun_catalog.TELLING in text and len(text) <= noun_catalog.BUDGET
    assert noun_catalog.TELLING not in noun_catalog.nouns_map({'sense'})      # 적을 수 없는 자리에는 말하지 않는다
