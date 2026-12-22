"""되풀이된 명사 결합을 세어 되돌아보기에 놓는다 — 저장하지도, 실행자에게 밀어 넣지도 않는다(설계서 §18)."""
import json
import sqlite3

import pytest

import boot_paths  # noqa: F401
import deep_execution as de
import episode_logger as el
import noun_recurrence as nr
from ibl_code_corpus import naming_offers
from test_deep_execution import KEEP, make, scope, script  # noqa: F401

HEAD = '#!ibl edition=2\n'
READ = '[noun:논문글]{자료:[noun:열람].자료}'


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    def connect():
        conn = sqlite3.connect(tmp_path / 'pulse.db')
        conn.row_factory = sqlite3.Row
        return conn
    monkeypatch.setattr(el, '_get_db', connect)
    el._ensure_corpus_table()

    def ran(task, code, success=True):
        with el.trajectory_scope(task_id=task):
            assert el.record_ibl_code(HEAD + code, success)
    return ran


def variants(n):
    """값·변수 이름·풀어 쓴 모양이 달라도 같은 결합."""
    return [f'return [noun:논문글]{{자료:[noun:열람]{{독자:thing("사람","나")}}.자료,부터:"2026-12-{n:02d}"}}',
            f'$h{n}=[noun:열람]{{까지:"2026-12-{n:02d}"}}\n$t=$h{n}.자료\nreturn len([noun:논문글]{{자료:$t.items}}.items)'][n % 2]


def test_shapes_ignore_values_names_and_layout():
    assert {frozenset(nr.read(HEAD + variants(n))[0]) for n in range(1, 5)} == {frozenset([READ])}
    assert nr.read(HEAD + 'return [noun:저작]{논문:thing("논문","x")}.저자')[0] == set()       # 낱말 하나는 결합이 아니다
    assert nr.read(HEAD + 'return [noun:저작]{논문:every([thing("논문","x"),thing("논문","y")])}')[0] == {'[noun:저작]{논문:every(…)}'}
    assert nr.read(HEAD + '$a=[noun:열람]{}\nreturn map([1],($a)=>[noun:논문글]{자료:$a})')[0] == set()   # 가려진 이름


def test_recurrence_counts_tasks_not_programs(corpus):
    for n in range(1, 7):
        corpus('t1', variants(n))
    assert nr.recurring('t1', definitions={}) == []          # 한 일에서 여섯 번 고쳐 쓴 것
    corpus('t2', variants(7))
    corpus('t3', variants(8), success=False)
    assert nr.recurring('t2', definitions={}) == []          # 실패한 글은 세지 않는다
    corpus('t3', variants(9))
    assert [(r['shape'], r['tasks']) for r in nr.recurring('t3', definitions={})] == [(READ, 3)]
    assert nr.recurring('t4', definitions={}) == []          # 이 턴에서 쓰지 않았다
    corpus('t4', variants(9))                                # 같은 글을 다른 일에서 다시 돌렸다
    assert nr.recurring('t4', definitions={})[0]['tasks'] == 4


def test_what_already_has_a_name_is_not_offered(corpus):
    for t in 'abc':
        corpus(t, variants(ord(t) % 9 + 1))
    named = {'noun:읽은논문': HEAD + '[noun:읽은논문](){ return [noun:논문글]{자료:[noun:열람]{}.자료}.논문 }'}
    assert nr.recurring('c', definitions=named) == []
    within = {'noun:신작': HEAD + '[noun:신작](){ $p=[noun:논문글]{자료:[noun:열람]{}.자료}\nreturn [noun:저작]{논문:$p.논문} }'}
    rows = nr.recurring('c', definitions=within)
    assert rows[0]['inside'] == ['신작'] and '신작' in nr.telling(rows)


def test_the_larger_combination_speaks_for_its_parts(corpus):
    for t in 'abc':
        corpus(t, f'return [noun:저작]{{논문:[noun:논문글]{{자료:[noun:열람]{{부터:"{t}"}}.자료}}.논문}}')
    assert [r['shape'] for r in nr.recurring('c', definitions={})] == [f'[noun:저작]{{논문:{READ}.논문}}']


def test_an_offer_waits_until_it_doubles(corpus):
    for t in 'abc':
        corpus(t, variants(ord(t) % 9 + 1))
    nr.offered(nr.recurring('c', definitions={}), 'c')
    assert naming_offers() == {READ: 3}
    for t in 'de':
        corpus(t, variants(ord(t) % 9 + 1))
        assert nr.recurring(t, definitions={}) == []
    corpus('f', variants(1))
    assert nr.recurring('f', definitions={})[0]['tasks'] == 6


def test_a_member_never_sees_what_the_owner_wrote(corpus, monkeypatch):
    for t in 'abc':
        corpus(t, variants(ord(t) % 9 + 1))
    monkeypatch.setattr('member_runtime.is_member', lambda: True)
    assert nr.recurring('c', definitions={}) == []


@pytest.mark.parametrize('policy', ['count_v1', 'budget_v1'])
def test_reflection_reads_the_count_and_only_its_words_reach_the_executor(corpus, tmp_path, monkeypatch, scope, policy):  # noqa: F811
    monkeypatch.setattr(de, '_file_settings', lambda: {'policy': policy})
    monkeypatch.setattr('ibl_v2_store.definitions', lambda: {})
    for t in ('a', 'b', 'task-deep-test'):
        corpus(t, variants(len(t) % 9 + 1))
    _, controller = make(tmp_path, monkeypatch, scope, framing={'task_framing': '문제', 'deep_execution': 2})
    offer = KEEP.replace('2. 없음', '2. 이름 제안: 읽은논문 — 내가 연 글이 가리키는 논문')
    seen = script(monkeypatch, {'reflect': ['길', offer, '길', KEEP]})
    ask = lambda n: json.loads(controller.reframe({'kind': 'checkpoint', 'evidence': f'본 것 {n}', 'unchanged_reason': '이어 간다'}))
    told = ask(1)
    assert READ not in seen[0][1] and f'{READ} — 이 턴까지 서로 다른 일 3건' in seen[1][1]    # 길을 다시 꼽을 때는 보이지 않는다
    assert '읽은논문' in told['content'] and READ not in told['content']
    assert naming_offers() == {READ: 3}
    ask(2)
    assert len(seen) == 4 and READ not in seen[3][1]          # 같은 제안을 되풀이해 묻지 않는다


def test_a_reflection_goes_on_when_counting_fails(tmp_path, monkeypatch, scope):  # noqa: F811
    monkeypatch.setattr(de, '_file_settings', lambda: {'policy': 'count_v1'})
    monkeypatch.setattr(nr, 'recurring', lambda *a, **k: 1 / 0)
    _, controller = make(tmp_path, monkeypatch, scope)
    script(monkeypatch, {'reflect': ['길', KEEP]})
    told = json.loads(controller.reframe({'kind': 'checkpoint', 'evidence': '본 것', 'unchanged_reason': '이어 간다'}))
    assert told.get('verdict') == 'KEEP', told
