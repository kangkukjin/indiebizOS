"""
agent_pipeline.py - 인지 파이프라인 공유 드라이버 (Task B 통합)
IndieBiz OS Core

파이프라인(연상→분류→의식→실행→평가→반성) 오케스트레이션이 진입점(WS 프로젝트/시스템AI
스트림, 블로킹, 이메일/통신)마다 복사-붙여넣기 되어 있던 것을 **하나의 제너레이터**로
통합한다. 진입점은 이벤트를 pump(스트림)하거나 drain(블로킹)하는 얇은 transport 어댑터가
된다 — 기능 하나(예: 반성)를 더할 때 한 곳만 고치면 전 경로가 상속한다.
([[architecture_entrypoint_drift_shared_boot]], docs/COGNITIVE_PIPELINE_UNIFY_HANDOFF.md)

이벤트 어휘 = ai_agent.process_message_stream 과 동일(text/tool_start/tool_result/
thinking/final/error) + 추가 2종:
  - cognition   : 작업전 공개(계기판 신뢰 보정) — 클라이언트 전달용
  - _turn_meta  : 턴 종료 메타(도구이력 등) — 내부용, 클라이언트 미전달

transport에 남는 것: 에피소드 start/end, thread_context 설정, event pump/drain,
DB save_message, 태스크·세션·클라이언트 관리, 취소/타임아웃 처리.
"""

import runtime_work
import copy as _copy
import json
import threading as _threading
from contextlib import contextmanager as _contextmanager

from typing import Generator, Dict, Any, List, Optional


def _extract_map_tag_texts(text: str) -> List[str]:
    """응답 텍스트에 실린 [MAP:{...}] 지도 태그를 원문 그대로 추출 (대괄호 짝 맞춤 —
    프론트 parseMapData 와 동일 규칙). 반성 턴이 응답을 교체할 때 이월용."""
    tags, i = [], 0
    while True:
        i = text.find("[MAP:", i)
        if i < 0:
            break
        depth, j = 0, i + 5
        while j < len(text):
            ch = text[j]
            if ch == "[":
                depth += 1
            elif ch == "]":
                if depth == 0:
                    break
                depth -= 1
            j += 1
        if j < len(text):
            tags.append(text[i:j + 1])
            i = j + 1
        else:
            break
    return tags


def _quality_of_result(rt: Any) -> tuple:
    """명시된 품질 상태와 첫 미달 사유를 증류로 전달한다.

    실행 성공은 품질 통과와 별개다. 미판정 단계가 있으면 호출 전체를 재시도
    통과로 요약하지 않는다. _criteria_retried 는 출처이며 판정 근거가 아니다.
    사용자 items 내용은 훑지 않고 기존 결과 봉투만 읽는다.
    """
    try:
        s = rt if isinstance(rt, str) else json.dumps(rt, ensure_ascii=False, default=str)
        if "pass_after_retry" not in s and "unjudged" not in s:
            return None, None

        def _probe(obj, key="criteria_verdict"):
            if not isinstance(obj, dict):
                return None
            if obj.get(key) in {"unjudged", "pass_after_retry"}:
                return obj[key], obj.get("criteria_feedback") or None
            return None

        obj = json.loads(s) if isinstance(rt, str) else rt
        if not isinstance(obj, dict):
            return None, None
        found = [_probe(obj)]
        found.extend(_probe(row, "verdict") for row in (obj.get("criteria_steps") or []))
        for verdict in ("unjudged", "pass_after_retry"):
            matches = [r for r in found if r and r[0] == verdict]
            if matches:
                feedback = list(dict.fromkeys(r[1] for r in matches if r[1]))
                return verdict, " / ".join(feedback) or None
        return None, None
    except Exception:
        return None, None


def drain_stream(gen) -> Dict[str, Any]:
    """블로킹 진입점용 어댑터 — 제너레이터를 소비해 최종 응답만 취한다.

    반성·평가도 제너레이터 안에서 일어나므로, 블로킹 경로(이메일·논스트림)가
    스트림 경로의 기능을 자동 상속한다(Task B의 payoff).

    Returns:
        {"final": str, "error": str|None, "tool_calls": list, "clarify": bool,
         "session_reset": bool}
    """
    final = ""
    evaluation = None
    error = None
    tool_calls: List[Dict] = []
    clarify = False
    session_reset = False
    turn_tokens = None
    for ev in gen:
        et = ev.get("type")
        if et == "final":
            final = ev.get("content", "")
            evaluation = ev.get("evaluation")
        elif et == "error":
            error = ev.get("content", "")
        elif et == "_turn_meta":
            turn_tokens = ev.get("turn_tokens")
            tool_calls.extend(ev.get("tool_calls") or [])
            clarify = bool(ev.get("clarify"))
            session_reset = bool(ev.get("session_reset"))
    return {"final": final, "error": error, "tool_calls": tool_calls, "evaluation": evaluation,
            "clarify": clarify, "session_reset": session_reset, "turn_tokens": turn_tokens}


def per_turn_provider_view(provider):
    """provider 의 얕은 사본 — 턴마다 달라지는 값 속성만 사유화한다.

    비싼 것(_client·세션 저장소·소켓)은 참조로 공유하고, `system_prompt`·`agent_id`·
    도구 수확 버퍼처럼 **턴마다 값이 달라지는 속성**만 사본에 둔다. 사본을 못 만드는
    프로바이더면 원본을 그대로 돌려준다 — 격리가 턴을 죽여선 안 된다(옛 동작으로 후퇴).
    """
    if provider is None:
        return None
    try:
        view = _copy.copy(provider)
    except Exception as e:
        print(f"[턴격리] provider 사본 실패 — 공유 객체로 진행 (무시): {e}")
        return provider
    for f in ("_last_tool_images", "_last_tool_results", "_last_tool_calls"):
        if hasattr(view, f):
            setattr(view, f, [])
    return view


def _reload_gate_notice() -> str:
    """재기동 관문이 서 있으면 안내문, 아니면 "" — 실패는 정상(관문 없음)으로 접는다."""
    if runtime_work.registry() is not None:
        return ""
    try:
        from runtime_utils import get_base_path
        from reload_gate import bounce_notice
        return bounce_notice(get_base_path())
    except Exception:
        return ""


