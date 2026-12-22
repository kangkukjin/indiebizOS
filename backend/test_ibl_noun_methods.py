"""같은 동사, 종류마다 다른 방법 (설계서 §7.2)."""
import pytest

import boot_paths  # noqa: F401
from ibl_v2_compile import compile_program
from ibl_v2_ir import Fault
from ibl_v2_runtime import Runtime
from test_ibl_noun_library import save  # noqa: F401 — 임시 원장

HOME = '''[noun:기기]($기기:"티비|전등|보일러"=null) {
  return [{기기:thing("티비","t")},{기기:thing("전등","l")},{기기:thing("보일러","b")}] }
[def:켜기]($기기:"티비",$세기=1) { return "티비 "+$기기.id+text($세기) }
[def:켜기]($기기:"전등") { return "전등 "+$기기.id }
'''


def run(code, definitions=None, registry=None):
    plan = compile_program(code, registry or {}, definitions=definitions or {})
    if plan.issues:
        return plan.issues[0]['code']
    out = Runtime(plan).run()
    return out['value'] if out['success'] else out['diagnostic']['code']


def test_the_kind_of_the_thing_picks_the_method():
    assert run(HOME + 'return [[fn:켜기]{기기:thing("티비","a")}, [fn:켜기]{기기:thing("전등","b")}]') == ['티비 a1', '전등 b']
    assert run(HOME + 'return filter([noun:기기]{}.기기.items, ($t)=>$t.kind != "보일러") >> [table:each]{ return [fn:켜기]{기기:$it} }') == ['티비 t1', '전등 l']


@pytest.mark.parametrize('body', ['[fn:켜기]{기기:$it}', '$it >> [fn:켜기]{}', '[if:$i == 9]{ return [fn:켜기]{기기:$it} } [else]{ return 1 }'])
def test_a_mixed_group_with_no_method_for_one_kind_runs_nothing(body):
    ran = []
    from ibl_v2_adapters import Adapter
    plan = compile_program(HOME + 'return [noun:기기]{}.기기 >> [table:each]{ ' + body + ' }', {})
    assert not plan.issues, plan.issues
    out = Runtime(plan).run()
    assert out['diagnostic']['code'] == 'NO_METHOD' and '보일러' in out['error'] and '티비' in out['error']


def test_impossible_and_mistaken_calls_are_refused_before_running():
    assert run(HOME + 'return [fn:켜기]{기기:thing("보일러","b")}') == 'NO_METHOD'
    assert run(HOME + 'return [fn:켜기]{기기:"거실"}') == 'KIND'
    assert run(HOME + 'return [fn:켜기]{기기:thing("전등","b"),세기:3}') == 'UNKNOWN_ARGUMENT'


def test_methods_may_not_overlap():
    assert run(HOME + '[def:켜기]($기기:"전등|팬") { return 1 }\nreturn 1') == 'DUPLICATE_FUNCTION'
    assert run(HOME + '[def:켜기]($기기) { return 1 }\nreturn 1') == 'DUPLICATE_FUNCTION'


def test_each_method_is_stored_and_revised_on_its_own(save):  # noqa: F811
    from ibl_v2_store import definitions, describe
    assert save('[def:끄기]($기기:"티비") { return "티비 끔" }')['name'] == '끄기@티비'
    assert save('[def:끄기]($기기:"전등") { return "전등 끔" }')['success']
    call = 'return [[fn:끄기]{기기:thing("티비","a")}, [fn:끄기]{기기:thing("전등","b")}]'
    assert run(call, definitions()) == ['티비 끔', '전등 끔']
    assert '이미 있습니다' in save('[def:끄기]($기기:"전등|팬") { return 1 }')['error']
    assert '함께 둘 수 없습니다' in save('[def:끄기]($기기) { return 1 }')['error']
    assert save('[def:끄기]($기기:"전등") { return "불 끔" }')['success']
    assert run(call, definitions()) == ['티비 끔', '불 끔']
    assert sorted(describe('끄기')['methods']) == ['전등', '티비']
