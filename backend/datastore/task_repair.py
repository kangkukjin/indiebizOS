"""일반 업무가 발견한 구현 결함의 한정 수리. 부모 목적과 수리 목적을 별도로 보존한다."""
import hashlib
import json
import math
import re
import time
from pathlib import Path

import component_continuation as parent_tasks
import repair_continuation as journal

from program_boundary import describe, eligible
NOTICE = '원래 업무에 필요한 구현 수리를 진행합니다. 수리 예산이 끝나면 진행 상황을 보고하고 계속할지 여쭙겠습니다.'


class RepairBudgetExpired(TimeoutError):
    pass


def reserve_tokens(parent):
    """부모 호출의 지연 정산까지 전체 원장에 남기고 자식 토큰의 시작점을 잡는다."""
    budget = parent['repair_budget']
    whole = parent['budget']
    used = whole['input'] + whole['output']
    tokens = max(0, budget['tokens'] - budget['spent_tokens'])
    if whole.get('hard_token_limit') is not None:
        remaining = max(0, whole['hard_token_limit'] - used)
        tokens = min(tokens, math.floor(remaining * (1 - budget['return_fraction'])))
    budget.update(token_start=used, token_ceiling=used + tokens)


def allocate_budget(parent, settings=None, *, now=None):
    """부모의 전체 한도를 바꾸지 않고 누적 수리 몫과 복귀 여유를 예약한다.

    settings는 소유자의 agent_resource_limits.task_repair 설정이다. 모델의
    도구 인자나 수리 후보가 한도를 새로 만들거나 늘리지 않는다.
    """
    now = time.time() if now is None else now
    budget = parent.get('repair_budget')
    if budget is None:
        settings = settings or {}
        policy = {'seconds': 90, 'tokens': 500000, 'return_fraction': .25, 'return_seconds': 10}
        for name, default in policy.items():
            value = settings.get(name, default)
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or value < 0
                    or name == 'return_fraction' and not 0 < value < 1):
                raise ValueError('유효하지 않은 업무 수리 예산: ' + name)
            policy[name] = value
        budget = parent['repair_budget'] = {**policy, 'spent_seconds': 0, 'spent_tokens': 0}
    if budget.get('started_at') is not None:
        return budget  # 같은 수리의 재개·중복 요청은 시계를 다시 시작하지 않는다.
    whole = parent['budget']
    seconds = max(0, budget['seconds'] - budget['spent_seconds'])
    if whole.get('deadline_at') is not None:
        remaining = max(0, whole['deadline_at'] - now)
        reserve = max(budget['return_seconds'], remaining * budget['return_fraction'])
        seconds = min(seconds, max(0, remaining - reserve))
    budget.update(started_at=now, deadline_at=now + seconds)
    reserve_tokens(parent)
    return budget


def budget_reason(parent, *, used=None, now=None):
    budget = parent.get('repair_budget') or {}
    if budget.get('stop_reason'):
        return budget['stop_reason']
    if budget.get('started_at') is None:
        return None
    now = time.time() if now is None else now
    whole = parent['budget']
    used = whole['input'] + whole['output'] if used is None else used
    if now >= budget['deadline_at']:
        return '업무 중 수리 몫의 시간 한도에 도달했습니다.'
    if used >= budget['token_ceiling']:
        return '업무 중 수리 몫의 토큰 한도에 도달했습니다.'
    return None


def finish_budget(parent, *, now=None):
    budget = parent.get('repair_budget') or {}
    started = budget.pop('started_at', None)
    if started is not None:
        now = time.time() if now is None else now
        budget['spent_seconds'] += max(0, now - started)
        whole = parent['budget']
        budget['spent_tokens'] += max(0, whole['input'] + whole['output'] - budget['token_start'])


def publication_pending(row, base=None):
    """예약 뒤의 게시·복구는 외부 제어자가 끝낸다. 예산 종료가 반쪽 적용을 만들지 않는다."""
    from restart_protocol import read_json
    from runtime_utils import get_base_path
    path = Path(base or get_base_path()) / 'data/system_ai_state/repair_sessions'
    task = journal.key(row.get('staging_task_id') or row['task_id'])
    session = read_json(path / (task + '.json')) or {}
    return session.get('status') == 'apply_scheduled'