class CognitivePipelineMixin:
    """AgentRunner용 인지 파이프라인 드라이버 — 프로젝트/시스템AI 공용.

    차이는 self.config['_is_system_ai'] 플래그와 파라미터로 흡수한다(별도 집 없음).
    """

    def _refresh_execution_prompt(
        self, message, consciousness_output=None, execution_memory="",
        *, extra_role=None, allowed_set=None, repair=False,
    ):
        """상주 러너의 초기 사전을 재사용하지 않고 이 턴의 활성 사전을 모델에 전달한다.

        안정/가변 분리는 유지한다. 같은 활성 집합이면 같은 prefix이며, 저장고 이동은
        다음 턴부터 소개 분량을 줄인다. 턴 사유 AI/provider만 갱신해 진행 중인 턴은 보존한다.
        repair = 이 턴에 수리 권한이 있는가(심층실행 안내가 하네스와 같은 단계를 말하게 한다).
        """
        if self.config.get("_is_system_ai"):
            role = self._load_role()
            memory = execution_memory
            stable, dynamic = self._build_system_ai_prompt_split(
                role, consciousness_output, memory,
                extra_role=extra_role, allowed_set=allowed_set,
            )
        else:
            # 초기화와 같은 역할 공급자를 사용한다. 연구 대화의 자료·관점도 이 계약에 포함된다.
            role = self._load_role()
            memory = execution_memory or ""
            stable, dynamic = self._build_system_prompt_split(
                role, consciousness_output, memory,
            )
        self.ai.system_prompt = stable
        if self.ai._provider:
            self.ai._provider.system_prompt = stable
        from execution_turn import current as current_execution
        available_tools = getattr(self, "_get_available_tools", None)
        if consciousness_output:
            from prompt_builder import compile_user_command
            message = compile_user_command(message, consciousness_output, repair=repair)
        elif current_execution() and available_tools and "reframe" in available_tools():
            from problem_chart import execute_guide
            from research_context import current as current_research
            dynamic = "\n\n".join(filter(None, (dynamic, execute_guide(bool(current_research())))))
        return f"{dynamic}\n\n{message}" if dynamic else message

    # ── 턴 사유 AI 뷰 (2026-08-31) ────────────────────────────────────────────
    # ★러너는 상주 객체다. 시스템 AI 러너는 **싱글턴**이라 채팅 턴·위임 턴·스케줄러
    # 턴이 같은 self.ai / self.ai._provider 를 공유한다. 그런데 파이프라인은 그 공유
    # 객체에 **턴마다 달라지는 값**을 쓴다 —
    #   · `self.ai.system_prompt` / `self.ai._provider.system_prompt`
    #     = 이 턴의 의식 framing·실행기억이 박힌 프롬프트 (4단계)
    #   · `self.ai._provider` 슬롯 = THINK/REPAIR 모델 스왑 (3단계)
    #   · `_last_tool_images/_results/_calls` = 이 턴의 도구 수확
    # 동시 턴이 겹치면 나중 턴의 대입이 앞 턴의 값을 덮는다. 스왑은 finally 에서
    # '진입 시점 provider' 로 복원하므로 최종 상태는 맞아도, **겹치는 구간 동안**
    # 한쪽이 남의 프롬프트·남의 모델로 돈다.
    #
    # 이 위험은 위임 루프를 파이프라인에 합류시키면서(2026-08-31, fbad190d) 비로소
    # 닿게 됐다 — 그전엔 위임이 파이프라인 밖이라 프롬프트를 안 썼다.
    #
    # 처방: **턴별 상태는 이미 이 코드베이스가 정한 집이 있다 — threading.local**
    # (thread_context 가 그 규약이고, WS 두 경로 모두 워커 스레드 안에서 턴 컨텍스트를
    # 다시 세운다). provider 슬롯만 스레드-사유화하면 `system_prompt` 대입이 여전히
    # 공유 객체를 때리므로, **self.ai 자체를 턴 사유 얕은 사본으로** 바꾼다. 그러면
    # 지금 있는 것도 앞으로 늘어날 턴 속성도 자동으로 사유화된다(속성마다 프로퍼티를
    # 하나씩 다는 방식은 반드시 새 속성에서 샌다 — pitfall_hand_picked_sweep_leaks).
    #
    # 잠금이 아니라 격리를 고른 이유: 잠금은 자기 위임(턴 안에서 [others:delegate] →
    # 위임 루프는 다른 스레드)이 같은 잠금을 기다리면 교착이다. 격리엔 그 위험이 없다.

    def _turn_local(self):
        """인스턴스별 threading.local (첫 접근 때 생성)."""
        tl = self.__dict__.get("_turn_local_store")
        if tl is None:
            tl = _threading.local()
            self.__dict__["_turn_local_store"] = tl
        return tl

    @property
    def ai(self):
        """이 턴의 AI. 턴 스코프 안이면 스레드-사유 사본, 밖이면 바탕 객체."""
        tl = self._turn_local()
        if getattr(tl, "depth", 0):
            return tl.ai
        return self.__dict__.get("_ai_base")

    @ai.setter
    def ai(self, value):
        # 턴 안의 대입은 사본에만, 턴 밖의 대입(_init_ai·기어 전파)은 바탕에.
        # 턴이 바탕을 바꾸면 남의 턴에 샌다.
        tl = self._turn_local()
        if getattr(tl, "depth", 0):
            tl.ai = value
        else:
            self.__dict__["_ai_base"] = value

    @_contextmanager
    def turn_ai_scope(self):
        """이 턴 동안 self.ai 를 스레드-사유 사본으로 세운다. 재진입 가능.

        중첩(위임 어댑터가 바깥에서 열고 파이프라인이 안에서 또 여는 경우)은 바깥
        스코프를 잇는다 — 안쪽이 또 사본을 뜨면 바깥이 건 모델 핀이 사라진다.
        """
        tl = self._turn_local()
        depth = getattr(tl, "depth", 0)
        base = self.__dict__.get("_ai_base")
        if depth == 0:
            view = base
            if base is not None:
                try:
                    view = _copy.copy(base)
                    view._provider = per_turn_provider_view(getattr(base, "_provider", None))
                    for f in ("_last_tool_images", "_last_tool_results", "_last_tool_calls"):
                        if hasattr(view, f):
                            setattr(view, f, [])
                except Exception as e:
                    print(f"[턴격리] AI 사본 실패 — 공유 객체로 진행 (무시): {e}")
                    view = base
            tl.ai = view
        tl.depth = depth + 1
        try:
            yield
        finally:
            tl.depth = depth
            if depth == 0:
                tl.ai = None

    def _collect_thread_tool_calls(self, tool_calls_log: list):
        """thread_context에 쌓인 node/action/ms 도구 이력을 수집(X-Ray용)하고 비운다."""
        try:
            from thread_context import get_tool_calls, clear_tool_calls
            _tc = get_tool_calls()
            if _tc:
                tool_calls_log.extend(_tc)
            clear_tool_calls()
        except Exception:
            pass

    @runtime_work.tracked("cognition")
    def cognitive_stream(self, message: str, history: Optional[list] = None, **kwargs):
        """턴 사유 AI 뷰를 세우고 본체를 흘린다 (동시 턴 격리 — turn_ai_scope 참조).

        ★기어 동기화(0단계)는 스코프 **밖**이다 — 그건 상주 러너의 바탕 모델을 바꾸는
        일이라 사본에만 적으면 다음 턴이 옛 모델로 돌아간다.
        """
        # 재기동 관문 (2026-09-02): 지연 적용이 쓰기~새 몸 부팅 사이면 일을 시작하지 않는다.
        # 옛 몸 안에서 기다리는 것은 답이 아니다(그 기다림은 옛 몸과 함께 죽는다) — 정직하게
        # 되돌려보내는 것이 유일한 선택. 사용자 표면은 전부 여기를 지난다(test_user_surface_pipeline).
        _notice = _reload_gate_notice()
        if _notice:
            print("[재기동 관문] 새 턴 되돌림 — 지연 적용 리로드 창")
            yield {"type": "text", "content": _notice}
            yield {"type": "final", "content": _notice}
            yield {"type": "_turn_meta", "tool_calls": [], "reload_gate": True}
            return
        self._sync_execution_gear()
        from thread_context import actor_context, get_current_agent_id, get_current_task_id
        from episode_logger import episode_task_id
        from uuid import uuid4
        from providers.base import turn_token_scope
        from world_pulse import _load_config
        runtime_config = _load_config()
        resource_limits = runtime_config.get("agent_resource_limits", {})
        situation_enabled = runtime_config.get('execution_situation', {}).get('enabled', True)
        if getattr(self, "config", {}).get("_member"):
            resource_limits = self.config["_member"]["limits"]
        agent_id = get_current_agent_id() or getattr(self.ai, "agent_id", None)
        task_id = episode_task_id() or get_current_task_id() or f"task_{uuid4().hex}"
        from task_cancellation import requested as task_cancel_requested
        task_owner = ('system' if getattr(self, 'config', {}).get('_is_system_ai')
                      else getattr(self, 'project_id', '') or 'system')
        original_cancel = kwargs.get('cancel_check')
        kwargs['cancel_check'] = lambda: task_cancel_requested(task_owner, task_id) or bool(original_cancel and original_cancel())
        from steer_inbox import task_scope
        from repeat_guard import execution_scope as repeat_scope
        steer_agents = (agent_id, getattr(self.ai, "agent_id", None),
                        getattr(getattr(self.ai, "_provider", None), "agent_id", None), kwargs.get("agent_name"))
        from repair_resume import user_resume
        from conversation_handoff import Handoff
        handoff = Handoff()
        from research_context import TurnResearch
        with TurnResearch() as research_session, self.turn_ai_scope(), actor_context(agent_id=agent_id, task_id=task_id), \
                repeat_scope(steer_agents, task_id), user_resume(self, message, history), \
                task_scope(steer_agents, task_id, journal=handoff.record if handoff.available else None), \
                turn_token_scope(agent_id, task_id, (getattr(self.ai, "agent_id", None),),
                                 hard_token_limit=resource_limits.get("hard_token_limit"),
                                 deadline_s=resource_limits.get("deadline_s")):
            # 화면·위임·스케줄러가 신원을 생략해도 감독과 MCP가 같은 턴을 찾는다.
            from execution_turn import enter, leave
            from execution_identity import record_current
            record_current(self)
            # 예산이 끝나 '계속할까요?'로 멈춘 업무에 대한 답이면 원장만 다시 열고 이 턴을 닫는다.
            # 수리와 원래 업무는 이 턴이 끝난 뒤 인계 소비자가 같은 대화에서 잇는다.
            if not kwargs.get("force_role") and kwargs.get("utterance_author") != "agent":
                from repair_resume import answer_pause
                _resumed = answer_pause(self, message, history)
                if _resumed:
                    yield {"type": "text", "content": _resumed}
                    yield {"type": "final", "content": _resumed}
                    yield {"type": "_turn_meta", "tool_calls": [], "repair_pause_answered": True}
                    return
            from thread_context import get_task_origin
            _execution_token = enter(self, enabled=not kwargs.get("force_role"),
                                     component_repair=(get_task_origin() == "user"
                                                       and kwargs.get("utterance_author") != "agent"),
                                     cancel_check=kwargs.get('cancel_check'), request=message)
            import component_continuation as parent_continuation
            from execution_turn import current as current_execution
            _execution = current_execution()
            if _execution:
                _execution.history, _execution.images = list(history or []), list(kwargs.get('images') or [])
                _execution.allowed_set = kwargs.get('allowed_set')
                _execution.repair_limits = dict(resource_limits.get('task_repair') or {})
            from conscious_supervisor import open_supervisor
            _supervisor = None
            _parent_response = None
            try:
                parent_continuation.attach(_execution)
                from task_repair import inherit_budget
                inherit_budget(_execution)
                if _execution:
                    kwargs['cancel_check'] = _execution.cancel_check
                    kwargs['allowed_set'] = _execution.allowed_set
                first_segment = True

                def segment(prompt, previous):
                    nonlocal _supervisor, first_segment
                    if _supervisor:
                        _supervisor.close()
                        _supervisor = None
                    if not kwargs.get("force_role"):
                        _supervisor = open_supervisor(self, prompt, previous, kwargs.get("cancel_check"))
                        from situation_evidence import attach as attach_situation
                        if situation_enabled:
                            attach_situation(_execution, _supervisor.store if _supervisor else None, handoff)
                            if _execution and _execution.situation:
                                from recovery_observation import configure
                                configure(_execution.situation, _supervisor.recovery if _supervisor else None)
                        else:
                            # 설정을 몰래 켜지 않는다. 이 실행은 기존 history 만 쓰며 완료 작업 참조는 전달되지 않는다.
                            from episode_logger import record_trajectory_event
                            record_trajectory_event("cognition.situation_delivery", {
                                "enabled": False, "completed_work_references": "not_delivered"})
                    else:
                        from episode_logger import record_trajectory_event
                        record_trajectory_event("cognition.supervisor_selected", {"reason": "force_role", "enabled": False})
                    from repair_continuation import current as repair_current
                    from repair_resume import review_stream
                    continuation = repair_current() if first_segment else None
                    first_segment = False
                    if continuation and continuation.get("phase") == "review":
                        yield from review_stream(self, _supervisor, continuation, kwargs.get("cancel_check"))
                    else:
                        yield from self._cognitive_stream_body(prompt, previous, _research_session=research_session, **kwargs)

                from dialogue_continuation import stream
                for event in research_session.events(stream(segment, message, history, agent_id, task_id, handoff,
                                    kwargs.get("cancel_check"))):
                    parent_continuation.checkpoint(_execution, event)
                    if event.get('type') == 'final':
                        _parent_response = event.get('content')
                    yield event
            finally:
                try:
                    parent_continuation.finish(_execution, _parent_response)
                finally:
                    try:
                        from execution_chart import finish as finish_chart
                        finish_chart(_execution, _parent_response)
                        if _supervisor:
                            _supervisor.close()
                    finally:
                        leave(_execution_token)
                if task_cancel_requested(task_owner, task_id):
                    from delegation_tasks import confirm_task_cancelled
                    confirm_task_cancelled(task_owner, task_id)

    def _cognitive_stream_body(
        self,
        message: str,
        history: Optional[list] = None,
        *,
        images: Optional[list] = None,
        action_hint: Optional[str] = None,
        extra_role: str = "",
        force_role: str = "",
        allowed_set=None,
        cancel_check=None,
        agent_name: Optional[str] = None,
        utterance_author: Optional[str] = None,
        _research_session=None,
    ) -> Generator[Dict[str, Any], None, None]:
        """인지 파이프라인 전체를 한 번만 수행하는 제너레이터.

        연상 → 분류(SESSION_RESET 포함) → 의식(THINK)/모델스왑(force_role) →
        clarification fast-path → 프롬프트 갱신 → 실행 → 평가(THINK) → 반성(EXECUTE) →
        메모리 쓰기(_after_response). 진입점은 이 이벤트를 pump/drain만 한다.

        Args:
            extra_role/force_role/allowed_set: 시스템 AI 표면 전용(앱메이커·포식 등).
            agent_name: 프로젝트 에이전트 역할파일(agent_{name}_role.txt) 해소용.
        """
        is_system_ai = bool(self.config.get("_is_system_ai"))
        history = history or []
        agent_name = agent_name or self.config.get("name", "")
        from thread_context import clear_goal_eval_outcome
        clear_goal_eval_outcome()  # 후속 구간·재사용 스레드가 앞 응답의 승인을 이어받지 않는다.

        # 0. 실행 축 기어 동기화는 래퍼(cognitive_stream)가 **스코프 밖에서** 끝냈다 —
        # 상주 러너의 바탕 모델 교체이므로 턴 사본에 적으면 안 된다. force_role
        # 스왑보다 먼저라는 순서는 그대로다(복원도 새 기어로 돌아온다).

        # 1. 연상 1상 — 공통 흐름(associative_recall): 실행기억·심층 지도/선택·가이드 목차·손발·수리 결말·판정 원장.
        #    사용자 디스크 탐색은 도구 실행에서만. ★포식(force_role="forage")은 심층 관련기억 주입을 끈다 — 필터버블 드리프트 방지.
        from repair_continuation import current as current_repair_continuation
        continuation = current_repair_continuation() if not force_role else None
        from component_continuation import is_task as component_parent
        parent_resume = component_parent(continuation)
        # 인계에는 이미 목표·규정·증거가 있다. 재개마다 새 연상/분류를 하지 않는다.
        # 사용자의 말로 이은 수리는 예외다: 의식이 지금 상태에서 남은 일을 새로 규정하므로 연상을 하고,
        # 실행자에게도 같은 상태를 사실로 건넨다(repair_resume.rethink, 2026-11-17).
        from repair_resume import user_resumed
        rethinking = bool(continuation) and not parent_resume and user_resumed()
        if rethinking:
            from repair_continuation import state_text
            extra_role = (extra_role + "\n\n" if extra_role else "") + state_text(continuation)
        recall = None if continuation and not rethinking else self._associate(
            message, history=history, action_hint=action_hint, deep=(force_role != "forage"))
        hippo_score, top_code = (recall.reflex.score, recall.reflex.code) if recall else (0, "")
        if cancel_check and cancel_check():
            yield {"type": "error", "content": "작업이 취소되었습니다."}
            return

        # 2. 분류 — 명시 태그(#think/#execute) → 무의식 분류
        if continuation:
            request_type = "EXECUTE" if parent_resume else "REPAIR"
        elif force_role:
            # 표면 강제 EXECUTE(포식 등): 무의식 분류기(경량 LLM 1회)를 건너뛴다.
            request_type = "EXECUTE"
            print(f"[무의식] 분류: EXECUTE (force_role={force_role} — 분류기 건너뜀)")
        else:
            request_type, _ = self._decide_request_type(
                message, hippo_score, top_code, history, images)
        from repair_continuation import current as current_repair_continuation
        if current_repair_continuation() and not force_role and not parent_resume:
            # 사용자 출처는 영속 인계의 소비자가 복원한다. 분류기가 이미 승인된
            # 자기수리의 후반부를 단순 응답으로 낮춰 그랜트를 잃게 하지 않는다.
            request_type = "REPAIR"

        # SESSION_RESET — Claude Code 세션 매핑만 제거하고 표준 응답 (AI 호출 없음)
        if request_type == "SESSION_RESET":
            from agent_cognitive import handle_session_reset
            reset_text = handle_session_reset()
            print(f"[SESSION_RESET] {agent_name}: 표준 응답 반환, AI 호출 스킵")
            yield {"type": "text", "content": reset_text}
            yield {"type": "final", "content": reset_text}
            yield {"type": "_turn_meta", "tool_calls": [], "session_reset": True}
            return

        context_update = request_type == "CONTEXT_UPDATE"
        if context_update:
            from turn_scope import CONTEXT_UPDATE
            recall.attach("context_update", CONTEXT_UPDATE)
            request_type = "EXECUTE"

        # 분류 결과와 연결 과제를 붙인 뒤 연상 제시 기록을 확정한다.
        if recall:
            recall.route(request_type, force_role=force_role, context_update=context_update)
        if cancel_check and cancel_check():
            yield {"type": "error", "content": "작업이 취소되었습니다."}
            return
        execution_memory = recall.text() if recall else ""
        if parent_resume:
            from component_continuation import context
            execution_memory = context(continuation)

        # 3. 의식(THINK) / force_role 모델 스왑
        from episode_logger import record_trajectory_event
        record_trajectory_event("cognition.route", {
            "request_type": request_type, "force_role": force_role,
            "intent": "context_update" if context_update else "task",
        })
        # 스왑 헬퍼는 runner-제네릭(시스템AI 전용 아님) — system_ai_core에 기거할 뿐.
        from system_ai_core import _switch_to_role, _restore_provider
        from chart_reply import reply_context
        from execution_turn import current as current_execution
        reply_binding = current_execution() if utterance_author != "agent" and not force_role and not parent_resume else None
        prior_step = None
        consciousness_output = None
        original_provider = None
        _reframe_channel = None
        _repair_granted_task = None  # 이 런이 발급한 RED 그랜트의 task_id (finally 회수용)
        from program_boundary import repair_requested
        if parent_resume:
            from component_continuation import framing
            from dialogue_continuation import recall_query
            consciousness_output = framing(recall_query(message))
        elif force_role:
            # 표면별 전용 에이전트: 의식 건너뛰고 지정 모델(기본 경량)로 바로 실행.
            original_provider = _switch_to_role(self, force_role)
        elif repair_requested(request_type):
            # 시스템 자기수정 경로 (헌법 2026-08-05): 사람 승인 게이트(Floor #4) 폐기 대신
            # ①사람 명령 태스크 ②고급 모델 승격 ③의식 각성(토글 OFF 여도 강제) + 기계 안전판.
            # 의식은 토글과 무관하게 깨운다 — _run_consciousness_or_reuse 는 토글을 안 본다.
            #
            # ★2026-08-25: 조건에서 `is_system_ai` 를 뗀다 — 헌법에 없는 네 번째 조건이었다.
            # 정본(커밋 6caa2ea·SELF_MODIFICATION_SAFETY_DESIGN.md)의 한도는 셋이고 그 첫째는
            # **누가 명령했나**(task_origin=='user')다. '누가 실행하나'(시스템 AI냐 프로젝트
            # 에이전트냐)는 다른 축인데 코드만 그 축을 하나 더 걸고 있었다. 심지어 헌법이
            # origin='user' 를 세우는 정당한 진입점 넷 중 하나로 이름 붙인 "에이전트 명령
            # HTTP"(= 폰 원격런처 → 프로젝트 에이전트)를 바로 그 조건이 배제했다.
            # 범위는 넓어지지 않는다: set_task_origin 호출처는 지금도 헌법이 적은 네 곳뿐이고
            # (위임 사슬·스케줄러·외부 채널 = 미세팅 = fail-closed), origin 은 threading.local
            # 이라 위임으로 상속되지 않는다. 기계 안전판(격리 스테이징·compile·백업·워치독·
            # 자동 롤백)은 실행 주체와 무관하게 그대로 걸린다.
            # repair=True: 수리 턴의 규정 규칙(14_consciousness_repair.md)을 의식 입력에 싣는다.
            consciousness_output = self._run_consciousness_or_reuse(message, history, execution_memory,
                                                                    repair=True)
            from thread_context import get_task_origin, get_current_task_id, get_current_agent_id
            _origin = get_task_origin()
            from program_boundary import repair_declined
            # REPAIR grants an isolated program workspace, never protected core.
            if repair_declined(consciousness_output, user_chosen=self._tag_override(message) == "REPAIR",
                               resumed=bool(continuation)):
                # 분류의 오판은 전체 맥락을 본 의식이 바로잡는다(2026-11-18 사용자 판정, 에피소드 6230).
                # 수리 사본·그랜트·모델 전환 없이 THINK 로 간다. 방금 세운 규정을 그대로 쓴다.
                # 사용자가 #repair 로 정한 길과 이어지는 수리는 여기 오지 않는다(repair_declined).
                request_type = "THINK"
                consciousness_output.pop("_repair_policy", None)
                record_trajectory_event("cognition.route", {
                    "request_type": "THINK", "previous_request_type": "REPAIR",
                    "reason": "consciousness_corrected_classification",
                    "force_role": "", "intent": "task",
                })
                print("[의식] 분류 정정: REPAIR → THINK — 프로그램 사본 작업 불필요(needs_repair:false)")
            elif _origin == "user" and utterance_author != "agent":
                original_provider = _switch_to_role(self, "system_repair")
                from red_grant import issue_grant
                _g_task = get_current_task_id()
                _repair_grant_agent = get_current_agent_id() or "system_ai"
                _issued_grant = issue_grant(agent_id=_repair_grant_agent, task_id=_g_task, reason=message)
                if _issued_grant:
                    _repair_granted_task = _g_task
                    print(f"[수리] 프로그램 수리 그랜트 발급 (task={_g_task}) — 보호 코어 제외")
            else:
                # 자율 태스크 — 승격·그랜트 없음. 의식 framing 은 하되
                # RED 쓰기는 게이트가 막고 [self:patch]{op:"propose"} 경로를 안내한다.
                print(f"[수리] REPAIR 분류지만 출처={_origin or '자율'} — 그랜트 없이 THINK 로 진행")
        elif request_type == "THINK":
            # 되물지 결정하는 의식도 사용자가 직접 선택한 자료를 볼 수 있다.
            prior_step = reply_context(message, history, reply_binding)
            planning_memory = execution_memory
            if prior_step:
                planning_memory = "\n\n".join(filter(None, (execution_memory, prior_step.text)))
            consciousness_output = self._run_consciousness_or_reuse(message, history, planning_memory)
            # 늦은 REPAIR 승격 (2026-08-20, ep1264): 분류기의 REPAIR 는 '수리' 의미론이라
            # 일반 프로그램 개발 명령("강의 창에 버튼 만들어줘")을 놓치고, 그러면 그랜트
            # 없이 주행해 apply 가 거부된다. 전체 맥락을 본 의식이 needs_repair 를 선언하면
            # REPAIR 분기와 같은 한도(사람 명령)로 승격·그랜트를 발급한다 —
            # 헌법 3조건 중 의식 각성은 THINK 경로가 이미 충족한 자리다.
            if self._consciousness_needs_repair(consciousness_output):
                from thread_context import get_task_origin, get_current_task_id, get_current_agent_id
                _origin = get_task_origin()
                if _origin == "user" and utterance_author != "agent":
                    original_provider = _switch_to_role(self, "system_repair")
                    from red_grant import issue_grant
                    _g_task = get_current_task_id()
                    _repair_grant_agent = get_current_agent_id() or "system_ai"
                    _issued_grant = issue_grant(agent_id=_repair_grant_agent, task_id=_g_task, reason=message)
                    if _issued_grant:
                        _repair_granted_task = _g_task
                        print(f"[수리] 늦은 프로그램 수리 승격 (task={_g_task})")
                    # 분류기가 놓친 수리 턴이라 의식은 수리 교리 없이 규정을 세웠다 —
                    # 교리를 싣고 한 번 더 깨워 규정(가설 원인 사슬·apply 기준)을 수리 턴 것으로 바꾼다.
                    _re = self._run_consciousness_or_reuse(message, history, execution_memory, repair=True)
                    if _re:
                        consciousness_output = _re
                else:
                    print(f"[수리] 의식 needs_repair 선언이지만 출처={_origin or '자율'}"
                          f" — 그랜트 없이 THINK 로 진행")

        # Clarification fast-path — 의식이 정보 부족으로 확인을 요청하면 실행 스킵
        # 추론 예산은 차선에 걸린다(EXECUTE=off, THINK/REPAIR=default — 정본 model_gear.json
        # lane_reasoning). 모델·티어가 아니라 무의식 관문의 판정이 정하므로 모델 교체를 살아남는다.
        # 위의 provider 전환(_switch_to_*)이 끝난 뒤, 턴 사본에만 찍는다(캐시 객체 불변).
        try:
            from model_resolver import reasoning_for_lane
            _lane = "EXECUTE" if force_role else request_type
            _prov = getattr(self.ai, "_provider", None)
            if _prov is not None:
                _prov.reasoning_mode = reasoning_for_lane(_lane)
                if _prov.reasoning_mode != "default":
                    print(f"[추론예산] 차선={_lane} → {_prov.reasoning_mode}")
        except Exception as _re:
            print(f"[추론예산] 적용 실패(기본 유지): {_re}")
        _clarify_text = self._consciousness_clarification(consciousness_output) if consciousness_output else None
        # 되묻기도 같은 채택/기록 경계를 지난다. 최초 실행 모델 호출만 건너뛴다.

        # 작업전 공개(계기판) — 실행 직전 "무슨 판단·얼마나 확신·무슨 연상"을 노출
        try:
            _decision = "think" if request_type in ("THINK", "REPAIR") else "execute"
            _criteria = ""
            if consciousness_output:
                _criteria = self._extract_achievement_criteria(consciousness_output) or ""
            yield {
                "type": "cognition",
                "decision": _decision,
                "score": round(float(hippo_score or 0.0), 3),
                "action": (top_code or ""),
                "criteria": _criteria,
            }
        except Exception as _ce:
            print(f"[인지] 작업전 공개(cognition) 생성 실패 (무시): {_ce}")

        if _research_session and not (force_role or _clarify_text or request_type == "REPAIR"):
            execution_memory += _research_session.activate(self, consciousness_output, message)

        # 4. 매 요청마다 현재 활성 어휘로 조립한다. 기억이 없는 EXECUTE도 예외가 아니다.
        augmented_message = self._refresh_execution_prompt(
            message, consciousness_output, execution_memory,
            extra_role=extra_role, allowed_set=allowed_set,
            repair=(_repair_granted_task is not None),
        )

        # 히스토리 편집 (명시적 빈 요약은 비움, 판단 부재만 원본 유지)
        history = self._apply_consciousness_to_history(history, consciousness_output)
        from execution_history import PendingExecutionHistory
        if not _clarify_text and request_type in ("EXECUTE", "THINK"):
            prior_step = prior_step or reply_context(message, history, reply_binding)
            if prior_step and prior_step.text not in augmented_message:
                augmented_message = prior_step.text + "\n\n" + augmented_message
        execution_history = PendingExecutionHistory(self)

        # 5~8. 실행 → 평가(THINK) → 반성(EXECUTE) — 궤적을 수집하며 이벤트 yield
        final_content = ""
        _response_completed = False
        eval_tool_calls: List[Dict] = []   # 평가/반성용 trace ({name,input,result,is_error})
        tool_results_log: List[str] = []   # legacy — 결과 문자열만
        tool_calls_log: List[Dict] = []    # 경험 증류·X-Ray용 구조화 이력
        _error_text = None
        from capability_guard import CapabilityGuard, adopt_response, defer_final
        _capability_guard = CapabilityGuard()

        _pair_cursor = 0  # id 없는 결과의 도착 순서 페어링 커서 (n번째 결과 = n번째 호출)

        def _collect(ev: dict):
            """tool_start/tool_result 이벤트를 궤적으로 페어링 수집 (MCP prefix 정규화)

            페어링은 프로바이더가 실은 도구 id 우선 — 병렬 호출 시 옛 [-1] 페어링은
            A의 결과를 B에 붙이고 B의 결과(실패 포함)를 유실했고, 빈 결과가 된 A가
            반성 게이트 "빈 껍데기" 트리거를 오발동시켰다(라이브 3회, 2026-08-15 수리).
            id가 비면 도착 순서 커서로 폴백 (결과는 tool_start 순서대로 도착한다).

            ★두 궤적은 tool_start 마다 **나란히** append 되므로 같은 인덱스가 같은 호출이다
            (tool_calls_log 의 다른 소스인 _collect_thread_tool_calls 는 스트림이 끝난 뒤에
            extend 하므로 이 함수가 도는 동안에는 정렬이 유지된다). 결과가 도착하면 그
            인덱스로 두 궤적을 함께 갱신한다 — eval 은 result/is_error, 증류용은 success.

            success 판정 (2026-08-15 수리): 예전엔 tool_start 에서 True 로 박아 두고 끝이라
            ibl_usage_rag.distill_experience 의 "성공한 IBL 호출만 필터"가 **죽은 코드**였다.
            목표평가 게이트를 통과한 턴 안에서 실패한 호출의 코드까지 좋은 용례로 해마에
            증류됐다. 판정은 손으로 다시 적지 않고 실패 표현 단일 소스를 쓴다 —
            프로바이더 층 오류(is_error)와 IBL 층 실패(결과 JSON 의 success:false·"Error:"
            접두)는 다른 갈래이고, 후자가 IBL 실패의 주된 모양이다.
            """
            nonlocal _pair_cursor
            import time as _time
            et = ev.get("type")
            if et == "tool_start":
                _raw = ev.get("name", "")
                _name = _raw[len("mcp__indiebizos__"):] if _raw.startswith("mcp__indiebizos__") else _raw
                # success 는 결과 도착 시 확정된다 — 여기서는 미확정 표시로 True 를 둔다
                # (결과가 끝내 안 오는 취소·중단 턴에서는 옛 동작 그대로).
                # _t0 = 시간 선택압의 측정 이음매 — 결과 도착 시 elapsed_ms 로 환산·제거된다.
                # 기록은 실행층과 같은 요청을 담는다(2026-10-03, ep4278 추적): 모델 원입력은 edition 을
                # 거의 싣지 않는데 실행층(system_tools)은 authoring_request 로 판본 2 를 기본값 삼아 돈다.
                # 기록층이 원입력을 그대로 적으면 소비자(연상 사용 집계·관용구 귀속·증류 재사용)가
                # 판본 1 로 파싱해 v2 코드를 전부 놓친다 — 정규화는 소비자마다가 아니라 이 한 자리.
                _input = ev.get("input", {})
                if _name == "execute_ibl" and isinstance(_input, dict):
                    try:
                        from ibl_edition import authoring_request
                        _input = authoring_request(_input)
                        # code 자리의 참조($checked·$rejected+code_edits)도 실행층과 같은 원문으로 적는다(긴문장 L18-7).
                        # 손잡이만 남으면 연상 사용 집계가 실행한 프로그램을 못 본다(ep4338: 해마 5건 제시·8호출·used 0).
                        from system_tools_ibl import _resolve_checked_code
                        _resolved, _ref_error = _resolve_checked_code(_input)
                        if not _ref_error:
                            _input = _resolved
                    except Exception:
                        pass
                tool_calls_log.append({"tool_name": _name, "input": _input,
                                       "success": True, "_t0": _time.monotonic()})
                eval_tool_calls.append({"id": ev.get("id", ""), "name": _name,
                                        "input": _input,
                                        "result": "", "is_error": False, "_result_received": False})
            elif et == "tool_result":
                _rt = ev.get("result", "")
                # 증류용 기록은 모델이 받은 결과를 적는다(2026-11-14). API 공급자의 result 는 화면 미리보기라
                # JSON 이 닫히지 않을 수 있어, 다를 때만 model_result 가 함께 온다 — 여기서 떼어 화면으로는 안 흘린다.
                _rec = ev.pop("model_result", _rt)
                # 되받아쓰기·가리킴 수치 메타 — 결과 원문은 싣지 않고 수치만(2026-09-06 [출력해부])
                try:
                    _rs = _rec if isinstance(_rec, str) else json.dumps(_rec, ensure_ascii=False)
                    if tool_calls_log and ('"retyped"' in _rs or '"turn_vars"' in _rs):
                        _ro = json.loads(_rs)
                        tool_calls_log[-1]["retyped_chars"] = int(((_ro.get("retyped") or {}).get("verbatim_chars")) or 0)
                        tool_calls_log[-1]["pointed"] = len(((_ro.get("turn_vars") or {}).get("injected")) or [])
                except Exception:
                    pass
                tool_results_log.append(_rt)
                _is_err = bool(ev.get("is_error", False))
                _rid = ev.get("id", "")
                _idx = None
                if _rid:
                    _idx = next((i for i, tc in enumerate(eval_tool_calls)
                                 if tc.get("id") == _rid and not tc.get("_result_received")), None)
                if _idx is None and _pair_cursor < len(eval_tool_calls):
                    _idx = _pair_cursor
                _pair_cursor += 1
                if _idx is not None:
                    eval_tool_calls[_idx]["result"] = _rt
                    eval_tool_calls[_idx]["_result_received"] = True
                    # 스트리밍 프로바이더(OpenAI 계열)는 tool_start 때 인자가 아직 없어 input={} 로
                    # 시작한다 — 결과 이벤트가 실어 온 input 으로 채운다(반성 게이트의 셸 읽기 분류·
                    # 평가자가 빈 인자를 보지 않도록. 2026-09-02 실측: run_command 명령이 '' 로 보였다).
                    if not eval_tool_calls[_idx].get("input") and isinstance(ev.get("input"), dict) and ev.get("input"):
                        eval_tool_calls[_idx]["input"] = ev["input"]
                    eval_tool_calls[_idx]["is_error"] = _is_err
                    eval_tool_calls[_idx]['transport_error'] = bool(ev.get('transport_error'))
                    if not (_supervisor and _supervisor.enabled):
                        from model_result_view import evidence_store
                        from cognitive_eval import CognitiveEvalMixin
                        visual = dict(eval_tool_calls[_idx])
                        if ev.get('images'):
                            visual['result'] = [_rt, ev['images']]
                        CognitiveEvalMixin()._collect_visual_artifacts('', [visual], evidence_store=evidence_store())
                        eval_tool_calls[_idx]['visual_evidence'] = visual.get('visual_evidence', [])
                    if _idx < len(tool_calls_log):
                        if not _is_err:
                            try:
                                from workflow_verdict import is_error_result
                                _is_err = is_error_result(_rec)
                            except Exception:
                                pass  # 판정 불가면 옛 동작(성공 취급) — 여기서 턴을 깨지 않는다
                        tool_calls_log[_idx]["success"] = not _is_err
                        tool_calls_log[_idx]["result"] = _rec
                        # 결과와 함께 온 실행 상황은 사본이 아니라 가리킴만 남긴다(본문은 situation 원장에 있다).
                        if ev.get("situation_delivery_id"):
                            tool_calls_log[_idx]["situation_delivery_id"] = ev["situation_delivery_id"]
                        from ibl_honesty import truncation_evidence
                        _evidence = truncation_evidence(_rec)
                        if _evidence:
                            tool_calls_log[_idx]["evidence"] = _evidence
                        _t0 = tool_calls_log[_idx].pop("_t0", None)
                        if _t0 is not None:
                            tool_calls_log[_idx]["elapsed_ms"] = \
                                int((_time.monotonic() - _t0) * 1000)
                        # criteria 미판정·재시도 통과를 구분해 증류로 나른다.
                        # 미달(fail)은 봉투 success:false → 위 판정이 이미 거른다. 재시도
                        # 통과는 success 지만 첫 지시가 약했다는 사실 — 증류가 이걸 모르면
                        # 약한 지시가 그대로 코퍼스에 들어간다(복리 출혈의 품질판).
                        _q, _fb = _quality_of_result(_rec)
                        if _q:
                            tool_calls_log[_idx]["quality"] = _q
                            if _fb:
                                tool_calls_log[_idx]["quality_feedback"] = _fb

        try:
            from thread_context import clear_tool_calls as _clear_tc
            _clear_tc()  # 턴 시작 — 이전 턴 잔여 이력 제거
            # 턴 토큰 원장은 cognitive_stream 진입에서 이미 열었다(인지 비용 포함).

            # 5.5 턴 안 재규정 통로 — 의식 규정이 있는 턴에만 연다(reframe.py). 실행자가
            # 깨진 전제를 들고 되물으면 의식이 다시 규정하고, 새 규정이 도구 결과로 같은
            # 대화에 돌아온다. 키는 도구 실행이 실어 오는 agent_id 와 같아야 한다(조향과 동형).
            _reframe_key = ""
            if consciousness_output:
                try:
                    from reframe import open_turn as _rf_open, turn_key_for as _rf_key
                    from thread_context import get_current_agent_id as _rf_cur
                    _reframe_key = _rf_key(self, fallback=agent_name)
                    _reframe_channel = _rf_open(_reframe_key, self, message, history, execution_memory,
                             consciousness_output, repair=(_repair_granted_task is not None),
                             aliases=[a for a in (_rf_cur() or "", agent_name or "") if a])
                except Exception as _rfe:
                    print(f"[재규정] 통로 열기 실패(무시): {_rfe}")

            # 6. 실행
            from supervision_bus import current as _supervisor_current
            _supervisor = _supervisor_current()
            _evaluation_enabled = (bool(consciousness_output)
                                   and not force_role and not _clarify_text)
            if not _supervisor:
                from execution_chart import attach as attach_chart
                from execution_turn import current as current_execution
                attach_chart(current_execution(), _reframe_channel)
            if _supervisor:
                _supervisor.request_intent = "context_update" if context_update else "task"
                _supervisor.configure(consciousness_output if _evaluation_enabled else None,
                                      repair=(_repair_granted_task is not None), channel=_reframe_channel)
            if _clarify_text:
                _initial_stream = iter([{"type": "final", "content": _clarify_text}])
            else:
                _initial_stream = self.ai.process_message_stream(
                    message_content=execution_history.message(augmented_message),
                    history=history, images=images, cancel_check=cancel_check)
            if prior_step and prior_step.key and not _clarify_text:
                _initial_stream = prior_step.observe(_initial_stream, reply_binding)
            if _repair_granted_task is not None and not _clarify_text:
                from repair_readiness import execution_stream
                _initial_stream = execution_stream(_initial_stream)
            try:
                for event in _initial_stream:
                    execution_history.observe(event)
                    _collect(event)
                    if _supervisor:
                        _supervisor.observe_native(event)
                    elif _execution := __import__('execution_turn').current():
                        if _execution.situation:
                            _execution.situation.observe_native(event)
                    if event.get("type") == "final":
                        final_content = event.get("content", "")
                        continue  # 초안은 흘리되 최종 채택 전에는 완료를 방출하지 않는다.
                    if _supervisor and _supervisor.enabled and event.get("type") in {"text", "final"}:
                        continue  # 저장된 후보만 검수 후 한 번 전달한다.
                    yield event
            finally:
                # 중단된 모델의 부분 사용량을 턴 비용·결말 기록보다 먼저 정산한다.
                if hasattr(_initial_stream, "close"):
                    _initial_stream.close()

            from task_repair import pending, pending_response
            # 도구 실패는 실행자가 이미 받은 관측이다. 실패 이력을 작업 미완료로
            # 해석해 종료 응답을 재생성하지 않는다. 선택된 검수만 아래에서 판단한다.
            if final_content and not pending():
                final_content = yield from adopt_response(
                    _capability_guard, self, message, final_content, eval_tool_calls, history,
                    collect=_collect, images=images, supervisor=_supervisor,
                    allowed_set=allowed_set, cancel_check=cancel_check)

            if notice := pending_response():
                yield {'type': 'final', 'content': notice}
                return

            # 6.5 실행 중 재규정이 있었으면 이후 단계(평가 기준·증류)는 갱신 규정을 본다
            if _reframe_key:
                try:
                    from reframe import current as _rf_current
                    _rch = _rf_current(_reframe_key)
                    if _rch is not None and _rch.revised:
                        consciousness_output = _rch.current
                        print(f"[재규정] 실행 중 {_rch.revisions}회 — 평가는 갱신 규정 기준")
                except Exception:
                    pass

            # 7. 독립 검토는 의식이 선택한 경우만. 완료 기준은 실행자도 사용한다.
            _eval_ran = False  # 기준 없는 생략을 평가 실행으로 기록하지 않는다.
            if _evaluation_enabled and _supervisor and _supervisor.enabled and final_content:
                _eval_ran = _supervisor.evaluation_enabled
                if _eval_ran:
                    record_trajectory_event("cognition.evaluation", {"path": "goal_eval", "supervised": True})
                final_content = yield from defer_final(_supervisor.finalize(
                    final_content, history, _collect, cancel_check, tool_calls=eval_tool_calls))
            elif (_evaluation_enabled and final_content
                  and consciousness_output.get("independent_review") is True):
                criteria = self._extract_achievement_criteria(consciousness_output) or message
                if criteria:
                    from world_pulse import _load_config as _load_wp_config
                    _goal_cfg = _load_wp_config().get("goal_eval", {})
                    if _goal_cfg.get("enabled", True):
                        _eval_ran = True
                        record_trajectory_event("cognition.evaluation", {"path": "goal_eval"})
                        print(f"[GoalEval] 달성 기준 감지: {criteria[:80]}")
                        # 진행 상태를 먼저 전달한 뒤 목표–최종 결과를 한 번 비교한다.
                        evaluated = yield from defer_final(self._run_goal_evaluation_stream(
                            user_message=message,
                            criteria=criteria,
                            initial_response=final_content,
                            history=history,
                            consciousness_output=consciousness_output,
                            max_rounds=_goal_cfg.get("max_rounds", 3),
                            tool_results=tool_results_log,
                            tool_calls=eval_tool_calls,
                            execution_memory=execution_memory,
                            cancel_check=cancel_check,
                        ))
                        if evaluated and evaluated.strip() and evaluated != final_content:
                            final_content = evaluated
                            print(f"[GoalEval] 최종 결과 반환 ({len(evaluated)}자)")

            if notice := pending_response():
                yield {'type': 'final', 'content': notice}
                return

            if not _eval_ran:
                record_trajectory_event("cognition.evaluation", {"path": "none"})
            _response_completed = not (cancel_check and cancel_check())
            if final_content and _response_completed:
                from thread_context import get_goal_eval_outcome, set_goal_eval_outcome
                from research_context import current as research_current, finish_review
                if not _eval_ran and not get_goal_eval_outcome():
                    set_goal_eval_outcome(status='NOT_RUN', review_status='NOT_RUN', reason='명시 목표 평가 미실행')
                if not _eval_ran and research_current():
                    from final_evaluator import prepare_standalone
                    prepare_standalone(self, final_content, message, consciousness_output,
                                       eval_tool_calls, history, cancel_check)
                outcome = get_goal_eval_outcome() or {}
                finish_review(final_content, outcome, outcome.get('citation_uses', []))
                _response_completed = not (cancel_check and cancel_check())
                if _response_completed:
                    yield {'type': 'final', 'content': final_content, 'evaluation': outcome}

        except GeneratorExit:
            # 소비자 조기 종료(취소·타임아웃) — finally에서 뒷정리만 하고 전파
            raise
        except Exception as e:
            print(f"[인지 파이프라인] 예외: {e}")
            _error_text = str(e)
        finally:
            execution_history.finish(_response_completed and not _error_text)
            # RED 그랜트 회수 — 이 런이 발급한 것만(동시 런의 그랜트 오소거 방지).
            # task origin 도 여기서 해제(풀 스레드 재사용 누수 방지 — 소비는 1회).
            if _repair_granted_task is not None:
                # 적용되지 않은 격리 스테이징 경고 — 격리의 장점(라이브 무변경)이 곧
                # 약점이라 apply 를 빠뜨리면 아무 흔적이 없다. 여기서 자동 적용하지는
                # 않는다(검증 결말을 못 본 채 응답이 이미 나갔으므로 = 거짓 보고).
                # 다음 턴의 연상이 <repair_staged> 로 물고 온다(red_report).
                try:
                    from runtime_utils import get_base_path
                    from red_report import collect_unapplied, staged_summary
                    for _s in collect_unapplied(str(get_base_path()), min_age_s=0.0):
                        print(f"[수리] 격리 세션 원장 — {_s['key']}: "
                              f"{staged_summary(_s)} (기능·활성화·커밋은 별도 확인).")
                except Exception:
                    pass
                try:
                    from red_grant import revoke_grant
                    # 공통 진입점이 확보한 실행 ID의 슬롯만 회수한다.
                    revoke_grant(task_id=_repair_granted_task)
                    print("[수리] RED 그랜트 회수")
                except Exception:
                    pass
            try:
                from thread_context import clear_task_origin, in_rehearsal
                # 리허설 출처는 에피소드 마감·증류 판정까지 남긴다 — 진입점이 턴 끝에서 걷는다.
                if not in_rehearsal():
                    clear_task_origin()
            except Exception:
                pass
            from unified_distill import capture_model
            _distill_model = capture_model(self)
            # 중급/역할 모델 사용 후 원래 provider 복원
            _restore_provider(self, original_provider)
            # 조향 별칭·미배달분은 바깥 task_scope가 같은 작업만 정리한다.
            # 재규정 통로 닫기 — 열려 있었으면 걷는다(평가 루프의 기계 방아쇠까지 다 지난 뒤)
            try:
                from reframe import close_turn as _rf_close
                if _reframe_channel is not None:
                    _rf_close(_reframe_channel.key, _reframe_channel.task_id, expected=_reframe_channel)
            except Exception:
                pass
            # thread_context의 node/action/ms 이력 합류 (X-Ray·증류용)
            self._collect_thread_tool_calls(tool_calls_log)
            # 활용 관측은 증류 성공·응답 완료·역할과 독립적이다. 먼저 영속화한다.
            if recall:
                try:
                    recall.finish(tool_calls=tool_calls_log, response=final_content,
                                  completed=_response_completed)
                except Exception as exc:
                    print(f"[연상:사용] 턴 종료 기록 실패: {type(exc).__name__}: {exc}")
            # 턴 토큰 원장 마감 — 이 턴의 모델 소요(토큰 선택압의 귀속 입력, 미측정=None).
            try:
                from providers.base import read_turn_tokens, read_turn_cache_read_tokens
                turn_tokens = read_turn_tokens()
                turn_cache_read = read_turn_cache_read_tokens()
                if turn_tokens:
                    _cr = f" cache_read={turn_cache_read}" if turn_cache_read is not None else ""
                    print(f"[턴비용] tokens={turn_tokens}{_cr}")
            except Exception:
                turn_tokens = None
                turn_cache_read = None
            # [출력해부](2026-09-06) — 이 턴에서 모델이 친 글자·되받아쓰기·가리킴·함수 호출 한 줄(관문 탐지기의 부산물)
            try:
                from cognitive_trace import ibl_call_cost as _ibl_cost
                _oc = _ibl_cost(tool_calls_log)
                if _oc["calls"] or _oc["other_calls"]:
                    print(f"[출력해부] calls={_oc['calls']} typed={_oc['typed_chars']} retyped={_oc['retyped_chars']}"
                          f"({_oc['retyped_warns']}) pointed={_oc['pointed']} fn_sites={_oc['fn_calls']}"
                          f" outside={_oc['other_calls']}/{_oc['other_typed_chars']}")
            except Exception:
                pass
            # 턴 종료 메모리 쓰기(경험+심층+포식) — 초크포인트 한 곳(_after_response).
            # ★force_role 표면(포식 등)은 제외 — stateless 검색이 심층/의미 메모리를
            # 더럽히지 않도록 메모리 정책을 진입점이 직접 관장한다(포식 브라우저는
            # assume_forage 포식 증류만 자체 수행 — api_system_ai 포식 스레드 참조).
            # ★백그라운드 실행 — 증류가 스트림 종료·에피소드 END 를 붙잡지 않게
            # (ep889: 증류 꼬리 6분이 턴을 물고 있었다). 컨텍스트 동반은 래퍼가 처리.
            if not force_role:
                # 직전 규정 기록 — 이 턴의 유효 규정(재규정됐으면 그 판)을 자아별로 적는다. 읽는 곳은 의식의
                # 계획 작성(최근 연구계획 후보)과 수리 재개다. 규정을 물려 쓰는 계승은 2026-11-17 없앴다.
                # 실패해도 턴을 깨지 않는다.
                if consciousness_output:
                    try:
                        from framing_record import remember as _fi_remember
                        _effective = (_reframe_channel.current
                                      if _reframe_channel is not None and _reframe_channel.revised
                                      else consciousness_output)
                        _fi_remember(self, message, _effective, completed=_response_completed)
                    except Exception as exc:
                        print(f"[규정기록] 저장 실패: {type(exc).__name__}: {exc}")
                if _response_completed:
                    self._after_response_async(
                        message, final_content,
                        tool_calls=tool_calls_log, hippo_score=hippo_score, top_code=top_code,
                        turn_tokens=turn_tokens,
                        presented=recall.usage_payload() if recall else {},
                        # 이 턴의 메시지를 누가 썼나 — 진입점이 선언한다. "owner"(주인이 직접 친 말)만
                        # 심층기억 증류의 재료다. 에이전트 위임문·보고 회수·예약 주입문·미선언은 닫힌다.
                        write_deep=(utterance_author == "owner"),
                        model_descriptor=_distill_model,
                    )
            elif force_role == "forage" and _response_completed:
                self._after_response_async(
                    message, final_content, tool_calls=tool_calls_log, turn_tokens=turn_tokens,
                    write_experience=False, write_deep=False, write_forage=True,
                    presented=recall.usage_payload() if recall else None,
                    model_descriptor=_distill_model)

        if _error_text is not None:
            yield {"type": "error", "content": _error_text}
        # 턴 예산(토큰·캐시 적중)을 메타에 동봉 — WS 가 end 이벤트에 실어 고정물(scripts/
        # probe_turn_budget.py)이 로그 긁기 없이 읽는다.
        yield {"type": "_turn_meta", "tool_calls": list(tool_calls_log),
               "turn_tokens": turn_tokens, "turn_cache_read": turn_cache_read,
               "clarify": bool(_clarify_text and not _capability_guard.resumes)}
