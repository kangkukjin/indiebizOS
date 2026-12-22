"""2026-12-05: 병렬 입장이 자원 선언을 읽는 길의 수리.

실행 기록에서 병렬 프로그램 106개가 입장 단계에서 거절됐고(10-01 이후 3,534개 가운데), 원인은 넷이었다.
① 등록 스크립트가 선언한 자원이 접근 분석에 쓰이지 않음 ② 낱말의 자원 선언이 op 의 효과와 무관하게 적용돼
읽기 op 이 쓰기로 잡힘 ③ 값이 가지 안에서 정해지는 자원이 선언한 영역과 무관하게 모든 것과 충돌 ④ 열쇠 없는
저장소(등록부 같은 한 덩어리)를 선언할 문법이 없음. 재는 법 = 실행 기록의 병렬 프로그램을 다시 컴파일해
가지별 접근 요약을 conflicts(unresolved=True) 로 대조한다.
"""
import threading

import boot_paths  # noqa: F401
import pytest

from ibl_v2_adapters import Adapter, validate_contract
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime


def codes(plan):
    return {issue['code'] for issue in plan.issues}


def device_registry(log):
    """기기 낱말(읽기·쓰기 op, 기기가 열쇠) + 작업 낱말(참조가 열쇠) + 등록부 낱말(열쇠 없음) + 파일 쓰기."""
    def record(name):
        def run(rt, args):
            log.append((name, dict(args)))
            if name == 'dev':
                return {'ref': {'kind': 'job', 'task_id': 'job-' + str(args.get('limb'))}}
            return {'ok': True}
        return run
    variants = [{'when': {'op': 'read'}, 'effects': ['read_external']},
                {'when': {'op': 'write'}, 'effects': ['write_external']}]
    return {
        't:dev': Adapter({'version': 1, 'params': {'op': 'Text', 'limb': 'Text'}, 'required': [],
                          'defaults': {'op': 'write'}, 'result': 'Record', 'effects': ['unknown'],
                          'variants': variants,
                          'read_resources': {'device': 'limb'}, 'write_resources': {'device': 'limb'}},
                         record('dev')),
        't:task': Adapter({'version': 1, 'params': {'op': 'Text', 'ref': 'Unknown'}, 'required': [],
                           'defaults': {'op': 'read'}, 'result': 'Record', 'effects': ['unknown'],
                           'variants': variants,
                           'read_resources': {'task': ['ref']}, 'write_resources': {'task': ['ref']}},
                          record('task')),
        't:roster': Adapter({'version': 1, 'params': {'op': 'Text', 'name': 'Text'}, 'required': [],
                             'defaults': {'op': 'read'}, 'result': 'Record', 'effects': ['unknown'],
                             'variants': variants,
                             'read_resources': {'roster': []}, 'write_resources': {'roster': []}},
                            record('roster')),
        't:save': Adapter({'version': 1, 'params': {'path': 'Text'}, 'result': 'Record',
                           'effects': ['write_external'], 'write_resources': {'file': 'path'}},
                          record('save')),
        't:peek': Adapter({'version': 1, 'params': {}, 'result': 'Record', 'effects': ['read_external']},
                          record('peek')),
    }


# ── ① 등록 스크립트의 자원 선언 ─────────────────────────────────────────────────────────────

def script_registry(monkeypatch, contract, log):
    from ibl_dependencies import script_contract
    catalog = {'append': {'file': 'append.py', 'interpreter': 'python', 'callable_contract': {
        'version': 1, 'adapter': {'protocol': 'registered-json/1'}, **contract}}}
    monkeypatch.setattr('ibl_dependencies._script_registry', lambda path: catalog)

    def invoke(rt, args):
        log.append(dict(args['args']))
        return {'ok': True}

    script = Adapter({'version': 1, 'params': {'id': 'Text', 'args': 'Record'}, 'result': 'Unknown',
                      'effects': ['unknown'], 'adapter': {'protocol': 'ibl-script/2'}},
                     invoke, specialize=script_contract)
    return {**device_registry([]), 'self:script': script}


