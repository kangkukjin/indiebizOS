"""Actionable compiler diagnostics preserve the existing rejection boundary."""
import boot_paths  # noqa: F401
import pytest

from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime


@pytest.mark.parametrize("value,expected", [(4, -4), (1.5, -1.5), (0, 0)])
def test_signed_literal_is_observed_for_declarative_bounds(value, expected):
    from ibl_v2_analysis import constant_value
    from ibl_v2_ir import Node
    literal = Node("literal", 0, 1, {"value": value})
    unary = Node("unary", 0, 2, {"op": "-", "value": literal})
    assert constant_value(unary) == expected


def test_signed_dynamic_or_invalid_values_remain_unknown():
    from ibl_callable_contract import UNRESOLVED
    from ibl_v2_analysis import constant_value
    from ibl_v2_ir import Node
    for node in (Node("ref", 0, 1, {"name": "x"}), Node("literal", 0, 1, {"value": "bad"})):
        assert constant_value(Node("unary", 0, 2, {"op": "-", "value": node})) is UNRESOLVED


@pytest.fixture
def registry():
    from ibl_v2_adapters import load_registry
    return load_registry()


@pytest.mark.parametrize('source', [
    '[table:ai]{items:[{text:"source"}],instruction:"extract",schema:"n(숫자), label(문자열)"}',
    '[self:struct]{text:"source",schema:"n(Number), label(Text)"}',
])
def test_schema_nullable_number_fails_before_model_and_guarded_version_passes(source, registry):
    unsafe = '$r=' + source + '; return number($r.items[0].n)'
    plan = compile_program(unsafe, registry=registry)
    assert any(i['code'] == 'ARITHMETIC' and i['actual'] == 'Null' for i in plan.issues)
    assert not Runtime(plan).run()['executed']
    safe = '$r=' + source + '; $n=$r.items[0].n; return $n == null ? null : number($n)'
    plan = compile_program(safe, registry=registry)
    assert not plan.issues, plan.issues
    assert 'Number' in str(plan.result_type) and 'Null' in str(plan.result_type)


def test_schema_types_flow_through_functions_each_and_projection(registry):
    source = '''
    [def:convert]($row){return number($row.n)}
    $r=[table:ai]{items:[{id:"a"}],instruction:"extract",
        schema:"n(숫자), yes(불리언)", fields:["n","yes"]}
    return $r.items >> [table:each]{return [fn:convert]{row:$it}}
    '''
    plan = compile_program(source, registry=registry)
    assert any(i['code'] == 'ARITHMETIC' and i['call_path'] for i in plan.issues)
    safe = source.replace('return number($row.n)',
                          'return $row.n == null ? null : number($row.n)')
    assert not compile_program(safe, registry=registry).issues


def test_schema_inspection_preserves_input_and_prose_stays_unknown(registry):
    source = '''$r=[table:ai]{items:[{n:1}],instruction:"extract",
        schema:"n(숫자), label(문자열)",inspect:"batch"}; return $r.items[0].n'''
    plan = compile_program(source, registry=registry)
    assert not plan.issues and str(plan.result_type) == 'Number'
    source = source.replace(',inspect:"batch"', '').replace('n(숫자)', 'n(금액 원)')
    plan = compile_program(source, registry=registry)
    assert not plan.issues and str(plan.result_type) == 'Unknown'


def test_nullable_arithmetic_diagnostic_explains_direct_guard():
    source = '''$rows >> [table:each]{
      $status=$it.price==null ? "unknown" : "ok"
      return $status=="ok" ? $it.price*2 : null
    }'''
    plan = compile_program(source, inputs={'rows': [{'price': None}, {'price': 3}]})
    issue = next(i for i in plan.issues if i['code'] == 'ARITHMETIC')
    assert issue['actual'] == 'Null'
    assert 'null' in issue['hint'] and '직접' in issue['hint']
    assert '상태 변수' in issue['hint']
    assert not Runtime(plan, {'rows': [{'price': None}, {'price': 3}]}).run()['executed']


@pytest.mark.parametrize('rows', [[], [{'price': None}], [{'price': 3}, {'price': None}]])
def test_direct_nullable_guard_runs_without_coercing_missing_to_zero(rows):
    source = '$rows >> [table:each]{return $it.price==null ? null : $it.price*2}'
    plan = compile_program(source, inputs={'rows': rows})
    result = Runtime(plan, {'rows': rows}).run()
    assert result['success'], result
    assert result['value'] == [None if row['price'] is None else row['price']*2 for row in rows]


