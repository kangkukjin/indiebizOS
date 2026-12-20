"""감독은 실제 경계를 막고, 승인한 본문은 재생성하지 않는다는 행동 계약."""
import json
import threading
import time
from types import SimpleNamespace

import pytest

import boot_paths  # noqa: F401
import associative_recall
import thread_context as tc
from conscious_supervisor import Supervisor
from supervision_bus import current, wrap
from supervision_store import TurnStore, digest
from supervision_watch import JobWatch


@pytest.fixture
def supervisor(tmp_path, monkeypatch):
    monkeypatch.setattr("consciousness_agent.system_ai_call", lambda *a, **kw: pytest.fail("시험의 실제 모델 호출 금지"))
    previous = tc.snapshot()
    tc.set_current_agent_id("worker")
    tc.set_current_task_id("task-supervision-test")
    calls = []

    def execute(name, payload, **kwargs):
        calls.append((name, payload, kwargs))
        return {"success": True, "value": payload}

    ai = SimpleNamespace(agent_id="worker", project_path=str(tmp_path),
                         tools=[{"name": "inspect", "input_schema": {"type": "object"}}],
                         _custom_execute_tool=execute)
    controller = Supervisor(SimpleNamespace(ai=ai), "목표 원문", [], "worker", "task-supervision-test",
                            {"tick_s": 1000}, directory=tmp_path / "store")
    controller.configure({"task_framing": "문제", "achievement_criteria": "실제 증거 확인",
                          "independent_review": True})
    controller.calls = calls
    try:
        yield controller
    finally:
        controller.close()
        tc.restore(previous)


def verdict(controller, status="APPROVED", **extra):
    manifest = controller.store.manifest()
    return json.dumps({"status": status, "reason": "근거를 확인했다", "response_version": manifest["version"],
                       "response_hash": manifest["hash"], **extra})


def test_review_reframes_shared_turn_evaluation_and_handoff_without_second_model(supervisor, monkeypatch):
    import reframe
    import final_evaluator
    from supervisor_handoff import handoff_state
    channel = reframe.open_turn(supervisor.owner, supervisor.runner, supervisor.message,
        [], "kept execution memory", supervisor.framing, task_id=supervisor.task)
    try:
        supervisor.configure(supervisor.framing, channel=channel)
        supervisor.store.put_response("기존 자료는 보존")
        final_evaluator.prepare(supervisor, [])
        old = dict(channel.current)
        calls = []
        def review(*args, **kwargs):
            calls.append(kwargs['phase'])
            return verdict(supervisor, 'REWORK', task_framing='직종별 차이를 비교하라',
                achievement_criteria='직종별 변화와 남은 불확실성',
                criteria=[{'text': '직종별 변화와 남은 불확실성', 'user_quote': '', 'fallback': ''}])
        monkeypatch.setattr('supervisor_runtime.invoke', review)
        supervisor.review('milestone', paused=True)
        assert channel.current == old  # 관찰 스레드는 실행 요청을 즉시 바꾸지 않는다.
        notice = supervisor.boundary()
        assert '직종별 차이를 비교하라' in notice['instruction']
        assert channel.current is supervisor.framing and channel.revisions == 1
        assert supervisor._final_criteria_contract["task_framing"] == channel.current["task_framing"]
        assert final_evaluator.snapshot_error(supervisor) is None  # 내부 규정은 최종 비교 목표가 아니다
        packet = final_evaluator.prepare(supervisor, [])
        contract = packet['context']['criteria_contract']
        assert contract['task_framing'] == channel.current['task_framing']
        assert contract['criteria'][0]['text'] == '직종별 변화와 남은 불확실성'
        handoff = handoff_state(supervisor, {'status': 'REWORK'})
        assert handoff['goal'] == channel.current['task_framing']
        assert handoff['user_message'] == supervisor.message
        assert supervisor.store.text == '기존 자료는 보존'
        assert supervisor.boundary() is None and calls == ['review']
    finally:
        reframe.close_turn(channel.key, channel.task_id, expected=channel)


@pytest.mark.parametrize('change', ['goal', 'progress', 'closed', 'final', 'unknown', 'invalid_criteria'])
def test_review_cannot_publish_stale_or_incomplete_framing(supervisor, monkeypatch, change):
    old = dict(supervisor.framing)
    update = {'task_framing': '새 요청'}
    if change == 'invalid_criteria':
        update['criteria'] = [{'text': 3}]
    monkeypatch.setattr('supervisor_runtime.invoke', lambda *a, **kw:
        verdict(supervisor, 'UNKNOWN' if change == 'unknown' else 'REWORK', **update))
    supervisor.review('milestone', paused=True)
    if change == 'goal':
        supervisor.framing = {**old, 'task_framing': '사용자의 더 최근 요청'}
    elif change == 'progress':
        supervisor.progress('새 근거로 결과 완성')
    elif change == 'closed':
        supervisor.close()
    elif change == 'final':
        supervisor.configure({**old, 'independent_review': False})
        list(supervisor.finalize('정상 완료', [], lambda ev: None))
    before = dict(supervisor.framing)
    notice = supervisor.boundary()
    assert supervisor.framing == before
    assert supervisor._framing_channel.revisions == 0
    if change == 'invalid_criteria':
        assert '적용하지 못했다' in notice['instruction']
    if change == 'final':
        assert supervisor.store.text == '정상 완료'


def test_executor_and_review_share_revision_memory_and_criteria(supervisor, monkeypatch):
    from reframe import open_turn, close_turn
    old = {'task_framing': '현재 범위를 조사하라', 'independent_review': False,
           'criteria': [{'text': '목표 원문', 'user_quote': '목표 원문', 'fallback': ''}],
           'achievement_criteria': '목표 원문'}
    channel = open_turn(supervisor.owner, supervisor.runner, supervisor.message, [], 'saved memory', old,
                        task_id=supervisor.task)
    try:
        supervisor.configure(old, channel=channel)
        observed = []
        supervisor.runner._run_consciousness = lambda message, history, memory, **kwargs: (
            observed.append((memory, kwargs['revision'])) or {'task_framing': '존재 여부부터 조사하라'})
        result = json.loads(supervisor.reframe({'broken_assumption': '감소가 확정되지 않음', 'evidence': '원 자료'}))
        assert result['revised'] and observed[0][0] == 'saved memory'
        assert channel.current is supervisor.framing and channel.revisions == 1
        assert channel.current['criteria'] == old['criteria']
        assert not supervisor.evaluation_enabled
        monkeypatch.setattr('supervisor_runtime.invoke', lambda *a, **kw:
            verdict(supervisor, 'REWORK', task_framing='분포를 비교하라'))
        supervisor.review('milestone', paused=True)
        supervisor.boundary()
        assert channel.current['task_framing'] == '분포를 비교하라' and channel.revisions == 2
        assert not supervisor.evaluation_enabled
    finally:
        close_turn(channel.key, channel.task_id, expected=channel)


def trigger_verdict(controller, instruction):
    ref = controller.store.evidence({'trigger': 'observed failure or stalled call'})['id']
    return verdict(controller, 'REWORK', instruction=instruction, findings=[{
        'id': 'trigger-repair', 'scope': 'trigger', 'reason': '관측한 호출/오류에 한정',
        'instruction': instruction, 'resolved_when': '해당 호출/오류 회복', 'evidence_ids': [ref]}])


def finish(controller, response):
    return list(controller.finalize(response, [], lambda ev: None))