WRITER = {'params': {'path': 'Text', 'line': 'Text'}, 'required': ['path'], 'aliases': {'target': 'path'},
          'result': {'ok': 'Bool'}, 'effects': ['write_external'], 'write_resources': {'file': 'path'}}


def test_registered_script_write_resources_admit_distinct_files(monkeypatch, tmp_path):
    log = []
    reg = script_registry(monkeypatch, WRITER, log)
    a, b = str(tmp_path / 'a.txt'), str(tmp_path / 'b.txt')
    code = '[self:script]{id:"append",args:{path:"%s",line:"1"}} & [self:script]{id:"append",args:{path:"%s",line:"2"}}'
    plan = compile_program(code % (a, b), reg)
    assert not plan.issues, plan.report()
    out = Runtime(plan).run()
    assert out['success'], out
    assert sorted(row['path'] for row in log) == [a, b]
    assert 'PARALLEL_WRITE_CONFLICT' in codes(compile_program(code % (a, a), reg))


def test_registered_script_resources_follow_its_aliases(monkeypatch, tmp_path):
    reg = script_registry(monkeypatch, WRITER, [])
    a = str(tmp_path / 'a.txt')
    plan = compile_program('[self:script]{id:"append",args:{target:"%s"}} & [self:script]{id:"append",args:{path:"%s"}}'
                           % (a, a), reg)
    assert 'PARALLEL_WRITE_CONFLICT' in codes(plan)


def test_registered_script_relative_path_stays_unresolved(monkeypatch):
    """스크립트는 제 작업 폴더에서 돈다 — 상대 경로가 어느 파일인지는 모른다(같은 파일일 수 있다)."""
    log = []
    reg = script_registry(monkeypatch, WRITER, log)
    plan = compile_program('[self:script]{id:"append",args:{path:"out/a.txt"}} & [self:script]{id:"append",args:{path:"out/b.txt"}}', reg)
    assert not plan.issues, plan.report()
    out = Runtime(plan).run()
    assert out['diagnostic']['code'] == 'PARALLEL_RESOURCE_CONFLICT' and not log


def test_registered_script_keyed_read_runs_beside_a_file_write(monkeypatch, tmp_path):
    log = []
    reader = {'params': {'query': 'Text', 'page': 'Number'}, 'required': [], 'result': {'ok': 'Bool'},
              'effects': ['read_external'], 'read_resources': {'drug': ['query', 'page']}}
    reg = script_registry(monkeypatch, reader, log)
    plan = compile_program('[self:script]{id:"append",args:{query:"타이레놀",page:2}} & [t:save]{path:"%s"}'
                           % (tmp_path / 'c.txt'), reg)
    assert not plan.issues, plan.report()
    out = Runtime(plan).run()
    assert out['success'], out
    assert log == [{'query': '타이레놀', 'page': 2}]


def test_lifted_selector_reads_the_nested_record_and_its_defaults():
    from ibl_callable_contract import UNRESOLVED, lift_resources, resource_values
    lifted = lift_resources({'file': {'param': 'out', 'fallback': 'path', 'parent': True}, 'svc': ['q', 'n']}, 'args')
    assert lifted == {'file': {'param': 'args.out', 'fallback': 'args.path', 'parent': True},
                      'svc': ['args.q', 'args.n']}
    nested = {'args': {'defaults': {'out': '/data/out/a.json'}, 'aliases': {'query': 'q'}}}
    first = resource_values(lifted, {'args': {'query': 'x'}}, nested=nested)
    assert first[0] == ('file', '/data/out') and first[1][0] == 'svc'
    assert first == resource_values(lifted, {'args': {'q': 'x', 'out': '/data/out/b.json'}}, nested=nested)
    # 인자 레코드를 통째로 모르면 미정이다.
    assert resource_values(lifted, {'args': UNRESOLVED}, nested=nested) is None


