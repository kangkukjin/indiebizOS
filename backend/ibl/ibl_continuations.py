"""Task-completion wakeups over the existing journal, independent of HTTP leases.

Only a persisted owner invocation can run unattended. Approval suspensions never
wake automatically; all other principals retain explicit, authenticated resume.
"""
import json
from contextlib import nullcontext
import sqlite3
import threading
from pathlib import Path
import runtime_work

_stop = threading.Event()
_worker = None
_changed = threading.Event()
_guard = threading.Lock()
_targets = set()
_subscriptions = {}


def _forget(wake):
    with _guard:
        old = _subscriptions.pop(wake, None)
        if old:
            old.close()
        _targets.discard(wake)


def _follow(wake, ref, *, initial=False):
    """기존 재개 루프의 다음 대조를 앞당긴다. 새 권한이나 실행 요청은 만들지 않는다."""
    from execution_signals import Subscription, task_key
    if not ref or _stop.is_set() or not _worker or not _worker.is_alive():
        return
    key = task_key(ref)

    def signal():
        with _guard:
            if not _stop.is_set() and _subscriptions.get(wake) is sub:
                _targets.add(wake)
                _changed.set()

    with _guard:
        if _stop.is_set():
            return
        old = _subscriptions.get(wake)
        if old and old.key == key:
            return
        if old:
            old.close()
        if len(_subscriptions) >= 4096:
            return  # 기존 순회로 대조한다
        sub = Subscription(key, signal)
        _subscriptions[wake] = sub
    if initial:
        signal()  # 마지막 상태 조회와 대기 등록 사이의 완료도 회수한다



def remember(journal, request, project_path, agent_id, input_evidence=None):
    import principal
    from thread_context import get_allowed_nodes, get_task_origin, get_current_task_id, get_current_agent_id, snapshot
    from ibl_v2_ir import pack
    journal.db.execute('CREATE TABLE IF NOT EXISTS continuation(request TEXT, result TEXT)')
    repairing = bool(getattr(journal, 'repair_plan', None))
    if not journal.resuming or repairing:
        import conversation_sessions as sessions
        from dataclasses import asdict
        binding = sessions.effect_current()
        payload = {'actor': get_current_agent_id(), 'conversation': asdict(binding) if binding else None, 'request': pack({k: v for k, v in request.items() if k not in ('approval', 'resume', 'repair')}),
                   'project_path': str(Path(project_path).resolve()), 'agent_id': agent_id,
                   'allowed': sorted(get_allowed_nodes()) if get_allowed_nodes() is not None else None,
                   'origin': get_task_origin(), 'task_id': get_current_task_id(),
                   'input_evidence': input_evidence,
                   'context': {k: v for k, v in snapshot().items() if k in (
                       'project_id', 'agent_id', 'agent_name', 'call_channel', 'delegation_chain')},
                   'automatic': principal.current() == principal.OWNER}
        if repairing:
            journal.db.execute('UPDATE continuation SET request=?,result=NULL', (json.dumps(payload),))
        else:
            journal.db.execute('INSERT INTO continuation(request,result) VALUES(?,NULL)', (json.dumps(payload),))
        journal.db.commit()


