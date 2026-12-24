"""의식의 계획·조건부 감독과 선택한 독립 검토를 연결하는 턴 제어기."""
import json
import threading
import time
import uuid
import contextvars
from collections import OrderedDict, deque
from contextlib import contextmanager
from pathlib import Path

from supervision_bus import current, register, unregister
from supervision_store import TurnStore, digest
from supervision_watch import JobWatch

DEFAULTS = {"enabled": True, "max_reviews": 2, "review_interval_s": 240,
            "stall_s": 180, "tick_s": 5,
            "call_timeout_s": 360, "max_tools_per_call": 10, "max_tools_total": 40,
            "final_tool_reserve": 12, "max_repairs": 1,
            "max_input_tokens": 300000, "max_output_tokens": 16000,
            "final_input_reserve": 80000, "final_output_reserve": 4000,
            "budget_mode": "soft", "review_input_reserve": 60000, "review_output_reserve": 2000,
            "repair_context_chars": 32000, "preparation_stall_s": 10}


def open_supervisor(runner, message, history, cancel_check=None):
    from thread_context import get_current_task_id, get_current_agent_id
    from world_pulse import _load_config
    config = {**DEFAULTS, **_load_config().get("conscious_supervisor", {})}
    task = get_current_task_id()
    agent = get_current_agent_id() or getattr(runner.ai, "agent_id", None)
    # 내부 원샷 역할·신원 없는 호출은 사용자 턴 감독에 참여하지 않는다.
    reason = "disabled" if not config["enabled"] else "no_task" if not task else "no_agent" if not agent else "available"
    from episode_logger import record_trajectory_event
    record_trajectory_event("cognition.supervisor_selected", {"reason": reason, "enabled": reason == "available"})
    if reason != "available":
        return None
    return Supervisor(runner, message, history, agent, task, config, cancel_check)


def with_resume_card(result, card):
    """재개 카드를 결과 봉투의 칸으로 붙인다. 결과를 문자열로 감싸 넣으면 결과가 선언한 표시 한도(_display)가
    가려져, 전달 단계가 한도를 기본값으로 보고 본문을 파일 참조로 바꾼다(2026-12-24 ep7999: 압축 직후의
    이어 읽기 3.5만 자가 참조로 바뀌어 실행자가 같은 쪽을 두 번 더 청했다). 봉투가 아닌 결과만 감싼다."""
    try:
        data = json.loads(result) if isinstance(result, str) else result
    except ValueError:
        data = None
    if isinstance(data, dict):
        return json.dumps({**data, "context_resume": card, "already_executed": True}, ensure_ascii=False)
    return json.dumps({"result": result, "context_resume": card, "already_executed": True}, ensure_ascii=False)


