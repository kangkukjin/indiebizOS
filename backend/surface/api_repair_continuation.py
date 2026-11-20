"""재기동 제어자의 ACTIVE 통지에서 영속 수리 인계를 소비한다.

웹 요청/사용자 재입력 없이도 같은 에이전트의 기존 명령 경로로 돌아간다.
파일 잠금과 runtime lease는 중복 실행 및 재개 도중 재기동을 막는다.
"""
import asyncio
import hashlib
import threading
import time
from pathlib import Path

from repair_continuation import (TERMINAL, cancelled, claim, directory, outcome, read, resuming,
                                 resume_context, save)
from restart_protocol import OwnerLock, read_json
from runtime_utils import get_base_path

_lock = threading.Lock()
_last_scan = 0.0


def retry_environment(task_id, base):
    """명시적 요청으로 실패한 읽기 확인만 재예약한다. 기존 결과는 보존한다."""
    from repair_continuation import key
    from red_apply import _load_handler
    lock = OwnerLock(directory(base) / (key(task_id) + ".lock"))
    if not lock.acquire():
        raise ValueError("수리 검사가 실행 중입니다")
    try:
        row = read(task_id, base) or {}
        active = row.get("active_verify") or {}
        if row.get("status") != "blocked" or active.get("state") != "failed":
            raise ValueError("종료된 실패 검사만 재실행할 수 있습니다")
        st = _load_handler({"repo": str(base)})._staging_mod()
        session = st.read_session(str(base), key(row.get("staging_task_id") or task_id)) or {}
        sealed = session.get("sealed") or {}
        if not sealed or any(st._candidate.fingerprint(st._candidate.target(base, rel)) != item["after"]
                             for rel, item in sealed.items()):
            raise ValueError("정본이 변경됐습니다. 새 변경 묶음을 검증해야 합니다")
        row.setdefault("active_verify_history", []).append(active)
        row.update(active_verify=None, status="waiting_apply", phase="active_verify",
                   reason="명시적 요청으로 기존 활성 검사 재예약")
        return save(row, base)
    finally:
        lock.close()


def active_check(row, base=None):
    """ACTIVE에서만 소비자가 호출한다. 부수효과의 불확실한 실행은 자동 반복하지 않는다."""
    result = row.get("result") or {}
    command = result.get("active_verify_cmd")
    if result.get("outcome") == "healthy" and not command:
        _commit_ready(row, base)
    if result.get("outcome") != "healthy" or not command:
        row["phase"] = "verify_remaining" if result.get("outcome") == "healthy" else "repair_apply"
        return save(row, base)
    from repair_live_probe import activation_check
    from red_apply import _run_post_verify, ACTIVE_VERIFY_TIMEOUT_S
    def persist(record):
        row.update(phase="active_verify", active_verify=record)
        save(row, base)
    row['active_verify'] = activation_check(base or get_base_path(), row.get('active_verify'),
                                            command, persist, _run_post_verify, timeout=ACTIVE_VERIFY_TIMEOUT_S)
    if row["active_verify"]["state"] == "passed":
        _commit_ready(row, base)
    row["phase"] = "verify_remaining" if row["active_verify"]["state"] == "passed" else "repair_active"
    try:
        import repair_root
        repair_root.note_active_check(Path(base or get_base_path()), _root_id(row), "active_verify_cmd", row["active_verify"])
    except Exception:
        pass
    return save(row, base)


def _commit_ready(row, base=None):
    from red_apply import _load_handler
    from repair_continuation import key
    root = str(base or get_base_path())
    st = _load_handler({"repo": root})._staging_mod()
    session_key = key(row.get("staging_task_id") or row["task_id"])
    sess = st.read_session(root, session_key)
    # 과거 영수증을 소급 각인하지 않는다. 새 판본의 검증된 묶음만 소비한다.
    if sess and sess.get("readiness"):
        # ACTIVE 소비자가 이미 수행한 같은 명령을 각인 경로에서 다시 실행하지 않는다.
        record = row.get('active_verify') or {}
        command = sess['readiness'].get('activation_commands', {}).get('active_verify_cmd')
        if (command and record.get('state') == 'passed' and
                record.get('command_sha256') == hashlib.sha256(command.encode()).hexdigest()):
            sess.setdefault('activation_checks', {})['active_verify_cmd'] = record
            st._save_session(root, sess)
        row["commit"] = st.commit_applied(root, session_key)


