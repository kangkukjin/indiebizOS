"""도구 결과에서 재사용할 수 있는 구조적 사실만 골라 한 본체의 단서에 보탠다."""
import logging
import time

import execution_turn
import member_runtime
import principal
import runtime_utils
import thread_context
from clue_store import ClueStore, Origin
from ibl_envelope import classify_currency

log = logging.getLogger(__name__)


def learning_origin():
    """자동 업무도 관측 학습과 제한된 조회에만 이 신원을 쓴다. 임의 기록은 허용하지 않는다."""
    return current_origin(learning=True)


def current_origin(*, learning=False):
    binding = execution_turn.current()
    if not binding or thread_context.get_isolated_origin() or thread_context.in_rehearsal():
        return None
    # MCP 재진입과 대화 종료 때 호출 스레드의 출처가 비어도 처음 묶은 실행 신원은 유지된다.
    context = binding.context
    source = context.get("task_origin")
    if source in thread_context.ISOLATED_ORIGINS or context.get("health_check_mode"):
        return None
    chain = tuple(context.get("delegation_chain") or ())
    current_chain = tuple(thread_context.get_delegation_chain())
    if current_chain and current_chain != chain:
        return None
    scheduled = source == "scheduler" or context.get("scheduled_task_id") == binding.task
    work = "scheduler" if scheduled else "delegation" if chain else ""
    if work and not learning:
        return None
    p = principal.current()
    agent, task = thread_context.execution_key()
    if (binding.principal != p or binding.chart_closed or task != binding.task
            or agent not in binding.aliases
            or (binding.cancel_check and binding.cancel_check())):
        return None
    try:
        if execution_turn.resolve_session(agent, task) is not binding:
            return None
    except ValueError:
        return None
    if p.is_owner:
        if (not binding.owner_turn and not work) or member_runtime.current():
            return None
    elif p.kind == principal.KIND_MEMBER:
        if not member_authorized(p, member_runtime.current(), task):
            return None
    else:
        return None
    if work:
        return Origin(p.key(), binding.agent, work_kind=work, work_task=binding.task, delegators=chain)
    return Origin(p.key(), binding.agent)


def member_authorized(p, state, task):
    import limb_keys
    import member_home
    if (not state or state["task_id"] != task or state["device_id"] != p.device_id
            or time.monotonic() >= state["deadline"] or state["cancel"].is_set()):
        return False
    record = limb_keys.get_by_device(p.device_id) or {}
    verified = limb_keys.validate(record.get("key")) if record.get("key") else None
    if not (verified and verified.get("approved") and verified.get("web")
            and verified.get("device_id") == p.device_id and str(verified.get("member_id")) == p.id
            and member_home.serves(verified)):
        return False
    return True


def store():
    from clue_vectors import shared
    return ClueStore(runtime_utils.get_base_path() / "data" / "task_memory" / "단서" / "graph.sqlite3", shared)


def findings(result):
    """결과의 필드명·값·질문·경로를 복사하지 않는다. 호출 성공과 업무 완료를 구분한다."""
    shape, obj, items, derived = classify_currency(result)
    if shape != "items" or not isinstance(obj, dict):
        return
    if not items:
        yield ("empty", "빈 목록", "정상 응답에도 결과가 0건일 수 있다. 조회 조건과 범위를 확인한다.",
               ["검색 결과 없음", "빈 목록", "0건"])
    if derived:
        yield ("derived", "표와 목록의 연결", "응답에 items가 없어도 표를 행 목록으로 읽을 수 있는 경우가 있다.",
               ["표 데이터", "행 목록", "다음 단계 입력"])
    total = obj.get("total")
    if obj.get("truncated") is True or (type(total) is int and total > len(items)):
        yield ("partial", "부분 결과", "반환된 행이 전체를 담지 않았다. 총계와 다음 구간을 확인한 뒤 집계한다.",
               ["전체 목록", "잘림", "누락", "페이지", "분모 확인"])


def observe(node, action, result, params=None, *, project_path=None):
    """실행 중 발견한 차이만 기록한다. 부가 기억의 장애는 본업의 결과를 바꾸지 않는다."""
    try:
        if (not execution_turn.current() or runtime_utils.in_test_process()
                or thread_context.is_health_check_mode()):
            return
        facts = list(findings(result))
        from ibl_registry import load_nodes_installed
        from clue_reading import reading_kind, collect
        config = load_nodes_installed()["nodes"].get(node, {}).get("actions", {}).get(action)
        if config is None:
            return
        kind = reading_kind(config, params or {})
        # 과거 업무에서 직접 연 문제공간차트만 독서로 친다. 검색 목록·대화 로그는 제외한다.
        params = params or {}
        chart = (node == "self" and action == "body" and params.get("op") == "trajectory"
                 and params.get("view") == "trace" and type(params.get("episode_id")) is int)
        if not (facts or kind or chart):
            return
        origin = learning_origin()
        if not origin:
            return
        if chart and principal.current().is_owner:
            shape, obj, _, _ = classify_currency(result)
            if (shape != "error" and isinstance(obj, dict) and obj.get("status") == "ok"
                    and obj.get("episode_id") == params["episode_id"] and isinstance(obj.get("path"), dict)):
                text = obj["path"].get("text")
                if isinstance(text, str) and text.strip():
                    collect("document", {"path": f"episode/{params['episode_id']}/chart"}, {"text": text})
        elif kind:
            collect(kind, params, result, project_path=project_path)
        if not facts:
            return
        from clue_events import digest
        ref = digest(f"{node}:{action}".encode())
        for code, title, text, cues in facts:
            source = "currency_" + code + "_" + ref
            store().learn("currency/" + code, dict(title=title, text=text, cues=cues,
                          source=source, scope="IBL 행 목록의 반환 형태"), origin=origin, verified={source})
    except Exception:
        log.warning("단서 관측을 저장하지 못했습니다", exc_info=False)