class Supervisor:
    def __init__(self, runner, message, history, agent, task, config=None, cancel_check=None, directory=None):
        from thread_context import snapshot
        from runtime_utils import get_base_path
        self.runner, self.message, self.history = runner, message, list(history or [])
        self.owner, self.task = agent, task
        self.turn_id = uuid.uuid4().hex
        self.supervisor_id = f"{agent}:conscious:{self.turn_id}"
        self.config = {**DEFAULTS, **(config or {})}
        self.cancel_check = cancel_check
        self.project_path = getattr(runner.ai, "project_path", ".")
        self.context = snapshot()
        from episode_logger import EpisodeLogger
        self.episode_id = getattr(EpisodeLogger.current(), "episode_id", None)
        from member_runtime import is_member, private_path
        if is_member():
            directory = private_path("supervision/" + self.turn_id)
        from common.spill import spill_dir
        self.store = TurnStore(directory or (Path(spill_dir()) / "supervision" / self.turn_id))   # 스필 루트 시임(2026-10-04)
        try:
            import principal
            from conversation_sessions import current as current_conversation
            from research_context import current as current_research
            binding, research = current_conversation(), current_research()
            if binding:
                conversation = ['conversation', str(Path(binding.db_path).resolve()),
                                binding.owner, binding.session_id]
            elif research and research.get('thread_id'):
                conversation = ['research', research.get('project_uid'), research['thread_id']]
            else:
                # 대화 신원이 없으면 같은 실행 안에서만 잇는다. 에이전트 ID만으로
                # 다른 사용자 대화·독립 작업의 증거를 가져오지 않는다.
                conversation = ['task', task]
            self.store.join_lineage(agent, self.project_path, principal.cache_key(),
                                    conversation=conversation)
        except Exception:
            pass  # 원장에 못 올리면 앞 턴 결과를 이어 쓰지 못할 뿐이다 — 턴은 그대로 진행한다.
        from supervision_delivery import DeliveryQueue
        self.delivery = DeliveryQueue(self.store.directory / "delivery", (self.store.directory / "published") if is_member() else get_base_path() / "공유창고", self.log)
        self.history_ref = self.store.evidence(self.history)
        self.lock = threading.RLock()
        self.review_lock = threading.RLock()
        self.stopped = threading.Event()
        self.wake = threading.Event()
        self.started = self.last_progress = self.last_review = time.monotonic()
        self.active = {}
        self.recent = deque(maxlen=24)
        self.jobs = {}
        self._framing_channel = None
        self.framing = None
        self.enabled = False
        self.reviews = self.failures = self.repeats = self.tools_used = self.call_tools = 0
        self.last_signature = ""
        self.last_result = ""
        self.tool_observations = deque(maxlen=24)
        self.trigger = ""
        self.pending = None
        import steer_inbox
        self.input_run = steer_inbox.current_run(self.owner, self.task)
        self._language_advice = OrderedDict()
        self.phase = "plan"
        self.preparing = None
        self.request_intent = "task"
        self.call_deadline = 0
        self.finalizing = False
        self.repair_kept = False
        self.exec_revision = 0
        self.action_revision = 0
        self.advice_reservations = {}
        self.sent_advice = set()
        self.review_cursor = 0
        self.usage = {"input": 0, "output": 0}
        self.final_usage = {"input": 0, "output": 0}
        self.phase_usage = {}
        self.issues = {}
        from supervisor_review import FailureReview
        self.failure_review = FailureReview()
        self._review_conditions = None
        from recovery_projection import RecoveryProjection
        import principal
        self.recovery = RecoveryProjection(principal.current().key(), task,
            lambda row: self.log('recovery.changed', incident_ref=row['incident_ref'],
                                 revision=row['revision'], resolution=row['resolution'], signal=row['signal']))
        self.last_decision = None
        self.checkpoints = set()
        self.checkpoint = None
        from verification_cache import VerificationCache
        self.verifications = VerificationCache()
        self.call_stop = None
        self.call_metrics = None
        self.call_usage = {}
        self.state_cursor = 0
        self.job_states = {}
        self.executor_paused = True
        self.cli_executor = hasattr(getattr(runner.ai, "_provider", None), "disable_session_persistence")
        self.final_images = None
        self.content_artifacts = []
        self._native = {}
        self._delivered = deque(maxlen=8)  # 실행 경계에서 방금 전한 지시의 id — 그 지시로 선 호출을 알아본다
        self._bridge_pending = {}
        # 이 턴에서 사용자 승인을 요구받은 명령. 승인은 사용자의 다음 말로만 온다.
        self.approval_requests = []
        self._execute = getattr(runner.ai, "_custom_execute_tool", None)
        if self._execute is None:
            from system_tools import execute_tool
            self._execute = execute_tool
        self.catalog = {t["name"]: t for t in getattr(runner.ai, "tools", []) if isinstance(t, dict) and t.get("name")}
        register(self, [agent, getattr(runner.ai, "agent_id", None), self.supervisor_id])
        self.log("turn.opened", role="harness")
        ctx = contextvars.copy_context()  # 토큰 원장·에피소드 객체도 같은 턴에 합산한다.
        self.thread = threading.Thread(target=lambda: ctx.run(self._watch), name=f"conscious-watch-{self.turn_id[:8]}", daemon=True)
        self.thread.start()

    def log(self, kind, role=None, **fields):
        from supervision_bus import identity
        role = role or ("consciousness" if identity()[0] == self.supervisor_id else "execution")
        phase = ("repair" if self.finalizing else "execute") if role == "execution" else self.phase
        from model_call_context import fields as call_fields
        trace = {k: v for k, v in call_fields().items() if k in {"call_id", "parent_call_id"}}
        row = self.store.log(kind, **{"role": role, "phase": phase, "time": time.time(), "task_id": self.task, **trace, **fields})
        # 큰 도구 본문은 한 파일, 사건 척추에는 손잡이만 보낸다.
        try:
            from episode_logger import record_trajectory_event
            record_trajectory_event("supervision." + kind, {**row, "store": str(self.store.directory)})
        except Exception:
            pass
        return row

    def close(self):
        from deep_execution import save_chart
        if not getattr(self, "execution_chart", None):
            save_chart(self, "turn_closed")   # 문제공간차트의 마지막 판본을 남긴다(관측용 — 못 남겨도 닫는다)
        self.stopped.set()
        from advice_delivery import close
        close(self)
        self.wake.set()
        self._framing_channel.closed = True
        unregister(self)
        self.log("turn.closed", role="harness", reviews=self.reviews, tools=self.tools_used)
        held = list(getattr(self, "_held_commands", ()))
        if held:
            # 제한 시간이 지나도 명령을 죽이지 않으므로, 실행자가 두고 간 턴 수명의 명령은 턴과 함께 끝낸다.
            # 대화에 묶인 세션은 워커가 턴 상태를 보고 스스로 끝내지만, 묶이지 않은 실행에서는 이 길뿐이다.
            # 접수증의 공통 취소를 쓴다(이미 끝난 것은 아무 일도 하지 않는다). 턴 종료를 붙잡지 않게 따로 돈다.
            def end():
                import task_receipts
                for ref in held:
                    try:
                        task_receipts.cancel(ref)
                    except Exception:
                        continue
            threading.Thread(target=end, name=f"held-commands-{self.turn_id[:8]}", daemon=True).start()
        # 모델/원격 도구를 기다리느라 사용자 턴 종료를 붙잡지 않는다. 늦은 판정은 폐기된다.

    def cancelled(self):
        return self.stopped.is_set() or bool(self.cancel_check and self.cancel_check())

    @contextmanager
    def preparation(self, name):
        """모델 이전 회상의 실제 대기 대상을 기록한다. 감시가 새 AI를 부르지 않는다."""
        if self.cancelled():
            raise RuntimeError("회상 시작 전에 작업이 취소되었습니다")
        started, previous = time.monotonic(), self.phase
        self.phase = "recall"
        self.preparing = {"stage": name, "started": started, "reported": False}
        self.log("recall.started", role="harness", stage=name)
        try:
            yield
        finally:
            self.log("recall.finished", role="harness", stage=name,
                     elapsed_ms=round((time.monotonic() - started) * 1000))
            self.preparing = None
            self.phase = previous

    @contextmanager
    def evaluation_stage(self, stage):
        """모델 호출 앞의 로컬 준비도 시작·종료·실패와 비용을 남긴다."""
        started, completed = time.monotonic(), False
        self.log("evaluation.stage_started", role="harness", stage=stage)
        try:
            yield
            completed = True
        finally:
            self.log("evaluation.stage_finished", role="harness", stage=stage,
                     elapsed_s=round(time.monotonic() - started, 6), completed=completed)

    def call_cancelled(self):
        from providers.base import turn_limit_reason
        task_limit = turn_limit_reason()
        if self.phase == "reflect" and getattr(self, "deep_budget", None) and self.deep_budget.paired:
            causes = self.deep_budget.stop_causes(self)
            if causes:
                self.call_stop = dict(kind=causes[0], reason="심층 판단 중단 · " + ", ".join(causes), causes=causes)
            return self.call_stop is not None
        if task_limit:
            self.call_stop = task_limit
        elif self.cancelled():
            self.call_stop = {"kind": "cancelled", "reason": "사용자가 취소했거나 감독 턴이 종료되었습니다"}
        elif self.phase == "reflect" and getattr(self, "deep_budget", None) and not self.model_admitted("reflect"):
            causes = self.deep_budget.stop_causes(self)
            self.call_stop = {"kind": "budget", "reason": "심층 판단 중단 · " + (", ".join(causes) or "잔여 예산 없음")}
        elif time.monotonic() >= self.call_deadline:
            self.call_stop = {"kind": "deadline", "reason": "의식 호출 시간 한도를 초과했습니다"}
        elif self.config["budget_mode"] == "hard" and not self.model_budget_available():
            self.call_stop = {"kind": "budget", "reason": "의식 호출 토큰 예산을 소진했습니다"}
        return self.call_stop is not None

    def model_budget_remaining(self):
        remaining = {}
        for key in ("input", "output"):
            in_flight = getattr(self.call_metrics, f"total_{key}_tokens", 0) if self.call_metrics else 0
            in_flight = max(in_flight, self.call_usage.get(key, 0))
            reserve = min(self.config[f"final_{key}_reserve"], self.config[f"max_{key}_tokens"])
            # 한 CLI 라운드의 입력은 한꺼번에 청구된다. 계획의 마지막 라운드가
            # 한도를 넘었어도 따로 확보한 최종 검수 몫까지 먹지 않는다.
            # 실제 초과량은 usage에 그대로 남긴다(예산 숫자로 비용을 깎지 않음).
            if self.finalizing:
                planning_spent = self.usage[key] - self.final_usage[key]
                limit = max(reserve, self.config[f"max_{key}_tokens"] - planning_spent)
                spent = self.final_usage[key]
            else:
                limit, spent = self.config[f"max_{key}_tokens"] - reserve, self.usage[key] - self.final_usage[key]
            remaining[key] = max(0, limit - spent - in_flight)
        return remaining

    def model_budget_available(self):
        return all(value > 0 for value in self.model_budget_remaining().values())

    def model_admitted(self, phase):
        """입장 심사와 진행 중 취소를 분리한다. 기본 배분은 소프트 한도다."""
        if phase == "reflect" and getattr(self, "deep_budget", None):
            conditions = (getattr(self, "_deep", None) or {}).get("conditions")
            if not conditions or not self.deep_budget.allowed(self) or not self.conditions_valid(conditions):
                return False
        if self.config["budget_mode"] == "hard":
            return self.model_budget_available()
        if phase in {"final", "receipt", "plan_completion", "reflect"}:
            # 필수 종결 호출은 탐색의 soft 배분으로 막지 않는다. 최종 검수는
            # 결함 보완은 max_repairs, 근거 회수는 새 구간·작업 예산으로 제한한다.
            # reflect는 위에서 독립 배정량을 검사한다.
            return True
        bucket = "review" if phase == "review" else "plan"
        spent = self.phase_usage.get(bucket, {})
        for key in ("input", "output"):
            middle = self.config[f"review_{key}_reserve"]
            limit = middle if bucket == "review" else max(1, self.config[f"max_{key}_tokens"]
                    - self.config[f"final_{key}_reserve"] - middle)
            in_flight = max(getattr(self.call_metrics, f"total_{key}_tokens", 0), self.call_usage.get(key, 0))
            if spent.get(key, 0) + in_flight >= limit:
                return False
        return True

    def review_conditions(self, reason):
        failure = self.failure_review.current if reason == 'repeated_failure' else {}
        sig = failure.get('signature', self.last_signature)
        return {"user_sequence": self.input_run.sequence if self.input_run else 0,
                "trigger": reason, "failure_id": failure.get('key'),
                "read_retry": failure.get('read_retry'), "structured": failure.get('structured'),
                "call_signature": sig,
                "goal": digest(json.dumps(self.framing, sort_keys=True, ensure_ascii=False)),
                "issues": {k: dict(v) for k, v in self.issues.items() if v["open"] and k == sig},
                "incidents": {r['incident_ref']: r['revision'] for r in self.recovery.view()
                              if r['origin']['call_id'] == failure.get('key', getattr(self, '_last_recovery_call', ''))},
                "active": list(self.active) if reason == "tool_stalled" else [],
                "jobs": {k: self.job_signature(v) for k, v in self.job_states.items()
                         if reason in {"job_failed", "job_stalled"}}}

    @staticmethod
    def job_signature(state):
        return [state.get(k) for k in ("phase", "units", "job_status", "cleanup")]

    def conditions_valid(self, conditions):
        if "authority" in conditions:
            from deep_review import valid
            if not valid(self, conditions):
                return False
        if "question_revision" in conditions and conditions["question_revision"] != len(
                (self.context.get("research") or {}).get("checkpoint_decisions", [])):
            return False
        if "chart_revision" in conditions:
            chart = self._framing_channel.chart
            with chart.lock:
                branch = conditions.get("chart_branch")
                if branch is None:
                    revision = chart.steps
                else:
                    current = chart.review_steps.get(branch)
                    if not current:
                        return False
                    revision = current[1]["n"]
                if conditions["chart_revision"] != revision:
                    return False
        if self.input_run and conditions.get("user_sequence", 0) != self.input_run.sequence:
            return False
        if conditions["goal"] != digest(json.dumps(self.framing, sort_keys=True, ensure_ascii=False)):
            return False
        if conditions.get('failure_id') in self.failure_review.recovered:
            return False
        if (conditions.get('trigger') == 'repeated_failure' and not conditions.get('failure_id')
                and conditions.get('call_signature')
                and next((error for sig, _, error in reversed(self.tool_observations)
                          if sig == conditions['call_signature']), True) is False):
            return False  # The same call has returned; do not replay its old retry instruction.
        if (conditions.get("trigger") == "repeated_failure" and self.failures < 2
                and not conditions.get("failure_id") and conditions["issues"]
                and all(v.get("pre_execution") for v in conditions["issues"].values())):
            return False
        incident_rows = {r['incident_ref']: r for r in self.recovery.view()}
        trigger_rows = [incident_rows[k] for k in conditions.get('incidents', {}) if k in incident_rows]
        if (conditions.get('trigger') == 'repeated_failure' and self.failures < 2
                and not any(r.get('repair_key') for r in trigger_rows)
                and not conditions.get('structured')
                and self.last_signature.startswith('execute_ibl')
                and trigger_rows and all(r.get('pre_execution') for r in trigger_rows)):
            return False  # Retire this trigger's advice, not the unresolved operation facts.
        if any(self.issues.get(k) != v for k, v in conditions["issues"].items()):
            return False
        current_incidents = {r['incident_ref']: r['revision'] for r in self.recovery.view()}
        if any(current_incidents.get(k) != v for k, v in conditions.get('incidents', {}).items()):
            return False
        if conditions["active"] and not any(k in self.active for k in conditions["active"]):
            return False
        for key, signature in conditions["jobs"].items():
            state = self.job_states.get(key, {})
            if self.job_signature(state) != signature:
                return False
        return True

    def plan(self, prompt, system_prompt, revision=None, *, completion=False):
        from supervisor_runtime import invoke, PLANNING_TOOL_PROMPT
        with self.review_lock:
            if revision:
                self.reviews += 1
            self.enabled = True
            if completion:
                return invoke(self, prompt, planning_prompt=system_prompt,
                              phase="plan_completion")
            return invoke(self, prompt, planning_prompt=system_prompt + "\n\n" + PLANNING_TOOL_PROMPT,
                          phase="reframe" if revision else "plan")

    @property
    def framing(self):
        return self._framing_channel.current

    @framing.setter
    def framing(self, value):
        from reframe import TurnChannel
        from consciousness_agent import project_framing
        if self._framing_channel is None:
            self._framing_channel = TurnChannel(self.owner, self.runner, self.message,
                self.history, "", value, self.owner)
            self._framing_channel.task_id = self.task
            self._framing_channel.context = self.context
            self._framing_channel.lock = self.lock
            self._framing_channel.revision_lock = self.review_lock
            self._framing_channel.on_change = self._framing_changed
        previous = self._framing_channel.current
        self._framing_channel.current = project_framing(value) or {}
        if any(previous.get(k) != self.framing.get(k) for k in
               ("task_framing", "criteria", "achievement_criteria")):
            self._final_criteria_contract = None

    def _framing_changed(self, framing):
        from supervisor_handoff import criteria_contract
        self._final_criteria_contract = criteria_contract(self.message, framing)
        self._capture_goal_documents(framing)
        self.last_decision = None
        self.enabled = bool(framing)
        changed = self._revise_request_intent(framing)
        self._framing_channel.request_intent = self.request_intent
        return changed

    def configure(self, framing, channel=None):
        from consciousness_agent import project_framing
        framing = project_framing(framing)
        if channel is not None:
            self._framing_channel = channel
            channel.lock = self.lock
            channel.revision_lock = self.review_lock
            channel.on_change = self._framing_changed
        self.framing = framing
        from execution_turn import current as current_execution
        from execution_chart import attach as attach_chart
        binding = current_execution()
        if binding and binding.task == self.task and self.owner in binding.aliases:
            attach_chart(binding, self._framing_channel, self)
        self._framing_channel.request_intent = self.request_intent
        self._framing_channel.cancel_check = self.cancelled
        self._final_criteria_contract = None
        # 작업 규정은 실행 맥락이다. 기준의 존재만으로 독립 검토를 켜지 않는다.
        self.enabled = bool(framing)
        self.phase = "execute"
        self.executor_paused = False
        self.context = __import__("thread_context").snapshot()
        self.log("framing", role="consciousness" if self.enabled else "harness",
                 evaluation_enabled=self.evaluation_enabled,
                 framing_source=(framing or {}).get("_framing_source", "unobserved"),
                 evidence=self.store.evidence(framing or {}))
        self._capture_goal_documents(framing)
        from deep_execution import prepare as deep_prepare
        deep_prepare(self)  # 계획과 심층 예산은 작업 단위로 이어진다.

    def _capture_goal_documents(self, framing):
        """사용자가 가리킨 문서를 규정이 선 지금 떠 둔다 — 실행이 손대기 전의 판본이 평가의 목표가 된다."""
        if not (framing or {}).get("goal_documents"):
            return
        from final_evaluator import capture_goal_documents
        before = len(getattr(self, "_goal_documents", None) or {})
        kept = capture_goal_documents(self, framing)
        if len(kept) > before:
            self.log("goal.documents", role="harness", documents=[
                {k: v for k, v in row.items() if k in ("path", "chars", "hash", "error")}
                for row in kept.values()])

    @property
    def evaluation_enabled(self):
        requested = (self.framing or {}).get("independent_review") is True
        return self.enabled and requested and bool(self.message.strip())

    def reframe(self, payload):
        from reframe import _revise, render_for_executor
        if (payload or {}).get("kind") == "checkpoint":
            from deep_execution import checkpoint  # 심층실행: 실행자가 알게 된 것을 적어 돌아왔다
            return checkpoint(self, payload)
        try:
            if not payload.get("broken_assumption") or not payload.get("evidence"):
                raise ValueError("broken_assumption과 evidence가 필요합니다")
            # 모델 직렬화만 호출 동안 유지한다. 상태 잠금은 재진입 도구에도 필요하다.
            with self.review_lock:
                with self.lock:
                    if self.cancelled() or (self.finalizing and self.phase != "repair"):
                        return render_for_executor({"revised": False, "reason": "실행이 종료 중입니다"})
                    paused, phase = self.executor_paused, self.phase
                    self.executor_paused = True
                    self._reframing = True
                try:
                    env = _revise(self._framing_channel, "executor", payload["broken_assumption"],
                                  payload["evidence"], payload.get("progress", ""), payload.get("kind", "other"))
                finally:
                    with self.lock:
                        self.executor_paused, self.phase = paused, phase
                        self._reframing = False
            self.log("premise.challenged", role="execution", input=self.store.evidence(payload), result=self.store.evidence(env))
            # 심층실행 안내는 이 턴에 이미 정한 단계로 쓴다(재규정이 규정 출처를 바꿔도 단계는 그대로다).
            return render_for_executor(env, deep_plan=getattr(self, "_deep_plan", None))
        except Exception as exc:
            return json.dumps({"revised": False, "reason": str(exc)}, ensure_ascii=False)

    def _revise_request_intent(self, framing):
        """의식의 명시적 정정을 실행 의도·관측에 반영한다. 도구 권한은 바꾸지 않는다."""
        reason = framing.get("request_intent_reason")
        if (self.request_intent != "context_update" or framing.get("request_intent") != "task"
                or not isinstance(reason, str) or not reason.strip()
                or framing.get("_salvaged") or framing.get("needs_clarification")):
            return
        self.request_intent = "task"
        self.log("scope.revised", role="consciousness", previous="context_update",
                 request_intent="task", reason=reason.strip())
        return True

    def state(self, *, delta=False, offset=None, mark=True, review=False):
        now = time.monotonic()
        from providers.base import read_turn_tokens, read_turn_cache_read_tokens
        with self.lock:
            cursor = self.state_cursor if offset is None else offset
            events = [e for e in self.recent if e["seq"] > (cursor if delta else self.review_cursor)]
            state = {"original_goal": self.message, "framing": self.framing,
                    "conversation_evidence": {k: self.history_ref[k] for k in ("id", "chars")},
                    "phase": self.phase, "executor_paused": self.executor_paused, "checkpoint": self.checkpoint, "elapsed_s": round(now - self.started),
                    "preparation": ({"stage": self.preparing["stage"],
                                     "elapsed_s": round(now - self.preparing["started"])}
                                    if self.preparing else None),
                    "active": [{**{k: x for k, x in v.items() if not k.startswith("_")},
                                "elapsed_s": round(now - v["started"])} for v in self.active.values()],
                    "events": events,
                    "earlier_events": "evidence id=events, offset=사건 seq로 이전 원문을 읽을 수 있습니다",
                    "jobs": list(self.job_states.values()),
                    "tools": [name for name in self.catalog if name not in {"reframe", "supervision"}],
                    "response": self.store.manifest() if self.store.version else None,
                    "pending_delivery": self.delivery.manifest(),
                    "tools_remaining": self.config["max_tools_total"] - self.tools_used, "usage": dict(self.usage),
                    "cursor": self.store.sequence,
                    "execution_cost": dict(self.store.cost),
                    "turn_tokens": read_turn_tokens(), "turn_cache_read_tokens": read_turn_cache_read_tokens(),
                    "budget_remaining": self.model_budget_remaining(),
                    "budget_policy": self.config["budget_mode"], "phase_usage": self.phase_usage,
                    "open_issues": dict([(k, v) for k, v in self.issues.items() if v["open"]][-12:]),
                    "open_issue_count": sum(v["open"] for v in self.issues.values()),
                    "previous_review": self.last_decision,
                    "criteria_contract": __import__("supervisor_handoff").criteria_contract(self.message, self.framing),
                    "reusable_checks": self.verifications.valid(digest(json.dumps(self.framing, sort_keys=True, ensure_ascii=False))),
                    "visual_review": getattr(self, "visual_review", {}),
                    "content_artifacts": self.content_artifacts}
            if mark:
                self.state_cursor = state["cursor"]
            if delta:
                for key in ("original_goal", "framing", "conversation_evidence", "tools"):
                    state.pop(key, None)  # 같은 모델 호출의 최초 snapshot에 이미 제공했다.
                state.update(since=cursor, changed=bool(events),
                             hint="최초 snapshot 이후 변경분. 과거 원문은 evidence id=events로 읽으세요")
            from execution_situation import current as current_situation
            situation = current_situation(self.owner, self.task)
            if situation:
                state['execution_situation'] = situation.snapshot()
            incidents = self.recovery.view()
            state['recovery_incidents'] = incidents if review else incidents[-24:]
            state['recovery_incident_count'] = len(incidents)
            if review:
                from supervisor_review_input import focus_state
                failures = self.failure_review.events if review == 'repeated_failure' else ()
                return focus_state(self.store, state, failures)
            return state

    def progress(self, detail):
        if __import__("supervision_bus").identity()[0] == self.supervisor_id:
            return
        with self.lock:
            signature = digest(str(detail))
            if signature != getattr(self, "progress_signature", None):
                self.progress_signature = signature
                self.last_progress = time.monotonic()
                self._reset_tool_cycle()
                self.exec_revision += 1
                self.recent.append(self.log("progress", role="execution", detail=str(detail)[:800]))

    def _start(self, name, payload):
        key = uuid.uuid4().hex
        with self.lock:
            self.action_revision += 1
            self.active[key] = {"name": name, "started": time.monotonic(), "input": self.store.evidence(payload), "_payload": payload}
            event = self.log("tool.started", id=key, name=name, input=self.active[key]["input"])
            self.active[key]['_event'] = event
            self.recent.append(event)
        from execution_situation import current as current_situation, active_call_id
        situation = current_situation()
        if situation and not active_call_id():
            situation.tool_started(key, name, payload)
        return key

    def _retire_repeat_issues(self):
        for sig, issue in list(self.issues.items()):
            if issue["open"] and issue.get("kind") == "repeat":
                self.issues[sig] = {"open": False, "generation": issue["generation"] + 1}

    def _reset_tool_cycle(self):
        self.repeats = 0
        self.tool_observations.clear()
        self._retire_repeat_issues()
        if self.trigger == "unchanged_repeat":
            self.trigger = ""

    def _finish(self, key, result, error=False, unknown=False, images=None):
        command = _approval_command(result)
        if command is not None:
            with self.lock:
                self.approval_requests.append({"call": key, "command": command})
            self.log("approval.requested", role="harness", id=key, command=command)
        from execution_situation import current as current_situation, active_call_id
        situation = current_situation()
        recovery_key = active_call_id() or key
        recovery_result, recovery_ref = result, self.store.evidence(result)
        if situation and not unknown:
            recovery_result, recovery_ref = situation.result_source(recovery_key, result, recovery_ref)
        if situation and not active_call_id():
            situation.tool_finished(key, result, unknown=unknown, error=error)
        with self.lock:
            self.action_revision += 1
            original_call = dict(self.active.get(key, {}))
        from recovery_observation import observe as observe_recovery
        observe_recovery(self.recovery, recovery_key, original_call.get('name', ''),
                         original_call.get('_payload'), recovery_result, recovery_ref,
                         error=error, unknown=unknown)
        with self.lock:
            call = self.active.pop(key, {})
            ref = self.store.evidence(result)
            from cognitive_eval import CognitiveEvalMixin
            visual_call = {'name': call.get('name'), 'input': call.get('_payload') or {},
                           'result': [result, images] if images else result, 'is_error': error}
            if str(call.get('name', '')).endswith('execute_ibl'):
                from final_evaluator import runtime_calls
                visual_call['runtime_calls'] = runtime_calls(self.store, result) or []
            CognitiveEvalMixin()._collect_visual_artifacts('', [visual_call], evidence_store=self.store)
            from supervisor_review import missing_read_observation
            observation = error and missing_read_observation(call.get("name", ""),
                                                             call.get("_payload") or {}, result)
            observed = result
            result_signature = ref["id"]
            if str(call.get("name", "")).endswith("execute_ibl"):
                from model_result_view import repeat_observation
                try:
                    observed = repeat_observation(result)
                    result_signature = digest(json.dumps(observed, sort_keys=True, ensure_ascii=False, default=str))
                except (ValueError, TypeError, KeyError, OSError) as exc:
                    self.log("observation.unavailable", role="harness", evidence=ref, error=str(exc))
            job_observation = _job_observation(observed)
            try:
                detail = json.loads(result) if isinstance(result, str) else result
                detail = detail if isinstance(detail, dict) else {}
                evidence_summary = detail.get('evidence_summary') or {}
            except (TypeError, ValueError):
                detail, evidence_summary = {}, {}
            held = detail.get("task_ref") if detail.get("timed_out") else None
            if (isinstance(held, dict) and held.get("kind") == "process" and held.get("task_id")
                    and (call.get("_payload") or {}).get("lifetime", "task") == "task"):
                # 몸이 쥔 명령이 아직 돌고 있다 — 턴 수명이면 턴이 끝날 때 함께 끝낼 것으로 적어 둔다.
                self.__dict__.setdefault("_held_commands", []).append(dict(held))
            self.recent.append(self.log("tool.finished", id=key, name=call.get("name"), evidence=ref,
                                        visual_evidence=visual_call.get('visual_evidence', []),
                                        is_error=error, observation="missing_read" if observation else "",
                                        internal_tool_failures=evidence_summary.get('tool_failures', 0),
                                        operation_outcomes=evidence_summary.get('operation_outcomes',
                                                                                detail.get('operation_outcomes', [])),
                                        source_failures=evidence_summary.get('source_failures', 0),
                                        check_rejected=detail.get('ok') is False and (
                                            detail.get('mode') == 'check' or
                                            (detail.get('executed') is False and detail.get('status') == 'invalid')),
                                        elapsed_s=round(time.monotonic() - call.get("started", time.monotonic()), 3)))
            payload = call.get("_payload") or {}
            if (not error and str(call.get("name", "")).endswith("execute_ibl") and not payload.get("code")
                    and (payload.get("read_result") is not None or payload.get("describe") is not None)):
                return  # Evidence paging neither repairs an execution failure nor repeats execution.
            self._last_recovery_call = recovery_key
            sig = call.get("name", "") + call.get("input", {}).get("id", "")
            self.tool_observations.append((sig, result_signature, bool(error)))
            self.repeats, period = _repeated_tool_cycle(self.tool_observations)
            self.last_signature, self.last_result = sig, result_signature
            if self.repeats < 3:
                # 다른 호출의 새 관측도 이전 순환을 끊는다. 검토 중이던 지시는
                # 해당 이슈의 세대가 달라져 전달 경계에서 폐기된다.
                self._retire_repeat_issues()
            if not observation:
                self.failures = self.failures + 1 if error else 0
            from supervisor_review import ibl_shape_repair_key, ibl_error_render_repair_key
            repair_key = (ibl_shape_repair_key(call.get("name", ""), payload)
                          or ibl_error_render_repair_key(call.get("name", ""), payload))
            if not observation:
                self.failure_review.observe(self, call, recovery_key, detail, error, repair_key, time.monotonic())
            if self.repeats >= 3:
                prior = self.issues.get(sig, {})
                self.issues[sig] = {"open": True, "generation": prior.get("generation", 0),
                                    "kind": "repeat",
                                    "pre_execution": (str(call.get("name", "")).endswith("execute_ibl")
                                                      and detail.get("executed") is False),
                                    "repair_key": repair_key}
            elif sig in self.issues and self.issues[sig]["open"]:
                self.issues[sig] = {"open": False, "generation": self.issues[sig]["generation"] + 1}
            if self.repeats == 1 and not error and not job_observation:
                self.last_progress = time.monotonic()
                self.exec_revision += 1  # 시작 예고·실패·같은 status 반복은 진척이 아니다.
            if self.failures >= 2 or self.repeats >= 3:
                if self.repeats >= 3 and self.failures < 2 and self.trigger != "unchanged_repeat":
                    self.log("tool.repeat_detected", role="harness", period=period,
                             repetitions=self.repeats, observations=list(self.tool_observations)[-period:])
                self.trigger = "repeated_failure" if self.failures >= 2 else "unchanged_repeat"
            elif (self.trigger == 'unchanged_repeat' or
                  (self.trigger == 'repeated_failure' and not self.failure_review.current.get('structured'))):
                self.log("review.trigger_retired", role="harness", trigger=self.trigger,
                         reason="execution_no_longer_repeating")
                self.trigger = ""
            self._discover_jobs(result)

    def run_tool(self, name, payload, execute):
        from supervision_bus import identity
        if identity()[0] == self.supervisor_id:
            return json.dumps({"success": False, "not_executed": True,
                               "error": "의식의 직접 도구는 supervision execute 작업대를 통해 호출하세요"}, ensure_ascii=False)
        from deep_execution import hold as deep_hold
        deep_hold(self, name)  # 심층실행: 하네스가 대신 되돌아보는 동안만 잠깐 기다린다
        from supervisor_review import accompanying_review
        # Inspect the instruction and register the call at one boundary.
        with self.lock:
            accompanying = self.pending if (not self.cancelled() and
                                             accompanying_review(self, name, payload)) else None
            if not accompanying:
                notice = self.boundary(include_advice=False)
                if notice:
                    return json.dumps({"success": False, "not_executed": True,
                                       "supervisor_instruction": notice}, ensure_ascii=False)
            if name != "reframe" and getattr(self, "_reframing", False):
                return json.dumps({"success": False, "not_executed": True,
                                   "error": "재규정 결과를 받은 뒤 작업을 이어가세요"}, ensure_ascii=False)
            key = None if name == "reframe" else self._start(name, payload)
        if key is None:
            return execute()
        try:
            from execution_situation import call_context, active_call_id
            with call_context(active_call_id() or key):
                result = execute()
        except BaseException as exc:
            self._finish(key, {"error": str(exc)}, True, unknown=True)
            raise
        self._finish(key, result, _failed(result))
        notice = None
        if accompanying:
            with self.lock:
                notice = self._take_pending() if self.pending is accompanying else None
        checkpoint = _find_checkpoint(result) if not notice else None
        if checkpoint and not self.finalizing:
            signature = digest(json.dumps(checkpoint, sort_keys=True, ensure_ascii=False))
            if signature not in self.checkpoints:
                self.checkpoints.add(signature)
                self.checkpoint = checkpoint
                self.log("milestone.reached", role="harness", evidence=self.store.evidence(checkpoint))
                self.review("milestone", paused=True)
                notice = self.boundary(include_advice=False)
                if notice:
                    return json.dumps({"result": result, "supervisor_instruction": notice,
                                       "already_executed": True}, ensure_ascii=False)
        # API·MCP에서는 조언만으로 작업을 세우지 않고 결과 원장 기록 뒤 실행자에게만 붙인다.
        with self.lock:
            if getattr(getattr(self.input_run, 'route', None), 'path', None) != 'api':
                notice = notice or self._take_language_advice()
        if notice:
            try:
                data = json.loads(result) if isinstance(result, str) else result
            except ValueError:
                data = result
            envelope = dict(data) if isinstance(data, dict) else {"result": result}
            envelope.update(supervisor_instruction=notice, already_executed=True)
            return json.dumps(envelope, ensure_ascii=False)
        card = self._take_resume_card()
        return with_resume_card(result, card) if card else result

    def note_compaction(self):
        """실행자 CLI 가 턴 안에서 문맥을 압축했다 — 다음 도구 결과에 재개 카드를 한 번 붙인다."""
        with self.lock:
            self._resume_card_due = True
        self.log("context.compacted", role="harness")

    def _take_resume_card(self):
        """압축 직후 한 번: 이 턴에서 이미 실행한 호출의 손잡이. 본문은 싣지 않는다."""
        with self.lock:
            due, self._resume_card_due = getattr(self, "_resume_card_due", False), False
        if not due:
            return None
        try:
            calls = self.store.tool_index(limit=12)
        except Exception:
            calls = []
        return {
            "note": ("문맥이 방금 압축됐습니다. 아래는 이 턴에서 이미 실행한 최근 호출입니다. 같은 일을 다시 하거나 "
                     "자기가 쓴 파일·프로그램을 다시 읽기 전에 이 목록으로 확인하세요."),
            "calls": [{"seq": row.get("seq"), "name": str(row.get("name", "")).rsplit("__", 1)[-1],
                       "input": (row.get("input") or {}).get("excerpt", "")[:200],
                       "input_id": (row.get("input") or {}).get("id"),
                       "result_id": (row.get("result") or {}).get("id"),
                       **({"is_error": True} if row.get("is_error") else {})} for row in calls],
            "recover": ('전체 목록은 execute_ibl(code="", read_result={"calls": true}). 그때의 프로그램 원문은 '
                        'read_result={"id": input_id, "path": ["code"]}, 결과는 read_result={"id": result_id} 로 읽고 '
                        'inputs 에 {"$ref": result_id} 로 이어 씁니다.'),
        }

    def observe_native(self, event):
        name = event.get("name") or event.get("tool") or ""
        bridge_name = name.removeprefix("mcp__indiebizos__")
        if bridge_name in {"execute_ibl", "supervision"} or bridge_name in self.catalog or name == "mcp__indiebizos__run_command":
            # 서버가 기록한 업무 실패는 중복 집계하지 않는다. 클라이언트의 승인·전송
            # 실패는 서버에 도달하지 않을 수 있어 CLI 경계의 증거로 따로 남긴다.
            native_id = event.get("id") or name
            if event.get("type") == "tool_start":
                self._bridge_pending[native_id] = event.get("input", {})
            elif event.get("type") == "tool_result":
                payload = self._bridge_pending.pop(native_id, {})
                if event.get("transport_error"):
                    key = self._start(name, payload)
                    self.log("tool.transport_error", id=key, name=name, role="execution")
                    self._finish(key, event.get("result", ""), True, unknown=True)
            return
        if event.get("type") == "tool_start":
            self._native[event.get("id") or name] = self._start(name, event.get("input", {}))
        elif event.get("type") == "tool_result":
            key = self._native.pop(event.get("id") or name, None)
            if key:
                result = event.get("result", event.get("content", ""))
                notice_id = event.get("is_error") and self._delivered_in(result)
                if notice_id:
                    self._held(key, result, notice_id)
                    return
                self._finish(key, result, event.get("is_error", False),
                             unknown=bool(event.get('transport_error')), images=event.get('images'))

    def _delivered_in(self, result):
        """이 결과가 하네스가 전한 지시를 싣고 있으면 그 지시의 id. 실행 전 훅은 지시를 그대로 내보낸다."""
        text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
        with self.lock:
            return next((ident for ident in self._delivered if ident in text), None)

    def _held(self, key, result, notice_id):
        """CLI 네이티브 도구가 실행 전 훅에서 하네스의 지시를 받고 섰다. 실행이 아니므로 실패가 아니다.

        API·MCP 통로(run_tool)는 같은 경우 호출을 시작으로도 기록하지 않는다. CLI 는 훅이 돌기 전에
        시작부터 알려 오므로 여기서 닫는다. 연속 실패 수·반복 관측·복구 원장·실패 집계에 넣지 않는다.
        (2026-11-17, 에피소드 6176: 심층실행이 돌아오라고 청하며 세운 Bash 호출이 실패 4건 중 1건으로
        세어졌고, 되돌아보던 의식이 "훅이 Bash를 막았다, Read로 읽으라"고 도구 문제로 읽었다.)
        """
        from execution_situation import current as current_situation, active_call_id
        situation = current_situation()
        if situation and not active_call_id():
            situation.tool_held(key, result)
        with self.lock:
            call = self.active.pop(key, {})
            self.recent.append(self.log("tool.held", role="harness", id=key, name=call.get("name"),
                                        notice_id=notice_id, evidence=self.store.evidence(result)))

    def _take_language_advice(self, *, attached=False):
        """호출자는 lock을 보유한다. 목표나 검토 사유가 사라지면 조언도 폐기한다."""
        from advice_delivery import direct
        return direct(self, attached)

    def boundary(self, *, include_advice=True):
        if self.cancelled():
            return "이 실행은 종료 또는 중단됐습니다. 새 작업을 시작하지 마세요."
        if self.finalizing and self.phase == "repair":
            return None  # 최종 검수 잠금을 가진 하네스가 실행자에게 명시적으로 인계했다.
        # 관찰 호출은 watcher가 맡는다. 훅/API 스레드는 확정된 개입만 다음 행동 전에 전달한다.
        with self.lock:
            notice = self._take_pending()
            # 네이티브 도구의 실행 전 훅은 이 경계에서만 감독 메시지를 받는다.
            return notice or (self._take_language_advice() if include_advice else None)

    def _take_pending(self):
        notice, self.pending = self.pending, None
        if notice and notice.get("framing_update"):
            # 이미 내려진 판단만 실행 경계에서 채택한다. 늦은 판단은 새 실행을 열지 않는다.
            if (self.finalizing or self.cancelled() or not self.conditions_valid(notice["conditions"])
                    or notice["revision"] != self.exec_revision):
                self.log("decision.stale", role="harness", notice_id=notice["id"],
                         reason="framing_or_observations_changed")
                return None
            from reframe import accept_revision, render_for_executor
            from research_planning import apply_revision_plan
            try:
                from supervisor_interventions import refresh_notice
                correction = (refresh_notice(self, notice) if any(
                    row.get("instruction") for row in notice["findings"]) else None)
                env = accept_revision(self._framing_channel, notice["framing_update"], {
                    "trigger": "review", "broken_assumption": notice["reason"],
                    "evidence": json.dumps(notice.get("evidence_ids", [])),
                }, prepare=lambda framing: apply_revision_plan(
                    framing, notice["framing_update"], notice.get("research_topic"),
                    self.project_path, self.cancelled))
                notice["instruction"] = render_for_executor(env, deep_plan=getattr(self, "_deep_plan", None))
                if correction:
                    notice["instruction"] += "\n" + correction["instruction"]
            except (ValueError, OSError, RuntimeError) as exc:
                self.log("framing.rejected", role="harness", reason=str(exc))
                notice["instruction"] = ("의식의 새 요청을 적용하지 못했다: " + str(exc)
                    + ". 기존 요청과 유효 결과는 유지된다. 적용되지 않은 변경을 완료했다고 보고하지 마라.")
        elif notice:
            from supervisor_interventions import refresh_notice
            notice = refresh_notice(self, notice)
        if notice:
            advice = self._take_language_advice(attached=True)
            if advice:
                notice["instruction"] += "\n" + advice["instruction"]
            self.log("instruction.delivered", role="harness", instruction=notice)
            if notice.get("id"):
                self._delivered.append(str(notice["id"]))
        return notice

    def _discover_jobs(self, value):
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                return
        if isinstance(value, list):
            for item in value:
                self._discover_jobs(item)
        elif isinstance(value, dict):
            for key, item in value.items():
                if key in {"log", "log_path", "log_file"} and isinstance(item, str):
                    # 도구 결과가 가리킨 로컬 script_runs 로그만 감시. 임의 파일을 스캔하지 않는다.
                    from runtime_utils import get_base_path
                    path = Path(item).resolve()
                    if path.is_relative_to((get_base_path() / "data" / "script_runs").resolve()):
                        if type(value.get("exit_code")) is int:
                            # 동기 실행의 완료 영수증은 진행 중 작업이 아니다.
                            # stdout의 날짜·generate 같은 업무 본문을 진척으로 읽지 않는다.
                            self.jobs.pop(str(path), None)
                            self.job_states.pop(str(path), None)
                        else:
                            self.jobs.setdefault(str(path), JobWatch(path))
                elif isinstance(item, (dict, list)):
                    self._discover_jobs(item)

    def _watch(self):
        from thread_context import restore
        restore(self.context)
        from execution_signals import Subscription
        sub = Subscription(self.input_run.signal, self.wake.set) if self.input_run else None
        try:
            if sub:
                self.wake.set()
            while not self.stopped.is_set():
                self.wake.wait(self.config["tick_s"])
                self.wake.clear()
                if self.stopped.is_set():
                    break
                try:
                    self.tick()
                except Exception as exc:
                    self.log("watch.error", role="harness", error=str(exc))
        finally:
            if sub:
                sub.close()

    def tick(self, now=None):
        now = time.monotonic() if now is None else now
        preparing = self.preparing
        if preparing:
            elapsed = now - preparing["started"]
            if not preparing["reported"] and elapsed >= self.config["preparation_stall_s"]:
                preparing["reported"] = True
                self.log("recall.stalled", role="harness", stage=preparing["stage"],
                         elapsed_s=round(elapsed), waiting_for="local_preparation", model_started=False)
            return
        if not self.enabled or self.finalizing or self.phase in {"plan", "reframe", "plan_completion"} or self.cancelled():
            return
        from deep_execution import tick as deep_tick  # 심층실행: 대신 되돌아봤으면 이번 주기는 그것만 한다
        if not hasattr(self, "deep_budget") and deep_tick(self):
            return
        with self.lock:
            for job in self.jobs.values():
                observed = job.poll(now)
                self.job_states[str(job.path)] = observed
                if observed["changed"]:
                    self.last_progress = now
                    self._reset_tool_cycle()
                    self.exec_revision += 1
                    self.recent.append(self.log("job.progress", role="harness", **observed))
                    if observed.get("job_status") in {"failed", "timeout", "lost"} or observed.get("cleanup") == "failed":
                        self.trigger = "job_failed"
                elif observed["stalled_s"] >= observed.get("stall_after_s", self.config["stall_s"]) and observed["phase"] != "complete":
                    self.trigger = "job_stalled"
            # 경과 시간만으로는 개입할 근거가 없다. 정상 진행·모델의 답변 작성은
            # 그대로 두고 실패·반복·뒤 작업의 정체 또는 명시적 이정표만 검토한다.
            # 구 설정의 long_task_s가 남아 있어도 시간 기반 감독은 재활성화하지 않는다.
            # 도구가 오래 돈다는 것만으로 의식을 부르던 방아쇠(tool_stalled, 180초)는 없앴다(2026-11-17):
            # 일하는 중인 명령과 서 있는 명령을 가르지 못해 최근 201턴의 11번이 모두 "계속"이었고, 턴당 2번뿐인 검토를
            # 정상 작업에 써 버려 진짜 멈춤은 아무도 보지 않았다(에피소드 6178). 명령이 살아 있는지는
            # 몸이 쥔 명령의 신호로 실행자가 직접 본다(docs/BODY_HELD_COMMANDS_DESIGN_2026_11_17.md 4.7).
            trigger = self.trigger
            if trigger == 'repeated_failure' and self.failure_review.waiting(self, now):
                return
        if trigger:
            self.review(trigger)
        elif hasattr(self, "deep_budget"):
            deep_tick(self)

    def review_current(self, conditions):
        with self.lock:
            if self.finalizing or self.cancelled() or not self.conditions_valid(conditions):
                return False
            if conditions['trigger'] == 'repeated_failure':
                failure = self.failure_review.current
                return (conditions.get('failure_id') == failure.get('key')
                        and (self.failures >= 2 or failure.get('structured'))
                        and not self.failure_review.waiting(self, time.monotonic()))
            return True

    def review(self, reason, paused=False):
        from supervisor_runtime import invoke, parse_decision
        if not self.enabled:
            return
        if not self.review_lock.acquire(blocking=False):
            return
        try:
            now = time.monotonic()
            with self.lock:
                # tick may have captured a trigger just before the executor recovered.
                # Keep unresolved failures in the evidence ledger; do not call a model
                # solely to confirm that the consecutive-failure condition has ended.
                if ((reason == "repeated_failure" and self.failures < 2
                     and not self.failure_review.current.get('structured'))
                        or (reason == "unchanged_repeat" and self.repeats < 3)):
                    self.log("review.skipped", role="harness", trigger=reason,
                             reason="execution_no_longer_repeating")
                    return
            if (self.finalizing or self.cancelled() or self.reviews >= self.config["max_reviews"]
                    or not self.model_admitted("review")
                    or (self.reviews and now - self.last_review < self.config["review_interval_s"])):
                return
            with self.lock:
                previous_review = self.last_review
                self.executor_paused = paused
                revision = self.exec_revision
                conditions = self.review_conditions(reason)
                cursor = self.store.sequence
            from research_planning import revision_context
            research_topic = revision_context(self.framing, self.runner, self.project_path)
            state = {"trigger": reason, **self.state(review=reason)}
            if research_topic:
                state["research_topic"] = research_topic
            # 막힌 자리의 판단 앞에 지나온 길을 놓는다(문제공간차트). 이 검토의 입력에만 싣고 공용 state() 는 그대로 둔다.
            from deep_execution import settings as deep_settings
            from reframe import chart_for_judgment
            chart = chart_for_judgment(self._framing_channel,
                                       budget=int(deep_settings(self.config)["chart_chars"]))
            if chart:
                state["problem_chart"] = chart
            from supervisor_review_input import encode
            prompt = encode(state)
            with self.lock:
                if not self.review_current(conditions):
                    self.log("review.skipped", role="harness", trigger=reason, reason="trigger_changed")
                    return
                self._review_conditions = conditions
                self.reviews += 1
                self.last_review = now
                if self.trigger == reason:
                    self.trigger = ""
            raw = invoke(self, prompt, phase="review")
            if raw is None:
                with self.lock:
                    self.reviews -= 1
                    self.last_review = previous_review
                    if (reason == 'repeated_failure' and not self.trigger
                            and self.failure_review.waiting(self, time.monotonic())):
                        self.trigger = reason
                return
            decision = parse_decision(raw)
            if self.cancelled():
                return
            self.log("decision", role="consciousness", trigger=reason, decision=decision)
            try:
                # 막힌 자리의 판정도 길 기록의 한 자리다(문제공간차트). 의식의 말을 그대로 쌓는다.
                self._framing_channel.chart.add_review(
                    trigger=reason, status=decision.get("status"), reason=decision.get("reason"),
                    corrections=[row.get("instruction") for row in decision.get("findings") or ()
                                 if isinstance(row, dict)] or [decision.get("instruction")])
            except Exception:
                pass  # 길 기록을 못 남겨도 판정은 그대로 전달된다.
            from recovery_observation import assess as assess_recovery
            accepted = assess_recovery(self, decision, conditions['goal'])
            conditions['incidents'].update({k: v for k, v in accepted.items() if k in conditions['incidents']})
            self.review_cursor = cursor
            from reframe import REVISION_FIELDS
            update = {k: v for k, v in decision.items() if k in REVISION_FIELDS} if decision["status"] == "REWORK" else {}
            advice = decision.get("language_advice")
            with self.lock:
                self._language_advice.pop("review", None)
                if (decision["status"] in {"CONTINUE", "REWORK", "UNKNOWN"}
                        and isinstance(advice, str) and advice.strip()
                        and not self.finalizing and self.conditions_valid(conditions)):
                    self._language_advice["review"] = {"id": uuid.uuid4().hex, "conditions": conditions,
                                                       "text": advice.strip()}
                    self._language_advice.move_to_end("review", last=False)
                    if self.input_run:
                        from execution_signals import publish
                        publish(self.input_run.signal)
                if decision["status"] in {"REWORK", "UNKNOWN"} and (update or decision.get("instruction") or decision.get("findings")):
                    from supervisor_interventions import refresh_notice, review_findings
                    notice = {"id": uuid.uuid4().hex, "reason": decision["reason"],
                                    "source": "supervisor", "target": {"agent": self.owner, "task": self.task},
                                    "sequence": self.store.sequence, "expires_at": None,
                                    "findings": review_findings(decision), "review": self.reviews, "revision": revision,
                                    "conditions": conditions}
                    if update:
                        notice.update(framing_update=update, research_topic=research_topic,
                                      evidence_ids=decision.get("evidence_ids", []))
                        self.pending = notice
                    else:
                        self.pending = refresh_notice(self, notice)
                    if self.pending:
                        self.log("instruction.queued", role="harness", instruction=self.pending)
        except Exception as exc:
            self.log("review.error", role="consciousness", error=str(exc))
        finally:
            self.phase = "execute"
            self._review_conditions = None
            self.executor_paused = False
            self.review_lock.release()

    def tool(self, payload, multimedia=False):
        from supervision_bus import identity
        is_manager = identity()[0] == self.supervisor_id
        op = payload.get("op")
        try:
            if self.cancelled():
                raise ValueError("이 감독 턴은 닫혔습니다")
            if is_manager:
                if getattr(self, "_citation_review", False) and (op not in {"evidence", "response"} or self.call_tools >= 2):
                    raise ValueError("출처 재확인은 evidence/response 읽기만 가능합니다. 내용 수정은 실행자에게 넘기세요")
                # 되돌아보기의 판정 호출은 원문 읽기만 한다. 사람이 주문한 횟수라 턴 전체의 감독 도구 몫에서 빼지 않고
                # (model_admitted 와 같은 까닭), 한 호출의 상한만 둔다.
                reading = self.phase == "reflect"
                if reading and op != "evidence":
                    raise ValueError("되돌아보기에서는 원문 읽기(op=evidence)만 가능합니다")
                reserve = 0 if self.finalizing else self.config["final_tool_reserve"]
                if (self.call_cancelled() or self.call_tools >= self.config["max_tools_per_call"]
                        or (not reading and self.tools_used >= self.config["max_tools_total"] - reserve)):
                    raise ValueError("이번 판정에서 읽을 수 있는 횟수를 다 썼습니다. 읽은 것으로 판정을 마치세요" if reading
                                     else "감독 도구 예산 소진. 가능한 근거만으로 UNKNOWN/실행 위임을 판정하세요")
                if self.phase not in {"final", "receipt"} and op in {"execute", "evidence"} and not self.model_admitted(self.phase):
                    raise ValueError("이번 단계의 추가 탐색 배분을 소진했습니다. 현재 근거로 판정을 마치고 미해결은 실행자에게 위임하세요")
                if reading and getattr(self, "deep_budget", None):
                    self.deep_budget.read(self, int(payload.get("limit", 12000)))
                self.call_tools += 1
                self.tools_used += 0 if reading else 1
            elif op not in {"state", "response", "evidence", "patch", "keep", "calculate"}:
                raise ValueError("실행자는 자신의 기존 도구를 직접 사용하세요")
            offset, limit = int(payload.get("offset", 0)), int(payload.get("limit", 12000))
            if offset < 0 or not 1 <= limit <= 24000:
                raise ValueError("offset은 0 이상, limit은 1~24000이어야 합니다")
            if op == "state":
                result = self.state(delta=is_manager and bool(self.state_cursor), offset=offset or None, mark=is_manager,
                                    review=is_manager and self.phase == 'review')
            elif op == "evidence":
                key = payload.get("id", "")
                if key == "events":
                    result = self.store.read_events(offset, limit)
                elif key.startswith("ibl:"):
                    from supervisor_runtime import action_schema
                    result = action_schema(key[4:])
                else:
                    result = self.catalog[key[5:]] if key.startswith("tool:") else self.store.read_evidence(key, offset, limit, mark=is_manager)
            elif op == "response":
                result = self.store.read_response(offset, limit, mark=is_manager, block_id=payload.get("id") or None)
            elif op == "calculate":
                from quantity_checks import calculate
                args = payload.get("input") or {}
                result = calculate(args.get("expression"), args.get("values"), args.get("unit", ""))
            elif op in {"patch", "keep"}:
                if not self.finalizing or (not is_manager and self.phase != "repair"):
                    raise ValueError("응답 패치는 검수·보완 단계에만 가능합니다")
                if op == "patch":
                    before_blocks = {b["id"]: b["hash"] for b in self.store.blocks}
                    result = self.store.patch(payload.get("version"), payload.get("patches", []))
                    result["blocks"] = [b for b in result["blocks"] if before_blocks.get(b["id"]) != b["hash"]]
                    result["scope"] = "changed_blocks_only"
                else:
                    self.repair_kept = True
                    result = self.store.manifest()
            elif op == "execute":
                name, args = payload.get("name"), payload.get("input", {})
                if name not in self.catalog or name in {"reframe", "supervision"}:
                    raise ValueError("실행자에게 부여된 실제 작업 도구만 사용할 수 있습니다")
                # 도구는 임의 코드/워크플로우를 품을 수 있다. 이름 추측으로 read-only 판정하지 않고
                # 실행 중인 동작이 하나라도 있으면 직접 실행 전체를 막아 단일 작성자를 지킨다.
                with self.lock:
                    if self.active or not self.executor_paused:
                        raise ValueError("실행자가 아직 작업 중입니다. 기록을 관찰하고 다음 정지 경계에서 필요한 지시를 남기세요")
                    if self.phase == "review" or any(j.phase != "complete" for j in self.jobs.values()):
                        from cognitive_trace import _classify_call, _ibl_safety_map, _ibl_op_safety_map
                        kind, _ = _classify_call({"name": name, "input": args}, _ibl_safety_map(), _ibl_op_safety_map())
                        if kind != "read":
                            raise ValueError("백그라운드 작성자가 남아 있습니다. 자원·산출물 회수 후 수정하세요")
                self.log("ownership.acquired", role="consciousness", name=name)
                try:
                    from thread_context import actor_context
                    # ToolContext는 kwargs가 아니라 thread_context를 읽는다.
                    # 감독 신원은 모델·권한 확인용, 실제 도구 자원은 실행자 소유다.
                    with actor_context(agent_id=self.owner):
                        result = self._execute(name, args, project_path=self.project_path, agent_id=self.owner)
                finally:
                    self.log("ownership.released", role="consciousness", name=name)
            else:
                raise ValueError("알 수 없는 감독 작업")
            if isinstance(result, str):
                try:
                    result = json.loads(result)
                except ValueError:
                    pass
            if is_manager and op == "evidence" and self.phase == "reflect" and getattr(self, "deep_budget", None):
                budget = self.deep_budget
                if budget.paired:
                    with budget.lock:
                        if (isinstance(result, dict) and result.get("id") == key
                                and result.get("integrity") == "verified" and result.get("text")):
                            budget.read_ids.add(key)
                        why = budget.read_limit(self, 1)
                        if why:
                            budget.read_closed = why
                            result = {"evidence": result, "finish": f"열람 마감({why}). 지금 판정하고 미확인은 열어 둔다."}
            self.log("tool.supervisor" if is_manager else "response.operation", role="consciousness" if is_manager else "execution",
                     operation=op, input=self.store.evidence(payload), result=self.store.evidence(result),
                     is_error=_failed(result) or (isinstance(result, dict) and bool(result.get("requires_approval"))))
            if multimedia and isinstance(result, dict) and result.get("images"):
                visible = self.store.present_evidence(result.get("content", "")) if is_manager else result.get("content", "")
                return {"content": json.dumps({"success": not _failed(result), "result": visible}, ensure_ascii=False),
                        "images": result["images"], "details": result.get("details")}
            if is_manager and op == "execute":
                # Short results need the same receipt as long ones; unseen tails remain unread.
                failed = _failed(result)
                approval = isinstance(result, dict) and result.get("requires_approval")
                result = {"success": not failed, "requires_approval": bool(approval),
                          **self.store.present_evidence(result),
                          "hint": "추가 원문은 evidence.id와 page.offset + len(page.text)로 읽으세요"}
            # 문자열 JSON을 다시 문자열 안에 감싸지 않는다. 실제 거절/오류도 바깥에 전파한다.
            blocked = isinstance(result, dict) and bool(result.get("requires_approval"))
            return json.dumps({"success": not (_failed(result) or blocked), "result": result}, ensure_ascii=False, default=str)
        except Exception as exc:
            self.log("tool.error", role="consciousness" if is_manager else "execution", operation=op, error=str(exc))
            return json.dumps({"success": False, "error": str(exc)}, ensure_ascii=False)

    def finalize(self, response, history, collect, cancel_check=None, tool_calls=None):
        if not self.enabled:
            return response
        with self.lock:
            self.finalizing = True
            self.pending = None
            from advice_delivery import close
            close(self)
        from episode_logger import record_trajectory_event
        from supervisor_runtime import parse_decision
        from final_evaluator import invoke, prepare, snapshot_error
        from thread_context import set_goal_eval_outcome
        from deep_execution import ending as deep_ending
        # 심층실행의 끝 기록: 의식의 마지막 판정과 그 뒤에 일어난 일을 하네스가 차트에 나란히 적는다(모델을 부르지 않는다).
        # 사용자가 단계를 주문한 턴이면 답 끝에 붙일 두 줄이 돌아온다. 독립 검토가 도는 턴에는 붙이지 않는다 — 평가자는
        # 이 기록을 받지 않고, 검수한 응답과 전달하는 응답의 지문이 같아야 한다(docs/LAST_LEG_END_DESIGN_2026_12_06.md 4.3).
        closing_note = deep_ending(self)
        if not self.evaluation_enabled:
            # 실행자가 확인한 결과를 전달한다. 독립 검토 미실행을 승인으로 기록하지 않는다.
            response += closing_note
            self.store.put_response(response)
            set_goal_eval_outcome(status="NOT_RUN", review_status="NOT_RUN",
                                  reason="실행 AI의 응답으로 종료; 독립 검토 미선택",
                                  response_hash=self.store.manifest()["hash"])
            if not self.cancelled():
                try:
                    delivery = self.delivery.manifest()
                    self.delivery.deliver(delivery["hash"] if delivery else None, self.cancelled)
                except Exception as exc:
                    reason = f"산출물·알림을 전달하지 못했습니다: {exc}"
                    response += "\n\n" + reason
                    self.store.put_response(response, replace=True)
                    set_goal_eval_outcome(False, 0, status="UNKNOWN", review_status="NOT_RUN",
                                          reason=reason, response_hash=self.store.manifest()["hash"],
                                          delivery={"status": "UNKNOWN", "reason": str(exc)})
            self.log("evaluation.skipped", role="harness", reason="독립 검토 미선택")
            yield {"type": "text", "content": response}
            yield {"type": "final", "content": response}
            return response
        set_goal_eval_outcome(False, 0, status="UNKNOWN", reason="검수 진행 중")
        self.finalizing = True
        self.review_cursor = 0  # 증거는 턴 전체에서 수집하되 평가는 의식이 정한 기준으로 한정한다.
        self.store.put_response(response)
        decision = {"status": "UNKNOWN", "reason": "검수가 완료되지 않았습니다"}
        wait_started = time.monotonic()
        self.log("evaluation.stage_started", role="harness", stage="wait")
        with self.review_lock:
            self.log("evaluation.stage_finished", role="harness", stage="wait",
                     elapsed_s=round(time.monotonic() - wait_started, 6), completed=True)
            self.executor_paused = True
            attempt = 0
            while True:
                if self.cancelled():
                    break
                from providers.base import turn_limit_reason
                if limit := turn_limit_reason():
                    decision = {"status": "UNKNOWN", **limit}
                    break
                attempt += 1
                self.phase = "final"
                self.call_stop = None
                yield {"type": "thinking", "content": "사용자 목표와 최종 결과를 비교하고 있습니다."}
                try:
                    with self.evaluation_stage("prepare"):
                        prepare(self, tool_calls)
                    raw = invoke(self, "", phase="final")
                    decision = ({"status": "UNKNOWN", **self.call_stop} if self.call_stop
                                else parse_decision(raw))
                except Exception as exc:
                    decision = {"status": "UNKNOWN", "reason": str(exc)}
                if decision["status"] == "CONTINUE":
                    decision = {"status": "UNKNOWN", "reason": "최종 검수에서 완료 판정 대신 계속 진행 신호를 받았습니다"}
                manifest = self.store.manifest()
                if decision["status"] == "APPROVED" and (
                    decision.get("response_version") != manifest["version"]
                    or decision.get("response_hash") != manifest["hash"] or self.cancelled()
                ):
                    decision = {"status": "UNKNOWN", "reason": "평가한 응답의 버전·지문이 일치하지 않거나 작업이 취소됐습니다"}
                if decision["status"] == "APPROVED":
                    changed = snapshot_error(self)
                    if changed:
                        decision = {"status": "UNKNOWN", "reason": changed}
                delivery = self.delivery.manifest()
                if decision["status"] == "APPROVED" and delivery and decision.get("delivery_hash") != delivery["hash"]:
                    decision = {"status": "UNKNOWN", "reason": "공개 산출물·알림의 승인 지문이 현재 초안과 다릅니다"}
                self.log("decision", role="evaluate", validator="goal_eval", decision=decision, response=manifest)
                from episode_logger import record_trajectory_event
                record_trajectory_event("validation.completed", {
                    "validator": "goal_eval", "round": attempt,
                    "status": {"APPROVED": "ACHIEVED", "REWORK": "NOT_ACHIEVED"}.get(decision["status"], "UNKNOWN"),
                    "review_status": decision["status"], "goal_status": decision.get("goal_status", "UNKNOWN"),
                    "final": False,
                    "feedback_text": decision.get("reason", ""), "response_hash": manifest["hash"],
                    "response_version": manifest["version"], "store": str(self.store.directory),
                })
                # Final comparison reports the mismatch; it does not launch research,
                # evidence recovery, or another execution of the user's task.
                break
        approved = decision["status"] == "APPROVED"
        delivery_result = None
        if approved:
            try:
                self.delivery.deliver(decision.get("delivery_hash"), self.cancelled)
            except Exception as exc:
                self.log("delivery.failed", role="harness", error=str(exc))
                delivery_result = {'status': 'UNKNOWN', 'reason': str(exc)}
                record_trajectory_event("validation.completed", {
                    "validator": "goal_eval", "status": "UNKNOWN", "achieved": False,
                    "feedback_text": str(exc), "stage": "delivery"})
        status = "ACHIEVED" if approved else "NOT_ACHIEVED" if decision["status"] == "REWORK" else "UNKNOWN"
        completion = decision
        if delivery_result:
            status = "UNKNOWN"
            completion = {**decision, 'status': 'UNKNOWN', 'goal_status': 'UNKNOWN',
                          'reason': delivery_result['reason'], 'repair_scope': 'blocked'}
        set_goal_eval_outcome(approved, 2 if status == "NOT_ACHIEVED" else 0,
                              method="goal_result",
                              status=status, reason=decision.get("reason", ""), review_status=decision["status"],
                              goal_status=completion.get("goal_status", "UNKNOWN"),
                              goal_reason=delivery_result['reason'] if delivery_result else decision.get("goal_reason", ""),
                              goal_evidence=decision.get("goal_evidence", []), remaining=decision.get("remaining", []),
                              response_hash=self.store.manifest()["hash"],
                              citation_uses=decision.get("citation_uses", []) if approved else [],
                              delivery=delivery_result)
        from thread_context import get_goal_eval_outcome
        outcome = get_goal_eval_outcome()
        record_trajectory_event("validation.completed", {"validator": "goal_eval", "final": True, **outcome})
        # 과거 원문·승인 지문과 실패 범주를 보존해 다음 요청에서 재검수할 수 있다.
        (self.store.directory / "review_status.json").write_text(json.dumps({
            **outcome, "stop_kind": decision.get("kind"), "response": self.store.manifest(),
            "original_goal": self.message, "episode_id": self.episode_id,
            "validator": "goal_eval",
            "learning": "eligible" if outcome["goal_status"] == "ACHIEVED" else "components_only",
        }, ensure_ascii=False), encoding="utf-8")
        print(f"[GoalEval] 최종 판정: {status}")
        final = self.store.text
        from research_context import finish_review
        finish_review(final, outcome, outcome.get('citation_uses', []))
        self.log("response.delivered", role="harness", status=decision["status"], response=self.store.manifest())
        yield {"type": "text", "content": final}
        yield {"type": "final", "content": final, "evaluation": outcome}
        return final


