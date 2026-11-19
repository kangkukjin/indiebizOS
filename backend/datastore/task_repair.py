"""일반 업무가 발견한 구현 결함의 한정 수리. 부모 목적과 수리 목적을 별도로 보존한다."""
import hashlib
import json
import math
import re
import time
from dataclasses import asdict
from pathlib import Path

import component_continuation as parent_tasks
import repair_continuation as journal

from program_boundary import describe, eligible
NOTICE = '원래 업무에 필요한 구현 수리를 진행합니다. 수리 예산이 끝나면 진행 상황을 보고하고 계속할지 여쭙겠습니다.'
TIME_LIMIT = '업무 중 수리 몫의 시간 한도에 도달했습니다.'
TOKEN_LIMIT = '업무 중 수리 몫의 토큰 한도에 도달했습니다.'
# 사용자가 계속하라고 답한 턴의 응답. 무엇이 이어지는지에 따라 갈린다(resume_paused 의 반환값이 열쇠).
RESUMED = {
    'child': '같은 수리 사본에서 이어갑니다. 수리 예산을 새로 열었습니다. 수리가 끝나면 원래 업무로 돌아가고, '
             '예산이 다시 끝나면 진행 상황을 보고하고 계속할지 여쭙겠습니다.',
    'parent': '원래 업무를 이어갑니다. 수리 예산을 새로 열었습니다. 예산이 다시 끝나면 진행 상황을 보고하고 '
              '계속할지 여쭙겠습니다.',
}
WHOLE_LIMIT = '원래 업무의 전체 시간·토큰 한도가 끝나 이어갈 수 없습니다. 남은 일은 새 요청으로 맡겨 주세요.'
# 멈춘 지 하루가 지난 질문에는 답해도 잇지 않는다. 멈춘 수리를 사용자의 말로 잇는 판정의 최근 창과 같다
# (framing_record.RECENT_WINDOW_S). 매 턴의 원장 조회도 이 창 안의 기록으로 한정된다.
ANSWER_WINDOW_S = 24 * 3600


class RepairBudgetExpired(TimeoutError):
    pass


def allocate_budget(parent, settings=None):
    """첫 접수 때 소유자의 한도를 고정한다. 시계는 수리 실행이 열릴 때 start_budget 이 켠다.

    settings는 소유자의 agent_resource_limits.task_repair 설정이다. 모델의
    도구 인자나 수리 후보가 한도를 새로 만들거나 늘리지 않는다.
    """
    budget = parent.get('repair_budget')
    if budget is None:
        settings = settings or {}
        # 기본값은 간단한 수리 하나가 끝까지 갈 크기다(2026-11-20, 그 전에는 90초·50만 토큰). 기록이 남은 수리의
        # 사본 준비→완료 판정이 15~270초, 검사 실패가 낀 것은 449초였고, CLI 실행자의 관측 토큰(캐시 읽기
        # 포함)은 초당 6~9천이다. 옛 값은 82초짜리 턴 하나(약 70만 토큰)보다 작았다.
        policy = {'seconds': 600, 'tokens': 5000000, 'return_fraction': .25, 'return_seconds': 10}
        for name, default in policy.items():
            value = settings.get(name, default)
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or value < 0
                    or name == 'return_fraction' and not 0 < value < 1):
                raise ValueError('유효하지 않은 업무 수리 예산: ' + name)
            policy[name] = value
        budget = parent['repair_budget'] = {**policy, 'spent_seconds': 0, 'spent_tokens': 0}
    return budget


def available(parent, *, now=None):
    """지금 수리 실행을 열면 쓸 수 있는 (초, 토큰). 부모의 전체 한도는 바꾸지 않고 복귀 여유를 남긴다."""
    now = time.time() if now is None else now
    budget, whole = parent['repair_budget'], parent['budget']
    # 사용자가 계속하라고 답할 때마다 처음과 같은 크기의 몫을 한 번 더 연다. 누적 사용량은 지우지 않는다.
    grants = 1 + budget.get('approvals', 0)
    seconds = max(0, budget['seconds'] * grants - budget['spent_seconds'])
    if whole.get('deadline_at') is not None:
        remaining = max(0, whole['deadline_at'] - now)
        reserve = max(budget['return_seconds'], remaining * budget['return_fraction'])
        seconds = min(seconds, max(0, remaining - reserve))
    tokens = max(0, budget['tokens'] * grants - budget['spent_tokens'])
    if whole.get('hard_token_limit') is not None:
        remaining = max(0, whole['hard_token_limit'] - (whole['input'] + whole['output']))
        tokens = min(tokens, math.floor(remaining * (1 - budget['return_fraction'])))
    return seconds, tokens


