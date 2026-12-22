"""명사 — 정의·결합·한정·가정·근거 (정본: docs/IBL_NOUN_LANGUAGE_DESIGN_2026_12_22.md §13)."""
import pytest

import boot_paths  # noqa: F401
from ibl_v2_adapters import load_registry
from ibl_v2_compile import compile_program
from ibl_v2_ir import Fault
from ibl_v2_runtime import Runtime

REGISTRY = {k: v for k, v in load_registry().items() if k.startswith('table:') or k == 'self:write'}

WORLD = '''
[noun:열람]($독자:"사람"=null, $자료:"논문"=null) {
  return [{독자:thing("사람","나"), 자료:thing("논문","a"), 날짜:"2026-12-21"},
          {독자:thing("사람","나"), 자료:thing("논문","b"), 날짜:"2026-12-21"}]
}
[noun:저작]($논문:"논문"=null, $저자:"사람"=null):{needs:"논문|저자"} {
  $w = [["a","갑"],["b","병"],["x","갑"],["x","병"],["y","갑"],["o","갑"],["d","정"],["z","정"]]
  return map($w, ($r)=>{논문:thing("논문",$r[0]), 저자:thing("사람",$r[1])})
}
[noun:논문]($논문:"논문"=null) {
  $w = [["a","2026-01-01"],["b","2026-01-01"],["x","2026-12-20"],["y","2026-12-01"],["o","2025-01-01"],["d","2026-12-01"],["z","2026-12-10"]]
  return map($w, ($r)=>{논문:thing("논문",$r[0]), 발표일:$r[1]})
}
[noun:인용]($인용한:"논문"=null, $인용된:"논문"=null) {
  $w = [["x","a"],["x","b"],["y","a"],["q","x"],["z","y"],["a","z"],["q","b"]]
  return map($w, ($r)=>{인용한:thing("논문",$r[0]), 인용된:thing("논문",$r[1])})
}
[noun:저자신작]($독자, $기준일, $일수=30) {
  $본 = [noun:열람]{독자:$독자}.자료
  $후보 = [noun:저작]{저자:[noun:저작]{논문:$본}.저자}.논문
  $시작 = date_add($기준일, 0-$일수)
  $새 = [noun:논문]{논문:$후보} >> [table:filter]{where:($r)=>$r.발표일 >= $시작}
  return difference($새.논문, $본)
}
$나 = thing("사람","나"); $a = thing("논문","a"); $둘 = [$a, thing("논문","b")]
'''
NEW = '[noun:저자신작]{독자:$나,기준일:"2026-12-22"}'


def run(code):
    plan = compile_program(WORLD + code, REGISTRY, definitions={})
    assert not plan.issues, plan.issues
    out = Runtime(plan).run()
    if not out['success']:
        raise Fault(out['diagnostic']['code'], out['error'])
    return out['value']


def ids(code):
    return sorted(row['id'] for row in run('return ' + code)['items'])


def issues(code):
    return {i['code'] for i in compile_program(WORLD + code, REGISTRY, definitions={}).issues}


@pytest.mark.parametrize('code,expected', [
    (NEW, ['x', 'y']),
    ('[noun:저자신작]{독자:$나,기준일:"2026-12-22",일수:7}', ['x']),
    (NEW + '.논문', ['x', 'y']),
    ('[noun:인용]{인용된:$둘}.인용한', ['q', 'x', 'y']),
    ('[noun:인용]{인용된:every($둘)}.인용한', ['x']),
    ('[noun:저작]{논문:atleast(3,[noun:논문]{}.논문)}.저자', ['갑']),
    ('[noun:인용]{인용된:none($a)}.인용한', ['a', 'q', 'z']),
    # 인용은 a→z→y→a 로 돈다 — 닿는 곳을 한 번씩만 세고 끝나야 한다.
    ('[noun:인용]{인용된:through($a)}.인용한', ['a', 'q', 'x', 'y', 'z']),
    ('$둘 >> [noun:저작]{}.저자', ['갑', '병']),
    ('($둘 >> [noun:저작]{}).저자', ['갑', '병']),
])
def test_combinations_answer_the_checked_world(code, expected):
    assert ids(code) == expected


def test_table_verbs_keep_roles_so_nouns_continue_after_them():
    assert ids('([noun:논문]{} >> [table:sort]{by:"발표일",descending:true} >> [table:take]{n:2}).논문') == ['x', 'z']
    assert ids('[noun:저작]{논문:([noun:논문]{}.논문 >> [table:take]{n:1})}.저자') == ['갑']


COUNTED = '[noun:저작]{논문:[noun:논문]{}} >> [table:groupby]{by:"저자",agg:{수:["count"]}}'


def test_tool_side_table_verbs_give_back_the_same_things():
    # 도구 쪽에서 도는 표 동사(묶기·합치기)를 지나도 그 사물로 다음 명사를 부를 수 있어야 한다.
    assert run(f'$g={COUNTED}; $많은=$g >> [table:filter]{{where:($r)=>$r.수>=3}}; '
               'return map([noun:저작]{저자:$많은.저자}.논문,($p)=>$p.id)') == ['a', 'x', 'y', 'o']
    assert ids('([table:join]{left:[noun:논문]{},right:[noun:저작]{논문:[noun:논문]{}},on:"논문"}).저자') == ['갑', '병', '정']