def finished(journal, result, project_path):
    from ibl_v2_ir import projection
    import task_receipts as T
    result['task_ref'] = T.ref('ibl_run', journal.run_id, str(Path(project_path).resolve()))
    stored = projection(result)
    if hasattr(journal, 'result_roots'):
        stored['_result_roots'] = journal.result_roots
    if getattr(journal, 'part_index', None):
        stored['_part_index'] = journal.part_index
    journal.db.execute('UPDATE continuation SET result=?', (json.dumps(stored, ensure_ascii=False),))
    journal.db.commit()
    wake = journal.root / (journal.run_id + '.wake')
    if not result.get('suspended'):
        from execution_signals import task_changed
        task_changed(result['task_ref'])
    if result.get('suspended') and (result.get('diagnostic') or {}).get('code') == 'TASK_PENDING':
        if (result.get('waiting', {}).get('task_ref') or {}).get('kind') == 'question':
            saved = json.loads(journal.db.execute('SELECT request FROM continuation').fetchone()[0])
            saved['question_wait'] = True
            journal.db.execute('UPDATE continuation SET request=?', (json.dumps(saved),))
            journal.db.commit()
        wake.touch(mode=0o600)
        waiting = (result.get('waiting') or {}).get('task_ref')
        if waiting and json.loads(journal.db.execute('SELECT request FROM continuation').fetchone()[0]).get('automatic'):
            _follow(wake, waiting, initial=True)
        import member_runtime
        state = member_runtime.current()
        if state and state.get('program_project'):
            from ibl_questions import member_waiting
            question = member_waiting(state['local_task_id'])
            if question:
                state['input_required'] = question['title']
    elif result.get('suspended') and (result.get('diagnostic') or {}).get('code') == 'PART_PENDING':
        # 행 결과의 합류 보류로 멈췄다. 기다리는 자식 작업은 없다 — 결정이 원장에 쌓이면 같은 순회가 깨운다.
        saved = json.loads(journal.db.execute('SELECT request FROM continuation').fetchone()[0])
        saved['part_wait'] = True
        journal.db.execute('UPDATE continuation SET request=?', (json.dumps(saved),))
        journal.db.commit()
        wake.touch(mode=0o600)
        if saved.get('automatic'):
            _follow(wake, result['task_ref'], initial=True)
    elif wake.exists():
        _forget(wake)
        saved = json.loads(journal.db.execute('SELECT request FROM continuation').fetchone()[0])
        _report_resume(saved, result, journal.run_id)
        wake.unlink(missing_ok=True)


def _report_resume(saved, result, run_id):
    if not saved.get('automatic') or result.get('suspended'):
        return
    if saved.get('conversation'):
        from late_results import deliver
        from ibl_v2_ir import projection
        value = result.get('value') if result.get('success') else result.get('error')
        deliver(saved['conversation'], 'continuation:' + run_id,
                json.dumps(projection(value), ensure_ascii=False), kind='continuation')
    elif saved.get('question_wait') or saved.get('part_wait'):
        from notify_dispatch import notify_user
        from ibl_v2_ir import projection
        ok = result.get('success')
        value = result.get('value') if ok else result.get('error')
        message = value if isinstance(value, str) else json.dumps(projection(value), ensure_ascii=False)
        after = '답변 후' if saved.get('question_wait') else '보류 결정 후'
        notify_user(after + (' 실행 완료' if ok else ' 실행 실패'), message[:2000],
                    source='question_result' if saved.get('question_wait') else 'part_result')


def _wrote(path):
    """멈추기 전에 바깥 상태를 바꾼 호출이 있었나. 알 수 없으면 있었다고 본다."""
    try:
        with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=1) as db:
            if 'state_change' not in {r[1] for r in db.execute('PRAGMA table_info(calls)')}:
                return True
            return bool(db.execute('SELECT 1 FROM calls WHERE state_change=1 LIMIT 1').fetchone())
    except sqlite3.Error:
        return True


RERUN_HELD = (' 답은 물음 기록에 남아 있습니다. 멈추기 전에 쓴 작업이 있어 자동으로 다시 돌리지 않았습니다 — '
              '같은 문장을 reuse:{run_id:"%s"}로 다시 실행하면 같은 물음은 다시 묻지 않습니다.')


PART_RERUN_HELD = (' 보류와 결정은 그 실행의 기록에 남아 있습니다. 멈추기 전에 쓴 작업이 있어 자동으로 다시 돌리지 않았습니다 — '
                   '다시 실행하면 그 결정은 따라오지 않습니다.')


def _read(path):
    if path.is_symlink() or not path.is_file():
        return None
    try:
        with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=1) as db:
            row = db.execute('SELECT request,result FROM continuation').fetchone()
            if not row or not row[1]:
                return None
            saved, result = json.loads(row[0]), json.loads(row[1])
            times = db.execute('SELECT created,ended FROM lifecycle').fetchone()
            result['_run_times'] = times
            return saved, result
    except (sqlite3.Error, ValueError):
        return None