@pytest.mark.parametrize("selection", [None, False, "false"])
def test_completion_criteria_do_not_require_independent_review(supervisor, monkeypatch, tmp_path, selection):
    framing = {"task_framing": "보고서 작성", "achievement_criteria": "결과를 저장하고 확인"}
    if selection is not None:
        framing["independent_review"] = selection
    supervisor.configure(framing)
    monkeypatch.setattr('final_evaluator.prepare', lambda *a, **kw: pytest.fail('불필요한 검수 준비'))
    monkeypatch.setattr('final_evaluator.invoke', lambda *a, **kw: pytest.fail('불필요한 독립 검토'))
    report = tmp_path / 'report.md'
    report.write_text('# 확인한 보고서\n본문')
    # 셸의 자연스러운 출력 형식은 완료를 막는 별도 증명 서식이 아니다.
    supervisor.run_tool('shell', {}, lambda: json.dumps({'path': str(report), 'role': 'submission'})
                        + '\n' + report.read_text())
    response = f'보고서를 저장하고 확인했습니다. [{report.name}]({report})'
    assert finish(supervisor, response)[-1]['content'] == response
    assert tc.get_goal_eval_outcome()['review_status'] == 'NOT_RUN'
    assert supervisor.store.text == response
    assert not supervisor.evaluation_enabled and supervisor.framing['criteria']


def test_unreviewed_delivery_failure_remains_visible(supervisor, monkeypatch):
    supervisor.configure({'task_framing': '결과 전달', 'achievement_criteria': '전달'})
    def failed(*args):
        raise OSError('destination unavailable')
    monkeypatch.setattr(supervisor.delivery, 'deliver', failed)
    result = finish(supervisor, '작성 완료')[-1]['content']
    assert 'destination unavailable' in result
    assert tc.get_goal_eval_outcome()['status'] == 'UNKNOWN'
    assert tc.get_goal_eval_outcome()['review_status'] == 'NOT_RUN'
    assert tc.get_goal_eval_outcome()['response_hash'] == digest(result)


def manager_tool(controller, payload):
    with tc.actor_context(agent_id=controller.supervisor_id):
        controller.call_deadline = time.monotonic() + 60
        return json.loads(controller.tool(payload))


def test_saved_recommendations_are_projected_without_automatic_schema_reads(supervisor, monkeypatch):
    import supervisor_runtime
    old = {'task_framing': '문제', 'achievement_criteria': '실제 증거 확인',
           'capability_focus': {'hint': '입력의 범위를 확인', 'highlight_actions': ['self:read']}}
    supervisor.configure(old)
    assert supervisor.framing['capability_focus'] == {'hint': '입력의 범위를 확인'}
    assert old['capability_focus']['highlight_actions'] == ['self:read']
    schema = supervisor_runtime.action_schema
    monkeypatch.setattr(supervisor_runtime, 'action_schema', lambda *a: pytest.fail('automatic schema read'))
    context = supervisor_runtime.tool_context(supervisor)
    assert 'focused_actions' not in context and 'self:read' in context['available_actions']
    monkeypatch.setattr(supervisor_runtime, 'action_schema', schema)
    explicit = manager_tool(supervisor, {'op': 'evidence', 'id': 'tool:inspect'})
    assert 'input_schema' in json.dumps(explicit)


@pytest.mark.parametrize("code", [
    'return [engines:image_read]{op:"read",path:"/tmp/attachment.jpg",question:"숫자"}',
    'return [self:health]{op:"save",category:"혈압",systolic:117,diastolic:72}',
])
def test_reframe_corrects_intent_without_changing_execution_authority(supervisor, monkeypatch, code):
    provider = SimpleNamespace(marker="original")
    supervisor.runner.ai._provider = provider
    supervisor.request_intent = "context_update"
    supervisor.configure(None)
    assert provider.marker == "original"
    payload = {"code": code}
    denial = {"success": False, "error": "actual resource permission"}
    assert supervisor.run_tool("execute_ibl", payload, lambda: denial) == denial
    assert supervisor.failures == 1
    revisions = []

    def revise(*args, **kwargs):
        revisions.append(kwargs["revision"])
        return {"task_framing": "제공된 자료를 읽고 요청한 기록만 저장한다",
                "request_intent": "task", "request_intent_reason": "사용자가 기록을 명시적으로 요청했다"}

    supervisor.runner._run_consciousness = revise
    result = json.loads(supervisor.reframe({"broken_assumption": "기록 요청을 통보로 분류",
                                           "evidence": "첨부 판독·저장이 실행 전에 거절됨"}))
    assert result["revised"] and "실행 의도를 작업 요청으로 정정" in result["content"]
    assert revisions[0]["previous_request_intent"] == "context_update"
    assert supervisor.request_intent == "task" and provider.marker == "original"
    assert supervisor.run_tool("execute_ibl", payload, lambda: denial) == denial
    assert supervisor.failures == 2  # 재규정이 실제 자원의 거절을 해제하지 않는다.
    supervisor.close()
    assert provider.marker == "original"


@pytest.mark.parametrize("fields", [
    {}, {"request_intent": "task"},
    {"request_intent": "task", "request_intent_reason": " "},
    {"request_intent": "context_update", "request_intent_reason": "단순 통보"},
    {"request_intent": "task", "request_intent_reason": "x", "_salvaged": True},
    {"request_intent": "task", "request_intent_reason": "x", "needs_clarification": True},
])
def test_reframe_keeps_intent_without_valid_decision_and_preserves_resource_denial(supervisor, fields):
    provider = SimpleNamespace(marker="original")
    supervisor.runner.ai._provider = provider
    supervisor.request_intent = "context_update"
    supervisor.configure(None)
    supervisor.configure(None)  # 원래 provider 상태를 덮어쓰지 않는다.
    supervisor.runner._run_consciousness = lambda *a, **kw: {"task_framing": "새 조사 금지", **fields}
    result = json.loads(supervisor.reframe({"broken_assumption": "검색 필요", "evidence": "주장"}))
    assert result["revised"]
    assert supervisor.request_intent == "context_update" and provider.marker == "original"
    reply = supervisor.run_tool("execute_ibl", {"code": '[sense:weather]{city:"서울"}'},
                                lambda: {"success": False, "error": "stored materials only"})
    assert reply == {"success": False, "error": "stored materials only"}
    assert supervisor.failures == 1
    supervisor.close()
    assert provider.marker == "original"


def test_approval_delivers_exact_bytes_without_executor_call(supervisor, monkeypatch):
    monkeypatch.setattr("final_evaluator.invoke", lambda c, *a, **kw: verdict(c))
    original = "  시작\n\n```py\nx = 1\n```\n\n끝  \n"
    events = finish(supervisor, original)
    assert events[-1]["type"] == "final" and events[-1]["content"] == original
    assert events[-1]["evaluation"]["review_status"] == "APPROVED"
    assert [e["content"] for e in events if e["type"] == "text"] == [original]
    assert not supervisor.calls
    assert tc.get_goal_eval_outcome()["review_status"] == "APPROVED"
    assert tc.get_goal_eval_outcome()["goal_status"] == "UNKNOWN"


@pytest.mark.parametrize("raw", ["", "{}", "```json\n{\"achieved\":true}\n```", "모델 오류", "[]",
                                  '{"status":"CONTINUE","reason":"더 진행"}'])
def test_empty_or_malformed_judgment_never_passes(supervisor, monkeypatch, raw):
    monkeypatch.setattr("final_evaluator.invoke", lambda *a, **kw: raw)
    events = finish(supervisor, "원래 결과")
    assert events[-1]["evaluation"]["review_status"] != "APPROVED"
    assert events[-1]["content"].startswith("원래 결과")
    assert tc.get_goal_eval_outcome()["goal_status"] == "UNKNOWN"
    assert tc.get_goal_eval_outcome()["review_status"] == "UNKNOWN"


