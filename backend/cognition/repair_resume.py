"""자기수리의 보존된 규정·검수 지점 재개. 새 의식·새 구현을 시작하지 않는다."""
from pathlib import Path
from contextlib import contextmanager
import copy

import contextvars

from repair_continuation import current, inherited_framing
from restart_protocol import read_json

# 이 턴이 사용자의 말로 이은 수리인가. 기록에 남기지 않는다 — 하네스가 자동으로 잇는 턴(재기동 뒤·검수 지점
# 복원)과 구별하려는 표식이고, 저장된 인계에 실려 다음 자동 턴까지 따라가면 안 된다.
_user_resumed = contextvars.ContextVar("repair_user_resumed", default=False)


def user_resumed():
    return bool(_user_resumed.get()) and bool(current())


# ── 재개 판정 ───────────────────────────────────────────────────────────────
# 사용자의 새 말이 멈춘 수리의 실행을 잇는 말인가. 2026-11-17 까지 framing_inheritance 에 있었다 — 쓰는 곳은
# 여기뿐이다.

_RELATION_PROMPT = "repair_resume_relation_prompt.md"
_prompt_cache: dict = {}


def _prompt(name: str) -> str:
    from runtime_utils import get_base_path
    path = Path(get_base_path()) / "data" / "common_prompts" / name
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return ""
    cached = _prompt_cache.get(name)
    if cached and cached[0] == mtime:
        return cached[1]
    text = path.read_text(encoding="utf-8")
    _prompt_cache[name] = (mtime, text)
    return text


def _oneshot(prompt: str, system_prompt: str, role: str) -> str:
    from consciousness_agent import oneshot_ai_call
    raw = oneshot_ai_call(prompt, system_prompt=system_prompt, role=role)
    return raw if isinstance(raw, str) else ""


def judge_resume(previous: dict, message: str, *, strict=False, history=None) -> str:
    """새 메시지가 멈춘 수리의 실행을 잇는 말인가 — CONTINUE / NEW 한 단어. 규정을 고치지 않는다.

    의식 축의 모델이 판정한다(2026-11-17, 사용자 판정: 수리야말로 중요하니 의식이 판단한다). 그 전에는 분류
    축의 경량 모델이 답했다 — CONTINUE 한 단어가 옛 완료 기준과 수리 권한을 되살리는데도. 최대 기어에서도
    분류 축은 경량이라, 이 판정을 그 축에 두면 늘 경량 모델이 답한다. 어긋난 답은 strict 면 오류, 아니면 NEW.
    """
    import json
    from history_excerpt import conversation_excerpt
    system_prompt = _prompt(_RELATION_PROMPT)
    if not system_prompt:
        if strict:
            raise ValueError("관계 판정 프롬프트가 없습니다")
        return "NEW"
    body = json.dumps({
        "previous_message": (previous.get("message") or "")[:800],
        "previous_framing": ((previous.get("framing") or {}).get("task_framing") or "")[:700],
        "new_message": (message or "")[:1500],
        "conversation_history": conversation_excerpt(history, 8000),
    }, ensure_ascii=False)
    answer = _oneshot(body, system_prompt, "consciousness").strip().upper()
    if strict and answer not in {"CONTINUE", "NEW"}:
        raise ValueError("관계 판정 응답을 확인하지 못했습니다")
    return "CONTINUE" if answer == "CONTINUE" else "NEW"