def task_status(ref, *, any_actor=False):
    import task_receipts as T
    from ibl_run_journal import journal_root
    import re
    # 관측 옵션(_view 등)은 참조의 신원이 아니다 — 소유 확인은 원래 참조로 한다.
    observe = ref.get('_view')
    ref = {k: v for k, v in ref.items() if not k.startswith('_')}
    if not re.fullmatch('[0-9a-f]{32}', str(ref.get('task_id', ''))):
        return T.view(ref, T.UNKNOWN)
    path = journal_root(ref.get('owner') or '.') / (ref['task_id'] + '.sqlite')
    row = _read(path.absolute())
    from ibl_run_control import enrich as _enrich
    enrich = lambda r, base: _enrich(r, base, observe, any_actor=any_actor)
    if not row:
        return enrich(ref, T.view(ref, T.UNKNOWN))
    result = row[1]
    state = T.SUCCEEDED if result.get('success') else T.WAITING_CHILDREN if result.get('suspended') else T.FAILED
    if (result.get('diagnostic') or {}).get('kind') == 'cancelled':
        state = T.CANCELLED
    elif state not in T.TERMINAL and path.with_suffix('.cancel').exists():
        state = T.CANCEL_REQUESTED
    return enrich(ref, T.view(ref, state, result=result.get('value'), error=None if result.get('success') else result.get('error'),
                  accepted_at=(result.get('_run_times') or [None, None])[0],
                  ended_at=(result.get('_run_times') or [None, None])[1] if state in T.TERMINAL else None,
                  progress={'resume': result.get('resume'), 'waiting': result.get('waiting')}))


def completed_call(ref, source):
    """Read a successful owned execution for explicit learning; never invent a result."""
    import re
    from ibl_run_journal import journal_root
    from ibl_v2_ir import unpack
    if (not isinstance(ref, dict) or ref.get('kind') != 'ibl_run' or
            not isinstance(ref.get('owner'), str) or
            not re.fullmatch('[0-9a-f]{32}', str(ref.get('task_id', '')))):
        return None
    path = journal_root(ref['owner']) / (ref['task_id'] + '.sqlite')
    row = _read(path.absolute())
    if not row:
        return None
    saved, result = row
    request = unpack(saved['request'])
    if (request.get('code') != source or result.get('success') is not True or
            result.get('executed') is not True or result.get('source_complete') is not True):
        return None
    return {'tool_name': 'execute_ibl', 'input': request, 'result': result, 'success': True}


def task_cancel(ref):
    import task_receipts as T
    from ibl_run_journal import journal_root
    current = task_status(ref)
    if current['state'] in T.TERMINAL or current['state'] == T.UNKNOWN:
        return current
    from ibl_run_control import mark_cancel
    if mark_cancel(ref):
        return task_status(ref)
    path = journal_root(ref.get('owner') or '.') / (ref['task_id'] + '.cancel')
    path.touch(mode=0o600)
    # A suspended owner wait is picked up by the same worker, even if its child
    # remains live. Child cancellation has its own explicit task contract.
    path.with_suffix('.wake').touch(mode=0o600)
    return task_status(ref)