def test_unread_tail_is_supplied_and_its_defect_can_fail_evaluation(supervisor, monkeypatch):
    def evaluate(prompt, **kwargs):
        assert "뒤쪽 중요한 오류" in prompt
        return "NOT_ACHIEVED\nSEVERITY: 2\n뒤쪽 중요한 오류를 고쳐라"
    monkeypatch.setattr("consciousness_agent.system_ai_call", evaluate)
    supervisor.config["max_repairs"] = 0
    events = finish(supervisor, "x" * 24000 + "뒤쪽 중요한 오류")
    assert events[-1]["evaluation"]["review_status"] != "APPROVED"
    assert tc.get_goal_eval_outcome()["goal_status"] == "UNKNOWN"
    assert tc.get_goal_eval_outcome()["review_status"] == "REWORK"


def test_long_response_is_evaluated_without_page_read_tools(supervisor, monkeypatch):
    def evaluate(prompt, **kwargs):
        assert "끝</block>" in prompt
        assert kwargs["role"] == "evaluate"
        return "ACHIEVED"
    monkeypatch.setattr("consciousness_agent.system_ai_call", evaluate)
    text = "원문" * 21000 + "끝"
    assert finish(supervisor, text)[-1]["content"] == text


def test_patch_is_atomic_and_rejects_stale_hash_and_version(tmp_path):
    store = TurnStore(tmp_path)
    store.put_response("A" * 4000)
    b = store.blocks
    with pytest.raises(ValueError):
        store.patch(1, [{"id": "0", "hash": b[0]["hash"], "text": "yes"},
                        {"id": "1", "hash": "stale", "text": "no"}])
    assert store.text == "A" * 4000
    store.patch(1, [{"id": "0", "hash": b[0]["hash"], "text": "new"}])
    with pytest.raises(ValueError):
        store.patch(1, [{"id": "1", "hash": b[1]["hash"], "text": "stale"}])


def test_real_boundary_returns_instruction_before_side_effect(supervisor, monkeypatch):
    monkeypatch.setattr("supervisor_runtime.invoke", lambda c, *a, **kw:
                        verdict(c, "REWORK", instruction="같은 실패를 재시도하지 말고 원인을 확인하세요"))
    execute = wrap(supervisor._execute)
    for _ in range(3):
        execute("inspect", {"same": True})
    assert len(supervisor.calls) == 3
    supervisor.tick()  # 관찰은 watcher가 한다. 실행 경계는 모델을 기다리지 않는다.
    blocked = json.loads(execute("inspect", {"side_effect": True}))
    assert blocked["not_executed"] is True
    assert blocked["supervisor_instruction"]["instruction"]
    assert len(supervisor.calls) == 3
    execute("inspect", {"different": True})
    assert len(supervisor.calls) == 4
    assert supervisor.reviews == 1


def test_silent_active_tool_does_not_wake_supervisor_by_elapsed_time(supervisor, monkeypatch):
    """도구가 조용히 오래 돈다는 것만으로는 의식을 부르지 않는다(2026-11-17, 에피소드 6178). 경과 시간은 일하는
    명령과 서 있는 명령을 가르지 못한다. 살아 있는지는 몸이 쥔 명령의 신호로 실행자가 본다. 뒤 작업(job)의
    기록이 멈춘 경우는 지금처럼 job_stalled 로 본다."""
    calls = []
    monkeypatch.setattr("supervisor_runtime.invoke", lambda c, *a, **kw:
                        calls.append(kw["phase"]) or verdict(c, "CONTINUE"))
    supervisor._start("slow_voice_job", {})
    supervisor.tick(supervisor.last_progress + 181)
    supervisor.tick(supervisor.last_progress + 3600)
    assert calls == [] and supervisor.trigger == ""


def test_manager_observation_does_not_trigger_recursive_review(supervisor):
    manager_tool(supervisor, {"op": "state"})
    manager_tool(supervisor, {"op": "state"})
    manager_tool(supervisor, {"op": "state"})
    assert supervisor.trigger == ""
    assert not supervisor.recent


def test_manager_tool_has_budget_and_exclusive_ownership(supervisor):
    key = supervisor._start("production", {})
    assert not manager_tool(supervisor, {"op": "execute", "name": "inspect", "input": {}})["success"]
    assert not supervisor.calls
    supervisor._finish(key, "done")
    supervisor.executor_paused = True
    assert manager_tool(supervisor, {"op": "execute", "name": "inspect", "input": {}})["success"]
    assert len(supervisor.calls) == 1
    supervisor.tools_used = supervisor.config["max_tools_total"] - supervisor.config["final_tool_reserve"]
    assert not manager_tool(supervisor, {"op": "state"})["success"]
    supervisor.finalizing = True
    assert manager_tool(supervisor, {"op": "state"})["success"]


def test_same_agent_two_tasks_and_closed_alias_do_not_collide(supervisor, tmp_path):
    other = Supervisor(supervisor.runner, "다른 목표", [], "worker", "other-task",
                       {"tick_s": 1000}, directory=tmp_path / "other")
    try:
        assert current("worker", supervisor.task) is supervisor
        assert current("worker", "other-task") is other
        other.close()
        assert current("worker", "other-task") is None
        assert current("worker", supervisor.task) is supervisor
    finally:
        other.close()


def test_job_watch_liveness_is_not_progress_and_reads_incrementally(tmp_path):
    path = tmp_path / "job.log"
    path.write_text('PROGRESS {"phase":"generate","completed":2,"total":8}\n')
    job = JobWatch(path, now=0)
    assert job.poll(1)["changed"]
    with path.open("a") as stream:
        stream.write("heartbeat alive\n")
    observed = job.poll(90)
    assert observed["stalled_s"] == 89 and observed["silent_s"] == 0
    assert not observed["changed"]
    with path.open("a") as stream:
        stream.write('PROGRESS {"phase":"generate","completed":3,"total":8}\n')
    assert job.poll(91)["units"] == [3, 8]
    assert job.poll(92)["stalled_s"] == 1


def test_mcp_bridge_restores_scope_and_supervisor_cannot_bypass_workbench(supervisor):
    from api_supervision import dispatch
    original = tc.get_current_agent_id()
    supervisor.call_deadline = time.monotonic() + 60
    result = dispatch(supervisor.supervisor_id, supervisor.task, {"op": "state"})
    assert result["success"]
    assert tc.get_current_agent_id() == original
    with tc.actor_context(agent_id=supervisor.supervisor_id):
        blocked = json.loads(supervisor.run_tool("execute_ibl", {}, lambda: pytest.fail("bypass")))
    assert blocked["not_executed"]


def test_stale_response_approval_is_unknown(supervisor, monkeypatch):
    def invoke(c, *args, **kwargs):
        old = verdict(c)
        block = c.store.blocks[0]
        c.store.patch(1, [{"id": "0", "hash": block["hash"], "text": "changed"}])
        c.store.read_response(mark=True)
        return old
    monkeypatch.setattr("final_evaluator.invoke", invoke)
    assert finish(supervisor, "original")[-1]["evaluation"]["review_status"] != "APPROVED"