def rethink(runner, message, history, memory, preserved):
    """사용자의 말로 이은 수리는 의식이 지금 상태에서 남은 일을 새로 규정한다. 완료 기준은 보존된 것 그대로다.

    (2026-11-17, 사용자 판정) 그 전에는 수리를 시작하기 전에 쓴 규정을 그대로 다시 틀었다. 멈춤은 새로 알게 된
    것이 가장 많은 지점인데 아무도 다시 생각하지 않았다. 하네스가 자동으로 잇는 턴은 같은 턴이 이어지는 것이라
    새로 판단할 것이 없어 보존된 규정으로 간다. 의식이 답하지 못하면 보존된 규정으로 가고 그 사실을 남긴다.
    """
    if not user_resumed():
        return preserved
    from episode_logger import record_trajectory_event
    from repair_continuation import state_facts
    why, fresh = "", None
    try:
        fresh = runner._run_consciousness(message, history, memory, repair=True, resume=state_facts(current()))
    except Exception as exc:
        why = f"{type(exc).__name__}: {exc}"
    if not isinstance(fresh, dict) or not str(fresh.get("task_framing") or "").strip():
        record_trajectory_event("repair.resume_rethink", {"used": False, "reason": why or "의식이 규정을 내지 못했다"})
        print(f"[수리재개] 의식이 남은 일을 규정하지 못했다 — 보존된 규정으로 간다: {why or '빈 답'}")
        return preserved
    # 사용자가 승인한 것과 권한은 의식이 바꾸지 못한다. 최종 평가도 인계의 기준 계약을 쓴다(감독이 복원).
    fixed = ("criteria", "achievement_criteria", "needs_repair", "_repair_policy", "independent_review")
    # 사본에서 일하는 동안(정본 반영 전)에는 심층실행이 돈다 — 의식이 적은 첫 걸음과, 사용자가 이 말에 붙인
    # 단계를 그대로 둔다. 정본에 반영된 뒤에는 되돌아보기가 없으므로 버린다(deep_execution.turn_plan).
    from repair_continuation import before_canonical
    turn_only = () if before_canonical(current()) else ("deep_execution", "first_step")
    result = {k: v for k, v in fresh.items() if k not in fixed and k not in turn_only}
    result.update({k: copy.deepcopy(preserved[k]) for k in fixed if k in preserved})
    result["_framing_source"] = "repair_continuation"
    record_trajectory_event("repair.resume_rethink", {
        "used": True, "needs_clarification": bool(result.get("needs_clarification")),
        "task_framing_chars": len(result["task_framing"])})
    return result


def preserve_unfinished(controller, session, response, reason):
    """적용 전 실패도 원래 기준·사본을 보존한다. 재개 정책은 기존 계속 실행자가 결정한다."""
    from principal import is_owner
    from thread_context import get_task_origin
    from repair_continuation import save
    from supervisor_handoff import criteria_contract
    if (not session or controller.cancelled() or not is_owner() or get_task_origin() != "user"
            or session.get("status") not in {"staging", "applied"}):
        return
    previous = current() or {}
    config = controller.runner.config
    row = {**previous, "task_id": controller.task, "root_task_id": session.get("root_task_id", controller.task),
           "parent_task_id": previous.get("task_id"), "staging_task_id": session["key"],
           "status": "blocked", "phase": "execution" if session["status"] == "staging" else "verify_remaining",
           "goal": previous.get("goal", controller.message), "framing": copy.deepcopy(controller.framing),
           "criteria_contract": copy.deepcopy(getattr(controller, "_final_criteria_contract", None)
                                   or criteria_contract(controller.message, controller.framing)),
           "repair_policy": session.get("repair_policy", 1), "worktree": session["worktree"],
           "applied": session["status"] == "applied",
           "response": response, "reason": reason, "store": str(controller.store.directory),
           "verification_records": controller.verifications.records,
           "project_id": config.get("_project_id", ""), "agent_id": config.get("id") or controller.owner,
           "system_ai": bool(config.get("_is_system_ai")), "episode_id": controller.episode_id,
           "authorized_origin": "user", "retry_at": None}
    from deep_execution import record as deep_record
    deep = deep_record(controller)  # 되돌아본 횟수와 작업 메모 — 사용자가 이 수리를 이을 때 남은 횟수를 잇는다
    if deep:
        row["deep"] = deep
    row.pop("resume_task_id", None)
    row.pop("resume_message", None)
    save(row)
    if previous and previous['task_id'] != controller.task:
        save({**previous, "status": "continued", "child_task_id": controller.task})
    return row


def continue_staging(controller, session, response, reason, base=None):
    """Receipt-based repairs use the same bounded continuation as reviewed work."""
    if session.get('status') != 'staging' or controller.cancelled():
        return False
    from repair_continuation import _continue_execution
    row = preserve_unfinished(controller, session, response, reason)
    if not row:
        return False
    criteria = (row.get('criteria_contract') or {}).get('criteria') or []
    decision = {'reason': reason, 'defects': [
        {'criterion_id': c['id'], 'evidence': reason} for c in criteria],
        'instruction': '같은 사본과 원래 전체 완료 기준을 유지하여 미완료 구현·공식 등록·검사·적용·활성 확인·각인을 끝낸다. '
                       '이미 완료한 효과는 반복하지 않는다. 재기동 중 도구 미실행은 ACTIVE 복구 후 재시도한다.'}
    return (_continue_execution(controller, row, decision, base)
            and row['status'] == 'waiting_execution')