def check_pending_budget(row, base=None):
    if row.get('phase') not in {'execution', 'review', 'repair_apply', 'repair_active'}:
        return  # 이미 시작한 활성화·복구·각인은 기존 완료 영수증까지 진행한다.
    parent = parent_of(row, base)
    reason = budget_reason(parent)
    if reason and not publication_pending(row, base):
        raise RepairBudgetExpired(reason)


def implementation_unit(relative):
    item = describe(relative)
    return item['owner'] if item and item['route'] == 'workspace' else None


def valid_paths(paths):
    return (isinstance(paths, list) and 1 <= len(paths) <= 64
            and all(eligible(p) for p in paths)
            and len(set(paths)) == len(paths))


def scope(row):
    return (row or {}).get('task_scope')


def check_delta(session, relatives, *, current=None):
    limit = scope(session)
    active = scope(journal.current())
    if active and limit != active:
        raise PermissionError('업무 수리의 사본 범위를 다른 세션으로 바꿀 수 없습니다')
    if not limit:
        return
    paths = limit.get('paths')
    if not valid_paths(paths):
        raise PermissionError('업무 수리의 구현 범위가 유효하지 않습니다')
    from program_boundary import change
    support = {p for p in relatives if (change(p, session.get('baseline', {}).get(p),
               {'pending': True}) or {}).get('kind') == 'test'}
    # Only collection with actual bytes may accept an official owner's output.
    # A file-path preflight cannot borrow a previous registry receipt.
    if current is not None:
        support.update(p for p in relatives if (item := change(
            p, session.get('baseline', {}).get(p), current.get(p),
            managed=session.get('managed_files'))) and item['mutable'] and item['kind'] == 'managed')
    outside = set(relatives) - set(paths) - session.get('derived_files', {}).keys() - support
    if outside:
        raise PermissionError('업무 수리 범위 밖 변경: ' + ', '.join(sorted(outside)))


def parent_of(row, base=None, *, check=True):
    limit = scope(row)
    if not limit:
        return None
    parent = journal.read(limit['parent'], base)
    if not parent or not parent_tasks.is_task(parent) or parent.get('repair_child') != limit['root']:
        raise PermissionError('수리의 원래 업무 연결이 유효하지 않습니다')
    if check:
        from task_cancellation import requested
        owner = 'system' if parent['system_ai'] else parent['project_id']
        if (parent['status'] != 'waiting_repair' or journal.cancelled(parent, base)
                or requested(owner, parent['original_task_id'])):
            raise PermissionError('원래 업무가 취소되었거나 수리 대기 상태가 아닙니다')
        budget = parent['budget']
        if (budget.get('deadline_at') is not None and budget['deadline_at'] <= time.time()
                or budget.get('hard_token_limit') is not None
                and budget['input'] + budget['output'] >= budget['hard_token_limit']):
            raise PermissionError('원래 업무의 관측 예산·시간 한도가 끝났습니다')
        import conversation_sessions as sessions
        b = parent['last_conversation']
        with sessions.connection(b['db_path']) as conn:
            last = conn.execute('SELECT id,state FROM conversation_turns WHERE session_id=? '
                                'ORDER BY started_at DESC,id DESC LIMIT 1', (b['session_id'],)).fetchone()
        if not last or last[0] != b['turn_id'] or last[1] == 'cancelled':
            raise PermissionError('원래 대화에 새 요청이 있습니다. 이전 업무의 수리를 자동 실행하지 않습니다')
    return parent


