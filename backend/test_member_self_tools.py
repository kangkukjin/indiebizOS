"""실행자 자기관리 도구(재규정·차트·할일)는 주인·회원이 한 정의를 공유한다.

회원 목록 = 공통 목록 + 회원 몫. 공통 목록에 더한 도구는 회원에게도 자동으로 열리고,
주인 전용 도구(가이드·계획 모드)와 바깥 자원 도구의 회원 노출 범위는 바뀌지 않는다.
"""
import json
import threading
from types import SimpleNamespace

import pytest

import boot_paths  # noqa: F401
import execution_chart
import execution_turn
import member_runtime as MR
import principal as P
from executor_self_tools import EXECUTOR_SELF_TOOLS, schemas
from member_runner import MemberRunner
from thread_context import actor_context

OWNER_ONLY = {"read_guide", "enter_plan_mode", "exit_plan_mode"}


def member_runner(tmp_path):
    runner = MemberRunner.__new__(MemberRunner)
    runner.project_path = tmp_path
    runner.config = {"allowed_nodes": ["self", "sense"]}
    return runner


def test_common_list_has_reframe_and_schemas_match_names():
    assert "reframe" in EXECUTOR_SELF_TOOLS
    assert [t["name"] for t in schemas()] == list(EXECUTOR_SELF_TOOLS)
    assert not OWNER_ONLY & set(EXECUTOR_SELF_TOOLS)


@pytest.mark.parametrize("shell", [False, True])
def test_member_tools_include_every_common_tool_and_no_owner_only(tmp_path, shell):
    runner = member_runner(tmp_path)
    with P.narrow(P.member("a", 4, "d")), MR.turn_scope(tmp_path, "d", "t", threading.Event(), {}):
        MR.current().update(shell_available=shell)
        names = runner._get_available_tools()
        built = [t["name"] for t in runner._build_ibl_tools()]
    for tools in (names, built):
        assert set(EXECUTOR_SELF_TOOLS) <= set(tools)
        assert not OWNER_ONLY & set(tools)
        assert ("run_command" in tools) is shell
    assert sorted(names) == sorted(built)


def test_owner_tools_use_the_same_common_list():
    from agent_runner import AgentRunner
    runner = AgentRunner.__new__(AgentRunner)
    runner.config = {"name": "t"}
    names = runner._get_available_tools()
    assert set(EXECUTOR_SELF_TOOLS) <= set(names) and OWNER_ONLY <= set(names)
    built = [t["name"] for t in runner._build_ibl_tools()]
    assert set(EXECUTOR_SELF_TOOLS) <= set(built)


def test_member_dispatch_records_reframe_chart_step_in_member_turn(tmp_path, monkeypatch):
    events = []
    monkeypatch.setattr("episode_logger.record_trajectory_event", lambda kind, data: events.append(kind))
    runner = member_runner(tmp_path)
    key = P.member("a", 4, "d").key()
    step = {"kind": "chart", "evidence": "두 후보를 비교했다",
            "chart": {"branch": "후보 A", "judgment": "근거가 더 많다"}, "progress": "A를 검증한다"}
    with P.narrow(P.member("a", 4, "d")), MR.turn_scope(tmp_path, "d", "turn-a", threading.Event(), {}), \
            actor_context(agent_id=key, task_id="turn-a"):
        stub = SimpleNamespace(ai=SimpleNamespace(_provider=SimpleNamespace(agent_id=key)))
        token = execution_turn.enter(stub, request="회원 작업")
        try:
            binding = execution_turn.current()
            execution_chart.attach(binding)
            recorded = json.loads(runner._execute_member_tool("reframe", step, agent_id=key))
            assert "걸음 1" in recorded["recorded"], recorded
            read = json.loads(runner._execute_member_tool("reframe", {"kind": "chart"}, agent_id=key))
            assert "후보 A" in read["chart"]
            todo = json.loads(runner._execute_member_tool("todo_write", {"todos": [{"content": "x"}]}, agent_id=key))
            assert todo["count"] == 1
        finally:
            execution_turn.leave(token)
    assert any(kind.startswith("supervision.") for kind in events), events


def test_member_execute_turn_prompt_carries_chart_guide(tmp_path):
    """agent_pipeline 의 EXECUTE 턴 차트 안내 조건('reframe' in 도구 목록)이 회원에게도 참이다."""
    from problem_chart import execute_guide
    runner = member_runner(tmp_path)
    runner.config["_member_sentences"] = ""
    runner._load_role = lambda: "회원 역할"
    runner.ai = SimpleNamespace(system_prompt="", _provider=None)
    key = P.member("a", 4, "d").key()
    with P.narrow(P.member("a", 4, "d")), MR.turn_scope(tmp_path, "d", "turn-p", threading.Event(), {}), \
            actor_context(agent_id=key, task_id="turn-p"):
        stub = SimpleNamespace(ai=SimpleNamespace(_provider=SimpleNamespace(agent_id=key)))
        token = execution_turn.enter(stub, request="회원 작업")
        try:
            message = runner._refresh_execution_prompt("가격을 비교해 줘")
        finally:
            execution_turn.leave(token)
    assert execute_guide(False) in message and message.endswith("가격을 비교해 줘")


def test_member_dispatch_still_refuses_owner_only_tools(tmp_path):
    runner = member_runner(tmp_path)
    with P.narrow(P.member("a", 4, "d")), MR.turn_scope(tmp_path, "d", "t", threading.Event(), {}):
        for name in OWNER_ONLY:
            result = json.loads(runner._execute_member_tool(name, {"query": "codebase_map"}))
            assert result["success"] is False and result["error_type"] == "permission"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