def test_parameter_names_cannot_contain_a_dot():
    with pytest.raises(ValueError):
        validate_contract({'version': 1, 'params': {'a.b': 'Text'}, 'result': 'Number', 'effects': ['pure']})


# ── ② 선언은 낱말 단위, 효과는 op 단위 ───────────────────────────────────────────────────────

def test_read_op_of_a_word_with_write_declaration_is_a_read():
    log = []
    reg = device_registry(log)
    plan = compile_program('[t:dev]{op:"read",limb:"A"} & [t:dev]{op:"read",limb:"A"} & [t:dev]{op:"write",limb:"B"}', reg)
    assert not plan.issues, plan.report()
    out = Runtime(plan).run()
    assert out['success'] and len(log) == 3, out
    plan = compile_program('[t:dev]{op:"read",limb:"A"} & [t:dev]{op:"write",limb:"A"}', reg)
    assert 'PARALLEL_WRITE_CONFLICT' in codes(plan)


# ── ③ 값이 가지 안에서 정해지는 자원은 선언한 영역 안에서만 충돌한다 ─────────────────────────────

def test_fleet_pattern_runs_in_parallel():
    """기기마다 명령을 내고 그 작업을 기다린다 — 기다릴 참조는 가지 안에서 나온다(입장 때는 값이 없다)."""
    log, barrier = [], threading.Barrier(2)
    reg = device_registry(log)
    inner = reg['t:dev'].run

    def start(rt, args):
        barrier.wait(timeout=5)  # 두 기기에 대한 명령이 실제로 동시에 떠 있다.
        return inner(rt, args)

    from dataclasses import replace
    reg['t:dev'] = replace(reg['t:dev'], run=start)
    code = ('["A","B"] >> [table:each]{parallel:2} {\n'
            '  $job = [t:dev]{op:"write",limb:$it}\n'
            '  return [t:task]{op:"read",ref:$job.ref}\n'
            '}')
    plan = compile_program(code, reg)
    assert not plan.issues, plan.report()
    out = Runtime(plan).run()
    assert out['success'], out
    assert sorted(a['ref']['task_id'] for name, a in log if name == 'task') == ['job-A', 'job-B']


def test_unresolved_resource_still_conflicts_inside_its_realm():
    reg = device_registry([])
    # 기다리는 참조도 취소하는 참조도 가지 안에서 나온다 — 같은 작업일 수 있다.
    code = ('["A","B"] >> [table:each]{parallel:2} {\n'
            '  $job = [t:dev]{op:"write",limb:$it}\n'
            '  $seen = [t:task]{op:"read",ref:$job.ref}\n'
            '  return [t:task]{op:"write",ref:$job.ref}\n'
            '}')
    plan = compile_program(code, reg)
    assert not plan.issues, plan.report()
    assert Runtime(plan).run()['diagnostic']['code'] == 'PARALLEL_RESOURCE_CONFLICT'


def test_undeclared_read_still_conflicts_with_any_write():
    reg = device_registry([])
    plan = compile_program('[t:peek]{} & [t:dev]{op:"write",limb:"A"}', reg)
    assert not plan.issues, plan.report()
    assert Runtime(plan).run()['diagnostic']['code'] == 'PARALLEL_RESOURCE_CONFLICT'


def test_admission_scope_of_an_unresolved_access_is_its_realm():
    from ibl_v2_access import Access, conflicts
    waiting = {Access('read', None, 't:task', True, realms=('task',))}
    device = {Access('write', (('device', 'A', None),), 't:dev', True)}
    unknown = {Access('write', None, 't:any', False)}
    task = {Access('write', (('task', 'x', None),), 't:task', True)}
    assert not conflicts(waiting, device, unresolved=True)
    assert conflicts(waiting, task, unresolved=True)
    assert conflicts(waiting, unknown, unresolved=True)
    # 정적 검사는 종전대로 해소된 것끼리만 본다.
    assert not conflicts(waiting, task)