def test_real_aiagent_role_uses_same_tools_but_separate_identity(supervisor, monkeypatch):
    from providers.base import ProviderMetrics
    from supervisor_runtime import invoke
    providers = []

    class Provider:
        is_ready = True

        def __init__(self, **kwargs):
            self.metrics = ProviderMetrics()
            self._client = None
            self.kwargs = kwargs
            providers.append(self)

        def init_client(self):
            pass

        def process_message_stream(self, message, history, images, execute_tool, cancel_check):
            assert tc.get_current_agent_id() == supervisor.supervisor_id
            assert self.agent_role == "consciousness"
            assert self.kwargs["tools"][0]["name"] == "supervision"
            result = execute_tool("supervision", {"op": "execute", "name": "inspect", "input": {"probe": 1}},
                                  supervisor.project_path, supervisor.supervisor_id)
            assert json.loads(result)["success"]
            yield {"type": "tool_result", "name": "supervision", "result": result}
            yield {"type": "final", "content": '{"task_framing":"확인한 사실로 계획"}'}

    monkeypatch.setattr("providers.get_provider", lambda name, **kw: Provider(**kw))
    monkeypatch.setattr("model_resolver.resolve", lambda role: {"provider": "openai", "model": "fake", "api_key": ""})
    supervisor.executor_paused = True
    answer = invoke(supervisor, "기존 inspect 도구로 확인", phase="plan")
    assert json.loads(answer)["task_framing"] == "확인한 사실로 계획"
    assert supervisor.calls[0][2]["agent_id"] == supervisor.owner
    assert providers[0].disable_session_persistence is True
    assert tc.get_current_agent_id() == supervisor.owner


@pytest.mark.parametrize("lane", ["THINK", "EXECUTE", "HIGH_RECALL", "NO_FRAMING", "NO_CRITERIA", "CONTEXT_UPDATE"])
@pytest.mark.parametrize("signal", ["read", "write", "failed", "unknown"])
@pytest.mark.parametrize("supervised", [False, True])
@pytest.mark.parametrize("independent_review", [False, True])
def test_real_pipeline_suppresses_draft_and_fast_lane_has_no_supervisor_call(supervisor, monkeypatch, lane, signal, supervised, independent_review):
    from agent_pipeline import CognitivePipelineMixin
    from pathlib import Path
    calls = []
    trace = []
    monkeypatch.setattr("episode_logger.record_trajectory_event", lambda kind, data: trace.append((kind, data)))

    class Runner(CognitivePipelineMixin):
        config = {"name": "worker"}
        project_path = Path(supervisor.project_path)
        _associate = associative_recall.stub()
        _decide_request_type = lambda *a: ("EXECUTE" if lane == "HIGH_RECALL" else "THINK" if lane in {"NO_FRAMING", "NO_CRITERIA"} else lane,
                                          "[self:time]" if lane == "HIGH_RECALL" else None)
        _run_consciousness_or_reuse = lambda *a: None if lane == "NO_FRAMING" else {"task_framing": "문제", "independent_review": independent_review, "achievement_criteria": "" if lane == "NO_CRITERIA" else "기준"}
        _consciousness_clarification = lambda *a: None
        _extract_achievement_criteria = lambda *a: "" if lane == "NO_CRITERIA" else "기준"
        _run_goal_evaluation_stream = lambda self, **kw: calls.append(1) or iter(())
        _load_role = lambda self: ""
        _build_system_prompt_split = lambda *a: ("stable", "")
        _apply_consciousness_to_history = lambda self, history, co: history
        _after_response_async = lambda *a, **kw: None

    def stream(**kwargs):
        code = '[self:write]{path:"fixture.txt",content:"fixture"}' if signal == "write" else '[self:time]'
        name = "native_fixture" if signal == "unknown" else "mcp__indiebizos__execute_ibl"
        result = json.dumps({"success": signal != "failed", **({"error": "fixture failure"} if signal == "failed" else {})})
        for i in range(3):
            yield {"type": "tool_start", "id": str(i), "name": name, "input": {"code": code}}
            if signal != "unknown":
                supervisor.run_tool(name, {"code": code}, lambda: result)
            yield {"type": "tool_result", "id": str(i), "name": name, "result": result, "is_error": signal == "failed"}
        yield {"type": "text", "content": "사용자 응답"}
        yield {"type": "final", "content": "사용자 응답"}

    runner = Runner()
    runner.ai = supervisor.runner.ai
    runner.ai._provider = None
    runner.ai.process_message_stream = stream
    supervisor.runner = runner
    if not supervised:
        monkeypatch.setattr("supervision_bus.current", lambda *a, **kw: None)
    monkeypatch.setattr("final_evaluator.invoke", lambda c, *a, **kw: calls.append(1) or verdict(c))
    supervisor.enabled = False
    tc.set_goal_eval_outcome(True, status="ACHIEVED", goal_status="ACHIEVED", response_hash="prior-response")
    events = list(runner._cognitive_stream_body("질문", []))
    assert not [e for e in events if e["type"] == "error"], events
    assert [e["content"] for e in events if e["type"] == "text"] == ["사용자 응답"]
    reviewed = lane in {"THINK", "NO_CRITERIA"} and independent_review
    assert len(calls) == int(reviewed)
    if not reviewed:
        outcome = next(e['evaluation'] for e in events if e['type'] == 'final')
        assert outcome['review_status'] == 'NOT_RUN' and outcome['goal_status'] == 'UNKNOWN'
    expected = {"path": "goal_eval", **({"supervised": True} if supervised else {})} if reviewed else {"path": "none"}
    assert ("cognition.evaluation", expected) in trace


@pytest.mark.parametrize("enabled,task,agent,reason", [
    (False, "t", "a", "disabled"), (True, "", "a", "no_task"),
    (True, "t", "", "no_agent"), (True, "t", "a", "available"),
])
def test_supervisor_selection_reports_reason_without_creating_fallback_identity(monkeypatch, enabled, task, agent, reason):
    import conscious_supervisor as module
    events = []
    monkeypatch.setattr("world_pulse._load_config", lambda: {"conscious_supervisor": {"enabled": enabled}})
    monkeypatch.setattr(tc, "get_current_agent_id", lambda: agent)
    monkeypatch.setattr(tc, "get_current_task_id", lambda: task)
    monkeypatch.setattr(module, "Supervisor", lambda *a: "controller")
    monkeypatch.setattr("episode_logger.record_trajectory_event", lambda kind, data: events.append((kind, data)))
    result = module.open_supervisor(SimpleNamespace(ai=SimpleNamespace(agent_id=agent)), "private", [])
    assert result == ("controller" if reason == "available" else None)
    assert events == [("cognition.supervisor_selected", {"reason": reason, "enabled": reason == "available"})]


def test_same_poll_with_elapsed_numbers_is_not_progress(supervisor):
    initial = supervisor.last_progress
    for i in range(3):
        key = supervisor._start("status", {})
        supervisor._finish(key, {"items": [{"job_id": "j", "status": "running", "duration_ms": i * 1000}]})
    assert supervisor.last_progress == initial
    assert supervisor.trigger == ""
    assert supervisor.repeats == 1  # 결과가 다르다. 시간 변화만으로 진척이라 보고하지도 않는다.


def test_alternating_retry_and_inspection_reaches_existing_review(supervisor, monkeypatch):
    """조회 성공이 같은 전송 실패를 번갈아 덮어도 순환을 검토한다."""
    seen = []
    monkeypatch.setattr(supervisor, "review", seen.append)
    for _ in range(3):
        key = supervisor._start("send", {"document": "report"})
        supervisor._finish(key, "destination unavailable", error=True)
        key = supervisor._start("inspect", {"destination": "archive"})
        supervisor._finish(key, {"reachable": False})
    assert supervisor.failures == 0  # 순차 실패 계수와는 독립이다.
    assert supervisor.trigger == "unchanged_repeat"
    supervisor.tick(time.monotonic())
    assert seen == ["unchanged_repeat"]


