"""Helpful diagnostics for familiar foreign syntax without changing IBL grammar."""
import boot_paths  # noqa: F401
import pytest
from common.expression_parser import parse
from common.expression_ir import Fault
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime


@pytest.mark.parametrize('source', [
    'return [x.name for x in $f]',
    'return [$x.name for $x in $f]',
    'return [x.name\nfor x in $f if x.ok]',
])
def test_comprehension_is_an_ordinary_value(source):
    """2026-12-23 언어 개정: 거절하던 목록 표기를 받는다."""
    inputs = {'f': [{'name': 'a', 'ok': True}]}
    plan = compile_program(source, {}, inputs=inputs)
    assert not plan.issues, plan.report()
    assert Runtime(plan, inputs=inputs).run()['value'] == ['a']


def test_effects_inside_a_comprehension_point_to_each():
    plan = compile_program('return [[self:time]{} for x in $f]', {}, inputs={'f': [1]})
    assert plan.issues and '순수' in str(plan.issues)


@pytest.mark.parametrize('name,role', [('i', 'repeat'), ('it', 'table:each'), ('error', 'catch')])
def test_block_names_are_ordinary_outside_and_readonly_inside(name, role):
    plan = compile_program(f'${name}=1;return ${name}', {})
    assert not plan.issues and Runtime(plan).run()['value'] == 1
    inside = {'i': '[repeat:2]{$i=1}', 'it': '[1]>>[table:each]{$it=1}', 'error': '[try]{1/0}[catch]{$error=1}'}[name]
    issue = next(x for x in compile_program(inside, {}).issues if x['code'] == 'READONLY')
    assert role in issue['hint'] and '블록 밖' in issue['hint'] and '$image' in issue['hint']


def test_suggested_projection_and_non_comprehension_literals_keep_working():
    source = '$f=[{name:"a"},{name:"b"}];$image=map($f,($x)=>$x.name);return {files:$image,literal:["for"],field:{for:1}}'
    plan = compile_program(source, {})
    assert not plan.issues, plan.report()
    assert Runtime(plan).run()['value'] == {'files':['a','b'], 'literal':['for'], 'field':{'for':1}}


if __name__ == '__main__':
    import sys
    raise SystemExit(pytest.main([__file__] + sys.argv[1:]))