@runtime_work.tracked('ibl-continuation', defer=True)
def sweep(targets=None):
    """Bounded scan of durable waits; journal file locks arbitrate manual resumes."""
    import task_receipts as T
    import principal
    from ibl_run_journal import runs_root, journal_root
    from ibl_v2_ir import unpack
    from thread_context import snapshot, restore, set_allowed_nodes, actor_context
    from ibl_v2_entry import handle_request
    root = runs_root()
    if targets is None:
        with _guard:
            stale = list(_subscriptions)
        for wake in stale:
            if not wake.exists():
                _forget(wake)
    for wake in (root.glob('*/*.wake') if targets is None else targets):
        if targets is not None and (wake.parent.parent != root or not wake.is_file()):
            _forget(wake)
            continue
        path = wake.with_suffix('.sqlite')
        row = _read(path.absolute())
        if not row:
            continue
        saved, result = row
        if not saved.get('automatic'):
            _forget(wake)
            continue
        if not result.get('suspended'):
            _report_resume(saved, result, path.stem)
            wake.unlink(missing_ok=True)
            _forget(wake)
            continue
        diagnostic = result.get('diagnostic') or {}
        cancelled = path.with_suffix('.cancel').is_file()
        if diagnostic.get('code') not in ('TASK_PENDING', 'PART_PENDING') and not cancelled:
            continue
        ref = (result.get('waiting') or {}).get('task_ref')
        import conversation_sessions as sessions
        binding = sessions.Binding(**saved['conversation']) if saved.get('conversation') else None
        _follow(wake, result.get('task_ref') if diagnostic.get('code') == 'PART_PENDING' else ref)
        if diagnostic.get('code') == 'PART_PENDING':
            from ibl_run_parts import ready
            if not cancelled and not ready(path.absolute()):
                continue
        else:
            with sessions.scope(binding):
                if not cancelled and (not ref or T.status(ref)['state'] not in T.TERMINAL | {T.UNKNOWN}):
                    continue
        before = snapshot()
        try:
            restore({**before, **saved.get('context', {})})
            with sessions.scope(binding), principal.narrow(principal.OWNER), actor_context(agent_id=saved.get('actor', saved['agent_id']),
                    task_id=saved.get('task_id'), origin=saved.get('origin')):
                set_allowed_nodes(set(saved['allowed']) if saved['allowed'] is not None else None)
                if path.parent != journal_root(saved['project_path']):
                    continue
                # reuse 로 시작한 실행도 이어 돌 때는 자기 저널에서 복원한다 — 저장된 reuse 를 함께 실으면
                # 'resume 과 reuse 는 함께 못 쓴다'로 거절돼, 다시 멈춘 실행이 답을 받고도 끝나지 못했다.
                request = {k: v for k, v in unpack(saved['request']).items() if k != 'reuse'}
                resumed = handle_request({**request, 'resume': {'run_id': path.stem}}, saved['project_path'], saved['agent_id'],
                                         input_evidence=saved.get('input_evidence'))
                if resumed.get('executed') is False and (resumed.get('diagnostic') or {}).get('code') != 'RESUME_BUSY':
                    # Preserve the rejection (changed definition/authority) as
                    # the observable outcome, rather than a permanent wait.
                    from filelock import FileLock, Timeout
                    try:
                        with FileLock(str(path) + '.lock', timeout=0):
                            with sqlite3.connect(path, timeout=10) as db:
                                db.execute('UPDATE continuation SET result=?', (json.dumps(resumed),))
                            wake.unlink(missing_ok=True)
                            _forget(wake)
                    except Timeout:
                        continue
                    # 사람의 답을 기다리던 실행이 정의·언어 구현의 변경으로 거절됐다. 답을 준 사람은 자리에 없다.
                    # 멈추기 전에 쓴 것이 없으면 같은 요청을 앞 실행의 읽기와 답을 이어받아(reuse) 한 번 다시 돈다.
                    # 쓴 것이 있으면 두 번 쓰지 않도록 돌리지 않고, 이어 돌리는 법을 거절과 함께 알린다.
                    # 보류한 행의 결정을 기다리던 실행도 같다 — 다시 도는 실행이 보류·후보·결정을 물려받는다.
                    outcome = resumed
                    if (resumed.get('diagnostic') or {}).get('code') == 'RESUME_CHANGED' and (
                            saved.get('question_wait') or saved.get('part_wait')):
                        if _wrote(path.absolute()):
                            outcome = {**resumed, 'error': str(resumed.get('error', '')) + (
                                RERUN_HELD % path.stem if saved.get('question_wait') else PART_RERUN_HELD)}
                        else:
                            from ibl_run_parts import inheriting
                            with inheriting(path) if saved.get('part_wait') else nullcontext():
                                outcome = handle_request({**request, 'reuse': {'run_id': path.stem}}, saved['project_path'],
                                                         saved['agent_id'], input_evidence=saved.get('input_evidence'))
                    # 다시 돈 실행이 또 멈췄으면(내용이 달라진 새 물음 등) 그 실행의 대기가 이어서 알린다.
                    _report_resume(saved, outcome, path.stem)
        finally:
            restore(before)


def start():
    global _worker
    import task_receipts as T
    from ibl_run_control import register
    register()
    if _worker and _worker.is_alive():
        return
    _stop.clear()
    def loop():
        import time
        deadline = time.monotonic() + 2
        while not _stop.is_set():
            _changed.wait(max(0, deadline - time.monotonic()))
            if _stop.is_set():
                break
            with _guard:
                targets = tuple(_targets)
                _targets.clear()
                _changed.clear()
            try:
                if time.monotonic() >= deadline:
                    sweep()
                    deadline = time.monotonic() + 2
                elif targets:
                    sweep(targets)
            except Exception as exc:
                deadline = time.monotonic() + 2
                import logging
                logging.getLogger(__name__).warning('IBL continuation wakeup: %s', exc)
    _worker = threading.Thread(target=loop, name='ibl-continuations', daemon=True)
    _worker.start()


def stop():
    _stop.set()
    _changed.set()
    with _guard:
        for sub in _subscriptions.values():
            sub.close()
        _subscriptions.clear()
        _targets.clear()