@contextmanager
def user_resume(runner, message, history):
    """사용자 후속을 이전 미완료 작업에 연결한다. 관계 판정은 기준을 수정하지 않는다."""
    from repair_continuation import read, resuming, staging_session
    from thread_context import get_task_origin, get_current_agent_id, get_current_task_id
    from principal import is_owner
    if (current() or get_task_origin() != "user" or not is_owner()):
        yield
        return
    from framing_record import _load, agent_key, _age_s, RECENT_WINDOW_S
    saved = _load(agent_key(runner))
    last = saved.get("last") or {}
    # An explicit task key selects an existing task in this conversation; it is
    # not a new permission or a reason to allocate another empty workspace.
    import re
    records = [last, *(saved.get("repeat") or {}).values()]
    explicit = [r for r in records if r.get("task_id") and
                re.search(r"(?<![A-Za-z0-9_-])" + re.escape(r["task_id"]) + r"(?![A-Za-z0-9_-])", message)]
    if len({r["task_id"] for r in explicit}) > 1:
        raise ValueError("재개할 수리 작업을 하나로 지정해야 합니다")
    if explicit:
        last = explicit[0]
    elif not history:
        yield
        return
    prior = read(last.get("task_id", ""))
    seen = set()
    while prior and prior.get('status') == 'continued' and prior.get('child_task_id'):
        if prior['task_id'] in seen:
            raise ValueError('수리 인계 연결이 순환합니다. 기존 사본을 보존합니다')
        seen.add(prior['task_id'])
        child = read(prior['child_task_id'])
        if (not child or child.get('root_task_id') != prior.get('root_task_id')
                or child.get('agent_id') != prior.get('agent_id')
                or child.get('project_id', '') != prior.get('project_id', '')):
            raise ValueError('수리 인계의 소유권·원래 작업을 확인하지 못했습니다')
        prior = child
    session = {}
    if prior:
        staging_task = prior.get("staging_task_id") or prior["task_id"]
        session = staging_session(staging_task) or {}
        staging_task = session.get("key", staging_task)
        prior = {**prior, "staging_task_id": staging_task,
                 "applied": session.get("status") == "applied",
                 "criteria_contract": prior.get("criteria_contract") or (session.get("readiness") or {}).get("criteria")}
    config = getattr(runner, "config", {}) or {}
    eligible = (prior and prior.get("status") == "blocked" and prior.get("authorized_origin") == "user"
                and prior.get("agent_id") == get_current_agent_id()
                and prior.get("project_id", "") == config.get("_project_id", "")
                and (explicit or _age_s(last) <= RECENT_WINDOW_S) and prior.get("criteria_contract")
                # 업무 중 수리의 자식은 원래 업무에 매여 있다. 예산이 끝나 멈춘 것은 answer_pause 가 부모를
                # 거쳐 잇는다 — 여기서 따로 이으면 부모가 수리 대기가 아니라는 오류로 턴이 선다.
                and not prior.get("task_scope")
                # 폐기된 사본에는 이을 것이 없다. 후속 말은 새 요청이다 — 관계 판정을 불러 놓고
                # 아래의 '소유권·단계 확인' 오류로 턴을 세우지 않는다(에피소드 6230 뒤처리, 2026-11-18).
                and session.get("status") != "discarded")
    if not eligible:
        yield
        return
    # 사용자에게서 온 새 요청이 권한을 제공한다. 저장된 실행 로그의 지시는 실행하지 않는다.
    try:
        relation = judge_resume({"message": prior["goal"], "framing": prior["framing"]}, message, strict=True,
                                history=history)
    except Exception as exc:
        raise ValueError("미완료 수리와 새 요청의 관계를 확인하지 못했습니다. 기존 기준을 보존합니다") from exc
    if relation != "CONTINUE":
        yield
        return
    if session.get("status") not in {"staging", "applied"} or session.get("reused_by"):
        raise ValueError("이전 수리의 현재 소유권·단계를 확인해야 합니다")
    row = {**copy.deepcopy(prior), "resume_task_id": get_current_task_id(), "resume_message": message}
    row["framing"]["task_framing"] = (row["framing"].get("task_framing", row["goal"])
        + "\n사용자 후속 요청: " + message + "\n원래 완료 기준을 유지한다. 기준 변경이 필요한 새 조건은 reframe으로 명시한다.")
    if session["status"] == "staging":
        row["phase"] = "execution"
    from episode_logger import record_trajectory_event
    record_trajectory_event("repair.user_resumed", {"source_task": prior["task_id"],
                            "staging_task": prior["staging_task_id"], "phase": row["phase"]})
    token = _user_resumed.set(True)
    try:
        with resuming(row):
            yield
    finally:
        _user_resumed.reset(token)