def test_cycle_review_retires_after_changed_result(supervisor):
    for _ in range(3):
        for name in ("inspect_queue", "inspect_worker"):
            supervisor._finish(supervisor._start(name, {}), "waiting")
    assert supervisor.trigger == "unchanged_repeat"
    conditions = supervisor.review_conditions("unchanged_repeat")
    supervisor._finish(supervisor._start("inspect_queue", {}), "completed")
    assert supervisor.trigger == ""
    assert not supervisor.conditions_valid(conditions)


def test_changing_work_and_explicit_progress_do_not_accumulate_cycles(supervisor):
    for count in range(5):
        supervisor._finish(supervisor._start("inspect_queue", {}), {"completed": count})
        supervisor._finish(supervisor._start("inspect_worker", {}), "running")
        assert supervisor.trigger == ""
    for count in range(5):
        supervisor.progress({"page_written": count})
        for name in ("inspect_queue", "inspect_worker"):
            supervisor._finish(supervisor._start(name, {}), "running")
        assert supervisor.trigger == ""


def test_explicit_progress_invalidates_pending_cycle_review(supervisor):
    for _ in range(3):
        supervisor._finish(supervisor._start("inspect", {}), "waiting")
    conditions = supervisor.review_conditions("unchanged_repeat")
    supervisor.progress({"files_written": 1})
    assert supervisor.trigger == ""
    assert not supervisor.conditions_valid(conditions)
    supervisor._finish(supervisor._start("inspect", {}), "waiting")
    assert supervisor.repeats == 1


def test_changing_inputs_and_long_history_preserve_bounded_cycle_detection(supervisor):
    for page in range(30):
        supervisor._finish(supervisor._start("read_page", {"page": page}), "empty")
    assert supervisor.trigger == ""
    assert len(supervisor.tool_observations) == 24
    for _ in range(3):
        for name in ("read_queue", "read_worker", "read_destination"):
            supervisor._finish(supervisor._start(name, {}), "waiting")
    assert supervisor.trigger == "unchanged_repeat"


def test_verdict_from_before_real_progress_is_not_delivered(supervisor, monkeypatch):
    active = supervisor._start("inspect", {"target": "stalled"})
    def invoke(c, *args, **kwargs):
        c._finish(active, "recovered")
        return trigger_verdict(c, "예전 작업을 다시 시작하라")
    monkeypatch.setattr("supervisor_runtime.invoke", invoke)
    supervisor.review("tool_stalled")
    assert supervisor.pending is None
    assert "decision.stale" in (supervisor.store.directory / "events.jsonl").read_text()


def test_job_completion_comes_from_runner_row(tmp_path):
    path = tmp_path / "job.log"
    path.write_text("프로그램의 평범한 출력\n")
    (tmp_path / "jobs").mkdir()
    (tmp_path / "jobs/job.json").write_text('{"status":"done","runner_pid":123}')
    state = JobWatch(path, now=0).poll(2)
    assert state["phase"] == "complete" and state["job_status"] == "done"


def test_known_long_job_does_not_spend_periodic_review_budget(supervisor, monkeypatch, tmp_path):
    path = tmp_path / "voice.log"
    path.write_text('PROGRESS {"phase":"model-load","stall_after_s":1200}\n')
    job = JobWatch(path, now=supervisor.started)
    job.poll(supervisor.started)
    supervisor.jobs[str(path)] = job
    supervisor.progress({"phase": "model-load"})
    monkeypatch.setattr("supervisor_runtime.invoke", lambda *a, **kw: pytest.fail("정상적인 적재 대기 중 의식 낭비"))
    supervisor.tick(supervisor.started + 800)
    assert supervisor.reviews == 0


def test_cli_profiles_limit_manager_and_install_execution_boundary():
    from providers.claude_code import ClaudeCodeProvider
    from providers.codex import CodexProvider
    claude = ClaudeCodeProvider(api_key="", model="test", system_prompt="supervision")
    claude._binary_path = "claude"
    claude.agent_role = "consciousness"
    cmd = claude._build_command(mcp_config_path="/tmp/mcp.json")
    assert cmd[cmd.index("--tools") + 1] == "Read"
    assert "mcp__indiebizos__supervision" in cmd[cmd.index("--allowed-tools") + 1]
    hooks = claude.native_hook_settings()["hooks"]["PreToolUse"]
    assert any("supervision_hook.py" in h["hooks"][0]["command"] for h in hooks)
    codex = CodexProvider(api_key="", model="test", system_prompt="supervision")
    codex._binary_path = "codex"
    codex.agent_role = "consciousness"
    cmd = codex._build_command(mcp_config_path="http")
    assert "--dangerously-bypass-approvals-and-sandbox" not in cmd
    assert cmd[cmd.index("--sandbox") + 1] == "read-only"
    assert 'approval_policy="never"' in cmd
    assert 'mcp_servers.indiebizos.enabled_tools=["supervision"]' in cmd
    assert 'mcp_servers.indiebizos.tools.supervision.approval_mode="approve"' in cmd


def test_codex_workbench_permission_is_role_and_transport_scoped(monkeypatch):
    from providers.codex import CodexProvider
    monkeypatch.setattr("providers.codex._stdio_bridge_command", lambda: ["python", "mcp_server.py"])
    codex = CodexProvider(api_key="", model="test", system_prompt="supervision")
    codex._binary_path = "codex"
    approval = 'mcp_servers.indiebizos.tools.supervision.approval_mode="approve"'
    for transport in ("http", "stdio"):
        codex.agent_role = "consciousness"
        assert approval in codex._build_command(mcp_config_path=transport, resume_session_id="session")
        assert approval not in codex._build_command(mcp_config_path=transport, tools_mode="none")
        codex.agent_role = "execution"
        command = codex._build_command(mcp_config_path=transport)
        assert approval not in command
        assert not any("enabled_tools" in part for part in command)
    codex.agent_role = "consciousness"
    assert approval not in codex._build_command()


def test_observation_does_not_hold_native_or_api_boundary(supervisor, monkeypatch):
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()

    def review(c, *args, **kwargs):
        entered.set()
        assert release.wait(3)
        return verdict(c, "CONTINUE", instruction="불필요한 지시")

    monkeypatch.setattr("supervisor_runtime.invoke", review)
    thread = threading.Thread(target=lambda: supervisor.review("tool_stalled"))
    thread.start()
    assert entered.wait(2)
    result = []

    def execute():
        assert supervisor.boundary() is None
        result.append(supervisor.run_tool("inspect", {}, lambda: "completed"))
        finished.set()

    worker = threading.Thread(target=execute)
    worker.start()
    try:
        assert finished.wait(1), "관찰 모델을 기다리느라 실제 도구가 멈췄다"
        assert result == ["completed"]
    finally:
        release.set()
        thread.join(3)
        worker.join(3)
    journal = (supervisor.store.directory / "events.jsonl").read_text()
    assert "decision.stale" not in journal  # CONTINUE는 진척 후에도 폐기할 개입이 없다.
    assert supervisor.pending is None


def test_start_announcement_cannot_invalidate_intervention(supervisor, monkeypatch):
    def review(c, *args, **kwargs):
        c.observe_native({"type": "tool_start", "id": "next", "name": "Bash", "input": {}})
        return verdict(c, "REWORK", instruction="정체 원인을 확인")

    monkeypatch.setattr("supervisor_runtime.invoke", review)
    supervisor.review("tool_stalled")
    assert '정체 원인을 확인' in supervisor.boundary()["instruction"]
    assert "decision.stale" not in (supervisor.store.directory / "events.jsonl").read_text()


def test_progress_after_review_before_delivery_retires_old_instruction(supervisor, monkeypatch):
    monkeypatch.setattr("supervisor_runtime.invoke", lambda c, *a, **kw: trigger_verdict(c, "재시도"))
    key = supervisor._start("inspect", {})
    supervisor.review("tool_stalled")
    supervisor._finish(key, "recovered")
    assert supervisor.boundary() is None
    assert supervisor.pending is None


