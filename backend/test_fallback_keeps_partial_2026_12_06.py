"""`??` 가 부분 값을 실은 실패를 만났을 때 (2026-12-06 언어 개정).

12-01 매물찾기 회차: 덜 받은 조회가 `?? {items:[]}` 를 만나 받은 행까지 버려졌다. 왼쪽이 낱말 호출 하나이고
바로 그 호출이 부분 값을 싣고 실패했으면 대체값 대신 그 값을 돌려준다. 불완전 표지는 줄지 않는다.
"""
import boot_paths  # noqa: F401

from ibl_v2_adapters import Adapter
from ibl_v2_compile import compile_program
from ibl_v2_ir import Fault
from ibl_v2_runtime import Runtime

ROWS = {'items': [{'title': 'a'}, {'title': 'b'}]}


def registry(calls=None):
    def partial(rt, args):
        if calls is not None:
            calls.append('partial')
        raise Fault('PARTIAL_SOURCE', '덜 받았다', kind='partial', partial=ROWS)

    def broken(rt, args):
        raise Fault('HTTP_403', '거절', kind='runtime')

    def full(rt, args):
        return {'items': [{'title': 'z'}]}

    def echo(rt, args):
        return args['from']

    read = {'version': 1, 'params': {}, 'result': 'Record', 'effects': ['read_external']}
    return {'t:partial': Adapter(read, partial), 't:broken': Adapter(read, broken), 't:full': Adapter(read, full),
            't:echo': Adapter({**read, 'params': {'from': 'Record'}}, echo)}


def run(source, reg=None, **kwargs):
    reg = reg or registry()
    plan = compile_program(source, reg)
    assert not plan.issues, plan.report()
    return Runtime(plan, **kwargs).run()


def kinds(out, kind):
    return [e for e in out['evidence'] if e['kind'] == kind]


def test_partial_of_the_left_call_is_returned_and_right_is_not_run():
    out = run('return [t:partial]{} ?? [t:full]{}')
    assert out['success'] and out['value'] == ROWS, out
    assert not [e for e in kinds(out, 'invoke') if e['action'] == 't:full'], '오른쪽을 실행했다'
    recovered = kinds(out, 'recovered')[0]
    assert recovered['partial_kept'] is True and recovered['partial_rows'] == 2, recovered
    # 정직 표지는 그대로다.
    assert out['source_complete'] is False
    assert kinds(out, 'tool_failure')[0]['incomplete'] is True


def test_failure_without_value_still_takes_the_right():
    out = run('return [t:broken]{} ?? {items:[]}')
    assert out['success'] and out['value'] == {'items': []}, out
    assert 'partial_kept' not in kinds(out, 'recovered')[0]
    assert out['source_complete'] is False


def test_partial_from_inside_is_not_returned():
    for source, expected in (('return [t:echo]{from:[t:partial]{}} ?? {items:[]}', {'items': []}),
                             ('return [t:partial]{}.items ?? []', []),
                             ('[def:f](){return [t:partial]{}};return [fn:f]{} ?? {items:[]}', {'items': []}),
                             ('return [table:each]{items:[1]}{return [t:partial]{}} ?? {items:[]}', {'items': []})):
        out = run(source)
        assert out['success'] and out['value'] == expected, (source, out)
        assert out['source_complete'] is False, source
        assert 'partial_kept' not in kinds(out, 'recovered')[0], source


def test_success_and_empty_are_unchanged():
    assert run('return [t:full]{} ?? {items:[]}')['value'] == {'items': [{'title': 'z'}]}


def test_replay_takes_the_same_branch():
    calls = []
    reg = registry(calls)
    first = run('return [t:partial]{} ?? {items:[]}', reg)
    again = run('return [t:partial]{} ?? {items:[]}', reg, replay=True, recordings=first['recordings'])
    assert again['success'] and again['value'] == ROWS, again
    assert calls == ['partial'], '재생이 원천을 다시 불렀다'
    assert again['source_complete'] is False