def test_call_after_a_guard_that_already_returned_is_not_a_missing_argument(registry):
    """빈 목록임이 알려진 채 `[if:len($list) == 0] { return null }`을 지난 뒤의 도구 호출은 닿지 않는다.

    그 인자(`$list[0].path`)는 값이 없는 자리(Never)인데, 이를 "필수 인자 누락"으로 거절하던 것(긴문장 41회차의
    이전통계 함수 — test_visualization_report 가 실패하던 까닭). 고치기 전 컴파일러로는 이 시험이 실패한다."""
    code = ('[def:이전]($list) {\n  [if:len($list) == 0] { return null }\n'
            '  $d = [self:read]{path:$list[0].path}\n  return $d.data\n}\n'
            'return [fn:이전]{list:$list}')
    plan = compile_program(code, registry, {'list': []})
    assert not plan.issues, plan.issues
    assert not compile_program(code, registry, {'list': [{'path': 'a.json'}]}).issues
    # 인자를 정말 빠뜨린 호출은 그대로 거절한다
    assert [i['code'] for i in compile_program('return [self:read]{}', registry).issues] == ['MISSING_ARGUMENT']


def test_other_arithmetic_type_errors_keep_their_own_advice():
    # 목록 × 정수는 2026-12-23 부터 되풀이다 — 수가 아닌 값의 산술은 빼기로 본다.
    plan = compile_program('return $x-2', inputs={'x': []})
    issue = next(i for i in plan.issues if i['code'] == 'ARITHMETIC')
    assert '상태 변수' not in issue['hint']
    assert not Runtime(plan, {'x': []}).run()['executed']


def test_collected_result_into_record_op_reports_actionable_error_without_huge_type(registry):
    prefix = '$r=[{text:"ok"}] >> [table:each]{on_error:"collect"}{return $it}\n'
    # 레코드 행만 받는 연산은 Result 목록을 안내와 함께 거절한다.
    bad = compile_program(prefix + '$r >> [table:select]{columns:["text"]}', registry)
    issue = next(i for i in bad.issues if i['code'] == 'TYPE')
    assert len(issue['message']) < 250 and 'flat_map' in issue['message']
    assert issue['actual'].startswith('List<Result<')
    assert not Runtime(bad).run()['executed']
    # filter 는 원소 타입을 묻지 않는다(2026-12-05 언어 개정) — is_ok 로 바로 거른다.
    direct = compile_program(prefix + 'return $r >> [table:filter]{where:($r)=>is_ok($r)}'
                             ' >> [table:each]{return unwrap($it)}', registry)
    assert not direct.issues, direct.issues
    assert Runtime(direct).run()['value'] == [{'text': 'ok'}]
    fixed = compile_program(prefix + '$r >> [table:each]{mode:"flat_map"}{'
                            '[if:is_ok($it)]{return [unwrap($it)]} return []}', registry)
    assert not fixed.issues, fixed.issues
    assert Runtime(fixed).run()['value'] == [{'text': 'ok'}]


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__]))


def test_result_field_error_teaches_typed_unwrap(registry):
    source = '$r=[{n:1}] >> [table:each]{on_error:"collect"}{return $it}; return $r[0].value.n'
    plan = compile_program(source, registry)
    issues = [i for i in plan.issues if i['code'] == 'FIELD_TYPE']
    assert issues and 'unwrap' in issues[0]['hint'] and 'is_ok' in issues[0]['hint']
    fixed = source.replace('$r[0].value.n', 'is_ok($r[0]) ? unwrap($r[0]).n : null')
    plan = compile_program(fixed, registry)
    assert not plan.issues, plan.issues
    assert Runtime(plan).run()['value'] == 1


@pytest.mark.parametrize("source,inputs,reason,expected,excluded", [
    ('$u=[if:false]{1}; return json({item:$u})', {}, "unsupported_type", "Unit", "round("),
    ('return json({callback:abs})', {}, "unsupported_type", "필드", "round("),
    ('return json({n:123456789.123456789*2})', {}, "precision_loss", "round(", "$error"),
    ('return json($x)', {"x": '{"a":1,"a":2}'}, "duplicate_key", "중복", "round("),
])
def test_json_hint_matches_structured_reason_at_static_or_runtime_boundary(source, inputs, reason, expected, excluded):
    plan = compile_program(source, inputs=inputs)
    result = Runtime(plan, inputs).run()
    assert not result["success"]
    if plan.issues:
        assert not result['executed']
        diagnostic = plan.issues[0]
    else:
        diagnostic = result["diagnostic"]
    assert diagnostic["code"] == "NON_JSON_RESULT"
    assert diagnostic["details"]["reason"] == reason
    assert diagnostic["details"]["path"].startswith("$")
    assert expected in diagnostic["hint"] and excluded not in diagnostic["hint"]


