"""턴의 현재 실행 요청을 소유하고 의식의 초기·중간 재규정을 연결한다.

실행자가 발견한 문제는 reframe으로 의식에 전달하고, 중간감사가 이미 내린 판단은
같은 채택 경로로 바로 반영한다. 요청·기준·계획을 함께 전달하며 기존 결과를 이어 쓴다.
IBL 어휘가 아닌 실행자↔의식의 통로이며 채널은 (agent_id, task_id)별이다.
"""
import copy
import json
import threading
import time
from typing import Dict, Optional
from problem_chart import Chart, STEP_SCHEMA, sync_research
from thread_context import execution_key, snapshot, restore

MAX_REVISIONS = 2
_TTL_SECONDS = 3600 * 3   # 턴이 닫히지 않고 죽은 채널의 유령 방지

_channels: Dict[tuple, "TurnChannel"] = {}
_lock = threading.Lock()

TOOL_SCHEMA = {
    "name": "reframe",
    "description": (
        "실행 근거에 비춰 현재 요청 자체를 고쳐야 할 때 의식에게 재규정을 요청한다. "
        "전제·범위·질문이 부정확하거나 이 틀로 사용자 목적을 이룰 수 없을 때 근거를 보낸다. "
        "깨진 계획 위에 계속 짓거나 혼자 목표를 바꾸지 말 것 — 이 도구가 새 규정(문제·접근·전제·달성 기준)을 "
        "돌려주고 작업은 그 자리에서 이어진다(처음부터 다시 시작하지 않는다). "
        "사소한 오류·재시도로 풀리는 실패에는 쓰지 않는다. 한 턴에 최대 2회. "
        "심층실행의 되돌아보기도 이 도구로 한다: 정해진 지점에서 kind=\"checkpoint\" 로 부르고 evidence 에 "
        "지금까지 알게 된 것, progress 에 다음에 하려는 것을 적으면 방향에 대한 판단과 다음에 돌아올 지점을 "
        "돌려준다(재규정 횟수에 세지 않는다). kind=chart는 의식을 부르지 않고 이 턴의 문제공간차트에 걸음을 적거나 "
        "(chart 있음) 차트를 읽는다(chart 없음). 차트에는 지나온 걸음, 닫은 길과 가지 않은 길, 지난 되돌아보기가 "
        "순서대로 쌓인다. "
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "broken_assumption": {
                "type": "string",
                "description": "깨진 전제 또는 틀린 규정 한 문장 (규정의 '이 계획의 전제' 줄을 그대로 인용하면 좋다)"
            },
            "evidence": {
                "type": "string",
                "description": "그것이 깨졌음을 보여주는 근거 — 실제 도구 결과·오류·수치를 압축해 3줄 안팎. "
                               "차트의 걸음에서는 본 것(대상·시도·결과·출처). 차트를 읽을 때는 비운다"
            },
            "progress": {
                "type": "string",
                "description": "지금까지 확보한 사실·산출물 요약 (새 규정이 제약으로 흡수한다)"
            },
            "unchanged_reason": {"type": "string", "description": "checkpoint에서 이번 구간에 적을 걸음이 없을 때 그 이유."},
            "chart": STEP_SCHEMA,
            "kind": {
                "type": "string",
                "enum": ["impossible", "dangerous", "wrong_problem", "other", "checkpoint", "chart"],
                "description": "impossible=이 틀 안에서 풀 수 없음 · dangerous=그대로 하면 위해 · wrong_problem=문제가 다른 것이었음 "
                               "· checkpoint=심층실행의 되돌아보기(broken_assumption 은 비운다)"
            },
        },
        # broken_assumption 과 evidence 는 재규정 요청에서 여전히 필요하다(실행부가 검사한다). 되돌아보기에는
        # broken_assumption 이 없고, 차트를 읽을 때는 둘 다 없다(2026-11-26: evidence 가 필수라 빈 문자열을 넘겨야 읽혔다).
        "required": [],
    },
}