def _repeated_tool_cycle(observations):
    """최근 24개 경계 안에서 입력·결과·실패 여부가 같은 1~8호출 순환.

    도메인 상태를 추측하거나 출력을 버리지 않는다. 기존 검토의 조건만 만들며
    실제 재실행·대기·중단 판단과 검토 예산은 기존 감독 경계가 소유한다.
    """
    rows = list(observations)
    best, period = 1, 1
    for width in range(1, min(8, len(rows) // 2) + 1):  # clamp-ok: 내부 순환 탐색 범위이며 사용자 요청·출력·실행을 자르지 않는다.
        tail, count = rows[-width:], 1
        while (count + 1) * width <= len(rows):
            if rows[-(count + 1) * width:-count * width] != tail:
                break
            count += 1
        if count > best:
            best, period = count, width
    return best, period


def _approval_command(value):
    """도구 결과가 사용자 승인을 요구했으면 그 명령(없으면 빈 문자열), 아니면 None."""
    for _ in range(3):
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                return None
        if not isinstance(value, dict):
            return None
        if value.get("requires_approval") is True:
            return str(value.get("command") or "")
        value = value.get("result")
    return None


def _failed(value):
    from workflow_verdict import is_error_result
    from ibl_honesty import completion_evidence
    return is_error_result(value) or bool(completion_evidence(value))


def _job_observation(value):
    """생산자가 반환한 작업 상태 전체를 보존한다. 변화가 곧 진척이라는 판단은 하지 않는다."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    if isinstance(value, dict):
        if value.get("job_id") and value.get("status"):
            return [value]
        rows = []
        for item in value.values():
            if isinstance(item, (dict, list)):
                rows.extend(_job_observation(item))
        return rows
    if isinstance(value, list):
        return [row for item in value for row in _job_observation(item)]
    return []


def _find_checkpoint(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if isinstance(value, dict):
        if isinstance(value.get("supervision_checkpoint"), dict):
            return value["supervision_checkpoint"]
        for key in ("value",):
            found = _find_checkpoint(value.get(key))
            if found:
                return found
    return None