def start_budget(parent, *, now=None):
    """수리 실행이 열리는 순간 시계와 토큰 시작점을 잡는다.

    접수한 턴이 닫히는 동안 흐른 시간과 그 턴이 끝나며 늦게 정산되는 토큰은 부모의 것이다. 접수 때 시계를
    켜던 판본에서는 접수 19초 뒤 부모 턴의 약 70만 토큰이 한꺼번에 보고되어 수리가 한 번도 돌지 못하고
    '몫 소진'으로 닫혔다(2026-11-20 00:23, study). 같은 몫 안의 재개·재기동은 시계를 다시 시작하지 않는다.
    """
    budget = parent.get('repair_budget')
    if not budget or budget.get('started_at') is not None:
        return budget
    now = time.time() if now is None else now
    seconds, tokens = available(parent, now=now)
    used = parent['budget']['input'] + parent['budget']['output']
    budget.update(started_at=now, deadline_at=now + seconds, token_start=used, token_ceiling=used + tokens)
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
        return TIME_LIMIT
    if used >= budget['token_ceiling']:
        return TOKEN_LIMIT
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


def whole_spent(budget):
    """원래 업무 전체의 시간·관측 토큰 한도가 끝났는가(수리 몫과 별개)."""
    return bool(budget.get('deadline_at') is not None and budget['deadline_at'] <= time.time()
                or budget.get('hard_token_limit') is not None
                and budget['input'] + budget['output'] >= budget['hard_token_limit'])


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
        if whole_spent(parent['budget']):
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
    seconds, tokens = available(parent)
    if seconds <= 0 or tokens <= 0:
        exhausted = TIME_LIMIT if seconds <= 0 else TOKEN_LIMIT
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
            f"{budget['spent_tokens']:,}토큰입니다.\n\n{progress}\n\n"
            "계속하라고 답하시면 수리 예산을 새로 열어 이어갑니다. 이 작업을 계속할까요?")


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
    # 묻는 것은 끝나지 않은 수리를 계속할지다. 수리가 정본 반영·검사·커밋까지 끝났으면 물을 것이 없다 —
    # 게시·재기동을 기다리는 사이 시간 한도가 지났더라도 원래 업무로 돌아간다.
    if limit_reason and not passed:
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


# ── 예산이 끝나 멈춘 업무에 사용자가 답했을 때 ─────────────────────────────────────────────────────────
# 멈춘 업무는 원장에 blocked + awaiting_user 로 남는다. 답을 읽는 판정은 인지 쪽(repair_resume.answer_pause)에
# 있고, 여기는 어느 업무가 답을 기다리는지와 원장을 다시 여는 일만 한다.

def paused_for(binding, agent, base=None):
    """이 대화에서 답을 기다리는 업무. 멈춘 뒤 사용자의 첫 말에서만 찾는다.

    그 사이 다른 요청이 있었으면 이전 업무를 잇지 않는다(parent_of 의 '원래 대화에 새 요청' 규칙과 같다).
    질문이 아직 대화에 보이지 않았으면 사용자의 말은 그 답이 아니다. 멈춘 지 ANSWER_WINDOW_S 가 지난 것도 아니다.
    """
    import conversation_sessions as sessions
    from restart_protocol import read_json
    if not binding or not getattr(binding, 'turn_id', ''):
        return None
    here = (str(binding.db_path), binding.owner, binding.session_id)
    recent = time.time() - ANSWER_WINDOW_S
    for path in sorted(journal.directory(base).glob('component-parent-*.json')):
        try:
            if path.stat().st_mtime < recent:
                continue
        except OSError:
            continue
        row = read_json(path)
        if not (parent_tasks.is_task(row) and row.get('awaiting_user') and row.get('status') == 'blocked'
                and row.get('agent_id') == agent and row.get('repair_budget')):
            continue
        origin = row['conversation']
        if (str(origin['db_path']), origin['owner'], origin['session_id']) != here:
            continue
        table = 'conversations' if row['system_ai'] else 'messages'
        with sessions.connection(binding.db_path) as conn:
            previous = conn.execute('SELECT id FROM conversation_turns WHERE session_id=? AND id!=? '
                                    'ORDER BY started_at DESC,id DESC LIMIT 1',
                                    (binding.session_id, binding.turn_id)).fetchone()
            asked = conn.execute(f'SELECT 1 FROM {table} WHERE session_id=? AND content=?',
                                 (binding.session_id, row.get('response', ''))).fetchone()
        if previous and previous[0] == row['last_conversation']['turn_id'] and asked:
            return row
    return None