class TurnChannel:
    """한 턴의 재규정 통로 — 파이프라인이 열고 닫는다."""

    def __init__(self, key: str, runner, message: str, history: list, execution_memory: str,
                 consciousness_output: dict, repair: bool, registry_key: str):
        self.key = key
        self.task_id = execution_key()[1]
        self.context = snapshot()
        self.lock = threading.RLock()
        self.revision_lock = threading.RLock()
        self.runner = runner
        self.message = message
        self.history = list(history or [])
        self.execution_memory = execution_memory or ""
        from consciousness_agent import project_framing
        self.original = project_framing(consciousness_output) or {}
        self.current = project_framing(consciousness_output) or {}
        self.repair = bool(repair)
        self.registry_key = registry_key or "default"
        self.chart = Chart()     # 문제공간차트 — 이 턴의 길 기록(problem_chart.py). 쌓이고, 덮어쓰지 않는다.
        self.research_context = self.context.get("research")   # 이 턴에 붙은 연구 자료실(없으면 None)
        self.revisions = 0
        self.log: list = []          # [{trigger, broken, kind, ts}]
        self.opened_at = time.time()
        self.closed = False
        self.on_change = None

    @property
    def revised(self) -> bool:
        return self.revisions > 0


def turn_key_for(runner, fallback: str = "") -> str:
    """도구 실행이 실어 오는 agent_id 와 같은 키 — 조향 인박스와 같은 식(agent_pipeline 의 _skey)."""
    try:
        prov = getattr(getattr(runner, "ai", None), "_provider", None)
        k = getattr(prov, "agent_id", "") or ""
        if k:
            return k
    except Exception:
        pass
    try:
        from thread_context import get_current_agent_id
        k = get_current_agent_id() or ""
        if k:
            return k
    except Exception:
        pass
    return fallback or ""


def open_turn(key: str, runner, message: str, history: list, execution_memory: str,
              consciousness_output: dict, repair: bool = False, aliases=(), task_id=None) -> Optional[TurnChannel]:
    """턴 시작 — 의식 산출물이 있을 때만 통로를 연다(규정이 없으면 재규정도 없다)."""
    if not key or not consciousness_output:
        return None
    try:
        from thread_context import get_current_registry_key
        rk = get_current_registry_key() or "default"
    except Exception:
        rk = "default"
    ch = TurnChannel(key, runner, message, history, execution_memory, consciousness_output, repair, rk)
    ch.task_id = execution_key(key, task_id)[1]
    ch.context.update(agent_id=key, task_id=ch.task_id)
    ch.chart.begin(ch.original)
    keys = {execution_key(agent, ch.task_id) for agent in (key, *(aliases or ())) if agent}
    with _lock:
        if any(k in _channels for k in keys):
            raise RuntimeError("이미 열린 작업의 재규정 통로입니다")
        for k in keys:
            _channels[k] = ch
    return ch


def current(key: str, task_id=None) -> Optional[TurnChannel]:
    with _lock:
        ch = _channels.get(execution_key(key or "", task_id))
    if ch and time.time() - ch.opened_at > _TTL_SECONDS:
        close_turn(key, task_id, expected=ch)
        return None
    return ch


def close_turn(key: str, task_id=None, *, expected=None) -> Optional[TurnChannel]:
    """턴 종료 — 통로를 걷고 그 통로를 돌려준다(파이프라인이 갱신 규정을 회수)."""
    with _lock:
        channel_key = execution_key(key or "", task_id)
        ch = _channels.get(channel_key)
        if expected is not None and ch is not expected:
            return None
        if ch is not None:
            ch.closed = True
            for k in [k for k, v in _channels.items() if v is ch]:
                _channels.pop(k, None)
    return ch


# ── 핵심: 의식 재호출 ─────────────────────────────────────────────────────────

def _revise(ch: TurnChannel, trigger: str, broken: str, evidence: str, progress: str, kind: str) -> dict:
    """재진입 워커도 원래 작업의 신원·궤적·비용을 쓰며 호출자 문맥을 복원한다."""
    from providers.base import adopt_turn_token_ledger
    previous = snapshot()
    try:
        restore(ch.context)
        # 모델 직렬화와 상태 잠금을 분리한다. 의식의 MCP 재진입은 다른 스레드다.
        with ch.revision_lock, adopt_turn_token_ledger(ch.key, ch.task_id):
            return _revise_in_context(ch, trigger, broken, evidence, progress, kind)
    finally:
        restore(previous)