def _project_runner(row):
    from api_agents import start_agent
    from agent_registry import agent_runners
    project, agent = row["project_id"], row["agent_id"]
    info = agent_runners.get(project, {}).get(agent, {})
    runner = info.get("runner")
    if runner is None or not runner.running:
        asyncio.run(start_agent(project, agent, None))
        runner = agent_runners[project][agent]["runner"]
    return runner


def _execute(row):
    from task_repair import scope
    if scope(row):
        from api_task_repair import execute
        return execute(row, _execute_bound)
    return _execute_bound(row)


def _execute_bound(row):
    from component_continuation import is_task
    if str(row.get("agent_id", "")).startswith("research:"):
        from research_threads import resume_repair
        return resume_repair(row)
    if not row["system_ai"]:
        from api_agents import _run_agent_command
        return _run_agent_command(row["project_id"], row["agent_id"], _project_runner(row),
                                  row["goal"], continuation=row,
                                  images=row.get('images') if is_task(row) else None)
    from system_ai_core import process_system_ai_message
    from system_ai_memory import (create_task, get_task, complete_task, save_conversation,
                                  get_history_for_ai)
    from thread_context import actor_context, get_goal_eval_outcome
    from episode_logger import EpisodeLogger
    task = row["resume_task_id"]
    with actor_context(agent_id="system_ai", task_id=task, origin="user"):
        try:
            EpisodeLogger.start_episode("시스템 AI", row["goal"], task_id=task)
            if not get_task(task):
                create_task(task, "user@gui", "system_ai", row["goal"], parent_task_id=row["task_id"])
            response, images = process_system_ai_message(
                row["goal"], row.get('history', []) if is_task(row) else get_history_for_ai(limit=7),
                images=row.get('images') if is_task(row) else None,
                extra_role='' if is_task(row) else resume_context(row),
                utterance_author="owner", cancel_check=lambda: cancelled(row))
            evaluation = get_goal_eval_outcome() or {}
            save_conversation("assistant", response, images=images)
            complete_task(task, response)
            return {"response": response, "evaluation": evaluation}
        finally:
            EpisodeLogger.end_episode()


def _root_id(row):
    import repair_root
    return repair_root.key(row.get("root_task_id") or row["task_id"])


def _deliver(row, text, base=None, *, completion=False):
    """사용자 전달 — 완료 기록과 직교하는 결과. 실패하면 같은 event id 로 다음 스캔이 전달만 재시도한다.
    completion=False 면 기존 차단 통지 형식([자기수리 미완료] 접두는 _deliver_blocked 가 붙인다)."""
    import repair_root
    base = Path(base or get_base_path())
    event = repair_root.delivery_event_id(_root_id(row), ("done:" if completion else "blocked:") + text)
    try:
        if _deliver_blocked({**row, "reason": text, **({"completion_notice": True} if completion else {})}) is False:
            return False
    except Exception as exc:
        from logging_utils import mask_secrets
        row_now = read(row["task_id"], base) or row
        save({**row_now, "delivery_pending": {"text": text, "event_id": event, "completion": completion,
                                              "error": mask_secrets(str(exc))[:300]}}, base)
        try:
            repair_root.note_delivery(base, _root_id(row), "failed", event, mask_secrets(str(exc)))
        except Exception:
            pass
        print(f"[수리 재개] 전달 실패 — 완료 기록은 유지, 전달만 재시도: {mask_secrets(str(exc))}")
        return False
    try:
        repair_root.note_delivery(base, _root_id(row), "delivered", event)
    except Exception:
        pass
    return True


def retry_deliveries(base):
    """종결된 인계의 미전달 통지만 다시 보낸다. 완료 판정·개발·적용은 반복하지 않는다."""
    for path in sorted(directory(base).glob("*.json")):
        row = read_json(path)
        pending = (row or {}).get("delivery_pending")
        if not row or not pending or row.get("status") not in TERMINAL:
            continue
        lock = OwnerLock(path.with_suffix(".lock"))
        if not lock.acquire():
            continue
        try:
            row = read_json(path) or row
            if not row.get("delivery_pending"):
                continue
            if _deliver(row, row["delivery_pending"]["text"], base, completion=bool(row["delivery_pending"].get("completion"))):
                row = read(row["task_id"], base) or row
                row.pop("delivery_pending", None)
                save(row, base)
        finally:
            lock.close()