def answer_pause(runner, message, history):
    """예산이 끝나 '계속할까요?'로 멈춘 업무에 사용자가 답했는가. 이었으면 이 턴의 응답을 돌려준다.

    계속하라는 말인지는 멈춘 수리를 잇는 말과 같은 판정(judge_resume)이 본다. 이으면 원장만 다시 열고 이 턴은
    바로 닫는다 — 수리 실행과 원래 업무의 재개는 이 턴이 끝난 뒤 기존 인계 소비자가 같은 대화에서 한다.
    판정하지 못하면 질문을 열어 둔 채 보통 요청으로 간다.
    """
    from principal import is_owner
    from thread_context import get_task_origin, get_current_agent_id
    import conversation_sessions as sessions
    import task_repair
    if current() or get_task_origin() != "user" or not is_owner() or not history:
        return None
    config = getattr(runner, "config", {}) or {}
    agent = str(get_current_agent_id() or config.get("id") or getattr(runner, "agent_id", None))
    binding = sessions.current()
    parent = task_repair.paused_for(binding, agent)
    if not parent:
        return None
    from episode_logger import record_trajectory_event

    def note(decision, **more):
        record_trajectory_event("repair.pause_answered", {"parent": parent["task_id"], "decision": decision, **more})

    try:
        relation = judge_resume({"message": parent["goal"], "framing": parent.get("framing")}, message,
                                strict=True, history=history)
    except Exception as exc:
        note("unjudged", error=f"{type(exc).__name__}: {exc}"[:200])
        print(f"[수리 예산] 멈춘 업무와 새 말의 관계를 판정하지 못했다 — 질문을 열어 둔다: {exc}")
        return None
    if relation != "CONTINUE":
        task_repair.decline_pause(parent)
        note("not_continued")
        return None
    if task_repair.whole_spent(parent["budget"]):
        task_repair.decline_pause(parent, reason=task_repair.WHOLE_LIMIT)
        note("whole_limit")
        return task_repair.WHOLE_LIMIT
    resumed = task_repair.resume_paused(parent, binding)
    note("continue", resumed=resumed, approvals=parent["repair_budget"]["approvals"])
    return task_repair.RESUMED[resumed]