def _revise_in_context(ch: TurnChannel, trigger: str, broken: str, evidence: str, progress: str, kind: str) -> dict:
    """의식을 다시 깨워 규정을 갱신. 반환 = 결과 봉투(dict). 상한·실패는 봉투로 정직하게."""
    from consciousness_agent import ConsciousnessCallSkipped

    with ch.lock:
        if ch.closed or getattr(ch, "cancel_check", lambda: False)():
            return {"revised": False, "reason": "이미 종료된 실행입니다"}
        if ch.revisions >= MAX_REVISIONS:
            return {"revised": False, "reason": f"이 턴의 재규정 상한({MAX_REVISIONS}회)에 닿았다",
                    "directive": ("더는 재규정하지 않는다. 지금까지 확보한 사실로 가능한 만큼만 마무리하고, "
                                  "무엇이 왜 안 됐는지(깨진 전제·근거)를 최종 보고에 그대로 적어라.")}
        revision = {
            "trigger": trigger,
            "kind": kind or "other",
            "previous_framing": ch.current.get("task_framing", ""),
            "previous_assumptions": ch.current.get("assumptions") or [],
            "previous_criteria": ch.current.get("criteria", []),
            "previous_contract": copy.deepcopy(ch.current),
            "previous_request_intent": ch.current.get("request_intent", getattr(ch, "request_intent", "task")),
            "previous_research_plan": ch.current.get("_research_plan"),
            "broken_assumption": (broken or "").strip()[:2000],
            "evidence": (evidence or "").strip()[:4000],
            "progress": (progress or "").strip()[:4000],
            "revision_no": ch.revisions + 1,
        }
    try:
        # 지나온 걸음과 닫은 길·가지 않은 길을 새 규정을 쓰는 의식 앞에 놓는다(설계 5절). 기록이 없으면 싣지 않는다.
        revision["problem_chart"] = chart_for_judgment(ch)
    except Exception:
        revision["problem_chart"] = ""
    runner = ch.runner
    try:
        out = runner._run_consciousness(ch.message, ch.history, ch.execution_memory,
                                        repair=ch.repair, revision=revision)
    except ConsciousnessCallSkipped as exc:
        return {"revised": False, "model_called": False, "stop_kind": exc.kind,
                "reason": f"의식 재규정 호출 생략: {exc}",
                "directive": ("새 규정이나 추가 권한은 부여되지 않았다. 기존 목표·권한 안에서 "
                              "깨진 전제에 의존하지 않는 작업만 마무리하고, 해결하지 못한 제약과 "
                              "호출 생략 사유를 최종 보고에 적어라.")}
    except TypeError:
        # 옛 서명(시험 대역 등) — revision 없이라도 의식은 깨운다
        out = runner._run_consciousness(ch.message, ch.history, ch.execution_memory)
    except Exception as e:
        return {"revised": False, "reason": f"의식 재호출 실패: {e}",
                "directive": "현재 규정으로 가능한 만큼 진행하고 깨진 전제를 최종 보고에 적어라."}
    if not out or not (out.get("task_framing") or "").strip():
        return {"revised": False, "reason": "의식이 새 규정을 내지 못했다",
                "directive": "현재 규정으로 가능한 만큼 진행하고 깨진 전제를 최종 보고에 적어라."}

    with ch.lock:
        if ch.current != revision["previous_contract"] or ch.revisions + 1 != revision["revision_no"]:
            return {"revised": False, "reason": "의식 호출 중 현재 규정이 변경되어 늦은 판단을 적용하지 않습니다"}
        return accept_revision(ch, out, revision)


# 중간감사는 최초 의식과 같은 필드만 수정한다. 내부 영수증·권한은 하네스 소유다.
REVISION_FIELDS = frozenset({
    "task_framing", "criteria", "assumptions",
    "capability_focus", "guide_files", "history_summary", "needs_clarification",
    "clarification_question", "deep_research", "independent_review",
    "request_intent", "request_intent_reason",
})


