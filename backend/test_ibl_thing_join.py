"""동사의 결과를 명사에 잇기 — 명사 칸은 명사값, 섞인 종류, 표기 (docs/IBL_THING_JOIN_DESIGN_2026_12_22.md)."""
from dataclasses import replace
from pathlib import Path

import pytest

import boot_paths  # noqa: F401
from common.expression_ir import Fault
from ibl_noun_yields import argument_problems, forms_of, spell
from ibl_v2_adapters import load_registry
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime

ALL = load_registry()
FOUND = [{'title': '하나', 'url': 'https://a.kr/1#top', 'summary': '첫째'}, {'title': '둘', 'url': 'https://a.kr/2'},
         {'title': '주소 없음', 'url': ''}]
# 웹문서 1 은 논문 p1, 2 는 p1·p2. 파일로 읽은 것이 하나 섞여 있다.
WORLD = '''
[noun:읽음]($자료:"웹문서|파일"=null) {
  return [{자료:thing("웹문서","https://a.kr/1")},{자료:thing("파일","/tmp/a.pdf")}]
}
[noun:실림]($자료:"웹문서"=null, $논문:"논문"=null, $곳:"곳"=null) {
  return [{자료:thing("웹문서","https://a.kr/1"),논문:thing("논문","p1"),곳:thing("곳","x")},
          {자료:thing("웹문서","https://a.kr/2"),논문:thing("논문","p1"),곳:thing("곳","y")},
          {자료:thing("웹문서","https://a.kr/2"),논문:thing("논문","p2"),곳:thing("곳","y")}]
}
$섞임 = [noun:읽음]{}.자료
'''


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(tmp_path))
    seen = []

    def read(runtime, args, **_):
        seen.append(args['path'])
        return {'success': True, 'text': 'ok', 'blocks': [], 'data': None}
    registry = {
        'sense:search': replace(ALL['sense:search'], run=lambda runtime, args, **_: {'success': True, 'items': FOUND}),
        'self:read': replace(ALL['self:read'], run=read),
        **{k: v for k, v in ALL.items() if k.startswith('table:')}}

    def run(code, whole=False):
        plan = compile_program(WORLD + code, registry, definitions={})
        if plan.issues:
            return plan.issues[0]['code']
        out = Runtime(plan).run()
        return out if whole else out['value'] if out['success'] else out['diagnostic']['code']
    run.seen = seen
    return run


def ids(value):
    return sorted(t['id'] for t in value['items'])


# ── 동사가 낸 칸은 명사값이다 ────────────────────────────────────────────────
def test_what_a_verb_finds_goes_straight_into_a_role(world):
    assert ids(world('return [noun:실림]{자료:[sense:search]{query:"q"}.웹문서}.논문')) == ['p1', 'p2']
    assert ids(world('return [sense:search]{query:"q"}.웹문서.웹문서')) == ['https://a.kr/1', 'https://a.kr/2']
    assert ids(world('return difference([sense:search]{query:"q"}.웹문서, [noun:실림]{논문:thing("논문","p2")}.자료)')) == ['https://a.kr/1']
    assert world('return map([sense:search]{query:"q"}.웹문서, ($r)=>$r.요약)') == ['첫째', None]


def test_rows_without_an_address_are_dropped_and_told(world):
    assert world('return [sense:search]{query:"q"}.웹문서.source_complete') is False


def test_a_search_that_does_not_read_the_column_is_unchanged(world):
    assert '웹문서' not in world('return [sense:search]{query:"q"}')


# ── 섞인 종류: 빼도 거짓이 생기지 않는 자리에서만 뺀다 ────────────────────────
def test_the_ones_that_fit_are_asked_and_the_rest_is_told(world):
    out = world('return [noun:실림]{자료:$섞임}.논문', whole=True)
    assert ids(out['value']) == ['p1'] and out['value']['source_complete'] is False
    assert out['left_out']['items'] == [{'at': '실림.자료', 'used': 1, 'left_out': {'파일': 1}}]
    assert ids(world('return [noun:실림]{자료:atleast(1,$섞임)}.논문')) == ['p1']
    assert 'left_out' not in world('return [noun:실림]{자료:thing("웹문서","https://a.kr/1")}.논문', whole=True)