@pytest.mark.parametrize('realms,allowed', [(None, True), (('device',), True), (('file',), False)])
def test_steered_call_needs_an_admission_in_its_own_realm(realms, allowed):
    """값 미정으로 입장한 접근은 제 영역만 맡아 둔 것이다 — 다른 영역의 새 대상까지 허락하지 않는다."""
    from ibl_v2_access import Access, ensure_admitted
    from ibl_v2_ir import Fault
    spec = Adapter({'version': 1, 'params': {'limb': 'Text'}, 'result': 'Record', 'effects': ['write_external'],
                    'write_resources': {'device': 'limb'}}, lambda rt, args: {'ok': True})
    runtime = Runtime(compile_program('[t:dev]{limb:"new"}', {'t:dev': spec}))
    runtime.local.resource_admissions = (frozenset({Access('write', None, 't:other', realms is not None, realms=realms)}),)
    if allowed:
        ensure_admitted(runtime, spec, spec.contract, {'limb': 'new'}, force=True)
    else:
        with pytest.raises(Fault) as error:
            ensure_admitted(runtime, spec, spec.contract, {'limb': 'new'}, force=True)
        assert error.value.code == 'PARALLEL_RESOURCE_CHANGED'


def test_whole_realm_admission_covers_keyed_calls_but_not_the_reverse():
    """영역 전체로 입장한 가지는 조향 뒤 그 영역의 어느 열쇠를 건드려도 범위 안이다. 열쇠 하나로 입장해 영역 전체를
    건드리는 것은 범위를 벗어난다."""
    from ibl_callable_contract import WHOLE_REALM
    from ibl_v2_access import Access, ensure_admitted
    from ibl_v2_ir import Fault
    def adapter(declaration):
        return Adapter({'version': 1, 'params': {'limb': 'Text'}, 'result': 'Record', 'effects': ['write_external'],
                        'write_resources': declaration}, lambda rt, args: {'ok': True})
    keyed, whole = adapter({'device': 'limb'}), adapter({'device': []})
    runtime = Runtime(compile_program('[t:dev]{limb:"new"}', {'t:dev': keyed}))
    runtime.local.resource_admissions = (frozenset({Access('write', (('device', WHOLE_REALM, None),), 't:all', True)}),)
    ensure_admitted(runtime, keyed, keyed.contract, {'limb': 'new'}, force=True)
    runtime.local.resource_admissions = (frozenset({Access('write', (('device', 'A', None),), 't:dev', True)}),)
    with pytest.raises(Fault) as error:
        ensure_admitted(runtime, whole, whole.contract, {}, force=True)
    assert error.value.code == 'PARALLEL_RESOURCE_CHANGED'
    # 다른 영역의 전체 예약은 덮지 않는다.
    runtime.local.resource_admissions = (frozenset({Access('write', (('task', WHOLE_REALM, None),), 't:task', True)}),)
    with pytest.raises(Fault):
        ensure_admitted(runtime, keyed, keyed.contract, {'limb': 'new'}, force=True)


# ── ④ 열쇠 없는 저장소 ──────────────────────────────────────────────────────────────────────

def test_whole_realm_resource():
    from ibl_callable_contract import resource_values, validate_resources
    validate_resources({'roster': []}, {})
    with pytest.raises(ValueError):
        validate_resources({'file': []}, {})
    assert resource_values({'roster': []}, {}) == resource_values({'roster': []}, {'name': 'x'})
    # 열쇠 인자를 선언하고 하나도 주지 않은 호출은 여전히 미정이다.
    assert resource_values({'task': ['ref']}, {}) is None
    log = []
    reg = device_registry(log)
    plan = compile_program('[t:roster]{} & [t:roster]{} & [t:dev]{op:"write",limb:"A"}', reg)
    assert not plan.issues, plan.report()
    assert Runtime(plan).run()['success'] and len(log) == 3
    assert 'PARALLEL_WRITE_CONFLICT' in codes(compile_program('[t:roster]{} & [t:roster]{op:"write",name:"x"}', reg))
    assert 'PARALLEL_WRITE_CONFLICT' in codes(compile_program(
        '[t:roster]{op:"write",name:"x"} & [t:roster]{op:"write",name:"y"}', reg))