def merge_revision(current, update):
    """생략은 계승하고 변경 필드는 교체한다. 의미 판단은 같은 의식이 소유한다."""
    from consciousness_agent import project_framing, validate_framing_focus
    update = project_framing(update)
    result = copy.deepcopy({**project_framing(current or {}), **update})
    validate_framing_focus(result)
    if not isinstance(result.get("task_framing"), str) or not result["task_framing"].strip():
        raise ValueError("현재 수행할 요청 task_framing이 필요합니다")
    for key in ("history_summary", "clarification_question"):
        if key in update and not isinstance(update[key], str):
            raise ValueError(f"{key}는 문자열이어야 합니다")
    for key in ("criteria", "assumptions", "guide_files"):
        if key in update and not isinstance(update[key], list):
            raise ValueError(f"{key}는 목록이어야 합니다")
    for row in result.get("criteria", []):
        if not isinstance(row, dict) or not isinstance(row.get("text"), str) or not row["text"].strip():
            raise ValueError("criteria에 text가 있는 기준 객체가 필요합니다")
    for key in ("needs_clarification", "deep_research", "independent_review"):
        if key in update and not isinstance(update[key], bool):
            raise ValueError(f"{key}는 참/거짓이어야 합니다")
    return result


def accept_revision(ch, update, revision, prepare=None):
    """이미 내려진 의식 판단을 채택하는 단일 경로. 모델을 다시 호출하지 않는다."""
    with ch.lock:
        if ch.closed or getattr(ch, "cancel_check", lambda: False)():
            return {"revised": False, "reason": "종료된 실행의 규정은 변경하지 않습니다"}
        out = merge_revision(ch.current, update)
        if prepare is not None:
            out = prepare(out)
        if out.get("needs_repair") and not ch.repair:
            out["needs_repair"] = False
            out["_repair_declared_mid_turn"] = True
        if "_repair_policy" in ch.current:
            out["_repair_policy"] = ch.current["_repair_policy"]
        out["_revision"] = {"trigger": revision["trigger"], "kind": revision.get("kind", "wrong_problem"),
                            "revision_no": ch.revisions + 1,
                            "broken_assumption": revision.get("broken_assumption", "")}
        out["_framing_origin"] = ch.original.get("task_framing", "")
        out["_framing_source"] = "fresh_consciousness_revision"
        previous = ch.current
        previous_task = previous.get("task_framing", "")
        ch.current = out
        ch.revisions += 1
        try:
            # 재규정도 지나온 길의 한 자리다. 앞선 걸음은 그대로 남고 그 뒤에 쌓인다(실행자가 청한 것과 감독의
            # 중간 수정이 모두 이 채택 경로를 지난다).
            chart = getattr(ch, "chart", None)
            if chart is not None:
                chart.begin(ch.original or previous)
                chart.add_reframe(no=ch.revisions, trigger=revision.get("trigger"), kind=out["_revision"]["kind"],
                                  broken=revision.get("broken_assumption", ""), previous=previous_task,
                                  new=out.get("task_framing", ""))
        except Exception:
            pass  # 길 기록 실패가 이미 채택한 규정을 되돌리지 않는다.
        ch.log.append({**out["_revision"], "ts": time.time()})
        env = {"revised": True, "output": out, "user_message": ch.message}
        if ch.on_change and ch.on_change(out):
            env["scope_revision"] = "task"
        try:
            from episode_logger import record_trajectory_event
            record_trajectory_event("framing.revised", {
                **out["_revision"], "evidence": revision.get("evidence", "")[:2000],
                "new_framing": out["task_framing"][:3000],
                "new_criteria": out.get("criteria", []),
            })
        except Exception:
            pass  # 관측 기록 실패가 이미 채택한 규정을 되돌리지 않는다.
        return env