def request(handler, payload, context, *, framing_factory):
    """관측 결함과 명시한 같은 단위의 구현을 기존 수리 실행에 맡긴다. 완성된 패치는 선택이다."""
    if context.tool_name != 'patch_op' or payload.get('op', 'propose') != 'propose' or handler._red_grant_active():
        return None
    raw = handler._get_path(payload)
    if not raw or not handler._REPO_ROOT:
        return None
    from runtime_utils import expand_body_path
    repo = Path(handler._REPO_ROOT).resolve()
    path = Path(expand_body_path(raw))
    path = path if path.is_absolute() else repo / path
    if not path.is_relative_to(repo):
        return None
    relative = path.relative_to(repo).as_posix()
    if not eligible(relative):
        return None
    paths = payload.get('paths', [relative])
    if not valid_paths(paths) or relative not in paths:
        raise ValueError('paths는 path를 포함하는 일반 프로그램의 정규 상대 경로 1~64개여야 합니다. 보호 코어는 제외합니다')
    from execution_turn import current
    from supervision_bus import current as supervisor
    turn, controller = current(), supervisor()
    if not turn or not controller or controller.repair_granted:
        raise PermissionError('직접 사용자 업무의 실행 문맥이 필요합니다')
    for rel in paths:
        file = repo / rel
        if not file.is_file() or file.resolve() != file or file.stat().st_nlink != 1:
            raise PermissionError('기존 일반 구현 파일만 업무 중 수리할 수 있습니다')
    reason = str(payload.get('reason') or '').strip()
    if not reason:
        raise ValueError('관측한 구현 결함과 원래 업무의 관계를 reason에 적으세요')
    before = path.read_text()
    content = payload.get('content')
    if content is None and ('old_string' in payload or 'new_string' in payload):
        old, new = payload.get('old_string'), payload.get('new_string')
        if not isinstance(old, str) or not old or not isinstance(new, str) or before.count(old) != 1:
            raise ValueError('old_string은 현재 구현에 정확히 한 번 있어야 합니다')
        content = before.replace(old, new, 1)
    if content is not None and (not isinstance(content, str) or content == before):
        raise ValueError('실제 구현 변경이 필요합니다')
    try:
        if content is not None and path.suffix == '.py':
            compile(content, relative, 'exec')
    except (SyntaxError, ValueError) as exc:
        raise ValueError(f'수정안의 Python 구문이 유효하지 않습니다: {exc}') from exc
    parent_tasks.arm(turn)
    parent = journal.read(turn.continuation_key) if turn.continuation_key else None
    if not parent:
        raise PermissionError('원래 대화·취소·예산을 보존할 수 없는 실행은 자동 수리하지 않습니다')
    if parent.get('awaiting_user'):
        raise PermissionError(parent['response'])
    signature = hashlib.sha256(json.dumps({
        'path': relative, 'content': content,
        'baseline': {rel: hashlib.sha256((repo / rel).read_bytes()).hexdigest() for rel in sorted(paths)},
    }, sort_keys=True).encode()).hexdigest()
    if parent.get('repair_child'):
        if parent.get('repair_signature') != signature:
            raise PermissionError('진행 중인 수리 뒤에 원래 업무로 복귀해야 합니다')
        controller.apply_scheduled = {'task_repair': parent['repair_child']}
        return json.dumps({'success': True, 'pending_repair': True, 'key': parent['repair_child'], 'message': NOTICE}, ensure_ascii=False)
    if signature in parent.get('repair_signatures', []) or len(parent.get('repair_signatures', [])) >= 3:
        raise PermissionError('같은 수정의 반복 또는 원래 업무의 수리 시도 한도입니다')
    allocation = allocate_budget(parent, turn.repair_limits)
    if exhausted := budget_reason(parent):
        finish_budget(parent)
        notice = pause_report(parent, exhausted, f'수리 요청 사유: {reason[:1000]}\n이번 수리 사본을 열기 전에 중단했습니다.')
        parent.update(status='blocked', reason=exhausted, response=notice, awaiting_user=True,
                      delivery_pending={'text': notice, 'completion': True})
        journal.save(parent)
        controller.apply_scheduled = {'awaiting_user': True}
        return json.dumps({'success': False, 'pending_repair': False, 'applied': False,
                           'reason': notice,
                           'repair_budget': allocation}, ensure_ascii=False)
    key = 'work-repair-' + hashlib.sha256((parent['task_id'] + signature).encode()).hexdigest()[:28]
    execution = key.replace('work-repair-', 'work-exec-')
    limit = {'parent': parent['task_id'], 'root': key, 'paths': paths}
    st = handler._staging_mod()
    with st._candidate.locked(str(repo), 'application'):
        candidate = st.stage_file(str(repo), execution, str(path))
        if not candidate:
            raise RuntimeError('수리 사본을 준비하지 못했습니다')
        session = st.read_session(str(repo), execution)
        session.update(task_scope=limit, repair_policy=2, program_policy=1, root_task_id=key)
        if content is not None:
            st._candidate.target(repo / session['worktree'], relative).write_text(content)
        st._candidate.collect(str(repo), session)
        st._save_session(str(repo), session)
    # 원래 기준을 후보 적용의 조건으로 삼지 않는다. 수리 검사 뒤 부모가 실제 업무를 마친다.
    goal = ('원래 사용자 업무를 계속하기 위해 관측된 구현 결함을 수리하세요. 기존 공개 계약·권한·지침을 유지하고 '
            '사본에서 관련 검사를 수행해 self:patch apply로 반영하세요. 파일 범위를 넓히지 마세요. '
            '수리 완료가 원래 업무 완료는 아니며 부모 실행자가 남은 일을 맡습니다. '
            '새 근거 없이 같은 실패를 반복하지 마세요. 검사·활성화까지 예산에 맞지 않거나 다른 방법이 유리하면 '
            '진행 상황과 남은 작업을 남기세요. 예산이 소진되면 원래 사용자에게 계속할지 묻습니다. '
            '후속 접수나 검사 생략으로 완료를 대신하지 마세요.\n' + json.dumps(
                {'original_goal': parent['goal'], 'observed_defect': reason, 'implementations': paths,
                 'diagnose_first': content is None, 'repair_budget': allocation}, ensure_ascii=False))
    child = {'task_id': key, 'root_task_id': key, 'resume_task_id': execution, 'staging_task_id': execution,
             'task_scope': limit, 'status': 'waiting_execution', 'phase': 'execution', 'retry_at': 0,
             'authorized_origin': 'user', 'goal': goal, 'framing': framing_factory(goal), 'repair_policy': 2,
             'attempt': 0, 'failures': [], 'worktree': session['worktree'], 'created_at': time.time(),
             **{k: parent[k] for k in ('agent_id', 'project_id', 'system_ai')}}
    parent.update(status='waiting_repair', repair_child=key, repair_signature=signature,
                  repair_signatures=[*parent.get('repair_signatures', []), signature],
                  repair_observation=reason)
    from situation_evidence import checkpoint
    parent['recovery_checkpoint'] = checkpoint(turn)
    # 저장 사이 사망 시 부모는 같은 child key를 복원한다. 부모 없는 자식은 실행하지 않는다.
    parent['repair_request'] = child
    journal.save(parent)
    journal.save(child)
    controller.apply_scheduled = {'task_repair': key}
    return json.dumps({'success': True, 'pending_repair': True, 'key': key, 'message': NOTICE}, ensure_ascii=False)