def test_whole_realm_overlaps_every_key_of_that_realm():
    """영역 전체를 쓰는 낱말과 그 영역의 한 열쇠만 읽는 낱말은 같은 것을 건드린다 — 다른 자원으로 보면 경합을 허용한다."""
    from ibl_callable_contract import resource_conflicts, resource_values
    whole = resource_values({'env': []}, {})
    keyed = resource_values({'env': ['package']}, {'package': 'a'})
    single = resource_values({'env': 'package'}, {'package': 'a'})
    assert resource_conflicts(whole, keyed) and resource_conflicts(keyed, whole)
    assert resource_conflicts(whole, single) and resource_conflicts(whole, whole)
    assert not resource_conflicts(whole, resource_values({'other': []}, {}))
    assert not resource_conflicts(keyed, resource_values({'env': ['package']}, {'package': 'b'}))


# ── 여러 값으로 이루어진 정체 ──────────────────────────────────────────────────────────────────

def test_record_valued_identity_is_compared_by_value():
    reg = device_registry([])
    same = '[t:task]{op:"read",ref:{kind:"job",task_id:"a"}} & [t:task]{op:"write",ref:{kind:"job",task_id:"a"}}'
    assert 'PARALLEL_WRITE_CONFLICT' in codes(compile_program(same, reg))
    other = '[t:task]{op:"read",ref:{kind:"job",task_id:"a"}} & [t:task]{op:"write",ref:{kind:"job",task_id:"b"}}'
    plan = compile_program(other, reg)
    assert not plan.issues, plan.report()
    assert Runtime(plan).run()['success']


def test_static_value_reads_closed_records_and_lists_only():
    from ibl_v2_types import Type, static_value
    text, number = Type('Text', literal='a'), Type('Number', literal=2)
    assert static_value(Type('Record', (('k', text), ('n', number)), open=False)) == {'k': 'a', 'n': 2}
    assert static_value(Type('Record', (('k', text),), open=True), 'unknown') == 'unknown'
    assert static_value(Type('Record', (('k', Type('Text')),), open=False), 'unknown') == 'unknown'
    assert static_value(Type('List', item=text, positions=(text, number))) == ['a', 2]
    assert static_value(Type('List', item=text), 'unknown') == 'unknown'


# ── ⑤ op 마다 다른 자원 ─────────────────────────────────────────────────────────────────────
# 한 낱말의 op 들이 건드리는 것이 다르다(명령은 기기, 취소는 접수증, 덧붙이기는 새 항목 하나). 낱말 단위 선언 하나로는
# 가장 넓은 것에 맞추거나(병렬이 막힌다) 좁은 것에 맞출(경합을 허용한다) 수밖에 없었다.

def test_op_level_declarations_are_projected_into_the_contract():
    from ibl_callable_contract import selected
    from ibl_v2_contracts import project_ops
    base = {'version': 1, 'params': {'op': 'Text', 'limb': 'Text', 'job': 'Text'}, 'required': [], 'result': 'Record',
            'effects': ['unknown'], 'adapter': {'protocol': 'legacy-envelope', 'value_path': ''},
            'read_resources': {'limb': 'limb'}, 'write_resources': {'limb': 'limb'}}
    config = {'ops': {'values': {'shell': '', 'cancel': '', 'result': '', 'blind': ''},
                      'side_effect': {'result': False}, 'returns': {'result': 'scalar'},
                      'read_resources': {'result': {'task': []}},
                      'write_resources': {'cancel': {'task': []}, 'blind': {}}}}
    contract = validate_contract(project_ops(base, config))
    assert selected(contract, {'op': 'shell'})['write_resources'] == {'limb': 'limb'}
    assert selected(contract, {'op': 'cancel'})['write_resources'] == {'task': []}
    assert selected(contract, {'op': 'result'})['read_resources'] == {'task': []}
    assert selected(contract, {'op': 'blind'})['write_resources'] == {}
    with pytest.raises(ValueError):
        project_ops(base, {'ops': {'values': {'shell': ''}, 'write_resources': {'ghost': {}}}})
    # 선언은 선언된 인자만 가리킨다 — 변이 안에서도 같은 검증을 받는다.
    with pytest.raises(ValueError):
        validate_contract({**base, 'variants': [{'when': {'op': 'x'}, 'write_resources': {'task': 'nope'}}]})