def render_for_executor(env: dict, deep_plan: dict = None, research=None) -> str:
    """실행자가 도구 결과로 읽을 본문 — 새 규정을 명령 어조로.

    deep_plan = 감독이 이 턴에 정해 둔 심층실행 단계(deep_execution.prepare). 있으면 그 단계로 안내를 쓴다.
    research = 이 턴에 연구 자료실이 붙어 있는가. 감독이 없는 턴에서 통로가 아는 값을 건넨다(감독이 있으면
    deep_plan 에 같은 값이 있다).
    """
    if not env.get("revised"):
        return json.dumps({"revised": False, "reason": env.get("reason", ""),
                           "directive": env.get("directive", ""),
                           **{key: env[key] for key in ("model_called", "stop_kind") if key in env}},
                          ensure_ascii=False, indent=2)
    from consciousness_agent import project_framing
    out = project_framing(env["output"])
    lines = ["[재규정] 의식이 깨진 전제를 반영해 문제를 다시 규정했다. 지금부터는 아래 규정을 따른다 — "
             "처음부터 다시 시작하지 말고, 이미 확보한 사실은 그대로 쓴다."]
    if env.get("scope_revision") == "task":
        lines.append("실행 의도를 작업 요청으로 정정했다. 기존 도구 권한 안에서 새 규정의 사용자 요청을 이어서 수행한다.")
    if out.get("needs_clarification") and (out.get("clarification_question") or "").strip():
        lines.append("★멈춤: 이 문제는 사용자 확인 없이는 진행할 수 없다. 더 실행하지 말고, 지금까지 확인한 "
                     "사실을 짧게 정리한 뒤 다음 질문으로 응답을 마무리하라:\n" + out["clarification_question"].strip())
    from prompt_builder import compile_user_command
    lines.append(compile_user_command(env.get("user_message", ""), out, deep_plan=deep_plan, research=research))
    if out.get("_repair_declared_mid_turn"):
        lines.append("재규정은 전역 수리 권한을 발급하지 않는다. 원래 목적을 유지하며 다른 명령·도구·지역 함수·Script로 "
                     "계속하라. 등록된 순수 변환 부품은 현재 사용자 업무의 파일 수정→self:patch apply로 한정 수리할 수 있다. "
                     "파서·재시작 제어·일반 패키지 구현은 self:patch propose(path, reason)로 진단부터 맡겨라. 관련 파일은 paths로 명시하라. pending_repair 뒤 턴을 끝내면 원래 업무로 자동 복귀한다. "
                     "호스트가 범위를 거절하면 그 근거를 보존하고 가능한 다른 방법을 실행하라. 자기 지침·권한은 바꾸지 않는다.")
    return json.dumps({"revised": True, "revision_no": out.get("_revision", {}).get("revision_no", 1),
                       "content": "\n\n".join(lines)}, ensure_ascii=False, indent=2)


def _open_chart(channel):
    """열려 있고 규정이 있는 통로의 차트. 착수를 떠 두고, 이번 실행의 연구 판단 영수증을 잇는다."""
    if channel is None:
        raise ValueError("현재 작업의 판단 채널이 없습니다")
    with channel.lock:
        if channel.closed or not channel.current:
            raise ValueError("현재 작업의 판단 채널이 닫혀 있거나 규정이 없습니다")
        channel.chart.begin(channel.original or channel.current)
    sync_research(channel.chart, getattr(channel, "research_context", None))
    return channel.chart


def _log_step(controller, chart, record):
    """걸음마다 사건을 남긴다. (2026-11-26 이전에는 차트 쓰기가 사건에 없어 실제 사용을 실행 로그에서 어림해야 했다.)"""
    try:
        fields = {"step": record["n"], "branch": f"길{record['branch']}", "status": record["state"]}
        if controller is not None:
            from deep_execution import _turn_context   # MCP 재진입 스레드에는 턴의 궤적 손잡이가 없다
            with _turn_context(controller):
                controller.log("chart.step", role="execution", **fields,
                               evidence=controller.store.evidence(chart.text_of(record)))
        else:
            from episode_logger import record_trajectory_event
            record_trajectory_event("chart.step", {**fields, "text": chart.text_of(record)[:4000]})
    except Exception:
        pass  # 관측 기록을 못 남겨도 걸음은 이미 차트에 있다.


def _log_read(controller, chart):
    """차트를 읽은 것도 사건으로 남긴다. 막혔을 때 실행자가 차트를 읽는지는 이 사건으로 센다.

    (2026-11-26: 쓰기만 남겨서, 읽었는지 알려면 실행자의 CLI 세션 기록을 열어야 했다.)
    """
    try:
        with chart.lock:
            count = len(chart.records)
        if controller is not None:
            from deep_execution import _turn_context
            with _turn_context(controller):
                controller.log("chart.read", role="execution", records=count)
        else:
            from episode_logger import record_trajectory_event
            record_trajectory_event("chart.read", {"records": count})
    except Exception:
        pass  # 관측 기록을 못 남겨도 읽기는 돌려준다.