def _deliver_blocked(row):
    text = row["reason"] if row.get("completion_notice") else "[자기수리 미완료] " + row["reason"]
    if row.get('conversation') and not str(row.get('agent_id', '')).startswith('research:'):
        import conversation_sessions as sessions
        bound = sessions.Binding(**row['conversation'])
        table = 'conversations' if row['system_ai'] else 'messages'
        with sessions.connection(bound.db_path) as conn:
            turn = conn.execute('SELECT state FROM conversation_turns WHERE id=? AND session_id=?',
                                (bound.turn_id, bound.session_id)).fetchone()
            if row.get('awaiting_user') and turn and turn[0] == 'running':
                return False  # 원래 응답이 이 질문을 먼저 전달할 수 있다.
            # 메시지 저장 뒤 전달 완료 기록 전에 재기동해도 같은 질문은 한 번만 보인다.
            if conn.execute(f'SELECT 1 FROM {table} WHERE session_id=? AND request_turn_id=? AND content=?',
                            (bound.session_id, bound.turn_id, text)).fetchone():
                return
        from late_results import deliver
        import hashlib
        key = 'repair:' + bound.turn_id + ':' + hashlib.sha256(text.encode()).hexdigest()
        deliver(row['conversation'], key, text, kind='repair')
        return
    _save_notice(row, text)


def _save_notice(row, text, bound=None):
    if str(row.get("agent_id", "")).startswith("research:"):
        from research_threads import repair_notice
        repair_notice(row, text)
        return
    if row["system_ai"]:
        from system_ai_memory import MEMORY_DB_PATH, save_conversation
        if bound and (Path(bound.db_path).resolve() != Path(MEMORY_DB_PATH).resolve() or bound.owner != 'system_ai'):
            raise ValueError('원래 시스템 대화 저장소와 일치하지 않습니다')
        save_conversation("assistant", text)
    else:
        from api_agents import project_manager
        from conversation_db import ConversationDB
        path = project_manager.get_project_path(row["project_id"])
        db = ConversationDB(str(path / "conversations.db"))
        user = db.get_or_create_agent("user", "human")
        # 기존 대화의 이름을 사용한다. 에이전트가 없어도 원장에는 차단이 남는다.
        import yaml
        config = yaml.safe_load((path / "agents.yaml").read_text())
        name = next(a["name"] for a in config["agents"] if a["id"] == row["agent_id"])
        agent = db.get_or_create_agent(name, "ai_agent")
        if bound:
            from conversation_sessions import pair_owner
            if Path(db.db_path).resolve() != Path(bound.db_path).resolve() or bound.owner != pair_owner(agent, user):
                raise ValueError('원래 프로젝트 대화와 수리 통지 대상이 일치하지 않습니다')
        db.save_message(agent, user, text, contact_type="gui")


def _settle(row, status, response, base):
    """마지막 구간이 끝나면 부모 구간의 대기도 함께 해소한다."""
    from api_agents import project_manager
    from conversation_db import ConversationDB
    from system_ai_memory import MEMORY_DB_PATH
    db_path = (MEMORY_DB_PATH if row["system_ai"] else
               project_manager.get_project_path(row["project_id"]) / "conversations.db")
    db = ConversationDB(str(db_path))
    tasks = {row.get("resume_task_id")}
    for path in directory(base).glob("*.json"):
        item = read_json(path)
        if item and item.get("root_task_id") == row["root_task_id"]:
            # 새 적용 예약을 방금 만든 자식은 호출자가 여기로 오지 않는다.
            save({**item, "status": status}, base)
            tasks.update((item["task_id"], item.get("resume_task_id")))
            tasks.update(item.get("review_task_ids", []))
    with db.get_connection() as conn:
        for task in tasks - {None}:
            conn.execute("UPDATE tasks SET status=?, result=?, completed_at=CURRENT_TIMESTAMP WHERE task_id=?",
                         (status, response[:500], task))
        conn.commit()