def op_registry(log):
    """일정 꼴: 목록은 원장 전체를 읽고, 덧붙이기는 새 항목 하나만 쓰고(기존 것을 읽지 않는다), 실행은 무엇을 할지 모른다."""
    def record(name):
        def run(rt, args):
            log.append((name, dict(args)))
            return {'ok': True}
        return run
    registry = device_registry(log)
    registry['t:book'] = Adapter(validate_contract({
        'version': 1, 'params': {'op': 'Text', 'title': 'Text', 'id': 'Text'}, 'required': [], 'result': 'Record',
        'effects': ['write_external'], 'adapter': {'protocol': 'legacy-envelope', 'value_path': ''},
        'read_resources': {'book': []}, 'write_resources': {'book': []},
        'variants': [{'when': {'op': 'list'}, 'effects': ['read_external']},
                     {'when': {'op': 'create'}, 'read_resources': {}, 'write_resources': {'book': ['title']}},
                     {'when': {'op': 'run'}, 'write_resources': {}}]}), record('book'))
    return registry


def test_appends_of_different_items_run_together_and_still_exclude_readers():
    log = []
    reg = op_registry(log)
    plan = compile_program('[t:book]{op:"create",title:"a"} & [t:book]{op:"create",title:"b"}', reg)
    assert not plan.issues, plan.report()
    assert Runtime(plan).run()['success'] and len(log) == 2
    for code in ('[t:book]{op:"create",title:"a"} & [t:book]{op:"create",title:"a"}',   # 같은 항목
                 '[t:book]{op:"list"} & [t:book]{op:"create",title:"b"}',               # 목록은 원장 전체를 읽는다
                 '[t:book]{op:"delete",id:"x"} & [t:book]{op:"create",title:"b"}'):     # 그 밖의 쓰기는 원장 전체
        assert 'PARALLEL_WRITE_CONFLICT' in codes(compile_program(code, reg)), code


def test_an_op_with_an_emptied_write_declaration_is_unknown_again():
    """`{}` 로 비운 op 는 무엇을 건드릴지 모른다 — 다른 쓰기와 함께 병렬 가지에 낄 수 없다."""
    log = []
    reg = op_registry(log)
    plan = compile_program('[t:book]{op:"run",id:"x"} & [t:save]{path:"/tmp/ibl-test-run.txt"}', reg)
    assert not plan.issues, plan.report()
    assert Runtime(plan).run()['diagnostic']['code'] == 'PARALLEL_RESOURCE_CONFLICT' and not log


# ── ⑥ 줄 때만 건드리는 파일 ─────────────────────────────────────────────────────────────────

def test_optional_file_resource_is_touched_only_when_given():
    from ibl_callable_contract import UNRESOLVED, resource_values, validate_resources
    declaration = {'browser': [], 'file': {'param': 'path', 'optional': True}}
    validate_resources(declaration, {'path': 'Text'})
    with pytest.raises(ValueError):
        validate_resources({'file': {'param': 'path', 'optional': 'yes'}}, {'path': 'Text'})
    assert [realm for realm, _ in resource_values(declaration, {})] == ['browser']
    assert [realm for realm, _ in resource_values(declaration, {'path': '/a/b.png'})] == ['browser', 'file']
    assert resource_values(declaration, {'path': UNRESOLVED}) is None   # 줬지만 값을 모른다 — 미정


