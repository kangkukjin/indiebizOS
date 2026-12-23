"""Callable builtin substitution across reusable domain compositions."""
import boot_paths  # noqa: F401

import pytest

from ibl_v2_compile import compile_program
from ibl_v2_expr import BUILTINS
from ibl_v2_runtime import Runtime, Budget, Binding
from ibl_v2_adapters import Adapter, table_operation


def run(code, registry=None, **kwargs):
    plan = compile_program(code, registry)
    assert not plan.issues, plan.report()
    return Runtime(plan, **kwargs).run()


# Census covers every declared builtin, including evidence and reduce which
# need the runtime's Binding/budget context rather than just Python values.
EXAMPLES = {
    'len': ('"가족"', 2),
    'has': ('{id:"a"},"id"', True),
    'get': ('{id:"a"},"missing",7', 7),
    'json': ('{id:"a"}', '{"id": "a"}'),
    'number': ('"12"', 12),
    'text': ('true', 'true'),
    'abs': ('-7', 7),
    'round': ('12.345,2', 12.34),  # Decimal tie-to-even; no binary float artifact.
    'min': ('[7,2,4]', 2),
    'max': ('7,2,4', 7),
    'sum': ('[7,2,4]', 13),
    'is_ok': ('$results[0]', True),
    'unwrap': ('$results[0]', 5),
    'propagate': ('$results[0]', 5),
    'error_of': ('$results[1]', None),
    'evidence': ('7', None),
    'reduce': ('[1,2,3],0,($acc,$row)=>$acc+$row', 6),
    'map': ('[1,2],($n)=>$n+1', [2, 3]),
    'filter': ('[1,2],($n)=>$n>1', [2]),
    'format_number': ('1234.5,",.2f"', '1,234.50'),
    'split': ('"a b"', ['a', 'b']),
    'replace': ('"a-b","-","_"', 'a_b'),
    'strip': ('" a "', 'a'),
    'upper': ('"ab"', 'AB'),
    'lower': ('"AB"', 'ab'),
    'contains': ('"hello","ell"', True),
    'join': ('"-",["a","b"]', 'a-b'),
    'unique': ('[1,"1",2]', [1, 2]),
    'union': ('[1,2],[2,3]', [1, 2, 3]),
    'intersection': ('[1,2],[2,3]', [2]),
    'difference': ('[1,2],[2,3]', [1]),
    'zip': ('[1,2],["a"]', [[1, 'a']]),
    'enumerate': ('["a"],3', [[3, 'a']]),
    'any': ('[false,true]', True),
    'all': ('[true,false]', False),
    'sorted': ('[{k:2},{k:1}],"k"', [{'k': 1}, {'k': 2}]),
    'keys': ('{a:1}', ['a']),
    'values': ('{a:1}', [1]),
    'entries': ('{a:1}', [['a', 1]]),
    'from_entries': ('[["a",1]]', {'a': 1}),
    'date_add': ('"2026-11-01",-1', '2026-10-31'),
    'date_diff': ('"2026-12-12","2026-09-29"', 74),
    'month_end': ('"2027-02-10"', '2027-02-28'),
    'find': ('"가나다라","다"', 2),
    'find_all': ('"a1b22","[0-9]+"', [{'text': '1', 'start': 1, 'end': 2, 'groups': [], 'named': {}},
                                     {'text': '22', 'start': 3, 'end': 5, 'groups': [], 'named': {}}]),
    'thing': ('"논문",7,"제목"', {'$ibl': 'thing', 'kind': '논문', 'id': '7', 'label': '제목'}),
    # 한정은 역할 자리의 조건이라 혼자서는 답이 아니고, why는 명사의 답에만 묻는다.
    'every': ('[1]', 'QUANTIFIER_NEEDS_ROLE'),
    'atleast': ('1,[1]', 'QUANTIFIER_NEEDS_ROLE'),
    'none': ('thing("논문",1)', 'QUANTIFIER_NEEDS_ROLE'),
    'through': ('thing("논문",1)', 'QUANTIFIER_NEEDS_ROLE'),
    'why': ('from_json("[1]"),thing("논문",1)', 'KIND'),
    'str': ('12', '12'), 'int': ('"12"', 12), 'float': ('"2.5"', 2.5), 'range': ('1,3', [1, 2]),
    'reversed': ('[1,2]', [2, 1]), 'list': ('"ab"', ['a', 'b']), 'dict': ('[["a",1]]', {'a': 1}),
    'from_json': ('"{\\"a\\":[1,null]}"', {'a': [1, None]}),
    'coalesce': ('null,2', 2), 'isinstance': ('{a:1},dict', True),
}


def test_builtin_census_remains_complete():
    # 점이 든 이름은 메서드(.split)와 계산 모음(math.floor)이다 — test_ibl_python_notation·_modules 가 견준다.
    assert set(EXAMPLES) == {name for name in BUILTINS if '.' not in name}


