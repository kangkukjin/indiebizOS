"""한 실행 턴의 문제공간차트 결속과 종료. 실행 권한이나 의식 규정을 만들지 않는다."""
import json
import logging
import threading
import time
import uuid
from pathlib import Path

from problem_chart import Chart, sync_research

logger = logging.getLogger(__name__)


class TurnChart:
    def __init__(self, binding):
        self.task = binding.task
        self.context = binding.context
        self.request = binding.request
        self.chart = None
        self.lock = threading.Lock()
        self.channel = None
        self.store = None
        self.controller = None
        self.calls = {}
        self.research_context = None

    @property
    def current(self):
        return self.channel.current if self.channel else {}

    def attach(self, channel, controller):
        self.channel = channel
        if controller and self.store is None:
            self.store = controller.store
            self.controller = controller
        if channel:
            channel.bind_chart(self)
            if channel.original or channel.current:
                self.ensure_chart().begin(channel.original or channel.current)

    def ensure_chart(self):
        with self.lock:
            if self.chart is None:
                self.chart = Chart()
            self.chart.request = self.request
            return self.chart

    def open(self):
        self.ensure_chart()
        sync_research(self.chart, self.research_context)
        return self.chart

    def checkpoint(self):
        chart = self.chart
        if chart is None:
            return None
        with chart.lock:
            if not chart.records or not chart.fresh():
                return None
            return {"chart": chart.export(), "memo": [r["row"] for r in chart.records if r["kind"] == "map"]}

    def ensure_store(self):
        if self.store is None:
            from common.spill import spill_dir
            from member_runtime import is_member, private_path
            from supervision_store import TurnStore
            name = "supervision/" + uuid.uuid4().hex
            directory = private_path(name) if is_member() else Path(spill_dir()) / name
            self.store = TurnStore(directory)
            try:
                self.log("turn.opened", role="harness")
            except Exception:
                self.store = None
                raise

    def log(self, kind, *, role, **fields):
        if self.controller:
            return self.controller.log(kind, role=role, **fields)
        from episode_logger import record_trajectory_event
        row = self.store.log(kind, role=role, phase="execute", task_id=self.task,
                             time=time.time(), **fields)
        record_trajectory_event("supervision." + kind, {**row, "store": str(self.store.directory)})


def attach(binding, channel=None, controller=None):
    if binding is None:
        return
    from research_context import current
    with binding.chart_lock:
        first = binding.chart is None
        if first:
            binding.chart = TurnChart(binding)
        state = binding.chart
        state.research_context = current()
        state.attach(channel, controller)
        if first:
            from repair_continuation import current as current_repair
            row = current_repair() or {}
            prior = row.get("chart_checkpoint") if binding.continuation_key else None
            if not controller and not prior:
                from deep_execution import handoff_facts
                prior = handoff_facts()
            if prior and (prior.get("chart") or prior.get("memo")):
                state.ensure_chart().load(prior.get("chart"), prior.get("memo"), prior.get("depth"))
        if controller:
            controller.execution_chart = state
        return state


def operate(payload, agent, task, call_id=None):
    import conversation_sessions
    import execution_turn
    import principal
    from deep_execution import _turn_context
    from reframe import _log_read, _log_step
    from thread_context import execution_key

    agent, task = execution_key(agent, task)
    binding = execution_turn.current()
    if binding is None or execution_turn.resolve_session(agent, task) is not binding:
        raise ValueError("현재 작업의 활성 실행 신원을 확인할 수 없습니다")
    conversation = conversation_sessions.current()
    if binding.principal != principal.current() or (conversation and conversation != binding.conversation):
        raise ValueError("현재 작업의 호출 주체나 대화가 다릅니다")
    if call_id is None:
        from tool_batch import provider_tool_id
        from model_call_context import fields
        tool_id = provider_tool_id.get()
        model_call = fields()
        call_id = ("api", model_call.get("call_id"), model_call.get("round_index"), tool_id) if tool_id else None
    with binding.chart_lock:
        state = binding.chart
        if binding.chart_closed or not state or (state.channel and state.channel.closed):
            raise ValueError("현재 작업의 차트가 닫혀 있습니다")
        delta = payload.get("chart")
        if delta is None:
            if any(str(payload.get(k) or "").strip() for k in ("evidence", "progress")):
                raise ValueError("걸음을 적으려면 chart가 필요합니다. 읽을 때는 evidence와 progress를 비우세요")
            if state.chart is None and not state.research_context:
                with _turn_context(state):
                    from episode_logger import record_trajectory_event
                    record_trajectory_event("chart.read", {"records": 0})
                return {"chart": "기록한 걸음 없음"}
            chart = state.open()
            _log_read(state if state.store else None, chart)
            if not chart.records and not state.current:
                return {"chart": "기록한 걸음 없음"}
            return {"chart": chart.render(state.current)}
        signature = (delta, payload.get("evidence"), payload.get("progress"))
        if call_id and call_id in state.calls:
            prior, receipt = state.calls[call_id]
            if prior != signature:
                raise ValueError("같은 호출 신원에 다른 걸음이 전달됐습니다")
            return receipt
        chart = state.open()
        record, added = chart.add_step(*signature)
        result = {"recorded": chart.receipt(record, added)}
        with _turn_context(state):
            try:
                state.ensure_store()
                if added:
                    _log_step(state, chart, record)
            except Exception:
                logger.exception("문제공간차트 걸음 저장소 열기 실패")
                result["storage"] = "현재 턴에 기록됨. 저장소 연결 실패"
        if call_id:
            state.calls[call_id] = (signature, result)
        return result


def persist(chart, framing, store, task, log, reason, response=""):
    """같은 잠금에서 판본·가린 원문·소유 작업 포인터를 게시한다."""
    with chart.lock:
        if not chart.records or chart.sealed:
            return None
        if reason == "turn_closed":
            chart.end(response)
        text = chart.render(framing)
        final = reason == "turn_closed"
        if chart.saved_snapshot == (text, final):
            return None
        ref = store.evidence(text)
        directory = store.directory
        kept = store.read_evidence(ref["id"], 0, None)["text"]
        (directory / "problem_chart.md").write_text(kept, encoding="utf-8")
        pointer = directory / "problem_chart.json"
        temp = pointer.with_suffix(".json.tmp")
        temp.write_text(json.dumps({"id": ref["id"], "chars": ref["chars"], "records": len(chart.records),
                                    "task_id": task, "final": final}, ensure_ascii=False), encoding="utf-8")
        temp.replace(pointer)
        chart.saved_snapshot = (text, final)
        log("chart.snapshot", role="harness", reason=reason, records=len(chart.records), evidence=ref)
        return ref


def finish(binding, response):
    if binding is None:
        return
    with binding.chart_lock:
        binding.chart_closed = True
        state = binding.chart
        if not state or not (state.chart or state.research_context):
            return
        try:
            chart = state.open()
            with chart.lock:
                try:
                    if chart.records:
                        state.ensure_store()
                        persist(chart, state.current, state.store, state.task, state.log, "turn_closed", response)
                finally:
                    chart.sealed = True
        except Exception:
            logger.exception("문제공간차트 마지막 판본을 저장하지 못했습니다")