# ── ⑦ 실제 어휘의 판정 ──────────────────────────────────────────────────────────────────────

@pytest.fixture(scope='module')
def vocabulary():
    from ibl_v2_adapters import load_registry
    return load_registry()


def test_limb_names_of_one_device_are_one_resource(vocabulary, monkeypatch):
    """같은 기기를 별칭과 device_id 로 달리 불러도 한 자원이다(자원 영역 limb 의 정체는 손발 원장이 정한다)."""
    import limb_keys
    monkeypatch.setattr(limb_keys, 'hardware_identity',
                        lambda name: {'거실PC': 'guestpc-aaa', '서재PC': 'guestpc-bbb'}.get(name, name))
    def judge(left, right):
        return codes(compile_program(
            f'[limbs:guestpc]{{op:"shell",limb:"{left}",cmd:"x"}} & [limbs:guestpc]{{op:"shell",limb:"{right}",cmd:"y"}}',
            vocabulary))
    assert not judge('거실PC', '서재PC')
    assert 'PARALLEL_WRITE_CONFLICT' in judge('거실PC', 'guestpc-aaa')
    assert 'PARALLEL_WRITE_CONFLICT' in judge('거실PC', '거실PC')


VERDICTS = [
    # 실행 기록에서 "자원 미상"으로 거절됐던 꼴들 — 이제 통과해야 한다.
    (True, '["거실PC","서재PC"] >> [table:each]{parallel:2}{ $j=[limbs:guestpc]{op:"shell",limb:$it,cmd:"x",background:true};'
           ' return [self:task]{op:"wait",ref:$j.task_ref} }'),
    (True, '[limbs:guestpc]{op:"shell",limb:"거실PC",cmd:"x"} & [self:task]{op:"wait",ref:"guestpc:j1"} & [self:limb]{op:"list"}'),
    (True, '[self:install_lib]{package:"a",check:true} & [self:install_lib]{package:"b",check:true}'),
    (True, '[self:manage_events]{op:"create",title:"a",date:"2026-12-13",time:"09:02"}'
           ' & [self:manage_events]{op:"create",title:"b",date:"2026-12-13",time:"22:58"}'),
    (True, '[sense:http]{url:"http://a.example/x"} & [limbs:browser]{op:"navigate",url:"http://a.example/"}'),
    (True, '[self:patch]{op:"status"} & [limbs:guestpc]{op:"shell",limb:"거실PC",cmd:"x"}'),
    (True, '[self:lecture]{op:"list"} & [limbs:guestpc]{op:"shell",limb:"거실PC",cmd:"x"}'),
    (True, '[self:ask]{prompt:"x"} & [self:write]{path:"/tmp/ibl-test-a.txt",content:"x"}'),
    (True, '[sense:weather]{city:"서울"} & [sense:place]{query:"서울역"} & [self:write]{path:"/tmp/ibl-test-a.txt",content:"x"}'),
    (True, '[limbs:browser]{op:"screenshot",path:"/tmp/ibl-test-shots/a.png"} & [self:write]{path:"/tmp/ibl-test-notes/b.md",content:"x"}'),
    # 같은 것을 건드리는 꼴 — 계속 막혀야 한다.
    (False, '[limbs:guestpc]{op:"cancel",job:"j1"} & [self:task]{op:"wait",ref:"guestpc:j1"}'),       # 같은 접수증
    (False, '[self:limb]{op:"remove",target:"거실PC"} & [limbs:guestpc]{op:"shell",limb:"서재PC",cmd:"y"}'),
    (False, '[self:install_lib]{package:"a"} & [self:install_lib]{package:"b"}'),                      # 공용 설치 폴더
    (False, '[self:install_lib]{package:"a",check:true} & [self:install_lib]{package:"b"}'),
    (False, '[self:manage_events]{op:"list"} & [self:manage_events]{op:"create",title:"b",date:"2026-12-13",time:"22:58"}'),
    (False, '[limbs:browser]{op:"navigate",url:"http://a.example/"} & [limbs:browser]{op:"navigate",url:"http://b.example/"}'),
    (False, '[sense:crawl]{url:"http://a.example/x"} & [limbs:browser]{op:"navigate",url:"http://a.example/"}'),
    (False, '[limbs:browser]{op:"screenshot",path:"/tmp/ibl-test-a.png"} & [self:write]{path:"/tmp/ibl-test-a.png",content:"x"}'),
    (False, '[self:script]{op:"status",job_id:"j"} & [self:task]{op:"cancel",ref:"script:j"}'),
    # 브라우저의 저장 자리는 폴더 단위다(확장자를 바꿔 쓴다) — 같은 폴더에 쓰는 가지와는 겹친다.
    (False, '[limbs:browser]{op:"screenshot",path:"/tmp/ibl-test-shots/a"} & [self:write]{path:"/tmp/ibl-test-shots/a.png",content:"x"}'),
]