@pytest.mark.parametrize('code', [
    '[noun:실림]{자료:every($섞임)}.논문',
    '[noun:실림]{자료:none($섞임)}.논문',
    '[noun:실림]{자료:$섞임, 곳:none(thing("곳","y"))}.논문',       # 곁의 역할이 줄어도 "없음"은 거짓이 된다
])
def test_where_leaving_out_could_lie_it_stops_and_shows_how_to_narrow(world, code):
    out = world('return ' + code, whole=True)
    assert not out['success'] and out['diagnostic']['code'] == 'KIND'
    assert '웹문서 1개에 파일 1개' in out['error'] and '$t.kind == "웹문서"' in out['error']


def test_the_way_it_shows_works(world):
    assert ids(world('return [noun:실림]{자료:every(filter($섞임.items, ($t)=>$t.kind == "웹문서"))}.논문')) == ['p1']


def test_an_answer_that_left_something_out_cannot_prove_absence(world):
    assert world('return difference([thing("논문","p2")], [noun:실림]{자료:$섞임}.논문)') == 'INCOMPLETE_NONE'


def test_nothing_that_fits_is_still_a_mistake(world):
    assert world('return [noun:실림]{자료:thing("파일","/tmp/a.pdf")}.논문') == 'KIND'
    assert world('return [noun:실림]{자료:filter($섞임.items, ($t)=>$t.kind == "파일")}.논문') == 'KIND'


def test_verbs_never_do_part_of_the_job(world):
    assert world('return [self:read]{path:$섞임}.text') != 'ok' and not world.seen


def test_a_noun_is_read_as_a_list_wherever_a_list_is_read(world):
    ids = lambda rows: [t['id'] for t in rows]
    assert world('$a=$섞임\nreturn len($a.items[0:1])') == 1
    assert ids(world('return [noun:실림]{자료:$섞임}.논문[0:1]')) == ['p1']
    assert ids(world('return [noun:실림]{자료:$섞임}.논문 + [thing("논문","p2")]')) == ['p1', 'p2']
    assert ids(world('return [thing("논문","p2")] + [noun:실림]{자료:$섞임}.논문')) == ['p2', 'p1']
    assert ids(world('$x=[noun:실림]{자료:$섞임}.논문\nreturn (len($x)==0 ? [] : $x)[0:5]')) == ['p1']
    assert world('return [noun:실림]{자료:$섞임}.논문 + 1') not in ('ok', 1)


# ── 표기 ─────────────────────────────────────────────────────────────────────
def test_one_file_has_one_name(world):
    home = str(Path.home())
    assert world('return thing("파일","~/a/../b.md") == thing("파일","' + home + '/b.md")') is True
    assert world('return thing("웹문서","https://a.kr/1#x") == thing("웹문서","https://a.kr/1")') is True
    assert world('return thing("웹문서","https://a.kr/1?x=1") == thing("웹문서","https://a.kr/1")') is False
    assert world('return thing("논문","a#b").id') == 'a#b'
    assert world('return thing("파일","docs/a.md")') == 'KIND'
    assert world('return thing("파일","~turn/a.md").id') == '~turn/a.md'     # 지난 턴의 기록에 남은 자리 — 멈추지 않는다
    world('return [self:read]{path:thing("파일","~/b.md")}.text')
    assert world.seen == [home + '/b.md']


def test_a_member_is_not_shown_where_the_body_lives(monkeypatch):
    import member_runtime
    monkeypatch.setattr(member_runtime, 'is_member', lambda: True)
    assert spell('파일', '~workspace/docs/a.md') == '~workspace/docs/a.md'


def test_a_kind_has_one_form():
    entry = lambda form: {'thing_args': {'q': {'kind': '글', 'form': form}}, 'params': {'q': 'string'}}
    nodes = {'n': {'actions': {'a': entry('url'), 'b': entry('path')}}}
    assert forms_of(nodes)[1] and not forms_of({'n': {'actions': {'a': entry('url'), 'b': entry('url')}}})[1]
    assert list(argument_problems(entry('없는것'))) and not list(argument_problems(entry('url')))