@pytest.mark.parametrize("elapsed", [500, 1800, 7200])
@pytest.mark.parametrize("state", ["progressing", "drafting", "single_failure"])
def test_elapsed_time_alone_never_starts_review(supervisor, monkeypatch, elapsed, state):
    seen = []
    monkeypatch.setattr("supervisor_runtime.invoke", lambda *a, **kw: (seen.append(kw) or '{"status":"CONTINUE","reason":"독립 처리 병렬 실행 중"}'))
    # 이전 설치의 설정이 남아 있어도 정상 실행/답변 작성을 주기적으로 검토하지 않는다.
    supervisor.config["long_task_s"] = 480
    key = supervisor._start("inspect", {})
    supervisor._finish(key, "progress" if state != "single_failure" else "failed",
                       error=state == "single_failure")
    now = supervisor.started + elapsed
    if state == "progressing":
        supervisor.last_progress = now - 10
        key = supervisor._start("inspect", {"target": "next source"})
        supervisor.active[key]["started"] = now - 10
    supervisor.tick(now)
    assert supervisor.reviews == 0
    supervisor.tick(now + 1)
    assert not seen


@pytest.mark.parametrize("failure", [False, True])
def test_failure_and_repeat_still_start_review_before_eight_minutes(supervisor, monkeypatch, failure):
    seen = []
    monkeypatch.setattr("supervisor_runtime.invoke", lambda c, prompt, **kw:
                        seen.append(json.loads(prompt)["trigger"]) or verdict(c, "CONTINUE"))
    for _ in range(2 if failure else 3):
        key = supervisor._start("inspect", {"target": "same"})
        supervisor._finish(key, "same result", error=failure)
    supervisor.tick(supervisor.started + 10)
    assert seen == ["repeated_failure" if failure else "unchanged_repeat"]
    assert supervisor.reviews == 1


@pytest.mark.parametrize("failure", [False, True])
def test_background_failure_and_stall_still_start_review(supervisor, monkeypatch, tmp_path, failure):
    seen = []
    monkeypatch.setattr("supervisor_runtime.invoke", lambda c, prompt, **kw:
                        seen.append(json.loads(prompt)["trigger"]) or verdict(c, "CONTINUE"))
    path = tmp_path / "render.log"
    path.write_text('PROGRESS {"phase":"generate","completed":1,"total":10}\n')
    job = JobWatch(path, now=supervisor.started)
    job.poll(supervisor.started)
    supervisor.jobs[str(path)] = job
    if failure:
        (tmp_path / "jobs").mkdir()
        (tmp_path / "jobs/render.json").write_text('{"status":"failed"}')
    supervisor.tick(supervisor.started + (10 if failure else 181))
    assert seen == ["job_failed" if failure else "job_stalled"]


@pytest.mark.parametrize("exit_code", [0, 1, -1])
def test_finished_script_receipt_is_not_a_stalled_job(supervisor, monkeypatch, tmp_path, exit_code):
    monkeypatch.setattr("runtime_utils.get_base_path", lambda: tmp_path)
    monkeypatch.setattr("supervisor_runtime.invoke", lambda *a, **kw: pytest.fail("완료 로그를 감독함"))
    path = tmp_path / "data/script_runs/done.log"
    path.parent.mkdir(parents=True)
    path.write_text(f'# script exit={exit_code} 66ms\nArticle 2026/10 generate models\n--- stderr ---\n')
    # 같은 경로가 실행 중에 먼저 발견됐어도 완료 영수증은 감시를 끝낸다.
    supervisor._discover_jobs({"log": str(path), "status": "running"})
    assert str(path) in supervisor.jobs
    receipt = {"success": exit_code == 0, "log": str(path), "exit_code": exit_code}
    supervisor._discover_jobs(json.dumps({"value": {"results": [receipt]}}))
    assert str(path) not in supervisor.jobs
    supervisor.tick(supervisor.started + 200)
    assert supervisor.reviews == 0


def test_pending_receipt_with_no_exit_code_keeps_job_watch(supervisor, monkeypatch, tmp_path):
    monkeypatch.setattr("runtime_utils.get_base_path", lambda: tmp_path)
    path = tmp_path / "data/script_runs/pending.log"
    supervisor._discover_jobs({"log": str(path), "exit_code": None, "status": "running"})
    assert str(path) in supervisor.jobs


def test_explicit_milestone_still_requests_review(supervisor, monkeypatch):
    seen = []
    monkeypatch.setattr("supervisor_runtime.invoke", lambda c, prompt, **kw:
                        seen.append((json.loads(prompt)["trigger"], c.executor_paused))
                        or verdict(c, "CONTINUE"))
    result = {"supervision_checkpoint": {"reason": "검토가 필요한 중간 산출물"}}
    assert supervisor.run_tool("inspect", {}, lambda: result) == result
    assert seen == [("milestone", True)]


def test_manager_state_is_delta_and_cannot_consume_job_progress(supervisor, tmp_path):
    path = tmp_path / "job.log"
    path.write_text('PROGRESS {"phase":"generate","completed":1,"total":4}\n')
    job = JobWatch(path)
    supervisor.jobs[str(path)] = job
    full = supervisor.state()
    assert "original_goal" in full
    delta = manager_tool(supervisor, {"op": "state"})["result"]
    assert not delta["changed"] and "original_goal" not in delta
    assert job.offset == 0  # 상태 조회는 로그를 소비하지 않는다.
    supervisor.tick()
    delta = manager_tool(supervisor, {"op": "state"})["result"]
    assert delta["changed"] and delta["jobs"][0]["units"] == [1, 4]


def test_cli_partial_usage_updates_budget_without_double_counting(supervisor, monkeypatch):
    from providers.claude_code import ClaudeCodeProvider
    from providers.base import ProviderMetrics
    from supervisor_runtime import UsageSnapshots
    provider = object.__new__(ClaudeCodeProvider)
    provider.model = "test"
    provider._note_model_round = lambda *a: None
    snapshots = UsageSnapshots(supervisor)
    provider.usage_snapshot_callback = snapshots.observe
    supervisor.call_metrics = ProviderMetrics()
    supervisor.config.update(max_input_tokens=1000, final_input_reserve=200)
    first = {"id": "msg-1", "usage": {"input_tokens": 100, "output_tokens": 5,
                                        "cache_read_input_tokens": 500, "cache_creation_input_tokens": 100}}
    provider._observe_response(first)
    provider._observe_response(first)  # 같은 응답의 다른 content block
    assert supervisor.call_usage["input"] == 700
    assert supervisor.model_budget_available()
    provider._observe_response({"id": "msg-2", "usage": {"input_tokens": 110, "output_tokens": 3}})
    assert not supervisor.model_budget_available()  # CLI 마지막 result 이전에 중단 조건 도달
    snapshots.reconcile(supervisor.call_metrics, 10)
    snapshots.reconcile(supervisor.call_metrics, 10)
    assert supervisor.call_metrics.total_input_tokens == 810
    assert supervisor.call_metrics.total_output_tokens == 8
    assert supervisor.call_metrics.total_requests == 1
    assert supervisor.call_metrics.total_cache_read_tokens == 500


def test_executor_state_read_does_not_advance_managers_cursor(supervisor):
    baseline = supervisor.state()["cursor"]
    key = supervisor._start("inspect", {})
    supervisor._finish(key, "new evidence")
    # 지금 actor는 실행자. 감독 모델이 아직 못 본 변경을 읽음으로 표시하면 안 된다.
    result = json.loads(supervisor.tool({"op": "state"}))
    assert result["success"] and supervisor.state_cursor == baseline
    delta = manager_tool(supervisor, {"op": "state"})["result"]
    assert any(e["kind"] == "tool.finished" for e in delta["events"])