def process_pending(base, generation, execute=_execute):
    """파일당 한 소유자. 프로세스 사망 뒤에는 같은 인계를 현재 상태 대조부터 재개한다."""
    retry_deliveries(base)
    for path in sorted(directory(base).glob("*.json")):
        lock = OwnerLock(path.with_suffix(".lock"))
        if not lock.acquire():
            continue
        try:
            row = read_json(path)
            if not row or row.get("status") in TERMINAL or row.get("authorized_origin") != "user":
                continue
            from component_continuation import is_task
            if is_task(row):
                from conversation_sessions import _PROCESS
                if row.get('status') == 'running' and row.get('process') == _PROCESS:
                    continue
                from api_component_continuation import consume
                consume(row, base, generation, execute)
                continue
            if row.get("status") == "running" and row.get("generation") == generation:
                from task_repair import scope
                from conversation_sessions import _PROCESS
                if not scope(row) or row.get('process') == _PROCESS:
                    continue
            if cancelled(row, base):
                _settle(row, "cancelled", "사용자가 수리 재개를 취소했습니다.", base)
                continue
            # 자식 예약을 저장한 직후 부모 상태 기록 전에 죽은 경우에도 중복 재개 금지.
            if any((read_json(p) or {}).get("parent_task_id") == row["task_id"]
                   for p in directory(base).glob("*.json")):
                save({**row, "status": "continued"}, base)
                continue
            from task_repair import scope
            if scope(row):
                from api_task_repair import ready
                if not ready(row, base):
                    continue
            if row.get("phase") in {"review", "execution"}:
                if row.get("retry_at") is None or row["retry_at"] > time.time():
                    continue
                row = save({**row, "status": "running", "generation": generation}, base)
            else:
                result = outcome(row, base)
                if result is None:
                    continue
                row = claim(row, generation, result, base)
            if row["status"] == "blocked":
                _close_root(row, base, complete=False, reason=row["reason"])
                _deliver(row, row["reason"], base)
                _settle(row, "blocked", row["reason"], base)
                continue
            if row.get("phase") not in {"review", "execution"}:
                row = active_check(row, base)
            if cancelled(row, base):
                _settle(row, "cancelled", "사용자가 수리 재개를 취소했습니다.", base)
                continue
            with resuming(row):
                answer = _receipt_completion(row, base) or execute(row)
            current = read(row["task_id"], base) or row
            if cancelled(current, base):
                _settle(row, "cancelled", "사용자가 수리 재개를 취소했습니다.", base)
                continue
            if current.get("status") == "continued":
                continue
            evaluation = answer.get("evaluation") or {}
            if current.get("status") in {"waiting_review", "waiting_execution"}:
                # 저장한 단계(남은 개발 또는 검수)를 다음 스캔에서 재개한다.
                continue
            # 실행 종료와 독립 검토의 목표 판정은 별개다. 검토를 선택하지 않은
            # 정상 종료를 심사 결과가 없다는 이유로 차단하지 않는다.
            status = ("completed" if evaluation.get("goal_status") == "ACHIEVED"
                      or evaluation.get("status") == "NOT_RUN" else "blocked")
            if answer.get("cancelled"):
                status = "cancelled"
            # 수리 몫 종료는 사용자의 원래 업무 취소가 아니다. 자식이 돌아온 뒤에만
            # 종결해 프로세스 정리 전 부모의 대체 실행이 시작되지 않게 한다.
            if scope(row):
                from task_repair import parent_of, budget_reason
                reason = budget_reason(parent_of(row, base, check=False))
                if reason and status != 'completed':
                    status = 'blocked'
                    evaluation = {**evaluation, 'reason': reason, 'status': 'REPAIR_BUDGET_EXHAUSTED'}
            response = answer.get("response", "")
            save({**current, "status": status, "evaluation": evaluation, "response": response,
                  "reason": evaluation.get("reason", "완료 검증을 확인하지 못했습니다")}, base)
            if status == "blocked":
                _close_root(row, base, complete=False, reason=evaluation.get("reason", "완료 검증을 확인하지 못했습니다"))
                if evaluation.get("status") != "REPAIR_BUDGET_EXHAUSTED":
                    _deliver(read(row["task_id"], base) or row, evaluation.get("reason", "완료 검증을 확인하지 못했습니다"), base)
            _settle(row, status, response, base)
        except Exception as exc:
            # 실패를 '완료'로 만들거나 매 activate마다 다시 모델을 호출하지 않는다.
            from logging_utils import mask_secrets
            from task_repair import RepairBudgetExpired
            row = read_json(path)
            if row:
                row.update(status="blocked", reason=mask_secrets(str(exc)))
                save(row, base)
                try:
                    if not isinstance(exc, RepairBudgetExpired):
                        _deliver_blocked(row)
                    _settle(row, "blocked", row["reason"], base)
                except Exception:
                    pass
            print(f"[수리 재개] 인계 실패: {mask_secrets(str(exc))}")
        finally:
            lock.close()