def pending():
    from execution_turn import current
    turn = current()
    row = journal.read(turn.continuation_key) if turn and turn.continuation_key else None
    if row and turn.task == row['execution_task_id']:
        return row if row.get('status') == 'waiting_repair' or row.get('awaiting_user') else None


def pending_response():
    """어느 실행 구간에서 접수했든 원래 업무의 성공 판정 대신 인계 대기를 기록한다."""
    row = pending()
    if not row:
        return None
    from thread_context import set_goal_eval_outcome
    if row.get('awaiting_user'):
        set_goal_eval_outcome(False, status='BLOCKED', reason=row['reason'])
        return row['response']
    set_goal_eval_outcome(False, status='PENDING_REPAIR', reason=NOTICE)
    return NOTICE


def inherit_budget(turn):
    row = journal.current()
    if not turn or not scope(row):
        return
    parent = parent_of(row)
    from principal import is_owner
    from thread_context import get_task_origin
    if not is_owner() or get_task_origin() != 'user':
        raise PermissionError('직접 소유자 업무만 수리 예산을 이어받습니다')
    if row['resume_task_id'] != turn.task or row['agent_id'] != turn.agent or row['goal'] != turn.request:
        raise PermissionError('수리 자식 실행 신원이 다릅니다')
    parent_tasks.restore_budget(turn, parent)
    turn.continuation_key = parent['task_id']
    budget = parent.get('repair_budget')
    if not budget or budget.get('started_at') is None:
        return  # 구 판본 인계는 기존 계약으로 종료한다.
    from providers.base import _turn_token_ledger
    from runtime_utils import get_base_path
    ledger = _turn_token_ledger.get()
    base = get_base_path()
    previous_cancel = turn.cancel_check
    deadline = time.monotonic() + max(0, budget['deadline_at'] - time.time())
    stopped = False

    def cancelled():
        nonlocal stopped
        if previous_cancel and previous_cancel():
            return True
        used = ledger['input'] + ledger['output']
        reason = budget_reason(parent, used=used, now=budget['deadline_at']
                               if time.monotonic() >= deadline else budget['started_at'])
        if not reason or publication_pending(row, base):
            return False
        if not stopped:
            # 사용자의 취소 표식을 세우지 않는다. 부모의 한도·취소와 자식의 몫 종료는 별개다.
            with parent_tasks._checkpoint_lock:
                # CLI watchdog는 ContextVar가 없는 스레드에서도 이 콜백을 부른다.
                # 포획한 같은 원장의 관측량만 갱신하고 부모의 전체 한도는 보존한다.
                latest = journal.read(parent['task_id'], base)
                latest['budget'].update({k: ledger.get(k, 0) for k in
                                         ('input', 'output', 'cache_read', 'execution_calls')})
                latest['repair_budget']['stop_reason'] = reason
                journal.save(latest, base)
            stopped = True
        return True

    turn.cancel_check = cancelled