def chart_step(channel, payload, *, controller=None, riding=False):
    """실행자의 걸음을 차트에 쌓는다. 돌려주는 것 = (기록, 실행자에게 줄 영수증 한 줄).

    riding = 점검(checkpoint)과 함께 낸 걸음이다. 크기를 넘거나 꼴이 틀리면 ValueError 로 통째로 거절한다.
    """
    chart = _open_chart(channel)
    record, added = chart.add_step(payload.get("chart"), payload.get("evidence"), payload.get("progress"),
                                   riding=riding)
    if added:
        _log_step(controller, chart, record)
    return record, chart.receipt(record, added)


def turn_chart(channel, payload, *, controller=None):
    """실행자의 차트 호출(reframe, kind=chart). chart 가 있으면 걸음을 쌓고 영수증 한 줄을, 없으면 차트 글을 돌려준다.

    쓰기의 응답에 차트 전체를 싣지 않는다(2026-11-26: 갈래 12개에서 쓰기 한 번의 응답이 1만 8천 자였다).
    """
    if payload.get("chart") is not None:
        _, line = chart_step(channel, payload, controller=controller)
        return {"recorded": line}
    if str(payload.get("evidence") or "").strip() or str(payload.get("progress") or "").strip():
        raise ValueError("걸음을 적으려면 chart가 필요합니다. 차트를 읽으려면 evidence와 progress를 비우세요")
    chart = _open_chart(channel)
    _log_read(controller, chart)
    return {"chart": chart.render(channel.current)}


def chart_for_judgment(channel, *, budget=None, pending_round=None, always=False):
    """판단 앞에 놓는 차트 글 — 되돌아보기·감독 검토·재규정이 읽는다. 목표는 뺀다(그 독자는 규정을 따로 받는다).

    기록이 없으면 빈 문자열이다(always=True 면 착수만 있는 글). 예산을 넘으면 앞선 기록을 한 줄씩으로 줄인다.
    """
    chart = getattr(channel, "chart", None)
    if chart is None:
        return ""
    sync_research(chart, getattr(channel, "research_context", None))
    if not chart.records and not always:
        return ""
    if budget is None:
        from deep_execution import settings
        budget = int(settings()["chart_chars"])
    return chart.render(channel.current, goal=False, budget=budget, pending_round=pending_round)


def execute_reframe(tool_input: dict, agent_id: str, task_id: str = None) -> str:
    """도구 진입점(두 경로 공용). 반환 = JSON 문자열."""
    tool_input = tool_input or {}
    from supervision_bus import current as supervisor_current
    supervisor = supervisor_current(agent_id, task_id)
    if tool_input.get("kind") == "chart":
        channel = supervisor._framing_channel if supervisor else current(agent_id or "", task_id)
        try:
            return json.dumps(turn_chart(channel, tool_input, controller=supervisor), ensure_ascii=False, indent=2)
        except ValueError as exc:
            return json.dumps({"error": str(exc)}, ensure_ascii=False)
    if supervisor:
        return supervisor.reframe(tool_input)
    if tool_input.get("kind") == "checkpoint":  # 감독이 없는 턴에는 되돌아보기도 없다
        return json.dumps({"checkpoint": False, "directive": "이 턴에는 되돌아보기가 없다. 그대로 진행한다."},
                          ensure_ascii=False, indent=2)
    ch = current(agent_id or "", task_id)
    if ch is None:
        return json.dumps({"revised": False,
                           "reason": "이 턴에는 재규정 통로가 없다(의식 규정 없이 시작한 턴이거나 이미 닫힘)",
                           "directive": "현재 정보로 가능한 만큼 진행하고, 깨진 전제가 있으면 최종 보고에 적어라."},
                          ensure_ascii=False, indent=2)
    broken = str(tool_input.get("broken_assumption") or "").strip()
    evidence = str(tool_input.get("evidence") or "").strip()
    if not broken or not evidence:
        return json.dumps({"revised": False, "reason": "broken_assumption 과 evidence 가 모두 필요하다"},
                          ensure_ascii=False)
    env = _revise(ch, trigger="executor", broken=broken, evidence=evidence,
                  progress=str(tool_input.get("progress") or ""), kind=str(tool_input.get("kind") or "other"))
    return render_for_executor(env, research=bool(getattr(ch, "research_context", None)))