def test_cli_final_totals_are_not_added_again_to_snapshots(supervisor):
    from providers.base import ProviderMetrics
    from supervisor_runtime import UsageSnapshots
    snapshots = UsageSnapshots(supervisor)
    snapshots.observe("m", {"input": 500, "output": 5})
    metrics = ProviderMetrics()
    metrics.record_usage(20, {"input_tokens": 520, "output_tokens": 8})
    snapshots.reconcile(metrics, 20)
    assert metrics.total_input_tokens == 520 and metrics.total_requests == 1


def test_supervisor_mcp_results_are_not_logged_as_native_reads(supervisor, monkeypatch):
    from providers.base import ProviderMetrics
    from supervisor_runtime import invoke

    class Agent:
        def __init__(self, *args, **kwargs):
            self._provider = SimpleNamespace(metrics=ProviderMetrics())
            self.model, self.provider_name = "test", "test"

        def process_message_stream(self, *args, **kwargs):
            yield {"type": "tool_start", "id": "mcp-1", "name": "mcp__indiebizos__supervision"}
            yield {"type": "tool_result", "id": "mcp-1", "name": "", "result": "already logged"}
            yield {"type": "tool_start", "id": "read-1", "name": "Read"}
            yield {"type": "tool_result", "id": "read-1", "name": "", "result": "actual native evidence"}
            yield {"type": "final", "content": "{}"}

    monkeypatch.setattr("ai_agent.AIAgent", Agent)
    monkeypatch.setattr("model_resolver.resolve", lambda *a: {})
    invoke(supervisor, "test")
    events = [json.loads(line) for line in (supervisor.store.directory / "events.jsonl").read_text().splitlines()]
    native = [e for e in events if e["kind"] == "model.native_tool"]
    assert len(native) == 2 and all(e["name"] == "Read" for e in native)


def test_manager_errors_are_typed_and_counted_in_whole_turn_cost(supervisor):
    supervisor.executor_paused = True
    supervisor._execute = lambda *a, **kw: json.dumps({"requires_approval": True, "command": "probe"})
    result = manager_tool(supervisor, {"op": "execute", "name": "inspect", "input": {}})
    assert result["success"] is False
    assert isinstance(result["result"], dict)
    key = supervisor._start("Bash", {})
    supervisor._finish(key, "denied", error=True)
    summary = supervisor.store.cost_summary(10)
    assert summary["supervisor_tool_failures"] == 1
    assert summary["execution_calls"] == 1 and summary["execution_failures"] == 1
    assert summary["wall_s"] == 10


def test_supervisor_action_contract_comes_from_registry():
    from supervisor_runtime import action_schema
    schema = action_schema("self:list")
    assert schema["action"] == "self:list"
    assert "path" in json.dumps(schema["definition"])
    assert schema["definition"]


@pytest.mark.parametrize("revision", [None, {"broken_assumption": "파일 없음"}])
def test_plan_and_reframe_use_planning_contract_without_review_fields(supervisor, monkeypatch, revision):
    import supervisor_runtime as runtime

    calls = []
    monkeypatch.setattr(runtime, "invoke", lambda *a, **kw: calls.append(kw) or "{}")
    # 중간 감독 문구가 바뀌어도 계획 호출에 섞이지 않는다.
    monkeypatch.setattr(runtime, "ROLE_PROMPT", "감독 전용 규칙 REWORK repair_scope instruction")
    assert supervisor.plan("사용자 입력", "계획 JSON 계약", revision) == "{}"
    prompt = calls[0]["planning_prompt"]
    assert prompt.startswith("계획 JSON 계약")
    assert "tool:도구이름" in prompt and "ibl:node:action" in prompt
    assert "계획 JSON 형식" in prompt
    assert "REWORK" not in prompt and "repair_scope" not in prompt
    assert "감독 전용 규칙" not in prompt
    assert calls[0]["phase"] == ("reframe" if revision else "plan")


@pytest.mark.parametrize("stop_kind", ["budget", "empty_response"])
def test_reframe_call_skip_survives_consciousness_pipeline(supervisor, monkeypatch, capsys, stop_kind):
    """실제 재규정→인지 믹스인→의식→호출 관문 왕복에서 생략과 빈 응답을 구분한다."""
    import consciousness_agent as consciousness
    import supervisor_runtime
    from cognitive_consciousness import CognitiveConsciousnessMixin

    agent = consciousness.ConsciousnessAgent.__new__(consciousness.ConsciousnessAgent)
    agent._provider = SimpleNamespace(is_ready=True)
    agent._prompt = agent._supervisor_prompt = "계획 JSON"
    monkeypatch.setattr(agent, "_reload_prompt_if_changed", lambda: None)
    monkeypatch.setattr(agent, "_build_input", lambda *a, **kw: "원래 요청과 깨진 전제")
    monkeypatch.setattr(consciousness, "get_consciousness_agent", lambda: agent)
    monkeypatch.setattr(consciousness, "get_world_pulse_text", lambda: "")
    monkeypatch.setattr("supervision_bus.current", lambda *a, **kw: supervisor)
    # 생략 시험에서는 모델 생성조차 없어야 한다.
    monkeypatch.setattr("ai_agent.AIAgent", lambda *a, **kw: pytest.fail("생략된 모델을 생성함"))
    runner = supervisor.runner
    runner.config = {"name": "worker"}
    runner._load_role = lambda: ""
    runner._get_available_tools = lambda: []
    runner._log = lambda *a: None
    runner._run_consciousness = CognitiveConsciousnessMixin._run_consciousness.__get__(runner)
    framing = dict(supervisor.framing)
    context = tc.snapshot()
    if stop_kind == "budget":
        supervisor.phase_usage["plan"] = {"input": supervisor.config["max_input_tokens"], "output": 0}
    else:
        monkeypatch.setattr(supervisor_runtime, "invoke", lambda *a, **kw: "")

    result = json.loads(supervisor.reframe({"broken_assumption": "파일이 존재한다", "evidence": "파일 없음"}))

    assert result["revised"] is False
    assert supervisor.framing == framing
    assert tc.snapshot() == context and supervisor.phase == "execute"
    from episode_logger import _current_role
    assert _current_role.get("") == ""
    output = capsys.readouterr().out
    if stop_kind == "empty_response":
        assert "새 규정을 내지 못했다" in result["reason"]
        assert "model_called" not in result and "stop_kind" not in result
        assert "JSON 파싱 실패" in output
    else:
        assert result["model_called"] is False and result["stop_kind"] == stop_kind
        assert "호출 생략" in result["reason"]
        assert ("예산" if stop_kind == "budget" else "횟수 상한") in result["reason"]
        assert "기존 목표·권한" in result["directive"]
        assert "깨진 전제에 의존하지 않는" in result["directive"]
        assert "JSON 파싱 실패" not in output and "AI 응답 수신" not in output


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))


def test_requested_reframe_is_not_blocked_by_automatic_review_count(supervisor, monkeypatch):
    supervisor.reviews = supervisor.config['max_reviews']
    calls = []
    monkeypatch.setattr('supervisor_runtime.invoke', lambda *a, **kw: calls.append(kw['phase']) or '{}')
    assert supervisor.plan('관측에 맞춰 수정', '계획', revision='new evidence') == '{}'
    assert calls == ['reframe']