def test_caught_unit_partial_gets_report_recovery_advice():
    plan = compile_program('''
$failure=[try] {
  [table:each]{items:[1,0],mode:"effect"} { assert $it>0,"positive required" }
  return {completed:true}
} [catch] { $error }
return json($failure)
''')
    result = Runtime(plan).run()
    diagnostic = result["diagnostic"]
    assert not result["success"]
    assert diagnostic["details"] == {
        "reason": "unsupported_type", "path": "$.partial[0]", "value_type": "Unit"}
    assert "$error" in diagnostic["hint"] and "value_wire" in diagnostic["hint"]
    assert "round(" not in diagnostic["hint"]


@pytest.mark.parametrize('expression', ['$rows', '{nested:[$rows]}',
                                        '($flag ? $rows : [1])'])
def test_json_collect_rejected_before_external_reads(expression):
    from ibl_v2_adapters import Adapter
    from ibl_v2_types import BOOL
    calls = []
    registry = {'probe:read': Adapter(
        {'version': 1, 'params': {}, 'result': 'Text', 'effects': ['read_external']},
        lambda rt, args: calls.append('read') or 'document')}
    source = ('$rows=[1,2] >> [table:each]{on_error:"collect"}{return [probe:read]{}}; '
              'return json(' + expression + ')')
    plan = compile_program(source, registry, input_types={'flag': BOOL})
    issue = next(i for i in plan.issues if i['code'] == 'NON_JSON_RESULT')
    assert issue['actual'] == 'Result'
    assert all(word in issue['hint'] for word in ('is_ok', 'unwrap', 'error_of'))
    assert source[issue['source_span']['start']:issue['source_span']['end']] == expression.strip('()')
    result = Runtime(plan, {'flag': True}).run()
    assert not result['success'] and not result['executed']
    assert calls == []


@pytest.mark.parametrize('prefix,call', [
    ('', 'json({nested:[abs]})'),
    ('$serialize=json;', '$serialize({nested:[abs]})'),
    ('[def:serialize]($value){return json($value)};', '[fn:serialize]{value:{nested:[abs]}}'),
])
def test_json_nested_callable_rejected_through_callable_analysis(prefix, call):
    plan = compile_program(prefix + 'return ' + call)
    issue = next(i for i in plan.issues if i['code'] == 'NON_JSON_RESULT')
    assert issue['actual'] == 'Callable' and issue['details']['path'] == '$.nested[0]'
    assert not Runtime(plan).run()['executed']


@pytest.mark.parametrize('value', [None, {'rows': [1, 'ok', True]}, 'literal text'])
def test_unknown_json_input_keeps_runtime_guard_and_accepts_business_values(value):
    import json
    from ibl_v2_types import UNKNOWN
    plan = compile_program('return json($value)', input_types={'value': UNKNOWN})
    assert not plan.issues and plan.guards
    result = Runtime(plan, {'value': value}).run()
    assert result['success'] and json.loads(result['value']) == value


@pytest.mark.parametrize('kind', ['unit', 'result', 'foreign'])
def test_unknown_json_input_keeps_strict_runtime_rejection(kind):
    from ibl_v2_ir import UNIT, ResultValue
    from ibl_v2_types import UNKNOWN
    from common.foreign_ref import ForeignRef
    values = {'unit': UNIT, 'result': ResultValue(True, 1)}
    if kind == 'foreign':
        # External object handles are transported explicitly, never plain JSON.
        value = ForeignRef('provider', 'owner', 'environment', 'generation', 'object', 'type')
    else:
        value = values[kind]
    plan = compile_program('return json($value)', input_types={'value': UNKNOWN})
    assert not plan.issues and plan.guards
    result = Runtime(plan, {'value': value}).run()
    assert not result['success'] and result['diagnostic']['code'] == 'NON_JSON_RESULT'
    if kind == 'result':
        assert 'unwrap' in result['diagnostic']['hint']


@pytest.mark.parametrize('source,expected', [
    ('[try]{return json({f:abs})}[catch]{return $error.code}', 'NON_JSON_RESULT'),
    ('json({f:abs}) ?? "recovered"', 'recovered'),
    ('$rows=[] >> [table:each]{on_error:"collect"}{return $it}; return json($rows)', '[]'),
    ('$rows=[1,2] >> [table:each]{on_error:"collect"}{return $it}; '
     '$plain=$rows >> [table:each]{return unwrap($it)}; return json($plain)', '[1, 2]'),
])
def test_json_recovery_empty_collect_and_unwrap_remain_usable(source, expected):
    plan = compile_program(source)
    assert not plan.issues, plan.issues
    result = Runtime(plan).run()
    assert result['success'] and result['value'] == expected


def test_json_observed_fields_are_not_static_rejection_evidence():
    from ibl_v2_types import Type, UNIT_T
    typ = Type('Record', fields=(('sample', UNIT_T),), observed=True)
    plan = compile_program('return json($row)', input_types={'row': typ})
    assert not plan.issues and plan.guards
    assert Runtime(plan, {'row': {'different': 1}}).run()['success']