def test_one_thing_with_two_labels_is_one_group():
    value = run('return [{p:thing("논문","a","제목"),n:1},{p:thing("논문","a"),n:2}] >> [table:groupby]{by:"p",agg:{합:["sum","n"]}}')
    assert [(row['p']['label'], row['합']) for row in value['items']] == [('제목', 3)]


def test_why_follows_grouping_joining_and_union():
    x, both = 'thing("논문","x")', '[table:join]{left:[noun:논문]{},right:[noun:저작]{논문:[noun:논문]{}},on:"논문"}'
    assert run(f'return len(why({COUNTED},thing("사람","갑")))') == 4
    assert [[s['noun'] for s in path] for path in run(f'return why({both},{x})')] == [['논문', '저작']] * 2
    one = '[table:union]{left:[noun:저작]{논문:$a},right:[noun:저작]{논문:thing("논문","b")}}'
    assert [len(path) for path in run(f'return why({one},thing("사람","병"))')] == [1]
    assert run(f'$g=[noun:저작]{{논문:[noun:논문]{{}}}} >> [table:filter]{{where:($r)=>$r.논문=={x}}}; '
               'return len(why($g,thing("사람","갑")))') == 1


def test_why_returns_every_path_and_only_when_asked():
    value = run(f'$답={NEW}; $x=filter($답,($p)=>$p.id=="x")[0]; return why($답,$x)')
    assert len(value) == 2
    assert all([step['noun'] for step in path] == ['논문', '저작', '저작', '열람'] for path in value)


def test_suppose_changes_only_its_block():
    value = run(f'''$밖={NEW}
$안=[suppose:{{저작:{{remove:[{{논문:$a,저자:thing("사람","갑")}}]}}}}]{{ return {NEW} }}
$뒤={NEW}
return {{밖:map($밖,($p)=>$p.id), 안:map($안,($p)=>$p.id), 뒤:map($뒤,($p)=>$p.id)}}''')
    assert (sorted(value['밖']), value['안'], sorted(value['뒤'])) == (['x', 'y'], ['x'], ['x', 'y'])


@pytest.mark.parametrize('code,expected', [
    ('return [noun:저작]{저자:$둘}', 'KIND'),
    ('return [noun:저작]{논문:"a"}', 'KIND'),
    ('return [noun:저작]{}', 'NEEDS_ROLE'),
    ('return [noun:저작]{글:$a}', 'UNKNOWN_ROLE'),
    ('return [noun:논문]{}.발표일', 'UNKNOWN_ROLE'),
    ('return [noun:저적]{논문:$a}', 'UNKNOWN_NOUN'),
    ('return $둘 >> [noun:인용]{}', 'ROLE_AMBIGUOUS'),
    ('return [noun:인용]{인용된:every($둘)}', 'QUANTIFIER_NEEDS_ROLE'),
    ('return [noun:저작]{논문:thing("논문",null)}', 'NULL_ROLE'),
    ('[noun:나쁨]($논문:"논문"=null){ [self:write]{path:"x",content:"a"}; return [] }', 'NOUN_EFFECT'),
    ('return [suppose:{저작:{rows:[]}}]{ [self:write]{path:"x",content:"a"} }', 'SUPPOSE_EFFECT'),
])
def test_mistakes_are_named_before_running(code, expected):
    assert expected in issues(code)


def test_one_reading_serves_questions_from_every_side():
    plan = compile_program(WORLD + 'return [noun:저작]{저자:[noun:저작]{논문:$둘}.저자}.논문', REGISTRY, definitions={})
    out = Runtime(plan).run()
    assert out['success'] and out['usage']['steps'] < 400
    once = Runtime(compile_program(WORLD + 'return [noun:저작]{논문:$둘}.저자', REGISTRY, definitions={})).run()
    assert out['usage']['steps'] < once['usage']['steps'] * 1.5


def test_empty_every_is_refused_not_vacuously_true():
    with pytest.raises(Fault) as caught:
        run('return [noun:인용]{인용된:every([])}.인용한')
    assert caught.value.code == 'EMPTY_EVERY'


def test_thing_reads_and_membership():
    assert run('return [len([noun:저작]{논문:$둘}), $a in [noun:저작]{논문:$둘}.논문, $a.label]') == [2, True, 'a']


def test_mixed_row_shapes_apply_each_shape_to_itself():
    assert run('$p={n:1,f:($o)=>$o.n}; $t={m:2,f:($o)=>$o.m}; return map([$p,$t],($o)=>$o.f($o))') == [1, 2]


def test_noun_and_function_names_do_not_collide():
    assert run('[def:논문](){ return 7 }\nreturn [[fn:논문]{}, len([noun:논문]{})]') == [7, 7]
