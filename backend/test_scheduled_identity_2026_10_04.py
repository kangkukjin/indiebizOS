"""정기 실행의 신원(2026-10-04): 정기 실행은 실행마다 고유한 task_id 를 받는다.

사건: 10-03~04 매시 뉴스 작업이 task_id="" 폴백으로 시스템 AI 의 수리 권한에 편승했다. 지금은 수리 권한
자체가 없다(2026-12-03 한 길 재설계) — 프로그램을 고칠 자격은 주인이 직접 시킨 턴에만 있고, 정기 실행은
origin 이 scheduler 라 그 자격이 없다. 고유 task_id·스케줄 위임의 부모 기록은 그대로 지킨다.
"""
import boot_paths  # noqa: F401
import pytest

import thread_context as tc
import write_gate
from types import SimpleNamespace

OWNER_TURN = SimpleNamespace(owner_turn=True)


@pytest.fixture(autouse=True)
def _clean():
    saved = tc.snapshot()
    yield
    tc.restore(saved)


@pytest.mark.parametrize('caller_task', [None, 'research_test_parent'])
def test_scheduled_pipeline_runs_under_its_own_task_without_owner_right(monkeypatch, tmp_path, caller_task):
    import ibl_v2_entry
    from ibl_scheduled import execute_scheduled
    tc.set_current_task_id(caller_task)
    seen = []

    def handle(payload, run_path, agent_id=None):
        seen.append((tc.get_current_agent_id(), tc.get_current_task_id(), write_gate.user_origin(OWNER_TURN)))
        return {"success": True, "final_result": "ok", "results": []}

    monkeypatch.setattr(ibl_v2_entry, "handle_request", handle)
    for _ in range(2):
        assert execute_scheduled("return 1", str(tmp_path), None)["success"]
    assert [s[0] for s in seen] == ["system_ai", "system_ai"]
    assert all(s[1].startswith("task_schedule_") and s[2] is False for s in seen)
    assert seen[0][1] != seen[1][1]
    assert tc.get_current_task_id() == caller_task


def test_scheduled_workflow_run_gets_its_own_task(monkeypatch):
    import workflow_engine
    from calendar_actions import CalendarActionsMixin
    seen = {}

    def run(workflow_id, run_path, params=None):
        seen.update(task=tc.get_current_task_id(), owner=write_gate.user_origin(OWNER_TURN), channel=tc.get_call_channel())
        return {"success": True}

    monkeypatch.setattr(workflow_engine, "execute_workflow", run)

    class Scheduler(CalendarActionsMixin):
        def _log(self, *a, **k):
            pass

        def _should_notify_result(self, task, result):
            return False

    assert Scheduler()._action_run_workflow({"action_params": {"workflow_id": "x"}})["success"]
    assert seen["task"].startswith("task_schedule_") and seen["owner"] is False and seen["channel"] == "scheduler"


def test_scheduled_delegation_parent_is_the_run_task(monkeypatch, tmp_path):
    import system_ai_memory as sam
    import system_ai_tools as sat
    monkeypatch.setattr(sam, "MEMORY_DB_PATH", tmp_path / "memory.db")
    tool_input = {"project_id": "__없는_프로젝트__", "agent_id": "a", "message": "m"}
    with tc.actor_context(agent_id="system_ai", task_id="task_schedule_test01", origin="scheduler"):
        tc.set_call_channel("scheduler", override=True)
        reply = sat._execute_call_project_agent(tool_input)
    assert reply.startswith("오류: 프로젝트")
    parent = sam.get_task("task_schedule_test01")
    assert parent and parent["requester"] == "scheduler" and parent["status"] == "completed"
    # 부모 기록이 이미 있는 신원은 스케줄 분기를 타지 않는다(기존 러너 경로).
    sam.create_task(task_id="task_schedule_test02", requester="scheduler", requester_channel="scheduler", original_request="m")
    with tc.actor_context(agent_id="system_ai", task_id="task_schedule_test02", origin="scheduler"):
        tc.set_call_channel("scheduler", override=True)
        sat._execute_call_project_agent(tool_input)
    assert sam.get_task("task_schedule_test02")["status"] != "completed"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
