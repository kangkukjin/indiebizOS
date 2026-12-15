"""반환 경계 안내는 실제 값을 만들거나 대신 실행하지 않는다."""
import pytest
import boot_paths  # noqa: F401
from ibl_v2_adapters import Adapter, load_registry
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime


WAIT = '$t=[self:task]{op:"wait",ref:{kind:"guestpc",task_id:"hidden-id"},timeout:180};'
SHELL = '$s=[limbs:guestpc]{op:"shell",limb:"hidden-id",cmd:"hidden-cmd"};'
TRACE = '$tr=[self:body]{op:"trajectory",view:"trace",episode_id:1};'


@pytest.fixture(scope='module')
def reg():
    actions = load_registry()
    return {name: actions[name] for name in ('self:task', 'limbs:guestpc', 'self:body')}


def suggestions(reg, source):
    result = compile_program(source, reg).report()
    assert result['ok'] and not result['executed'], result['issues']
    assert result['preflight']['status'] != 'abstained', result['preflight']
    return [w for w in result['warnings'] if w['code'] == 'RESULT_ACCESS']


@pytest.mark.parametrize('prefix,expr,field,hint', [
    (WAIT, 'get($t.result,"output")', 'result', 'task_ref'),
    (SHELL, '$s.result.output', 'result', 'task_ref'),
    (SHELL.replace('cmd:', 'background:true,cmd:'), '$s.result', 'result', 'task_ref'),
    (WAIT, 'get($t,"result",{}).output', 'result', 'task_ref'),
    (TRACE, 'text(get($tr,"path"))[-900:]', 'path', '.text'),
    (TRACE, 'text(get($tr,"response"))', 'response', 'links.documents'),
])
def test_unsafe_reads_are_located_without_running_tools(reg, prefix, expr, field, hint):
    warning, = suggestions(reg, prefix + '\nreturn ' + expr)
    assert warning['location']['line'] == 2
    assert warning['facts']['field'] == field and hint in warning['hint']
    assert warning['severity'] == 'warning' and 'hidden-' not in str(warning)


@pytest.mark.parametrize('source', [
    WAIT + 'return $t.result',
    WAIT + 'return $t.result == null ? $t.task_ref : get($t.result,"output")',
    WAIT + '[if:$t.result == null]{return $t};return $t.result.output',
    SHELL + '$v=get($s,"result");return $v != null ? $v.output : $s.task_ref',
    WAIT + 'return $t.result != null and has($t.result,"output")',
    TRACE + 'return json(get($tr,"path"))',
    TRACE + 'return text(get($tr,"response",""))',
    SHELL.replace('cmd:', 'background:true,cmd:') + 'return $s.task_ref',
    TRACE.replace('"trace"', '"episodes"') + 'return text(get($tr,"path"))',
    '$t={result:{output:"ok"}};return $t.result.output',
])
def test_guarded_and_unrelated_reads_are_quiet(reg, source):
    assert not suggestions(reg, source)


def test_advice_follows_bindings_and_describe(reg):
    from model_result_view import current_action_definition
    name = 'self:task'
    definition = current_action_definition({}, reg[name].contract)
    assert definition['result_guidance'] == reg[name].contract['analysis']['result_guidance']
    warning, = suggestions(reg, WAIT + '$x=get($t,"result");return $x.output')
    assert warning['facts']['action'] == name


def dynamic(value):
    return {'demo:read': Adapter({'version': 1, 'params': {}, 'result': 'Unknown',
                                  'effects': ['pure']}, lambda rt, args: value)}


@pytest.mark.parametrize('value,expr,code,actual,hint', [
    (None, 'get($v,"output","")', 'RECORD_REQUIRED', 'Null', 'null'),
    (None, '$v.output', 'FIELD_TYPE', 'Null', 'null'),
    ({'secret': 'private'}, 'text($v)', 'TEXT_REQUIRED', 'Record', 'json('),
    ([], 'has($v,"output")', 'RECORD_REQUIRED', 'List', 'List'),
    ({'k': 1}, 'get($v,$v.k)', 'RECORD_REQUIRED', 'Record', 'Text'),
])
def test_runtime_type_feedback_keeps_original_failure_and_hides_payload(value, expr, code, actual, hint):
    plan = compile_program('$v=[demo:read]{};return ' + expr, dynamic(value))
    assert not plan.issues
    out = Runtime(plan).run()
    diag = out['diagnostic']
    assert not out['success'] and diag['code'] == code
    assert diag['details']['ibl_type'] == actual and hint in diag['hint']
    assert 'private' not in str(diag) and 'secret' not in str(diag)


def test_branch_keeps_receipt_without_repeating_the_effect():
    calls = []
    def submit(rt, args):
        calls.append(1)
        return {'task_ref': {'kind': 'job', 'task_id': 'same'}, 'result': None}

    contract = {'version': 1, 'params': {}, 'result': 'Unknown', 'effects': ['write_external'],
                'analysis': {'result_guidance': [{'field': 'result', 'nullable': True,
                                                  'hint': 'same ref'}]}}
    reg = {'demo:submit': Adapter(contract, submit)}
    prefix = '$t=[demo:submit]{};'
    warning, = suggestions(reg, prefix + 'return $t.result.output')
    assert warning['hint'] == 'same ref' and not calls
    plan = compile_program(prefix + 'return $t.result == null ? $t.task_ref : $t.result.output', reg)
    out = Runtime(plan).run()
    assert out['success'] and out['value']['task_id'] == 'same' and calls == [1]
    assert not out.get('precheck_warnings')


def test_check_request_returns_bounded_hints_without_launching_a_job(tmp_path, monkeypatch):
    import ibl_engine
    from ibl_v2_entry import handle_request

    def forbidden(*args, **kwargs):
        pytest.fail('check must never launch work')

    monkeypatch.setattr(ibl_engine, 'execute_ibl', forbidden)
    code = SHELL + 'return [' + ','.join(['$s.result.output'] * 7) + ']'
    checked = handle_request({'edition': 2, 'code': code, 'check': True}, str(tmp_path))
    assert checked['ok'] and not checked['executed']
    assert len([w for w in checked['warnings'] if w['code'] == 'RESULT_ACCESS']) == 4
    assert checked['preflight']['warnings_omitted'] >= 3


def test_guidance_build_rejects_bad_selectors_and_shapes(monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'scripts'))
    from iblbuild_v2 import validate_v2_contracts
    entry = {'ops': {'values': {'read': ''}}, 'result_guidance': [
        {'field': 'value', 'hint': 'check', 'when': {'op': 'other'}, 'nullable': True},
        {'field': 'path', 'hint': 'check', 'nullable': 'false'},
        {'field': 'path', 'hint': 'check', 'kind': 'Record', 'absent': True}]}
    errors = validate_v2_contracts({'nodes': {'demo': {'actions': {'job': entry}}}})
    assert len(errors) == 3 and all('result_guidance' in e for e in errors)