@pytest.mark.parametrize('wrapped', [False, True])
@pytest.mark.parametrize('busy', [False, True])
def test_reframe_allows_http_reentry_without_unlocking_other_execution(supervisor, wrapped, busy):
    """모델 대기 중 별도 HTTP 스레드의 상태/도구 왕복; 실제 업무가 남으면 실행 거절."""
    from concurrent.futures import ThreadPoolExecutor
    from api_supervision import dispatch
    active = supervisor._start('other_work', {}) if busy else None
    pool = ThreadPoolExecutor(max_workers=1)
    seen = []

    def model(*args, **kwargs):
        supervisor.phase = 'reframe'
        supervisor.call_deadline = time.monotonic() + 20
        # 같은 RLock을 다른 스레드가 실제로 얻어야 성공하는 검사다.
        state = pool.submit(dispatch, supervisor.supervisor_id, supervisor.task,
                            {'op': 'state'}).result(timeout=2)
        assert state['success']
        blocked = pool.submit(dispatch, supervisor.owner, supervisor.task,
                              {'op': 'execute', 'name': 'inspect'}).result(timeout=2)
        assert not blocked['success']  # 실행자의 감독 도구 권한은 늘지 않는다.
        reply = pool.submit(dispatch, supervisor.supervisor_id, supervisor.task,
                            {'op': 'execute', 'name': 'inspect', 'input': {'read': 'guide'}}).result(timeout=2)
        seen.append(reply)
        denied = supervisor.run_tool('new_work', {}, lambda: pytest.fail('동시 업무 시작'))
        assert json.loads(denied)['not_executed']
        return {'task_framing': '확인한 근거로 수정'}

    supervisor.runner._run_consciousness = model
    payload = {'broken_assumption': '자료 존재', 'evidence': '조회 근거'}
    try:
        call = lambda: supervisor.reframe(payload)
        result = json.loads(supervisor.run_tool('reframe', payload, call) if wrapped else call())
        assert result['revised'] is True
        assert seen[0]['success'] is (not busy)
        assert len(supervisor.calls) == (0 if busy else 1)
        assert supervisor.phase == 'execute' and not supervisor.executor_paused
        assert not supervisor._reframing
        assert supervisor.framing['task_framing'] == '확인한 근거로 수정'
    finally:
        pool.shutdown(wait=True)
        if active:
            supervisor._finish(active, 'done')


@pytest.mark.parametrize('outcome', ['error', 'closed', 'changed'])
def test_reframe_restores_control_and_rejects_late_results(supervisor, outcome):
    old = dict(supervisor.framing)

    def model(*args, **kwargs):
        if outcome == 'error':
            raise RuntimeError('model failed')
        if outcome == 'closed':
            supervisor.close()
        else:
            supervisor.framing = {**old, 'task_framing': '더 최근 사용자 규정'}
        return {'task_framing': '늦게 도착한 규정'}

    supervisor.runner._run_consciousness = model
    result = json.loads(supervisor.reframe({'broken_assumption': 'x', 'evidence': 'y'}))
    assert not result['revised']
    assert supervisor.framing['task_framing'] == ('더 최근 사용자 규정' if outcome == 'changed' else old['task_framing'])
    assert not supervisor.executor_paused and not supervisor._reframing
    assert supervisor.phase == 'execute'


def test_native_call_held_for_an_instruction_is_not_an_executor_failure(supervisor, monkeypatch):
    """CLI는 실행 전 훅이 돌기 전에 시작을 알린다. 훅이 지시를 전하며 세운 호출은 실행이 아니다.

    (2026-11-17, 에피소드 6176: 하네스가 세운 Bash 호출이 실패로 세어지고 의식이 도구 문제로 읽었다.
    API·MCP 통로는 같은 경우 호출을 기록하지 않는다.)
    """
    monkeypatch.setattr("supervisor_runtime.invoke", lambda c, *a, **kw: trigger_verdict(c, "원인을 먼저 확인"))
    supervisor.observe_native({"type": "tool_start", "id": "t1", "name": "Bash", "input": {"command": "false"}})
    supervisor.observe_native({"type": "tool_result", "id": "t1", "result": "Exit code 1", "is_error": True})
    assert supervisor.failures == 1
    supervisor.review("tool_stalled")
    supervisor.observe_native({"type": "tool_start", "id": "t2", "name": "Bash", "input": {"command": "ls"}})
    notice = supervisor.boundary()  # 실행 전 훅이 받아 가는 자리
    assert notice and notice["id"]
    blocked = ("PreToolUse:Bash hook error: [hook]: [의식 개입 — 이 도구는 아직 실행되지 않았습니다] "
               + json.dumps(notice, ensure_ascii=False))
    supervisor.observe_native({"type": "tool_result", "id": "t2", "result": blocked, "is_error": True})

    assert supervisor.failures == 1 and supervisor.trigger != "repeated_failure"
    assert not supervisor.active
    summary = supervisor.store.cost_summary(1)
    assert summary["execution_calls"] == 1 and summary["execution_failures"] == 1
    assert [row["is_error"] for row in supervisor.store.tool_index(limit=10)] == [True]  # 의식이 받는 한 일 목록
    events = [json.loads(line) for line in (supervisor.store.directory / "events.jsonl").read_text().splitlines()]
    held = [event for event in events if event["kind"] == "tool.held"]
    assert len(held) == 1 and held[0]["notice_id"] == notice["id"] and held[0]["name"] == "Bash"

    # 하네스가 전한 지시를 싣지 않은 훅 오류는 그대로 실패다
    supervisor.observe_native({"type": "tool_start", "id": "t3", "name": "Bash", "input": {"command": "ls"}})
    supervisor.observe_native({"type": "tool_result", "id": "t3", "is_error": True,
                               "result": "PreToolUse:Bash hook error: 감독 통로를 확인하지 못해 이번 도구는 실행하지 않았습니다"})
    assert supervisor.failures == 2
    assert supervisor.store.cost_summary(1)["execution_failures"] == 2


@pytest.mark.parametrize("channel", ["tool", "native", "milestone", "correction", "stale"])
def test_review_language_advice_has_its_own_lifetime(supervisor, monkeypatch, channel):
    import supervisor_runtime as runtime

    advice = "두 ID가 같은 수로 읽혔으니 식별자를 범주로 보고 Python 정수로 원문과 대조해 볼 수 있다."
    assert runtime.LANGUAGE_REVIEW in runtime.ROLE_PROMPT and "language_advice" in runtime.ROLE_PROMPT
    correction = channel == "correction"
    decision = verdict(supervisor, "REWORK" if correction else "CONTINUE",
                       language_advice=advice, instruction="출처 확인" if correction else "무시")
    monkeypatch.setattr(runtime, "invoke", lambda *a, **kw: decision)
    if channel != "milestone":
        supervisor.review("milestone", paused=True)
    if channel == "stale":
        supervisor.framing = {"task_framing": "다른 목표"}
        assert supervisor.boundary() is None
        return
    if channel in {"native", "correction"}:
        notice = supervisor.boundary()
    else:
        calls = []
        result = {"success": True, "value": [1, 2]}
        if channel == "milestone":
            result["supervision_checkpoint"] = {"phase": "IDs"}
        raw = supervisor.run_tool("inspect", {}, lambda: calls.append(1) or json.dumps(result))
        envelope = json.loads(raw)
        assert calls == [1] and envelope["already_executed"] and envelope["value"] == [1, 2]
        notice = envelope["supervisor_instruction"]
    assert notice["instruction"].count(advice) == 1 and "무시" not in notice["instruction"]
    if correction:
        assert "출처 확인" in notice["instruction"]
    else:
        assert notice["advisory_only"] and not notice.get("findings")
    assert supervisor.boundary() is None