def pause_report(row, reason, progress):
    budget = row['repair_budget']
    return (f"{reason} 수리에 기록된 누적 사용량은 {budget['spent_seconds']:.1f}초, "
            f"{budget['spent_tokens']:,}토큰입니다.\n\n{progress}\n\n이 작업을 계속할까요?")


def advance_parent(row, base, completion_check):
    """수리 종결 영수증을 확인한 뒤에만 일반 업무의 복귀를 연다."""
    key = row.get('repair_child')
    if not key:
        return row
    child = journal.read(key, base)
    if not child:
        child = journal.save(row['repair_request'], base)
    seen = set()
    while child.get('status') == 'continued' and child.get('child_task_id'):
        if child['task_id'] in seen:
            raise ValueError('수리 인계 순환')
        seen.add(child['task_id'])
        child = journal.read(child['child_task_id'], base)
        if not child:
            return None
    if child['status'] not in journal.TERMINAL:
        return None
    from restart_protocol import read_json
    session = read_json(Path(base) / 'data/system_ai_state/repair_sessions' /
                        (journal.key(child.get('staging_task_id') or child['task_id']) + '.json')) or {}
    passed, reason = completion_check(session, child, base)
    limit_reason = budget_reason(row)
    finish_budget(row)
    row.update(repair_result={'task': child['task_id'], 'success': passed, 'reason': reason,
                              'failure': (limit_reason or child.get('reason', '')) if not passed else '',
                              'worktree': child.get('worktree'), 'session_status': session.get('status'),
                              'repair_budget': row.get('repair_budget'),
                              'followup_scheduled': False,
                              'response': child.get('response', '')}, returning_from_repair=True)
    row.pop('repair_child', None)
    row.pop('repair_request', None)
    if limit_reason:
        progress = []
        if observation := row.get('repair_observation'):
            progress.append('수리 요청 사유: ' + observation[:1000])
        if targets := scope(child):
            progress.append('수리 대상: ' + ', '.join(targets['paths']))
        if files := session.get('files'):
            progress.append('사본에 기록된 변경: ' + ', '.join(files))
        progress.append(reason)
        if worktree := child.get('worktree'):
            progress.append('수리 사본: ' + str(Path(base) / worktree))
        if summary := child.get('response'):
            progress.append(summary[:1500])
        notice = pause_report(row, limit_reason, '\n'.join(progress))
        row.update(status='blocked', reason=limit_reason, response=notice, awaiting_user=True,
                   delivery_pending={'text': notice, 'completion': True})
        return journal.save(row, base)
    row.update(status='waiting', process='', generation='')
    return journal.save(row, base)