@pytest.mark.parametrize('name', EXAMPLES)
@pytest.mark.parametrize('placement', ['variable', 'argument', 'default', 'container'])
def test_every_builtin_can_be_passed_as_an_existing_callable(name, placement):
    args, expected = EXAMPLES[name]
    setup = '$results=[2,0] >> [table:each]{on_error:"collect"}{return 10/$it}; '
    # Functions take the result inputs explicitly; they never capture callers.
    forms = {
        'variable': f'$f={name}; return $f({args})',
        'argument': f'[def:apply]($f,$results){{return $f({args})}}; [fn:apply]{{f:{name},results:$results}}',
        'default': f'[def:apply]($results,$f={name}){{return $f({args})}}; [fn:apply]{{results:$results}}',
        'container': f'$ops={{functions:[{name}]}}; $f=$ops.functions[0]; return $f({args})',
    }
    result = run(setup + forms[placement])
    if name in ('every', 'atleast', 'none', 'through', 'why'):
        assert result['diagnostic']['code'] == expected, result
        return
    assert result['success'], result
    if name == 'evidence':
        assert result['value']['events']
        assert result['value']['fingerprint']
    elif name == 'error_of':
        assert result['value']['code'] == 'VALUE'
    else:
        assert result['value'] == expected, result


@pytest.mark.parametrize('name', BUILTINS)
def test_indirect_builtin_arity_is_checked_before_argument_access(name):
    # Known aliases now reject the same invalid arity as direct calls, before execution.
    if name[0] != '.':
        plan = compile_program(f'$f={name}; return $f()')
        assert [issue['code'] for issue in plan.issues] == ['ARITY']
        assert Runtime(plan).run()['executed'] is False
    # The independent runtime boundary still checks before indexing arguments.
    from ibl_v2_expr import Builtin
    from ibl_v2_ir import Fault
    with pytest.raises(Fault) as error:
        Runtime(compile_program('return 1')).callback(Builtin(name), [])
    assert error.value.code == 'ARITY'


def test_builtin_reduce_callback_and_runtime_bound_reduce_alias():
    result = run('$fold=reduce; return $fold([10,30,20],0,max)')
    assert result['success'] and result['value'] == 30, result


def test_builtin_capture_uses_callable_guard_and_request_fingerprint():
    registry = {'fixture:select': Adapter(
        {'version': 1, 'params': {'items': 'List', 'columns': 'Callable'},
         'result': 'List', 'effects': ['pure']},
        lambda rt, args: table_operation('select', rt, args))}
    code = '$size=len; [fixture:select]{items:["가족","소식"],columns:($row)=>{n:$size($row)}}'
    result = run(code, registry)
    assert result['success'] and result['value'] == [{'n': 2}, {'n': 2}], result
    assert any(e.get('request_hash') for e in result['evidence'])


def test_builtin_can_be_a_direct_declared_callback():
    registry = {'fixture:size': Adapter(
        {'version': 1, 'params': {'f': 'Callable'}, 'result': 'Number', 'effects': ['pure']},
        lambda rt, args: rt.callback(args['f'], [Binding('가족')]).value)}
    result = run('[fixture:size]{f:len}', registry)
    assert result['success'] and result['value'] == 2, result


def test_builtin_alias_runtime_errors_are_catchable():
    known = compile_program('$f=abs; [try]{return $f("invalid")}[catch]{return $error.code}')
    assert not known.issues and any(g.get('recoverable') for g in known.guards)
    assert Runtime(known).run()['value'] == 'NUMBER_REQUIRED'
    registry = {'fixture:value': Adapter(
        {'version': 1, 'params': {}, 'result': 'Text', 'effects': ['read_external']},
        lambda rt, args: 'invalid')}
    result = run('$x=[fixture:value]; $f=abs; [try]{return $f($x)}[catch]{return $error.code}', registry)
    assert result['success'] and result['value'] == 'NUMBER_REQUIRED', result


def test_evidence_alias_preserves_value_provenance():
    result = run('$inspect=evidence; $x=1+2; return $inspect($x)')
    assert result['success'], result
    assert any(e['kind'] == 'binary' for e in result['value']['events'])


@pytest.mark.parametrize('expression', ['abs', '{f:abs}', '[abs]', '($x)=>$x'])
def test_callable_does_not_escape_the_value_wire_protocol(expression):
    result = run('return '+expression)
    assert not result['success'] and result['diagnostic']['code'] == 'VALUE_PROTOCOL', result


def test_indirect_reduce_keeps_shared_row_budget():
    result = run('$fold=reduce; return $fold([1,2,3],0,max)', budget=Budget(rows=1))
    assert not result['success'] and result['diagnostic']['kind'] == 'budget', result


@pytest.mark.parametrize('literal,expected', [('true', True), ('false', False), ('null', None)])
@pytest.mark.parametrize('context', ['return [{value}]', 'return {{items:[{value}]}}',
                                     'return [[{value}]]'])
def test_singleton_named_literals_are_lists(literal, expected, context):
    result = run(context.format(value=literal))
    assert result['success'], result
    wanted = {'items': [expected]} if 'items' in context else [[expected]] if '[[' in context else [expected]
    assert result['value'] == wanted


@pytest.mark.parametrize('code,expected', [
    ('[try]{return [true]}[catch]{return [false]}', [True]),
    ('[try]{1/0}[catch]{return [null]}[finally]{1}', [None]),
    ('[if:true]{return [true]}[else]{return [false]}', [True]),
    ('[case:1]{[when:1]{return [true]}[else]{return [false]}}', [True]),
    ('[repeat:1]{return [true]}', [True]),
    ('[def:f](){return [null]}; [fn:f]{}', [None]),
])
def test_list_disambiguation_preserves_existing_control_heads(code, expected):
    result = run(code)
    assert result['success'] and result['value'] == expected, result


if __name__ == '__main__':
    import sys
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
