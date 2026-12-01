"""일반 EXECUTE의 두 도구 입구와 작업 종료·영속 원문 경계."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import boot_paths  # noqa: F401
import conversation_sessions as sessions
import execution_chart
import execution_turn
import principal
from reframe import execute_reframe
from thread_context import actor_context
from test_episode3388_repairs import isolated  # noqa: F401
from test_execution_trace import ACCESS, trace  # noqa: F401


PICKUP = {"kind": "chart", "evidence": "두 예약에 지연 공지를 게시했다",
          "chart": {"branch": "고객 안내", "judgment": "배차가 고객 적용을 확인할 때까지 기다린다"},
          "progress": "내부 일정부터 변경하고 두 예약의 시각을 확인한다"}


@contextmanager
def active(task, request="픽업 일정 조정"):
    runner = SimpleNamespace(ai=SimpleNamespace(_provider=SimpleNamespace(agent_id="alias")))
    with actor_context(agent_id="worker", task_id=task):
        token = execution_turn.enter(runner, request=request)
        binding = execution_turn.current()
        try:
            execution_chart.attach(binding)
            yield binding
        finally:
            execution_turn.leave(token)


def invoke(task, payload=PICKUP, agent="alias", **kwargs):
    return json.loads(execute_reframe(payload, agent, task, **kwargs))


def test_unframed_task_ends_in_the_original_trace_and_next_task_starts_empty(trace, monkeypatch):
    service, root = trace
    monkeypatch.setattr("common.spill.spill_dir", lambda: str(root / "data/spill"))

    def observe(kind, data):
        with sqlite3.connect(root / "data/world_pulse.db") as db:
            seq = db.execute("SELECT max(event_seq)+1 FROM trajectory_event").fetchone()[0]
            db.execute("INSERT INTO trajectory_event VALUES(?,?,?,?,?,?,?,?,?)",
                       ("run-chart", seq, 1, "shared-task", "", "", kind, json.dumps(data), "test"))

    monkeypatch.setattr("episode_logger.record_trajectory_event", observe)
    with active("shared-task") as binding:
        assert invoke(binding.task, {"kind": "chart"}) == {"chart": "기록한 걸음 없음"}
        assert binding.chart.chart is None and binding.chart.store is None
        assert "걸음 1" in invoke(binding.task)["recorded"]
        assert not invoke(binding.task, {"kind": "checkpoint"})["checkpoint"]
        assert not invoke(binding.task, {"broken_assumption": "x", "evidence": "y"})["revised"]
        live = invoke(binding.task, {"kind": "chart"})["chart"]
        assert "사용자 요청: 픽업 일정 조정" in live and "착수:" not in live
        execution_chart.finish(binding, "내부 일정의 시각을 물었습니다.")
        assert "error" in invoke(binding.task)
    assert "error" in invoke("shared-task")
    with active("concurrent-task") as following:
        assert "걸음 1" in invoke(following.task)["recorded"]
        page = service.query(ACCESS, episode_id=1, chart_navigation=True)
        nav, = page["path"]["charts"]
        address = nav["steps"][1]
        selected = service.document(ACCESS, nav["source_ref"], episode_id=1,
                                    offset=address["offset"], limit=address["length"])["text"]
        assert selected == binding.chart.chart.text_of(binding.chart.chart.records[0])
        assert PICKUP["progress"] in selected and PICKUP["chart"]["judgment"] in selected
        assert service.document(ACCESS, nav["source_ref"], episode_id=3)["status"] == "forbidden"
        assert service.document(ACCESS, nav["source_ref"], episode_id=1)["text"].count("[도착") == 1
        assert following.chart.chart.steps == 1


def test_empty_and_failed_store_do_not_publish_a_document(tmp_path, monkeypatch):
    monkeypatch.setattr("common.spill.spill_dir", lambda: str(tmp_path))
    with active("weather") as b:
        execution_chart.finish(b, "맑음")
    assert not list(tmp_path.iterdir())
    with active("interrupted") as b:
        invoke(b.task)
        monkeypatch.setattr(b.chart.store, "evidence", lambda value: (_ for _ in ()).throw(OSError("disk full")))
        execution_chart.finish(b, None)
        assert "error" in invoke(b.task) and b.chart.chart.steps == 1
        assert not (b.chart.store.directory / "problem_chart.json").exists()


def test_concurrent_redelivery_and_close_check_active_identity(tmp_path, monkeypatch):
    monkeypatch.setattr("common.spill.spill_dir", lambda: str(tmp_path))
    with active("one") as one:
        with active("two") as two:
            assert "error" in invoke(one.task)
            assert "걸음 1" in invoke(two.task)["recorded"]
        with principal.narrow(principal.ANONYMOUS):
            with execution_turn.adopt_session("alias", one.task):
                assert "error" in invoke(one.task)
        with sessions.scope(sessions.Binding("other.db", "other", "worker")):
            assert "error" in invoke(one.task)
        assert "error" in invoke(one.task, agent="unregistered")

        def deliver():
            with execution_turn.adopt_session("alias", one.task):
                return invoke(one.task, call_id="original")

        with ThreadPoolExecutor(4) as pool:
            receipts = [f.result() for f in [pool.submit(deliver) for _ in range(8)]]
            assert len({r["recorded"] for r in receipts}) == 1
            invoke(one.task, {**PICKUP, "progress": "새 진행"})
            assert deliver() == receipts[0] and one.chart.chart.steps == 2
            closing = pool.submit(execution_chart.finish, one, None)
            racing = pool.submit(deliver)
            closing.result()
            assert racing.result() in (receipts[0], {"error": "현재 작업의 차트가 닫혀 있습니다"})
        assert "error" in deliver()
        assert "도착 · 최종 답변" not in (one.chart.store.directory / "problem_chart.md").read_text()


def test_old_document_with_ambiguous_structure_is_full_text_only():
    from problem_chart import navigation
    assert navigation("예전 원문", 1) is None
    assert navigation("목표\n## 지나온 걸음\n1. [길1]\n1. [길2]\n\n## 길의 지금 상태\n상태", 2) is None


@pytest.mark.parametrize("supervised,situation", [(False, False), (False, True), (True, False), (True, True)])
def test_execute_pipeline_records_without_framing_or_review(tmp_path, monkeypatch, isolated, supervised, situation):
    from test_episode3388_repairs import Runner
    from system_tools import execute_tool

    monkeypatch.setattr("world_pulse._load_config", lambda: {
        "conscious_supervisor": {"enabled": supervised, "tick_s": 1000},
        "execution_situation": {"enabled": situation}})
    monkeypatch.setattr(Runner, "_get_available_tools", lambda self: ["reframe"])
    monkeypatch.setattr(Runner, "_decide_request_type", lambda *args: ("EXECUTE", None))

    def stream(message_content, **kwargs):
        assert "reframe(kind=chart)" in message_content
        binding = execution_turn.current()
        assert bool(binding.situation) == situation
        assert bool(binding.chart.controller) == supervised
        assert not binding.chart.current
        result = execute_tool("reframe", PICKUP, str(tmp_path), binding.agent, cancel_check=lambda: False)
        assert "걸음 1" in json.loads(result)["recorded"]
        yield {"type": "final", "content": "배차 확인을 기다립니다."}

    events = list(Runner(tmp_path, stream).cognitive_stream("픽업 일정 조정", []))
    assert [e["content"] for e in events if e["type"] == "final"] == ["배차 확인을 기다립니다."]
    saved, = (tmp_path / "supervision").glob("*/problem_chart.md")
    assert "사용자 요청: 픽업 일정 조정" in saved.read_text()
    assert saved.read_text().count("도착 · 최종 답변") == 1


def test_failed_final_save_does_not_present_a_reflection_as_the_closed_document(trace, monkeypatch):
    from supervision_store import read_trace_chart_link
    _, root = trace
    monkeypatch.setattr("common.spill.spill_dir", lambda: str(root / "data/spill"))
    with active("snapshot") as b:
        invoke(b.task)
        state = b.chart
        store = state.store
        location = store.directory.parent, store.directory.name
        execution_chart.persist(state.chart, {}, store, b.task, state.log, "reflection")
        assert read_trace_chart_link(*location)["rows"]
        monkeypatch.setattr(store, "evidence", lambda value: (_ for _ in ()).throw(OSError("disk full")))
        execution_chart.finish(b, "마지막 응답")
        assert not read_trace_chart_link(*location, final_only=True)["rows"]
        assert state.chart.sealed
        with pytest.raises(ValueError):
            state.chart.add_step(PICKUP["chart"], "늦은 관측", "늦은 행동")


def test_component_checkpoint_restores_original_decisions_once(tmp_path, monkeypatch):
    import repair_continuation
    monkeypatch.setattr("common.spill.spill_dir", lambda: str(tmp_path))
    pin = {"question_id": "q1", "revision": 1, "revision_digest": "version-1"}
    with active("before") as b:
        invoke(b.task)
        b.chart.chart.add_receipts([pin])
        b.chart.chart.add_map({"round": 1, "rethink": "경로 확인"}, 1)
        checkpoint = b.chart.checkpoint()
    runner = SimpleNamespace(ai=None)
    with actor_context(agent_id="worker", task_id="after"), repair_continuation.resuming({
            "kind": "component_task", "chart_checkpoint": checkpoint}):
        token = execution_turn.enter(runner, request="같은 요청")
        binding = execution_turn.current()
        try:
            binding.continuation_key = "verified-parent"
            state = execution_chart.attach(binding)
            state.chart.add_receipts([pin])
            assert state.chart.steps == 0 and not state.chart.fresh()
            assert [r["kind"] for r in state.chart.records] == ["step", "receipt", "map"]
            assert "걸음 4" in invoke("after", agent="worker")["recorded"]
        finally:
            execution_turn.leave(token)


def test_replayed_mcp_request_returns_its_receipt_after_an_intervening_choice(tmp_path, monkeypatch):
    import asyncio
    import mcp_server
    from api_ibl import router
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(router)
    monkeypatch.setattr("common.spill.spill_dir", lambda: str(tmp_path))
    monkeypatch.setattr(mcp_server, "_http_identity", lambda ctx: ("alias", "", "pickup", ""))
    with active("pickup") as b, TestClient(app) as client:
        monkeypatch.setattr(mcp_server, "_post_backend", lambda path, body, timeout: client.post(path, json=body).text)

        def submit(number, progress):
            request = SimpleNamespace(headers={"mcp-session-id": "fixture"})
            ctx = SimpleNamespace(request_context=SimpleNamespace(request=request, request_id=number))
            return json.loads(asyncio.run(mcp_server.reframe(**{**PICKUP, "progress": progress}, ctx=ctx)))

        original = submit(1, "배차 확인")
        assert "걸음 1" in original["recorded"] and "걸음 2" in submit(2, "두 예약 확인")["recorded"]
        assert submit(1, "배차 확인") == original
        assert "error" in submit(1, "다른 결정") and b.chart.chart.steps == 2