def decline_pause(parent, base=None, *, reason='사용자의 다음 말이 계속하라는 답이 아니었습니다.'):
    """질문을 닫는다. 멈춘 업무는 그대로 남고 나중에 저절로 이어지지 않는다."""
    parent.pop('awaiting_user', None)
    parent.pop('delivery_pending', None)   # 질문은 이미 대화에 있다(paused_for 가 확인했다)
    parent['user_decision'] = reason
    return journal.save(parent, base)


def _latest_child(parent, base=None):
    """멈춘 수리의 마지막 실행 기록과 그 앞의 기록들. 수리 구간이 여러 번 이어졌으면 인계 연결을 끝까지 따라간다."""
    row = journal.read((parent.get('repair_result') or {}).get('task') or '', base)
    limit = scope(row)
    if not limit or limit.get('parent') != parent['task_id']:
        return None, []
    row = journal.read(limit['root'], base) or row
    earlier = []
    while row.get('child_task_id') and len(earlier) < 64:
        following = journal.read(row['child_task_id'], base)
        if not following or scope(following) != limit:
            break
        earlier.append(row)
        row = following
    return row, earlier


def resume_paused(parent, binding, base=None):
    """사용자가 계속하라고 답했다. 같은 크기의 수리 몫을 한 번 더 열고 멈춘 자리에서 잇는다.

    사본이 정본 반영 전(staging)이면 같은 사본의 수리 실행을 다시 연다 — 'child'. 사본을 열기 전에 멈췄거나
    사본이 그 단계를 지났으면 원래 업무를 재개해 실행자가 새 몫으로 다음 수단을 고른다 — 'parent'.
    이 턴이 끝난 뒤 기존 인계 소비자가 실행한다. 새 실행기를 만들지 않는다.
    """
    budget = parent['repair_budget']
    budget['approvals'] = budget.get('approvals', 0) + 1
    budget.pop('stop_reason', None)
    for name in ('awaiting_user', 'delivery_pending', 'user_decision'):
        parent.pop(name, None)
    parent.update(last_conversation=asdict(binding), process='', generation='')
    child, earlier = _latest_child(parent, base)
    session = journal.staging_session(child.get('staging_task_id') or child['task_id'], base) if child else None
    if child and (session or {}).get('status') == 'staging' and not journal.cancelled(child, base):
        for row in earlier:   # 종결 처리가 연결의 모든 기록을 blocked 로 닫았다. 연결을 되살린다.
            journal.save({**row, 'status': 'continued'}, base)
        turn = child.get('execution_round', 0) + 1
        child.update(status='waiting_execution', phase='execution', retry_at=time.time(), execution_round=turn,
                     resume_task_id='execute_' + hashlib.sha256((child['task_id'] + str(turn)).encode()).hexdigest()[:32],
                     reason='사용자가 수리를 계속하라고 답했습니다.',
                     next_instruction='사용자가 수리를 계속하라고 답해 수리 예산이 새로 열렸다. 같은 사본에서 남은 수리를 '
                                      '이어 간다. 이미 끝낸 수정·검사는 반복하지 않는다.')
        child.pop('evaluation', None)
        journal.save(child, base)
        parent.pop('repair_result', None)
        parent.pop('returning_from_repair', None)
        parent.update(status='waiting_repair', repair_child=scope(child)['root'], response='',
                      reason='사용자의 답으로 같은 사본의 수리를 잇습니다.')
        journal.save(parent, base)
        return 'child'
    result = dict(parent.get('repair_result') or {'success': False, 'failure': parent.get('reason', ''),
                                                  'followup_scheduled': False})
    result.update(repair_budget=budget, user_decision='사용자가 계속하라고 답해 수리 예산이 새로 열렸다.')
    parent.pop('repair_child', None)
    parent.pop('repair_request', None)
    parent.update(status='waiting', repair_result=result, returning_from_repair=True, response='',
                  reason='사용자의 답으로 원래 업무를 잇습니다.')
    journal.save(parent, base)
    return 'parent'
