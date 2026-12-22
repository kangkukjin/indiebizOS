"""본문 없는 명사 — 정의·부르기·가정·쓰기 거절·본문 채우기(docs/IBL_OPEN_NOUN_DESIGN_2026_12_22.md)."""
import json

import pytest

import boot_paths  # noqa: F401
import function_store
from dataclasses import replace
from ibl_v2_adapters import load_registry
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime
from ibl_v2_store import action, definitions, describe

OPEN = '''[noun:의존도]($회사:"회사"=null, $공급사:"회사"=null):{
  뜻:"이 공급사가 끊기면 얼마나 곤란한가", 미정:["주문액 비중인가, 대체에 걸리는 날수인가"]}'''
USER = '''[noun:위험공급사]($회사:"회사"=null, $공급사:"회사"=null) {
  return map(filter([noun:의존도]{회사:$회사}.items, ($r)=>$r.정도 >= 5), ($r)=>{회사:$r.회사, 공급사:$r.공급사}) }'''
ROW = '{회사:thing("회사","우리"),공급사:thing("회사","A"),정도:7}'
LOW = '{회사:thing("회사","우리"),공급사:thing("회사","B"),정도:1}'
FULL = f'''[noun:의존도]($회사:"회사"=null, $공급사:"회사"=null):{{뜻:"대체에 걸리는 날수"}} {{ return [{ROW},{LOW}] }}'''


@pytest.fixture
def save(tmp_path, monkeypatch):
    monkeypatch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setattr(function_store, '_root_provider', lambda for_write=False: tmp_path / 'workflows')
    (tmp_path / 'workflows').mkdir()
    import workflow_store
    monkeypatch.setattr(workflow_store, '_get_workflows_path', lambda: tmp_path / 'workflows')
    return lambda code, **params: action('save', {'code': code, **params}, '.')


def go(code, registry=None, **more):
    plan = compile_program(code, registry or load_registry(), definitions=definitions(), inputs=more.get('inputs'))
    assert not plan.issues, plan.issues
    return Runtime(plan, more.get('inputs') or {}, input_evidence=more.get('input_evidence')).run()


def writer(done):
    """실제 파일을 쓰지 않는 쓰기 동사."""
    registry = load_registry()
    registry['self:write'] = replace(registry['self:write'], run=lambda _runtime, args, **_: done.append(args) or {'success': True})
    return registry


# ── 정의 ─────────────────────────────────────────────────────────────────────
def test_a_noun_can_be_saved_with_only_its_meaning(save):
    out = save(OPEN)
    assert out['success'], out
    row = action('save', {'code': OPEN, 'dry_run': True}, '.')
    assert row['success']
    contract = describe('noun:의존도')['callable_contract']
    assert contract['noun']['undecided'] == {'뜻': '이 공급사가 끊기면 얼마나 곤란한가', '미정': ['주문액 비중인가, 대체에 걸리는 날수인가']}
    assert contract['noun']['roles'] == {'회사': ['회사'], '공급사': ['회사']}


@pytest.mark.parametrize('code, says', [
    ('[noun:갑]($회사:"회사"=null)', '본문'),
    ('[noun:갑]($회사:"회사"=null):{뜻:"뜻만"}', '미정'),
    ('[noun:갑]($회사:"회사"=null):{미정:["점만"]}', '뜻'),
    ('[noun:갑]($회사:"회사"=null):{뜻:"뜻",미정:[]}', '미정'),
    ('[noun:갑]($회사="x"):{뜻:"뜻",미정:["점"]}', '역할'),
    ('[noun:갑]($회사:"회사"=null):{뜻:"뜻",미정:["점"]} { return [] }', '본문이 있으면'),
    ('[def:갑]($회사):{뜻:"뜻",미정:["점"]}', '{'),
])
def test_what_is_missing_is_said(save, code, says):
    out = save(code)
    assert not out['success'] and says in out['error']


def test_the_next_line_after_a_bodyless_definition_is_its_own_statement():
    out = go(f'{OPEN}\n$x = 3\nreturn $x')
    assert out['success'] and out['value'] == 3


# ── 쓰기와 부르기 ────────────────────────────────────────────────────────────
def test_another_noun_may_lean_on_it_and_says_which_one_blocks(save):
    save(OPEN)
    assert save(USER)['success']
    out = go('return [noun:위험공급사]{회사:thing("회사","우리")}.공급사')
    assert not out['success'] and out['status'] == 'undecided'
    assert out['undecided']['noun'] == '의존도' and out['undecided']['path'] == ['위험공급사', '의존도']
    assert out['undecided']['뜻'].startswith('이 공급사가') and '날수' in out['undecided']['미정'][0]
    assert '위험공급사 → 의존도' in out['error']