def kick():
    """activate는 반복된다. 적용 검증이 끝난 뒤의 ACTIVE에서만 독립 root를 예약한다."""
    import runtime_work
    global _last_scan
    work = runtime_work.registry()
    base = get_base_path()
    if (not work or work.phase != "ACTIVE" or time.monotonic() - _last_scan < 5
            or not directory(base).exists() or not _lock.acquire(False)):
        return
    try:
        _last_scan = time.monotonic()
        candidates = [read_json(p) or {} for p in directory(base).glob("*.json")]
        if not any((r.get("status") in TERMINAL and r.get("delivery_pending")) or
                   (r.get("status") not in TERMINAL and
                    (r.get("phase") not in {"review", "execution"} or cancelled(r, base) or
                     r.get("retry_at") is not None and r["retry_at"] <= time.time()))
                   for r in candidates if r.get("authorized_origin") == "user"):
            _lock.release()
            return
        snapshot = work.snapshot()
        if snapshot.get("active_roots") or snapshot.get("active_children"):
            _lock.release()
            return
        def worker():
            try:
                process_pending(base, work.generation)
            finally:
                _lock.release()
        with runtime_work.service_scope():
            callback = runtime_work.bind_lease(worker, "repair-continuation")
            try:
                threading.Thread(target=callback, daemon=True, name="repair-continuation").start()
            except Exception:
                callback.release()
                raise
    except Exception:
        _lock.release()
        raise


def _receipt_completion(row, base):
    """새 정책의 정상 적용은 모델 세션을 열지 않고 기존 영수증으로 닫는다."""
    if (row.get("repair_policy") != 2 or row.get("completion_review_required") or row.get("pending_delivery")
            or row.get("phase") != "verify_remaining"):
        return None
    from repair_continuation import key
    from repair_policy import completion
    session = read_json(Path(base) / "data/system_ai_state/repair_sessions" /
                        (key(row.get("staging_task_id") or row["task_id"]) + ".json")) or {}
    if not session.get("task_scope"):
        return None  # 일반 업무는 적용 후 기존 실행자로 돌아가 남은 일을 마친다.
    passed, reason = completion(session, row, base)
    _record_receipt_verdict(row, session, base, passed, reason)
    if not passed:
        return {"response": reason, "evaluation": {"achieved": False, "status": "UNKNOWN", "goal_status": "UNKNOWN", "review_status": "NOT_RUN",
                "reason": reason, "method": "repair_receipts"}}
    commit = session.get("commit", {}).get("commit", "")
    from repair_policy import symptom_recheck
    recheck, recheck_note = symptom_recheck(session, row, base)
    response = row.get("response", "") + "\n\n[수리 완료] " + reason + (" (" + commit[:12] + ")" if commit else "")
    if recheck != "verified":
        response += "\n[원 증상 재검사 미확인] " + recheck_note
    _close_root(row, base, complete=True, reason=reason, symptom_recheck={"verdict": recheck, "note": recheck_note})
    # 완료 기록 뒤의 전달 실패는 전달만 회수한다(G5).
    _deliver(row, response, base, completion=True)
    return {"response": response, "evaluation": {"achieved": True, "status": "ACHIEVED", "goal_status": "ACHIEVED", "review_status": "NOT_RUN",
            "reason": reason, "method": "repair_receipts"}}


def _close_root(row, base, *, complete, reason, symptom_recheck=None, resume_condition=None):
    try:
        import repair_root
        repair_root.close(Path(base or get_base_path()), _root_id(row), complete=complete, reason=reason,
                          symptom_recheck=symptom_recheck, resume_condition=resume_condition)
    except Exception as exc:
        print(f"[수리 재개] root 종결 기록 실패(무시): {exc}")


def _record_receipt_verdict(row, session, base, passed, reason):
    """모델 세션 없이 닫아도 원래 작업의 검증 이력·학습 상태를 갱신한다."""
    from episode_logger import trajectory_scope, record_trajectory_event
    from restart_protocol import atomic_json
    status = "ACHIEVED" if passed else "UNKNOWN"
    verdict = {"validator": "repair_receipts", "status": status, "achieved": passed, "goal_status": status, "review_status": "NOT_RUN", "final": True,
               "reason": reason, "method": "repair_receipts", "commit": session.get("commit")}
    with trajectory_scope(task_id=row["task_id"], episode_id=row.get("episode_id")):
        record_trajectory_event("validation.completed", verdict)
    store = Path(row.get("store") or ".").resolve()
    home = (Path(base) / "data/spill/supervision").resolve()
    if store.is_relative_to(home) and store.is_dir():
        atomic_json(store / "review_status.json", {**verdict, "original_goal": row["goal"],
                    "episode_id": row.get("episode_id"), "learning": "eligible" if passed else "deferred"})