@pytest.mark.parametrize('allowed,code', VERDICTS)
def test_vocabulary_declarations_judge_parallel_branches(vocabulary, monkeypatch, allowed, code):
    import limb_keys
    monkeypatch.setattr(limb_keys, 'hardware_identity',
                        lambda name: {'거실PC': 'guestpc-aaa', '서재PC': 'guestpc-bbb'}.get(name, name))
    found = codes(compile_program('#!ibl edition=2\n' + code, vocabulary))
    assert (not found) if allowed else ('PARALLEL_WRITE_CONFLICT' in found), found


def test_a_word_that_resolves_paths_elsewhere_stays_undeclared(vocabulary):
    """`file` 의 정체는 프로젝트 폴더 기준이다. 상대 경로를 저장소 루트로 푸는 낱말에 `file` 선언을 붙이면 같은 글자의
    경로가 다른 파일을 가리켜 경합을 놓친다 — 선언 없이 두고 쓰기가 낀 병렬은 입장에서 막는다."""
    contract = vocabulary['sense:sqlite'].contract
    assert not contract.get('read_resources')
    plan = compile_program('#!ibl edition=2\n[sense:sqlite]{path:"data/x.db",query:"select 1"}'
                           ' & [self:write]{path:"/tmp/ibl-test-a.txt",content:"x"}', vocabulary)
    assert not plan.issues, plan.report()
    assert Runtime(plan).run()['diagnostic']['code'] == 'PARALLEL_RESOURCE_CONFLICT'


def test_resource_declaration_guard_holds():
    """바깥을 읽거나 쓰는 낱말은 선언과 함께 들어온다 — 동결한 부채 밖의 미선언은 빌드를 막는다."""
    import importlib.util
    import os
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'scripts', 'check_resource_declarations.py')
    spec = importlib.util.spec_from_file_location('check_resource_declarations', path)
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    from ibl_v2_adapters import load_registry
    registry = load_registry()
    assert guard.compare(guard.debts(registry), guard.BASELINE, registry) == []
    assert guard.compare({}, {'x:asleep': 'r'}, loaded={}) == []   # 꺼 둔 낱말은 갚은 부채가 아니다
    # 새 낱말의 미선언은 잡고, 갚은 부채는 기록을 줄이라고 알린다.
    assert guard.compare({'x:new': 'w'}, {}) and guard.compare({}, {'x:old': 'r'})


# ── ⑧ 읽기 낱말이 남기는 결과 파일 ─────────────────────────────────────────────────────────────

def test_large_results_saved_in_the_same_second_keep_separate_files(tmp_path):
    """조회 낱말은 읽기라 병렬 가지로 함께 돈다 — 같은 식별자의 두 결과가 한 파일을 덮어쓰면 안 된다."""
    from common.response_formatter import save_large_data
    first = save_large_data([1], 'x', 'financial_00126380', base_dir=str(tmp_path))
    second = save_large_data([2], 'x', 'financial_00126380', base_dir=str(tmp_path))
    assert first != second
    import json
    assert json.load(open(first)) == [1] and json.load(open(second)) == [2]