@pytest.mark.parametrize('ask', [
    '[noun:의존도]{}', '[noun:의존도]{회사:thing("회사","우리")}.공급사', '[noun:의존도]{회사:[]}.공급사',
    '[noun:의존도]{} ?? []', '[noun:의존도]{공급사:every(thing("회사","A"))}.회사'])
def test_it_never_turns_into_an_invented_answer(save, ask):
    save(OPEN)
    out = go(f'return {ask}')
    assert not out['success'] and out['status'] == 'undecided'


def test_a_catch_does_not_turn_it_into_a_value(save):
    save(OPEN)
    assert go('return [try] { [noun:의존도]{} } [catch] { 0 }')['status'] == 'undecided'


def test_checking_without_running_already_says_it(save):
    save(OPEN)
    plan = compile_program('return [noun:의존도]{}', load_registry(), definitions=definitions())
    assert [w['code'] for w in plan.report()['warnings']] == ['UNDECIDED_NOUN']


def test_a_required_role_is_still_required_but_the_meaning_is_shown(save):
    save(OPEN.replace('=null', ''))
    plan = compile_program('return [noun:의존도]{회사:thing("회사","우리")}.공급사', load_registry(), definitions=definitions())
    assert plan.issues[0]['code'] == 'NEEDS_ROLE' and '얼마나 곤란한가' in plan.issues[0]['message'] and '=null' in plan.issues[0]['message']


# ── 가정 ─────────────────────────────────────────────────────────────────────
def supposed(part, ask):
    return f'$답 = [suppose:{{의존도:{{{part}}}}}] {{ return {ask} }}\n'


def test_supposed_rows_are_computed_and_marked(save):
    save(OPEN), save(USER)
    out = go(supposed(f'rows:[{ROW},{LOW}]', '[noun:위험공급사]{}') + 'return $답')
    assert out['success'] and [r['공급사']['id'] for r in out['value']['items']] == ['A']
    assert out['assumed'] == ['의존도'] and out['value']['assumed'] == ['의존도'] and out['value']['source_complete']


def test_the_mark_survives_arithmetic(save):
    save(OPEN)
    out = go(supposed(f'rows:[{ROW}]', '[noun:의존도]{}') + 'return {수: len($답.items) + 1}')
    assert out['value'] == {'수': 2} and out['assumed'] == ['의존도']


def test_added_rows_are_only_part_of_an_unknown_whole(save):
    save(OPEN)
    out = go(supposed(f'add:[{ROW}]', '[noun:의존도]{}') + 'return $답')
    assert out['success'] and len(out['value']['items']) == 1 and out['value']['source_complete'] is False
    none = go(supposed(f'add:[{ROW}]', '[noun:의존도]{공급사:none(thing("회사","A"))}.회사') + 'return $답')
    assert none['diagnostic']['code'] == 'INCOMPLETE_NONE'
    assert go(supposed('add:[]', '[noun:의존도]{}') + 'return $답')['status'] == 'undecided'
    assert go(supposed('remove:[{공급사:thing("회사","A")}]', '[noun:의존도]{}') + 'return $답')['status'] == 'undecided'


@pytest.mark.parametrize('write', [
    '[self:write]{path:"x.txt",content:json($답)}',
    '$수 = len($답.items)\n[self:write]{path:"x.txt",content:f"${$수}곳"}',
    '[if:len($답.items)>0] { [self:write]{path:"x.txt",content:"있다"} }',
    '[def:적기]($글) { return [self:write]{path:"x.txt",content:$글} }\n[fn:적기]{글:json($답)}'])
def test_nothing_real_is_done_with_an_assumed_answer(save, write):
    save(OPEN)
    done = []
    out = go(supposed(f'rows:[{ROW}]', '[noun:의존도]{}') + write, writer(done))
    assert out['diagnostic']['code'] == 'ASSUMED_EFFECT' and not done


def test_an_unrelated_write_and_an_ordinary_supposition_are_untouched(save):
    save(OPEN), save('[noun:거래]($회사:"회사"=null) { return [{회사:thing("회사","A")}] }')
    done = []
    out = go(supposed(f'rows:[{ROW}]', '[noun:의존도]{}') + '[self:write]{path:"x.txt",content:"무관"}\nreturn $답', writer(done))
    assert out['success'] and len(done) == 1
    out = go('$답 = [suppose:{거래:{add:[{회사:thing("회사","B")}]}}] { return [noun:거래]{} }\n'
             '[self:write]{path:"x.txt",content:json($답)}\nreturn $답', writer(done))
    assert out['success'] and len(done) == 2 and 'assumed' not in out