def restore_review(controller, row):
    """같은 응답·파일·전달 지문을 복원한다. 승인 전에는 현재 파일을 다시 대조한다."""
    from runtime_utils import get_base_path
    from supervision_store import TurnStore
    from supervision_delivery import DeliveryQueue
    path = Path(row["review_path"]).resolve()
    root = get_base_path() / "data/spill/supervision"
    if not path.is_relative_to(root.resolve()) or path.name != "repair_review.json":
        raise ValueError("평가 체크포인트 경로가 작업 증거 영역 밖입니다")
    saved = read_json(path)
    if not saved or Path(saved["store"]).resolve() != path.parent:
        raise ValueError("평가 체크포인트의 증거 저장소가 일치하지 않습니다")
    if read_json(path.parent / "response.json") != saved["snapshot"]["response"]:
        raise ValueError("체크포인트 이후 응답이 수정됐습니다. 이전 응답을 승인하지 않습니다")
    controller.store = TurnStore(path.parent)
    controller.store.blocks = saved["blocks"]
    controller.store.version = saved["version"]
    # 이전 호출의 종료 사건 뒤에 이어 쓴다. 같은 seq를 재사용하지 않는다.
    events = path.parent / "events.jsonl"
    import json
    controller.store.sequence = max([saved["sequence"]] + [json.loads(line).get("seq", 0)
        for line in events.read_text().splitlines() if line.strip()]) if events.exists() else saved["sequence"]
    controller.delivery = DeliveryQueue(path.parent / "delivery", get_base_path() / "공유창고", controller.log)
    controller._evaluation_packet = saved["packet"]
    controller._evaluation_snapshot = saved["snapshot"]
    # 이전 판본도 시각 증거 원본을 packet에 저장했다. 해시가 일치할 때만 관측으로 복원한다.
    import base64, hashlib
    applied = {str((get_base_path() / name).resolve()) for name in
               ((row.get("result") or {}).get("apply") or {}).get("files", [])}
    for img in saved["packet"].get("images", []):
        name = img.get("_path")
        fingerprint = saved["snapshot"]["files"].get(name, {})
        if (name not in applied and fingerprint.get("mode") == "bytes"
                and hashlib.sha256(base64.b64decode(img["base64"], validate=True)).hexdigest() == fingerprint["hash"]):
            fingerprint["mode"] = "image"
    controller._final_criteria_contract = saved["packet"]["context"]["criteria_contract"]
    controller._final_repair_counts = saved.get("repair_counts", [0, 0])
    for name, usage in saved['packet'].get('evaluation_budget', {}).items():
        if name in {'usage', 'final_usage', 'phase_usage'}:
            setattr(controller, name, usage)
    controller._resume_evaluation = True
    controller._review_row = row
    if controller.store.manifest() != saved["snapshot"]["response"]:
        raise ValueError("평가 체크포인트의 응답 지문이 일치하지 않습니다")
    if saved['packet'].get('format_version', 0) < 3:
        # Rebuild inputs once at the existing restore boundary. Preserve the
        # observed pixels; do not rerun a capture or inherit an old approval.
        from final_evaluator import prepare, snapshot_error
        if snapshot_error(controller):
            return  # finalize가 기존 지문 불일치를 보고한다. 현재 파일로 과거 승인을 덮지 않는다.
        packet = prepare(controller, saved['packet'].get('calls', []))
        controller._evaluation_snapshot['files'].update(saved['snapshot']['files'])
        known = {r['id'] for r in packet['context']['visual_evidence']}
        for img in saved['packet'].get('images', []):
            value = dict(img)
            value['sha256'] = hashlib.sha256(base64.b64decode(img['base64'], validate=True)).hexdigest()
            ref = controller.store.evidence(value)['id']
            if ref in known:
                continue
            value['_evidence_id'] = ref
            metadata = {'id': ref, 'path': value.get('_path'), 'sha256': value['sha256'],
                        'observed_at': value.get('observed_at')}
            packet['images'] = [*packet['images'], value][-3:]
            packet['context']['visual_evidence'].append(metadata)
            controller._evaluation_snapshot['visuals'].append(copy.deepcopy(metadata))
        controller.log('evaluation.checkpoint_upgraded', role='harness', format_version=3)
    from research_context import current as research_current
    context = research_current()
    citations = controller._evaluation_packet['context'].get('research_citations')
    if context and citations:
        prepared = copy.deepcopy(citations)
        prepared['claims'] = controller._evaluation_packet['context'].get('research_claims', [])
        for source in prepared.get('valid', []):
            for receipt in source.get('receipts', []):
                receipt['quote'] = controller.store.read_evidence(receipt['evidence_ref']['id'], 0, None)['text']
        context['prepared_review'] = prepared
        texts = {a['subject']: a['text'] for a in controller._evaluation_packet.get('attachments', [])
                 if a.get('role') == 'submission'}
        context['submissions'] = [{**row, 'text': texts.get(row['path'], '')} for row in
                                  controller._evaluation_packet['context'].get('research_submissions', [])]


def review_stream(runner, controller, row, cancel_check=None):
    """기존 인지 파이프라인의 신원·사용량 스코프 안에서 평가 단계만 실행한다."""
    from red_grant import issue_grant, revoke_grant
    from system_ai_core import _switch_to_role, _restore_provider
    from reframe import open_turn, close_turn, turn_key_for
    if controller is None:
        raise ValueError("평가 재개에 필요한 감독이 비활성화되어 있습니다")
    framing = inherited_framing(row.get("resume_message", row["goal"]))
    controller.configure(framing, repair=True)
    from repair_policy import receipt_completion
    if receipt_completion(controller):
        # No model prompt, role swap or obsolete review checkpoint is needed to
        # compare the same sealed candidate, live bytes, activation and commit.
        yield from controller.finalize(row.get('response', ''), [], lambda event: None, cancel_check)
        return
    previous = _switch_to_role(runner, "system_repair")
    key = turn_key_for(runner)
    channel = None
    try:
        issue_grant(agent_id=controller.owner, task_id=controller.task, reason=row["goal"])
        runner._refresh_execution_prompt(row["goal"], framing, "", repair=True,
                                         extra_role="보존된 검수 재개. 평가가 지적한 결함만 보완하세요.")
        restore_review(controller, row)
        channel = open_turn(key, runner, row["goal"], [], "", framing, repair=True,
                            aliases=[controller.owner])
        response = yield from controller.finalize(controller.store.text, [], lambda event: None, cancel_check)
    finally:
        if channel:
            close_turn(key, expected=channel)
        revoke_grant(task_id=controller.task, agent_id=controller.owner)
        _restore_provider(runner, previous)
