"""검색, 표시 사본, 실제 호출을 분리한다. 검색어·인자·본문은 계측하지 않는다."""
import time

from execution_situation import active_call_id, optional_observation


def _record(kind, **data):
    from episode_logger import record_trajectory_event
    return record_trajectory_event('capability.' + kind, {'tool_call': active_call_id(), **data})


@optional_observation
def lookup(mode, result, started, *, purpose_status=None):
    from execution_turn import current
    from thread_context import get_invocation
    import principal
    if not principal.is_owner():
        return
    invoke = get_invocation() or {}
    run = invoke.get('run_id')
    combined = mode == 'combined'
    rows = result.get('items', [])
    selected = [(r['id'] if combined else 'script:' + r['id'], r.get('revision'))
                for r in rows[:10]]
    event = _record('lookup', mode=mode, ibl_run=run, call_id=invoke.get('call_id'),
                    candidates=selected, count=len(rows), omitted=len(rows) - len(selected),
                    **({'purpose_status': purpose_status, 'matched_by': [r.get('matched_by') for r in rows[:10]]}
                       if combined else {}),
                    complete=result.get('complete', True), more_available=result.get('more_available'),
                    success=result.get('success', True),
                    elapsed_ms=round((time.monotonic() - started) * 1000))
    turn = current()
    if event and run and turn and selected:
        with turn.chart_lock:
            pending = vars(turn).setdefault('_lookup_views', {})
            pending[(run, invoke.get('call_id'))] = (event['event_seq'], selected, combined)
            while len(pending) > 64:
                pending.pop(next(iter(pending)))


@optional_observation
def projected(result, display):
    """사본에서 ID와 판본을 함께 확인한 행만 센다. 모델의 주의·인과는 추론하지 않는다."""
    from execution_turn import current
    turn = current()
    if not turn or not getattr(turn, '_lookup_views', None):
        return
    run = (result.get('resume') or {}).get('run_id') or (result.get('task_ref') or {}).get('task_id')
    with turn.chart_lock:
        pending = turn._lookup_views
        views = [pending.pop(key) for key in list(pending) if key[0] == run]
    if not views:
        return
    visible, stack = set(), [display.get('value')]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, dict):
            if isinstance(node.get('id'), str) and isinstance(node.get('revision'), str):
                visible.add((node['id'], node['revision']))
            stack.extend(node.values())
    for seq, rows, combined in views:
        ranks = [i for i, (sid, revision) in enumerate(rows, 1)
                 if (sid if combined else sid.partition(':')[2], revision) in visible]
        _record('projected', lookup_seq=seq, ibl_run=run, confirmed_ranks=ranks)


@optional_observation
def described(name, definition, together):
    ref = definition.get('function_ref')
    if ref:
        _record('inspect', id=name, revision=ref.get('revision'), with_code=together)


@optional_observation
def script(runtime, event, args, dependency, call, success):
    """실제 호출만 기록한다. 재생된 영수증, 파일·회원 실행, 목록 조회는 제외한다."""
    if (not dependency or dependency.get('scope') not in ('script-closure', 'script-namespace')
            or args.get('op', 'run') != 'run' or not isinstance(args.get('id'), str)):
        return
    from ibl_dependencies import observed_script_revision
    try:
        revision = observed_script_revision(args['id'], dependency)
    except Exception:
        revision = None
    runtime.trace[event - 1]['registered_call'] = {
        'id': 'script:' + args['id'], 'revision': revision,
        'call_id': call, 'success': success, 'background': bool(args.get('background'))}


@optional_observation
def executed(plan, result):
    """한 실행 안에서 호출의 결과가 다음 호출의 근거에 포함됐는지 확인한다."""
    from member_runtime import is_member
    if is_member():
        return
    run = (result.get('resume') or {}).get('run_id') or (result.get('task_ref') or {}).get('task_id')
    events = result.get('evidence') or []
    if not run or not any(e.get('function_ref') or e.get('registered_call') for e in events):
        return
    # 성공한 함수의 부모는 반환값과 인자 양쪽이다. 내부에서 실행한 호출을
    # 다음 독립 호출의 인자 사용으로 오인하지 않도록 실제 invoke의 근거만 따라간다.
    used = set()
    for e in reversed(events):
        if e['kind'] == 'invoke' or e['id'] in used:
            used.update(e.get('parents', []))
    ranges = plan.dependencies.get('source_map', [])[1:]
    for e in events:
        data = e.get('registered_call')
        if e['kind'] == 'function_result' and e.get('function_ref'):
            data = {'id': e['name'] if e['name'].startswith('noun:') else 'fn:' + e['name'], 'revision': e['function_ref'].get('revision'),
                    'call_id': e['id'], 'success': e['success']}
        if not data:
            continue
        start = result.get('source_map', {}).get(e['node_id'], {}).get('start')
        parent = next((r.get('function_ref') for r in ranges
                       if start is not None and r['start'] <= start < r['end']), None)
        _record('invoked', ibl_run=run, **data, parent_function=(parent or {}).get('function_id'),
                feeds_invoke=e['id'] in used, program_source_complete=result.get('source_complete'))