def test_a_stored_assumed_answer_is_still_assumed_in_the_next_run(save):
    from model_result_view import input_ref_evidence
    save(OPEN)
    first = go(supposed(f'rows:[{ROW}]', '[noun:의존도]{}') + 'return len($답.items)')
    done, given = [], {'수': first['value']}
    notes = {'수': {'name': '수', 'evidence': input_ref_evidence(first)}}
    out = go('[self:write]{path:"x.txt",content:f"${$수}"}', writer(done), inputs=given, input_evidence=notes)
    assert out['diagnostic']['code'] == 'ASSUMED_EFFECT' and not done
    assert go('return $수 + 1', inputs=given, input_evidence=notes)['assumed'] == ['의존도']


# ── 본문 채우기 ──────────────────────────────────────────────────────────────
def test_filling_the_body_is_a_revision_and_callers_stay_as_they_are(save):
    save(OPEN), save(USER)
    refused = save(FULL)
    assert not refused['success'] and '날수인가' in refused['error'] and '사용자' in refused['error']
    seen = save(FULL, dry_run=True)
    assert seen['success'] and seen['decided']['미정'] and seen['change']['after'] == 2 and seen['used_by'] == ['noun:위험공급사']
    out = save(FULL, reason='사용자 답: 대체에 걸리는 날수')
    assert out['success'] and out['decided'] == {'미정': ['주문액 비중인가, 대체에 걸리는 날수인가'], 'reason': '사용자 답: 대체에 걸리는 날수',
                                                 'note': out['decided']['note']}
    answer = go('return [noun:위험공급사]{회사:thing("회사","우리")}.공급사')
    assert answer['success'] and [t['id'] for t in answer['value']['items']] == ['A'] and 'assumed' not in answer


def test_a_body_that_breaks_the_callers_is_refused(save):
    save(OPEN), save(USER)
    out = save('[noun:의존도]($업체:"회사"=null) { return [{업체:thing("회사","A")}] }', reason='사용자 답')
    assert not out['success'] and out['broken_callers']


def test_narrowing_one_point_keeps_the_rest_open(save):
    two = OPEN.replace('날수인가"]', '날수인가","한 회사만 볼지"]')
    save(two)
    assert not save(OPEN)['success']
    assert save(OPEN, reason='사용자 답: 한 회사만')['decided']['미정'] == ['한 회사만 볼지']
    assert go('return [noun:의존도]{}')['undecided']['미정'] == ['주문액 비중인가, 대체에 걸리는 날수인가']


def test_examples_wait_for_the_body_and_then_hold(save):
    example = 'examples:[{포함:["A"],제외:["B"]}]'
    assert save(OPEN.replace('미정:', example + ',미정:'))['success']
    wrong = FULL.replace('{뜻:', '{' + example + ',뜻:')
    assert not save(wrong, reason='사용자 답')['success']
    assert save(wrong.replace(f',{LOW}', ''), reason='사용자 답')['success']


def test_going_back_to_undecided_needs_a_reason_and_a_local_body_is_noticed(save):
    save(FULL)
    assert 'reason' in save(OPEN)['error']
    assert save(OPEN, reason='날수로는 설명되지 않는 경우가 나왔다')['reopened']
    plan = compile_program(FULL + '\nreturn [noun:의존도]{}', load_registry(), definitions=definitions())
    assert [w['code'] for w in plan.report()['warnings']] == ['UNDECIDED_SHADOW']


# ── 보이기 ───────────────────────────────────────────────────────────────────
def test_the_dictionary_shows_it_and_who_waits(save):
    import noun_catalog
    save(OPEN), save(USER, description='끊기면 곤란한 곳')
    rows = noun_catalog.entries()
    text = noun_catalog.render(rows, {}, {})
    assert '의존도(회사:회사, 공급사:회사) [아직 정해지지 않음] — 이 공급사가 끊기면 얼마나 곤란한가 · 미정: 주문액 비중인가' in text
    assert '위험공급사' in text and '[의존도이(가) 정해져야 답함]' in text
    small = noun_catalog.render(rows, {}, {}, budget=10)
    assert '의존도(회사:회사, 공급사:회사) [아직 정해지지 않음]' in small and '주문액' not in small
    seen = noun_catalog.details('의존도')
    assert '답에 적고' in seen['answering']   # 부르지 않고 둘러 계산하는 턴도 읽는 자리다
    assert seen['state'] == '아직 정해지지 않음' and seen['미정'] and 'noun:위험공급사' in json.dumps(seen, ensure_ascii=False)


def test_it_travels_to_another_body(save, tmp_path, monkeypatch):
    from ibl_v2_store import library
    from noun_bundle import pack
    save(OPEN), save(USER)
    parts = pack('noun:위험공급사', library())
    assert [p['name'] for p in parts] == ['noun:의존도', 'noun:위험공급사']
    (tmp_path / 'other').mkdir()
    monkeypatch.setattr(function_store, '_root_provider', lambda for_write=False: tmp_path / 'other')
    assert action('save', {'bundle': parts}, '.')['success']
    assert go('return [noun:위험공급사]{}')['undecided']['noun'] == '의존도'
