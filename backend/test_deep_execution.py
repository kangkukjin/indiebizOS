"""심층실행 — 단계의 출처, 실행자가 돌아오는 되돌아보기, 작업 메모, 돌아오지 않을 때의 상한, 끝에서는 의식을 부르지 않는 것."""
import json
import threading
import time
from types import SimpleNamespace

import pytest

import boot_paths  # noqa: F401
import deep_execution as de
import thread_context as tc
from conscious_supervisor import Supervisor
from supervision_bus import wrap

FAST = {"ceilings": [2, 2, 2], "grace": 2, "hold_s": 2}
SWITCH = ("1. 합성음을 다듬는 길이다\n2. 음원 후보 조사: 얻는 것 실제 음악 / 드는 것 호출 5회 / 뒤집을 관측 접근 제한\n"
          "3. 없음\nNEXT: 후보 두 개의 이용 조건을 확인하면 돌아온다\nVERDICT: SWITCH — 음원부터 찾아본다")
KEEP = "1. 같은 길이다\n2. 없음\n3. 없음\nNEXT: 초안이 나오면 돌아온다\nVERDICT: KEEP — 그대로 간다"
KEEP_LAST = "1. 같은 길이다\n2. 없음\n3. 없음\nNEXT: 없음\nVERDICT: KEEP — 그대로 간다"   # 마지막 차례, 확인할 것 없음


@pytest.fixture(autouse=True)
def no_live_config(monkeypatch):
    """운영 설정 파일의 값이 시험 결과를 바꾸지 않게 한다."""
    monkeypatch.setattr(de, "_file_settings", lambda: {})


@pytest.fixture
def scope():
    previous = tc.snapshot()
    made = []
    yield made
    for controller in made:
        controller.close()
    tc.restore(previous)


def make(tmp_path, monkeypatch, scope, deep=FAST, framing=None, stream=None, repair=False):
    monkeypatch.setattr("consciousness_agent.system_ai_call", lambda *a, **kw: pytest.fail("시험의 실제 모델 호출 금지"))
    tc.set_current_agent_id("worker")
    tc.set_current_task_id("task-deep-test")
    calls = []

    def execute(name, payload, **kwargs):
        calls.append((name, payload))
        return {"success": True, "value": payload}

    ai = SimpleNamespace(agent_id="worker", project_path=str(tmp_path),
                         tools=[{"name": "inspect", "input_schema": {"type": "object"}}],
                         _custom_execute_tool=execute,
                         process_message_stream=stream or (lambda **kw: iter(())))
    runner = SimpleNamespace(ai=ai)
    controller = Supervisor(runner, "목표 원문", [], "worker", "task-deep-test",
                            {"tick_s": 1000, "deep_execution": deep}, directory=tmp_path / "store")
    controller.configure(framing or {"task_framing": "문제", "first_step": "먼저 현황을 본다"}, repair=repair)
    controller.calls = calls
    scope.append(controller)
    return runner, controller


def make_bound(tmp_path, monkeypatch, scope, **kwargs):
    """실제 파이프라인처럼 감독의 수명을 등록된 사용자 실행 안에 둔다."""
    import execution_chart
    import execution_turn
    runner, controller = make(tmp_path, monkeypatch, scope, **kwargs)
    token = execution_turn.enter(runner, request=controller.message)
    binding = execution_turn.current()
    execution_chart.attach(binding, controller._framing_channel, controller)
    close = controller.close

    def finish():
        if not binding.chart_closed:
            execution_chart.finish(binding, controller.store.text if controller.store.version else "")
            execution_turn.leave(token)
        close()

    monkeypatch.setattr(controller, "close", finish)
    return runner, controller


def script(monkeypatch, replies):
    """phase 별로 준비한 응답을 차례로 돌려주고, 불린 phase 와 지문을 기록한다."""
    seen = []

    def fake(controller, prompt, **kw):
        seen.append((kw.get("phase"), prompt))
        queue = replies.get(kw.get("phase"), [])
        return queue.pop(0) if queue else ""
    monkeypatch.setattr("supervisor_runtime.invoke", fake)
    return seen


def work(controller, start, count):
    execute = wrap(controller._execute)
    return [execute("inspect", {"n": index}) for index in range(start, start + count)]


def test_depth_comes_only_from_route_default_and_user_order():
    cfg = de.settings({})
    assert cfg["enabled"] is True                                             # THINK 는 말이 없어도 1단계다
    assert de.depth_of({"task_framing": "x"}, cfg) == 1
    assert de.depth_of({"task_framing": "x", "deep_execution": 3}, cfg) == 3  # 사용자가 시킨 단계
    assert de.depth_of({"task_framing": "x", "deep_execution": "2"}, cfg) == 2
    assert de.depth_of({"task_framing": "x", "deep_execution": 9}, cfg) == 9  # 줄이지 않는다
    assert de.depth_of({"task_framing": "x", "deep_execution": "10"}, cfg) == 10
    assert "max_depth" not in cfg
    # 돌아오라고 청하는 간격은 적힌 값까지 늘고, 그 뒤 차례는 마지막 값에 머문다(끝없이 벌어지지 않는다)
    assert [de._ceiling(cfg, index) for index in (0, 1, 2, 3, 9)] == [16, 24, 32, 32, 32]
    assert de.depth_of({"task_framing": "x", "deep_execution": 0}, cfg) == 0  # 하지 말라는 주문
    assert de.depth_of({"task_framing": "x", "deep_execution": None}, cfg) == 1
    assert de.depth_of({"task_framing": "x", "deep_execution": True}, cfg) == 1  # 참/거짓은 주문이 아니다
    assert de.depth_of({"task_framing": "x", "deep_research": True}, cfg) == 0   # 심층연구는 그대로
    assert de.depth_of({"task_framing": "x", "deep_research": True, "deep_execution": 2}, cfg) == 2
    assert de.depth_of({"task_framing": "x", "needs_clarification": True}, cfg) == 0
    assert de.depth_of({"task_framing": "x", "_framing_source": "repair_execution"}, cfg) == 0
    assert de.depth_of({}, cfg) == 0                                          # 의식 규정이 없으면(EXECUTE) 없다
    off = de.settings({"deep_execution": {"enabled": False}})
    assert de.depth_of({"task_framing": "x", "deep_execution": 3}, off) == 0  # 끄면 언제나 0


def test_switched_off_leaves_the_turn_as_before(tmp_path, monkeypatch, scope):
    monkeypatch.setattr(de, "settings", lambda config=None: {**de.DEFAULTS, "enabled": False})
    assert de.execution_block({"task_framing": "x", "deep_execution": 3, "first_step": "y"}) == ""
    runner, controller = make(tmp_path, monkeypatch, scope)
    seen = script(monkeypatch, {})
    work(controller, 1, 10)
    controller.tick()
    assert seen == [] and controller.pending is None
    told = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "알게 된 것", "unchanged_reason": "예정한 확인을 이어간다"}))
    assert told["checkpoint"] is False and seen == []


def test_executor_is_told_the_first_step_and_how_to_come_back():
    block = de.execution_block({"task_framing": "x", "deep_execution": 2, "first_step": "현황부터 본다"})
    assert "심층실행 2단계" in block and "현황부터 본다" in block
    assert 'kind="checkpoint"' in block and "evidence" in block and "progress" in block
    # 준비만 마치고 돌아오면 의식이 다시 볼 것이 없다(에피소드 6115·6117·6119). 첫 걸음의 끝은 첫 결과다.
    assert "준비만 마친 때는 아직 돌아갈 때가 아니다" in block and "첫 결과" in block
    assert de.execution_block({"task_framing": "x", "deep_research": True}) == ""
    assert de.execution_block({}) == ""


def test_executor_comes_back_and_gets_direction_before_continuing(tmp_path, monkeypatch, scope):
    runner, controller = make(tmp_path, monkeypatch, scope)
    seen = script(monkeypatch, {"reflect": ["1. 없음\n2. 음원을 찾는다 / 합성음을 다듬는다\n3. 음원 후보", SWITCH]})
    work(controller, 1, 1)
    told = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "음원 파일이 없다는 것을 확인했다",
                                          "progress": "합성음을 더 다듬으려 한다", "chart": {"subject": "합성음", "judgment": "음원 부재로 합성음을 택함"}}))
    assert [phase for phase, _ in seen] == ["reflect", "reflect"]     # 알게 된 것은 실행자가 적었다
    first, second = seen[0][1], seen[1][1]
    assert "음원 파일이 없다는 것을 확인했다" in first and "먼저 현황을 본다" in first
    assert "inspect" not in first                                     # 한 일은 아직 보지 않는다
    assert "inspect" in second and "합성음을 더 다듬으려 한다" in second
    assert told["checkpoint"] is True and told["round"] == "1/1" and told["verdict"] == "SWITCH"
    assert "음원 후보 조사" in told["content"] and "VERDICT" not in told["content"]
    assert "되돌아보기를 모두 마쳤다" in told["content"]
    memo = (controller.store.directory / "problem_chart.md").read_text(encoding="utf-8")   # 작업 메모 = 문제공간차트
    assert "먼저 현황을 본다" in memo and "실행자가 적음" in memo and "판정: SWITCH" in memo
    again = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "더 알게 된 것"}))
    assert again["checkpoint"] is False and len(seen) == 2            # 주문한 횟수를 넘겨 부르지 않는다
    work(controller, 2, 6)
    controller.tick()
    assert len(seen) == 2 and controller.pending is None              # 다 썼으면 하네스도 끼어들지 않는다


def test_three_rounds_accumulate_one_memo_and_set_the_next_point(tmp_path, monkeypatch, scope):
    runner, controller = make(tmp_path, monkeypatch, scope, framing={"task_framing": "문제", "deep_execution": 3})
    seen = script(monkeypatch, {"reflect": ["길 하나", KEEP, "길 둘", SWITCH, "길 셋", KEEP]})
    work(controller, 1, 1)
    one = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "첫 번째로 알게 된 것", "unchanged_reason": "예정한 확인을 이어간다"}))
    assert one["round"] == "1/3" and one["verdict"] == "KEEP"
    assert "초안이 나오면 돌아온다" in one["content"] and "남은 되돌아보기 2번" in one["content"]
    work(controller, 2, 1)
    two = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "두 번째로 알게 된 것", "unchanged_reason": "예정한 확인을 이어간다"}))
    assert two["round"] == "2/3" and "남은 되돌아보기 1번" in two["content"]
    assert "첫 번째로 알게 된 것" in seen[2][1] and "판정: KEEP" in seen[2][1]   # 지난 되돌아보기를 메모에서 읽는다
    three = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "세 번째로 알게 된 것", "unchanged_reason": "예정한 확인을 이어간다"}))
    assert three["round"] == "3/3" and "되돌아보기를 모두 마쳤다" in three["content"]
    assert len(seen) == 6 and len(controller._deep["memo"]) == 3


def test_harness_first_asks_then_steps_in_only_if_executor_still_does_not_come_back(tmp_path, monkeypatch, scope):
    runner, controller = make(tmp_path, monkeypatch, scope, framing={"task_framing": "문제", "deep_execution": 2})
    seen = script(monkeypatch, {"reflect": ["- 확인된 것: 음원 파일이 없다", "길", SWITCH]})
    work(controller, 1, 1)
    controller.tick()
    assert seen == [] and controller.pending is None                  # 상한(2회) 전에는 아무 일도 없다
    work(controller, 2, 1)
    controller.tick()
    assert seen == []                                                 # 상한에 닿으면 먼저 청한다. 모델은 부르지 않는다
    asked = json.loads(wrap(controller._execute)("inspect", {"n": 3}))
    assert asked["not_executed"] is True
    assert "돌아올 지점을 지났다" in asked["supervisor_instruction"]["instruction"]
    assert 'kind="checkpoint"' in asked["supervisor_instruction"]["instruction"]
    work(controller, 4, 1)
    controller.tick()
    assert seen == []                                                 # 청한 뒤 기다리는 폭(2회) 안
    work(controller, 5, 1)
    controller.tick()
    assert [phase for phase, _ in seen] == ["reflect"] * 3            # 그래도 오지 않아 하네스가 대신 적고 되돌아봤다
    assert "돌아오지 않았다" in seen[0][1] and "- 확인된 것: 음원 파일이 없다" in seen[1][1]
    blocked = json.loads(wrap(controller._execute)("inspect", {"n": 6}))
    instruction = blocked["supervisor_instruction"]["instruction"]
    assert blocked["not_executed"] is True and "돌아오지 않아" in instruction and "음원 후보 조사" in instruction
    assert "남은 되돌아보기 1번" in instruction
    assert "하네스가 적음" in (controller.store.directory / "problem_chart.md").read_text(encoding="utf-8")
    assert len(controller.calls) == 4                                 # 청과 판단을 받은 두 호출은 실행되지 않았다


def test_executor_returning_after_being_asked_uses_its_own_note(tmp_path, monkeypatch, scope):
    runner, controller = make(tmp_path, monkeypatch, scope)
    seen = script(monkeypatch, {"reflect": ["길", KEEP]})
    work(controller, 1, 2)
    controller.tick()
    assert de._own_pending(controller) == "nudge"
    told = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "공식 안내와 포스터를 확인했다", "unchanged_reason": "예정한 확인을 이어간다"}))
    assert told["checkpoint"] is True and told["round"] == "1/1"
    assert [phase for phase, _ in seen] == ["reflect", "reflect"]     # 실행자가 적었으므로 대신 적는 호출이 없다
    assert "공식 안내와 포스터를 확인했다" in seen[0][1]
    assert controller.pending is None                                 # 청은 걷혔다
    assert work(controller, 3, 1)[0]["success"] is True               # 다음 호출은 막히지 않는다


def test_executor_arriving_after_harness_substitute_gets_that_judgment(tmp_path, monkeypatch, scope):
    """에피소드 6110: 하네스가 먼저 대신 되돌아본 뒤 실행자가 스스로 돌아왔다. 거절하지 않고 그 판단을 답으로 준다."""
    runner, controller = make(tmp_path, monkeypatch, scope)
    seen = script(monkeypatch, {"reflect": ["알게 된 것", "길", KEEP_LAST]})
    work(controller, 1, 2)
    assert de.reflect(controller, de._state(controller)) is True      # 한 번뿐인 되돌아보기를 하네스가 썼다
    assert controller.pending is None                                 # 전할 것이 없는 마지막 차례의 '계속'은 따로 전달하지 않는다
    told = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "공식 안내와 포스터를 확인했다", "unchanged_reason": "예정한 확인을 이어간다"}))
    assert told["checkpoint"] is True and told["round"] == "1/1" and told["verdict"] == "KEEP"
    assert "지금 길로 계속한다" in told["content"] and len(seen) == 3  # 모델을 다시 부르지 않는다
    again = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "더 알게 된 것"}))
    assert again["checkpoint"] is False and "모두 마쳤다" in again["directive"]

def test_keep_at_the_last_round_stays_silent(tmp_path, monkeypatch, scope):
    runner, controller = make(tmp_path, monkeypatch, scope)
    seen = script(monkeypatch, {"reflect": ["알게 된 것", "길", KEEP_LAST]})
    work(controller, 1, 2)
    assert de.reflect(controller, de._state(controller)) is True
    assert len(seen) == 3 and controller.pending is None
    assert work(controller, 3, 1)[0]["success"] is True

KEEP_WITH_POINTS = ("1. 같은 길이다\n2. 입력 출처 예비: 얻는 것 빈 입력 방지 / 드는 것 호출 4회 / 뒤집을 관측 전문 낭독\n"
                    "3. 회의록 Q&A는 과업의 어느 항목에 쓰이는가?\nNEXT: 정답 세트가 나오면 돌아온다\n"
                    "VERDICT: KEEP — 예비 출처와 Q&A 대체는 지금 길 위에서 조정하면 된다")


def test_keep_still_carries_the_branches_and_questions(tmp_path, monkeypatch, scope):
    """에피소드 6192: 의식이 새 갈래와 질문을 적고 '계속'으로 판정했는데 실행자는 사유 한 줄만 받았다.
    판정이 무엇이든 의식이 적은 갈래와 질문은 실행자에게 간다. 없어진 끝 확인을 약속하는 문장도 없다."""
    runner, controller = make(tmp_path, monkeypatch, scope)
    script(monkeypatch, {"reflect": ["길", KEEP_WITH_POINTS]})
    work(controller, 1, 2)
    told = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "요구를 확인했다", "unchanged_reason": "예정한 확인을 이어간다"}))
    assert told["verdict"] == "KEEP" and "지금 길로 계속한다" in told["content"]
    assert "입력 출처 예비" in told["content"] and "회의록 Q&A는 과업의 어느 항목에 쓰이는가?" in told["content"]
    assert "모두 마쳤다. 끝까지 진행한다." in told["content"] and "확인받는다" not in told["content"]
    assert "NEXT:" not in told["content"] and "VERDICT:" not in told["content"]


def test_harness_delivers_a_last_round_keep_that_has_points(tmp_path, monkeypatch, scope):
    """실행자가 돌아오지 않아 하네스가 대신 되돌아본 마지막 차례의 '계속'도, 전할 갈래·질문이 있으면 전한다."""
    runner, controller = make(tmp_path, monkeypatch, scope)
    script(monkeypatch, {"reflect": ["알게 된 것", "길", KEEP_WITH_POINTS]})
    work(controller, 1, 2)
    assert de.reflect(controller, de._state(controller)) is True
    assert controller.pending and "회의록 Q&A는 과업의 어느 항목에 쓰이는가?" in json.dumps(controller.pending, ensure_ascii=False)
    assert de._has_points(KEEP) is False and de._has_points(KEEP_WITH_POINTS) is True
    assert de._has_points("**2.** 없음.\n**3.** 실행자에게 물을 것: 없음") is False
    assert de._has_points("형식을 벗어난 판단 글") is True      # 읽지 못하면 전한다


def fail_on(controller, numbers, body):
    """정해 둔 차례의 호출만 실패 결과를 돌려주게 한다."""
    plain = controller._execute
    controller._execute = lambda name, payload, **kw: (
        {"success": False, "error": body} if payload.get("n") in numbers else plain(name, payload, **kw))


def test_failed_call_carries_what_it_actually_returned(tmp_path, monkeypatch, scope):
    """'실패' 표시만 보면 일부만 실패한 호출이 통째로 실패로 읽힌다(에피소드 6142)."""
    runner, controller = make(tmp_path, monkeypatch, scope)
    fail_on(controller, {2}, "Exit code 1 ## 7. 유지할 것과 바꿀 것 " + "본문 " * 300 + "(eval):2: ==== not found")
    seen = script(monkeypatch, {"reflect": ["길", KEEP]})
    work(controller, 1, 3)
    controller.reframe({"kind": "checkpoint", "evidence": "알게 된 것", "unchanged_reason": "예정한 확인을 이어간다"})
    first, second = seen[0][1], seen[1][1]
    assert "유지할 것과 바꿀 것" not in first                          # 첫 걸음은 한 일을 보지 않는다
    listed = second.split("[지금까지 한 일")[1].split("[실행자가 다음에 하려는 것]")[0]
    assert "도구 호출 3회, 그중 실패 1회" in listed and "결과의 일부는 돌아왔을 수 있어" in listed
    line = listed.split("[2] inspect 실패")[1].split("[3] inspect")[0]
    assert "유지할 것과 바꿀 것" in line and "==== not found" in line  # 돌아온 내용의 앞과 원인이 적힌 끝
    assert len(line) < 500                                            # 전문이 아니라 발췌다
    assert listed.count("결과 ") == 1                                 # 성공한 호출의 결과는 싣지 않는다


def test_failure_excerpts_stay_within_one_budget(tmp_path, monkeypatch, scope):
    runner, controller = make(tmp_path, monkeypatch, scope, deep={**FAST, "ceilings": [50], "failure_budget": 500})
    fail_on(controller, set(range(1, 7)), "원인 " * 400)
    seen = script(monkeypatch, {"reflect": ["길", KEEP]})
    work(controller, 1, 6)
    controller.reframe({"kind": "checkpoint", "evidence": "알게 된 것", "unchanged_reason": "예정한 확인을 이어간다"})
    listed = seen[1][1].split("[지금까지 한 일")[1].split("[실행자가 다음에 하려는 것]")[0]
    assert listed.count(" — 앞: ") == 2 and listed.count("(싣지 않음)") == 4   # 가까운 실패부터 싣고 나머지는 크기만
    assert "(싣지 않음)" in listed.split("[1] inspect 실패")[1].split("[2] inspect")[0]
    assert " — 앞: " in listed.split("[6] inspect 실패")[1]


def test_no_stop_directive_exists():
    assert de.parse_verdict("VERDICT: CUT — 이 갈래를 그만둔다") == ("KEEP", "")
    assert de.parse_verdict("본문\nVERDICT: **WRAP** — 충분하다") == ("WRAP", "충분하다")
    assert de.parse_verdict("판정 없음") == ("KEEP", "")
    assert de.parse_next("본문\nNEXT: 표를 채우면 돌아온다\nVERDICT: KEEP — x") == "표를 채우면 돌아온다"
    assert "그만두라고 지시하지 않는다" in de.R2 and "CUT" not in de.R2


def test_failed_reflection_never_stops_the_turn(tmp_path, monkeypatch, scope):
    runner, controller = make(tmp_path, monkeypatch, scope, framing={"task_framing": "문제", "deep_execution": 2})

    def broken(*a, **kw):
        raise RuntimeError("모델 장애")
    monkeypatch.setattr("supervisor_runtime.invoke", broken)
    work(controller, 1, 2)
    assert de.reflect(controller, de._state(controller)) is True      # 예외가 밖으로 나오지 않는다
    assert controller.pending is None and controller.phase == "execute"
    told = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "알게 된 것", "unchanged_reason": "예정한 확인을 이어간다"}))
    assert told["checkpoint"] is False and "하던 방향으로 진행" in told["directive"]
    assert controller.executor_paused is False and not controller._deep["busy"].is_set()
    assert work(controller, 3, 1)[0]["success"] is True
    controller.tick()                                                 # 감시 주기도 그대로 돈다

def test_checkpoint_needs_what_was_learned_and_reframe_still_needs_its_premise(tmp_path, monkeypatch, scope):
    from reframe import TOOL_SCHEMA, execute_reframe
    runner, controller = make(tmp_path, monkeypatch, scope)
    seen = script(monkeypatch, {})
    empty = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "  "}))
    assert empty["checkpoint"] is False and "evidence" in empty["reason"] and seen == []
    plain = json.loads(controller.reframe({"kind": "other", "evidence": "근거만 있다"}))
    assert plain["revised"] is False and seen == []                   # 재규정은 여전히 깨진 전제가 있어야 한다
    assert "checkpoint" in TOOL_SCHEMA["input_schema"]["properties"]["kind"]["enum"]
    assert TOOL_SCHEMA["input_schema"]["required"] == []      # 차트를 읽을 때는 evidence 도 없다. 나머지는 실행부가 검사한다
    routed = json.loads(execute_reframe({"kind": "checkpoint", "evidence": ""}, "worker", "task-deep-test"))
    assert routed["checkpoint"] is False and "evidence" in routed["reason"]   # 감독이 있으면 감독에게 간다
    alone = json.loads(execute_reframe({"kind": "checkpoint", "evidence": "x"}, "nobody", "no-task"))
    assert alone["checkpoint"] is False and "되돌아보기가 없다" in alone["directive"]


def test_hold_waits_only_while_reflecting(tmp_path, monkeypatch, scope):
    runner, controller = make(tmp_path, monkeypatch, scope)
    de.hold(controller)                                               # 상태가 없으면 바로 돌아온다
    state = de._state(controller)
    state["busy"].set()
    threading.Timer(0.4, state["busy"].clear).start()
    started = time.monotonic()
    de.hold(controller)
    assert 0.3 <= time.monotonic() - started < 1.9                    # 끝나면 풀리고, 상한(2초) 전에 돌아온다


def test_reflection_that_did_not_happen_is_not_reported_as_keep(tmp_path, monkeypatch, scope):
    """에피소드 6119: 예산 심사에서 불리지 않은 되돌아보기가 빈 답을 냈고 그것이 KEEP 으로 전달됐다."""
    runner, controller = make(tmp_path, monkeypatch, scope,
                              framing={"task_framing": "문제", "first_step": "먼저 현황을 본다", "deep_execution": 2})
    script(monkeypatch, {})                                            # 의식이 아무 답도 내지 못한다
    controller.call_stop = {"kind": "budget", "reason": "의식 호출 토큰 예산을 소진했습니다"}
    work(controller, 1, 3)
    told = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "알게 된 것", "progress": "다음에 할 것", "unchanged_reason": "다음 단계가 정해져 있다"}))
    assert told["checkpoint"] is False and "verdict" not in told
    assert "토큰 예산" in told["reason"] and "이루어지지 않았다고 적는다" in told["directive"]
    logged = [json.loads(line) for path in (tmp_path / "store").rglob("events.jsonl")
              for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    kinds = [row["kind"] for row in logged]
    assert "deep.error" in kinds and "deep.reflection" not in kinds
    memo = de._decision_memo(controller, controller._deep)
    assert "되돌아보기 1/2" in memo and "이루어지지 않음" in memo          # 다음 되돌아보기가 이 사실을 읽는다
    assert "알게 된 것" in memo                                          # 적어 온 것은 버리지 않는다


def test_ordered_reflections_are_not_starved_by_the_planning_share(tmp_path, monkeypatch, scope):
    """재규정이 계획 몫을 다 써도 사람이 주문한 되돌아보기는 불린다(6119: 재규정 두 번이 16만 8천 토큰)."""
    runner, controller = make(tmp_path, monkeypatch, scope)
    controller.phase_usage["plan"] = {"input": 10 ** 9, "output": 10 ** 9}
    assert controller.model_admitted("reflect") is True
    assert controller.model_admitted("plan") is False and controller.model_admitted("reframe") is False


PROSE_FIRST = """I'm asking for rework on the report. The work itself is done, but the draft contradicts itself.

The draft has two problems to fix:
1. **Placeholder sentences contradict the code.** `src/wish/plan.js:10` sets `COLS=20, ROWS=24`.
2. Call it as [self:script]{id:"소원마당glTF", args:{op:"board_check"}} once.

```json
{"status":"REWORK","reason":"보고 초안이 스스로 어긋난다","findings":[{"reason":"측정값과 표의 숫자가 다르다","instruction":"숫자를 다시 재서 표에 넣어라","scope":"goal"}]}
```
"""


def test_decision_is_read_from_the_shapes_the_model_actually_writes():
    from supervisor_runtime import parse_decision
    plain = json.dumps({"status": "CONTINUE", "reason": "요청과 맞는다"})
    assert parse_decision(plain)["status"] == "CONTINUE"
    assert parse_decision("```json\n" + plain + "\n```")["status"] == "CONTINUE"
    assert parse_decision("```json\n" + plain + "\n```\n덧붙임: 방향은 그대로다.")["status"] == "CONTINUE"
    assert parse_decision("방향은 맞다. " + plain + " 이상이다.")["reason"] == "요청과 맞는다"
    rework = parse_decision(PROSE_FIRST)
    assert rework["status"] == "REWORK" and rework["findings"][0]["scope"] == "goal"
    # 판정이 여럿이면 마지막 것 — 앞의 것은 예시나 인용일 수 있다
    later = json.dumps({"status": "REWORK", "reason": "숫자가 다르다", "instruction": "다시 재라"})
    assert parse_decision("형식은 " + plain + " 와 같다.\n\n" + later)["status"] == "REWORK"
    # 판정이 아닌 것은 전과 같이 UNKNOWN 이고, 사유가 갈린다
    assert parse_decision("")["reason"] == "의식 판정 JSON을 해석할 수 없습니다"
    assert parse_decision("방향은 맞다고 본다.")["reason"] == "의식 판정 JSON을 해석할 수 없습니다"
    assert parse_decision('{"verdict": "ok"}')["reason"] == "의식 판정이 없거나 유효하지 않습니다"
    assert parse_decision('{"status": "MAYBE", "reason": "x"}')["reason"] == "의식 판정이 없거나 유효하지 않습니다"
    assert parse_decision('{"status": "REWORK"}')["reason"] == "의식 판정에 근거가 없습니다"


def test_order_and_first_step_belong_to_their_turn():
    from framing_record import STRIP_ALWAYS
    assert "deep_execution" in STRIP_ALWAYS and "first_step" in STRIP_ALWAYS


def test_real_pipeline_ends_without_calling_consciousness_again(tmp_path, monkeypatch, scope):
    """운영 기본(켜짐)에서 실제 파이프라인 본문은 실행자의 최종 응답을 그대로 한 번 낸다. 끝에서 의식을
    따로 부르지 않는다(2026-11-16 사용자 결정: 끝내기 전 확인을 없앴다 — 실행 기록 전체를 읽는 호출이
    14번에 입력 211만 토큰을 쓰고 보완 요구는 1번이었으며, 결과를 보는 일은 선택된 독립 검토가 맡는다)."""
    import associative_recall
    from agent_pipeline import CognitivePipelineMixin
    _, controller = make(tmp_path, monkeypatch, scope)
    saved, requests = [], []

    class Runner(CognitivePipelineMixin):
        config = {"name": "worker"}
        project_path = controller.project_path
        _associate = associative_recall.stub()
        _decide_request_type = lambda *a: ("THINK", None)
        _run_consciousness_or_reuse = lambda *a, **kw: {"task_framing": "문제", "first_step": "먼저 현황을 본다"}
        _consciousness_needs_repair = lambda *a: False
        _consciousness_clarification = lambda *a: None
        _extract_achievement_criteria = lambda *a: ""
        _refresh_execution_prompt = lambda *a, **kw: "요청"
        _apply_consciousness_to_history = lambda self, h, c: h
        _after_response_async = lambda self, message, response, **kw: saved.append(response)

    def execute(**kwargs):
        requests.append(str(kwargs["message_content"]))
        yield {"type": "tool_start", "id": f"t{len(requests)}", "name": "Bash", "input": {"command": "true"}}
        yield {"type": "tool_result", "id": f"t{len(requests)}", "name": "Bash", "result": "ok"}
        yield {"type": "final", "content": "초안"}

    runner = Runner()
    runner.ai = SimpleNamespace(_provider=None, process_message_stream=execute)
    controller.runner = runner
    monkeypatch.setattr("supervision_bus.current", lambda: controller)
    monkeypatch.setattr("reframe.open_turn", lambda *a, **kw: None)
    seen = script(monkeypatch, {})
    events = list(runner._cognitive_stream_body("요청", []))
    assert not [e for e in events if e["type"] == "error"], events
    finals = [e["content"] for e in events if e["type"] == "final"]
    assert finals == ["초안"] and saved == finals                  # 실행자의 응답이 그대로 한 번 나간다
    assert len(requests) == 1 and seen == []                       # 실행자를 다시 잇지 않고 의식도 부르지 않는다
    assert not hasattr(de, "final_check") and "final_check" not in de.DEFAULTS


# ── 자기수리 턴 (2026-11-17, docs/REMAINING_REPAIRS_DESIGN_2026_11_17.md 1절) ─────────────────────

FRESH_REPAIR = {"task_framing": "고친다", "first_step": "고장 난 곳을 재현한다",
                "_framing_source": "fresh_consciousness", "_repair_policy": 2}
HANDOFF = {"task_framing": "이어서 고친다", "_framing_source": "repair_continuation", "_repair_policy": 2,
           "criteria": [{"text": "고쳐진다"}]}
EARLIER = {"round": 1, "by": "executor", "calls": 7, "learned": "원인은 캐시였다", "rethink": "캐시를 비우는 길",
           "verdict": "KEEP", "reason": "그대로 간다", "judgment": "1. 같은 길이다", "next": "고친 뒤"}


def logged(controller, kind):
    lines = (controller.store.directory / "events.jsonl").read_text(encoding="utf-8").splitlines()
    return [row for row in map(json.loads, lines) if row.get("kind") == kind]


def copy_session(task, status):
    """수리 사본의 기록. status: staging(사본에서 일하는 중)·apply_scheduled·applied."""
    import repair_continuation as journal
    path = journal.state_root() / "repair_sessions" / (journal.key(task) + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"key": task, "status": status}), encoding="utf-8")


def resumed_turn(row, by_user):
    """이어받은 수리 턴의 문맥. by_user=사용자의 말로 이었는가(아니면 하네스가 자동으로 이은 턴)."""
    from contextlib import contextmanager
    import repair_continuation as journal
    import repair_resume

    @contextmanager
    def scope():
        token = repair_resume._user_resumed.set(by_user)
        try:
            with journal.resuming(row):
                yield
        finally:
            repair_resume._user_resumed.reset(token)
    return scope()


def test_one_function_decides_the_turns_reflections():
    cfg = de.settings({})
    plan = lambda framing, **kw: de.turn_plan(framing, cfg, **kw)
    left = lambda framing, **kw: (lambda p: p["depth"] - p["done"])(plan(framing, **kw))
    # 의식이 새로 규정한 일은 수리 권한이 있든 없든 같다
    assert left({"task_framing": "x"}) == left(FRESH_REPAIR, repair=True) == 1
    assert left({**FRESH_REPAIR, "deep_execution": 4}, repair=True) == 4
    # 하네스가 자동으로 잇는 수리 턴과 업무 도중의 한정 수리에는 없다
    auto = {"resumed": False, "copy_stage": True, "depth": 1, "done": 0, "ordered": False, "memo": []}
    assert plan(HANDOFF, repair=True, handoff=auto) == de.NO_PLAN
    assert plan(HANDOFF, repair=True) == de.NO_PLAN                       # 인계 기록을 읽지 못해도 0
    assert left({"task_framing": "x", "_framing_source": "repair_execution"}, repair=True) == 0
    # 사용자의 말로 이은 수리, 정본 반영 전: 남은 횟수만 잇는다(기본 1단계를 새로 얹지 않는다)
    mine = {**auto, "resumed": True}
    assert left(HANDOFF, repair=True, handoff=mine) == 1
    assert left(HANDOFF, repair=True, handoff={**mine, "done": 1}) == 0
    assert left(HANDOFF, repair=True, handoff={**mine, "depth": 0}) == 0   # 심층실행 전의 수리 기록
    five = plan(HANDOFF, repair=True, handoff={**mine, "depth": 5, "done": 2, "ordered": True, "memo": [EARLIER]})
    assert (five["depth"], five["done"], five["ordered"], five["memo"]) == (5, 2, True, [EARLIER])
    # 그 말에 단계를 붙였으면 그 단계다. 차례 번호는 앞선 턴에서 잇는다
    more = plan({**HANDOFF, "deep_execution": 2}, repair=True, handoff={**mine, "depth": 5, "done": 5, "ordered": True})
    assert (more["depth"], more["done"], more["ordered"], more["unmet"]) == (7, 5, True, 0)
    # 정본에 반영된 뒤에는 사용자의 말로 이어도 없다
    after = plan({**HANDOFF, "deep_execution": 2}, repair=True, handoff={**mine, "copy_stage": False})
    assert (after["depth"], after["asked"], after["unmet"]) == (0, 2, 2) and "정본에 반영된 뒤" in after["why"]
    off = {**cfg, "enabled": False}
    assert de.turn_plan({**FRESH_REPAIR, "deep_execution": 4}, off, repair=True) == de.NO_PLAN


def test_fresh_repair_turn_gets_the_same_guidance_as_the_harness_runs(tmp_path, monkeypatch, scope):
    """의식이 새로 규정한 수리 턴은 사본에서 일하는 동안 THINK 와 같이 돈다 — 안내와 하네스가 같은 단계를 말한다.
    (그 전: 실행자는 "심층실행 1단계 … 돌아가 방향을 다시 받는다"를 받고, 돌아오면 "이 턴에는 되돌아보기가
    없다"를 받았다. 안내는 규정만 보고 하네스는 수리 권한까지 봤다.)"""
    runner, controller = make(tmp_path, monkeypatch, scope, framing=FRESH_REPAIR, repair=True)
    block = de.execution_block(FRESH_REPAIR, repair=True)
    assert block == de.execution_block(FRESH_REPAIR) and block.startswith("심층실행 1단계")  # THINK 와 글자까지 같다
    seen = script(monkeypatch, {"reflect": ["길 하나", KEEP]})
    work(controller, 1, 1)
    told = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "고장이 재현됐다", "unchanged_reason": "예정한 확인을 이어간다"}))
    assert told["checkpoint"] is True and told["round"] == "1/1" and len(seen) == 2
    assert logged(controller, "deep.started")[0]["depth"] == 1 and not logged(controller, "deep.not_applied")


def test_reflection_is_not_asked_once_the_copy_stage_is_over(tmp_path, monkeypatch, scope):
    """적용을 예약한 뒤와 정본에 반영된 뒤에는 돌아오라고 청하지 않는다(청하면 실행자의 다음 호출이 선다)."""
    runner, controller = make(tmp_path, monkeypatch, scope, framing={**FRESH_REPAIR, "deep_execution": 3}, repair=True)
    seen = script(monkeypatch, {"reflect": ["길 하나", KEEP]})
    copy_session(controller.task, "staging")
    work(controller, 1, 1)
    one = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "사본에서 고쳤다", "unchanged_reason": "예정한 확인을 이어간다"}))
    assert one["round"] == "1/3"
    for status in ("apply_scheduled", "applied"):
        copy_session(controller.task, status)
        work(controller, 2, 6)
        controller.tick()
        assert controller.pending is None and controller._deep["nudged_at"] is None
        told = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "적용했다"}))
        assert told["checkpoint"] is False and "정본에 반영된 뒤" in told["directive"]
    assert len(seen) == 2                                                  # 의식을 더 부르지 않았다
    rows = logged(controller, "deep.not_applied")                          # 주문한 단계가 남았다는 사실은 한 번 남는다
    assert len(rows) == 1 and (rows[0]["ordered"], rows[0]["done"], rows[0]["unmet"]) == (3, 1, 2)
    copy_session(controller.task, "staging")                               # 적용이 물려 사본으로 돌아오면 다시 돈다
    work(controller, 8, 1)
    controller.tick()
    assert de._own_pending(controller) == "nudge"


def test_scheduled_apply_stops_reflections_in_any_turn(tmp_path, monkeypatch, scope):
    runner, controller = make(tmp_path, monkeypatch, scope)
    script(monkeypatch, {})
    controller.apply_scheduled = {"task_repair": "child"}   # 업무 도중의 한정 수리를 예약하고 턴을 닫는 중이다
    work(controller, 1, 6)
    controller.tick()
    assert controller.pending is None and not de.reflect(controller, de._state(controller))


def test_automatic_repair_turn_says_so_when_ordered_steps_do_not_run(tmp_path, monkeypatch, scope):
    """하네스가 자동으로 잇는 수리 턴에는 되돌아보기가 없다. 사용자가 주문한 단계가 남았으면 그 사실을 알린다.
    (주문이 반영되지 않았는데 그 사실이 남지 않던 것 — 같은 날의 단계 상한 5, 규정 계승과 같은 부류.)"""
    row = {"task_id": "prior", "staging_task_id": "prior", "phase": "apply", "applied": True,
           "deep": {"depth": 5, "done": 2, "ordered": True, "memo": [EARLIER]}}
    with resumed_turn(row, by_user=False):
        block = de.execution_block(HANDOFF, repair=True)
        runner, controller = make(tmp_path, monkeypatch, scope, framing=HANDOFF, repair=True)
    assert block == ("사용자가 심층실행 5단계를 주문했다. 앞선 턴에서 2번 되돌아봤다. "
                     "이 턴에는 되돌아보기가 없다 — 하네스가 자동으로 잇는 수리 턴이다.")
    rows = logged(controller, "deep.not_applied")
    assert len(rows) == 1 and (rows[0]["ordered"], rows[0]["done"], rows[0]["unmet"]) == (5, 2, 3)
    script(monkeypatch, {})
    told = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "확인했다", "unchanged_reason": "예정한 확인을 이어간다"}))
    assert told["checkpoint"] is False and "되돌아보기가 없다" in told["directive"]
    assert controller.deep_record() == row["deep"]            # 이 턴이 쓰지 않은 기록은 그대로 다음으로 넘어간다
    # 주문이 없던 수리(기본 1단계)는 아무 말도 붙지 않고 사건도 없다
    plain = {**row, "deep": {"depth": 1, "done": 0, "ordered": False, "memo": []}}
    with resumed_turn(plain, by_user=False):
        assert de.execution_block(HANDOFF, repair=True) == ""
        assert de.prepare(SimpleNamespace(framing=HANDOFF, repair_granted=True, config={}))["unmet"] == 0


def test_user_resumed_repair_continues_the_count_and_reads_the_earlier_memo(tmp_path, monkeypatch, scope):
    """되돌아본 횟수와 작업 메모는 인계 기록에 실려 재기동을 넘는다. 사용자가 이으면 남은 횟수만 이어 쓴다."""
    row = {"task_id": "prior", "staging_task_id": "prior", "phase": "execution",
           "deep": {"depth": 3, "done": 1, "ordered": True, "memo": [EARLIER]}}
    copy_session("prior", "staging")
    framing = {**HANDOFF, "first_step": "남은 검사를 돌린다"}
    with resumed_turn(row, by_user=True):
        block = de.execution_block(framing, repair=True)
        runner, controller = make(tmp_path, monkeypatch, scope, framing=framing, repair=True)
    assert block.startswith("심층실행 2단계") and "앞선 턴에서 되돌아보기를 1번 마쳤다" in block
    assert "남은 검사를 돌린다" in block and not logged(controller, "deep.not_applied")
    seen = script(monkeypatch, {"reflect": ["길 하나", KEEP, "길 둘", KEEP]})
    work(controller, 1, 1)
    two = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "검사가 통과했다", "unchanged_reason": "예정한 확인을 이어간다"}))
    assert two["round"] == "2/3" and "남은 되돌아보기 1번" in two["content"]
    assert "원인은 캐시였다" in seen[0][1] and "앞선 턴" in seen[0][1]      # 앞선 턴의 되돌아보기를 메모에서 읽는다
    carried = controller.deep_record()
    assert (carried["depth"], carried["done"], carried["ordered"]) == (3, 2, True)
    assert [r["round"] for r in carried["memo"]] == [1, 2]
    assert all("answered" not in r and "carried" not in r for r in carried["memo"])
    json.dumps(carried)                                                    # 인계 기록(JSON)에 그대로 실린다
    # 다 쓴 수리를 이으면 다시 규정한 것이 곧 되돌아보기다 — 안내도 하네스도 0
    with resumed_turn({**row, "deep": {**row["deep"], "done": 3}}, by_user=True):
        assert de.execution_block(framing, repair=True) == ""
    # 정본에 반영된 뒤에 이으면서 단계를 붙였으면 돌지 않는다는 사실을 알린다
    copy_session("prior", "applied")
    with resumed_turn({**row, "applied": True, "phase": "verify_remaining"}, by_user=True):
        said = de.execution_block({**framing, "deep_execution": 2}, repair=True)
    assert said.startswith("사용자가 심층실행 2단계를 주문했다.") and "정본에 반영된 뒤의 수리 턴이다" in said


def test_reframed_guidance_keeps_the_turns_own_depth(tmp_path, monkeypatch, scope):
    """턴 도중의 재규정은 규정 출처를 바꾼다. 안내의 심층실행 단계는 이 턴에 정해 둔 것을 그대로 쓴다."""
    from reframe import render_for_executor
    row = {"task_id": "prior", "staging_task_id": "prior", "phase": "apply", "applied": True}
    with resumed_turn(row, by_user=False):
        runner, controller = make(tmp_path, monkeypatch, scope, framing=HANDOFF, repair=True)
    revised = {"task_framing": "다시 규정한 수리", "first_step": "다시 본다", "_framing_source": "fresh_consciousness_revision"}
    text = json.loads(render_for_executor({"revised": True, "output": revised, "user_message": "고쳐줘"},
                                          deep_plan=controller._deep_plan))["content"]
    assert "다시 규정한 수리" in text and "심층실행" not in text


# ── 마지막 차례의 '끝내기 전에 확인할 것' (2026-11-18, 에피소드 6220) ─────────────────────────────────

WRAP_WITH_CLOSING = ("1. 완성안을 전달하는 길에 있다\n2. 없음\n3. 없음\n"
                     "NEXT: 전달문에 설계 완성과 납품 완성의 구분, 문항은 계획 234개·완성 예시 6개라는 사실을 명시했는지 확인하면 된다.\n"
                     "VERDICT: WRAP — 추가 제작보다 완성안과 검증 한계를 정확히 전달하는 편의 이득이 크다")
KEEP_WITH_CLOSING = "1. 같은 길이다\n2. 없음\n3. 없음\nNEXT: 표의 합계가 본문 수치와 같은지 확인한다\nVERDICT: KEEP — 그대로 간다"


def test_last_round_carries_what_to_confirm_before_finishing(tmp_path, monkeypatch, scope):
    """에피소드 6220: 의식은 6/6 의 마지막 줄에 "전달문에 … 을 명시했는지 확인하면 된다"고 적었는데, 하네스는
    마지막 차례와 WRAP 에서 그 줄을 버렸다. 실행자는 받지 못했고 최종 답변에 그 한계들이 빠졌다."""
    runner, controller = make(tmp_path, monkeypatch, scope, framing={"task_framing": "문제", "deep_execution": 2})
    seen = script(monkeypatch, {"reflect": ["길 하나", KEEP, "길 둘", WRAP_WITH_CLOSING]})
    work(controller, 1, 1)
    one = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "첫 결과", "unchanged_reason": "예정한 확인을 이어간다"}))
    assert "다음 지점: 초안이 나오면 돌아온다" in one["content"] and "끝내기 전에 확인할 것" not in one["content"]
    work(controller, 2, 1)
    two = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "완성했다", "unchanged_reason": "예정한 확인을 이어간다"}))
    assert two["verdict"] == "WRAP" and "한계를 밝히고 마무리한다" in two["content"]
    assert "끝내기 전에 확인할 것: 전달문에 설계 완성과 납품 완성의 구분" in two["content"]
    assert "계획 234개·완성 예시 6개" in two["content"] and "다음 지점" not in two["content"]
    assert "NEXT:" not in two["content"] and "VERDICT:" not in two["content"]
    # 지문은 차례에 맞게 묻는다 — 돌아오는 차례에는 돌아올 지점을, 마지막 차례에는 끝내기 전에 확인할 것을
    first_r2, last_r2 = seen[1][1], seen[3][1]
    assert de.NEXT_RETURN in first_r2 and de.NEXT_CLOSING not in first_r2 and de.LAST_NOTE not in first_r2
    assert de.NEXT_CLOSING in last_r2 and "다시 돌아오면 되는지" not in last_r2
    assert "모두 2번이다." + de.LAST_NOTE in last_r2      # 마지막이라는 사정은 형식 줄이 아니라 머리 문장에 있다


def test_last_round_keep_also_delivers_the_closing_check(tmp_path, monkeypatch, scope):
    runner, controller = make(tmp_path, monkeypatch, scope)
    script(monkeypatch, {"reflect": ["길", KEEP_WITH_CLOSING]})
    work(controller, 1, 1)
    told = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "표를 만들었다", "unchanged_reason": "예정한 확인을 이어간다"}))
    assert told["round"] == "1/1" and "되돌아보기를 모두 마쳤다. 끝까지 진행한다." in told["content"]
    assert "끝내기 전에 확인할 것: 표의 합계가 본문 수치와 같은지 확인한다" in told["content"]
    # 확인할 것이 '없음'이면 그 줄은 붙지 않는다
    state = {"depth": 1}
    row = {"round": 1, "verdict": "KEEP", "reason": "그대로", "judgment": "1. 같은 길\n2. 없음\n3. 없음", "next": "없음."}
    assert "끝내기 전에 확인할 것" not in de._guidance(row, state)
    assert "끝내기 전에 확인할 것" not in de._guidance({**row, "next": ""}, state)
    # 돌아올 차례가 남은 WRAP 도 실행자가 끝내려는 차례다 — 의식이 적은 것을 그대로 전한다
    early = de._guidance({**row, "verdict": "WRAP", "next": "남은 한계를 보고에 적었는지 본다"}, {"depth": 3})
    assert "끝내기 전에 확인할 것: 남은 한계를 보고에 적었는지 본다" in early and "다음 지점" not in early


def test_harness_substitute_delivers_a_last_round_closing_check(tmp_path, monkeypatch, scope):
    """실행자가 돌아오지 않아 하네스가 대신 되돌아본 마지막 차례도, 끝내기 전에 확인할 것이 있으면 전한다."""
    runner, controller = make(tmp_path, monkeypatch, scope)
    script(monkeypatch, {"reflect": ["알게 된 것", "길", KEEP_WITH_CLOSING]})
    work(controller, 1, 2)
    assert de.reflect(controller, de._state(controller)) is True
    assert controller.pending and "끝내기 전에 확인할 것: 표의 합계가 본문 수치와 같은지 확인한다" in json.dumps(
        controller.pending, ensure_ascii=False)


def test_saved_judgment_reaches_existing_checkpoint_without_an_extra_round(tmp_path, monkeypatch, scope):
    import runpy
    from pathlib import Path
    from research_store import ResearchStore
    from research_questions import ResearchQuestions
    folder = tmp_path / 'research-case'
    folder.mkdir()
    store = ResearchStore(folder, 'chart-test')
    tid = store.create_thread('연구')['id']
    saved = ResearchQuestions(store, tid).apply([{'expected_revision': 0, 'text': '다음에 무엇을 확인할까?',
        'provisional_answer': '설치 수요만 관측함', 'next_probes': ['새 상품을 조사한다'],
        'change': {'nodes': [{'id': 'j', 'kind': 'judgment', 'field': 'provisional_answer',
                              'subject': '설치 상품', 'actor': '연구자', 'state': 'interpretation'}],
                   'links': []}}])['items'][0]
    render = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'data/scripts/연구판단보기.py'))['project']
    view = render({'selected': saved, 'history': [saved]})
    _, controller = make(tmp_path, monkeypatch, scope, framing={'task_framing': '후속 조사', 'deep_execution': 1})
    seen = script(monkeypatch, {'reflect': ['설치 수요까지 확인했다', KEEP_LAST]})
    result = json.loads(controller.reframe({'kind': 'checkpoint', 'evidence': view['text'],
                                            'progress': saved['next_probes'][0], 'unchanged_reason': '이전 판본의 다음 시험을 그대로 진행한다'}))
    assert result['round'] == '1/1' and len(seen) == 2
    assert saved['revision_digest'] in seen[0][1] and '설치 수요만 관측함' in seen[0][1]
    assert '새 상품을 조사한다' in seen[1][1]


def test_working_chart_is_used_for_the_next_choice_and_direct_execution_skips_it(tmp_path, monkeypatch, scope):
    from reframe import execute_reframe
    import supervision_bus
    from prompt_builder import compile_user_command

    assert '문제공간차트' not in compile_user_command('현재 가격은?', {})
    _, controller = make_bound(tmp_path, monkeypatch, scope, framing={'task_framing': '납기 비교', 'deep_execution': 1})
    assert '문제공간차트' in compile_user_command('납기 비교', controller.framing)
    monkeypatch.setattr(supervision_bus, 'current', lambda *args: controller)
    def chart(branch, evidence, judgment, action):
        result = execute_reframe({'kind': 'chart', 'chart': {'branch': branch, 'judgment': judgment},
                                  'evidence': evidence, 'progress': action}, controller.owner, controller.task)
        return json.loads(result)['recorded']
    chart('보통판', '제작표 A: 2일', '기한 내 가능', '검토 완료')
    chart('점자판', '접수 메모: 견적 없음', '기한 미확인', '생산표 조회')
    told = chart('점자판', '생산표 B: 6일', '4일 내 불가', '대안 검색')
    assert '걸음 3 기록' in told and '길2 점자판' in told and '접수 메모' not in told   # 쓰기의 응답은 영수증 한 줄이다
    view = json.loads(execute_reframe({'kind': 'chart'}, controller.owner, controller.task))['chart']
    assert all(s in view for s in ('접수 메모: 견적 없음', '기한 미확인', '생산표 B: 6일', '4일 내 불가'))  # 같은 길의 앞선 걸음이 남는다
    seen = script(monkeypatch, {'reflect': ['대안만 조사한다', KEEP_LAST]})
    result = json.loads(controller.reframe({'kind': 'checkpoint', 'evidence': '공급자 C: 3일',
        'progress': 'C 견적 요청', 'chart': {'branch': '대안', 'judgment': '기한 내 가능'}}))
    assert result['round'] == '1/1' and len(seen) == 2
    assert all(s in seen[0][1] for s in ('제작표 A: 2일', '생산표 B: 6일', '공급자 C: 3일', 'C 견적 요청'))
    assert seen[0][1].count('공급자 C: 3일') == 1               # 점검과 함께 낸 걸음은 관측문을 다시 싣지 않는다
    assert '생산표 B: 6일' in (controller.store.directory / 'problem_chart.md').read_text()


@pytest.mark.parametrize('surface', ['native', 'mcp'])
def test_checkpoint_requires_the_current_decision_before_consuming_a_round(tmp_path, monkeypatch, scope, surface):
    import asyncio
    import mcp_server
    from api_ibl import router
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from system_tools import execute_tool
    _, controller = make_bound(tmp_path, monkeypatch, scope, framing={'task_framing': '배송 방법 비교', 'deep_execution': 2})
    seen = script(monkeypatch, {'reflect': ['택배가 늦다', KEEP, '픽업을 계속한다', KEEP_LAST]})
    payload = {'kind': 'checkpoint', 'evidence': '배송표에서 택배 3일·픽업 당일을 확인', 'progress': '픽업 재고 조회'}

    app = FastAPI()
    app.include_router(router)
    monkeypatch.setattr(mcp_server, '_http_identity', lambda ctx: (controller.owner, '', controller.task, ''))
    with TestClient(app) as client:
        monkeypatch.setattr(mcp_server, '_post_backend', lambda path, body, timeout: client.post(path, json=body).text)

        def submit(**changes):
            args = {**payload, **changes}
            if surface == 'mcp':
                return json.loads(asyncio.run(mcp_server.reframe(**args)))
            return json.loads(execute_tool('reframe', args, str(tmp_path), controller.owner))

        missing = submit()
        assert missing['checkpoint'] is False and 'chart' in missing['directive']
        assert not seen and de._state(controller)['done'] == 0
        submit(kind='chart', chart={'subject': '택배', 'judgment': '기한 초과여서 픽업부터 본다'})
        assert submit()['round'] == '1/2' and '기한 초과' in seen[0][1]
        assert submit()['checkpoint'] is False  # 직전 차례의 기록이 새 분기 판단을 대신하지 않는다.
        assert submit(unchanged_reason='픽업 재고의 회신만 기다린다')['round'] == '2/2'


def test_research_checkpoint_uses_committed_decisions_from_its_run(tmp_path, monkeypatch, scope):
    import research_context
    from research_threads import project_operation
    from research_store import ResearchStore
    from research_runner import _context

    folder = tmp_path / 'project'
    folder.mkdir()
    store = ResearchStore(folder, 'research-chart')
    tid = store.create_thread('배송 방법')['id']
    run, _ = store.begin_run(tid, '납기 비교', 'request')
    identity = dict(path=str(folder), project_uid=store.uid, project_id='project', thread_id=tid,
                    run_id=run, epoch=store.epoch, attached=True)
    with research_context.scope(identity):
        _, controller = make(tmp_path, monkeypatch, scope, framing={'task_framing': '납기 비교', 'deep_execution': 2})
        evidence = {'kind': 'checkpoint', 'evidence': '배송표에서 택배 3일·픽업 당일을 확인', 'progress': '픽업 재고 조회'}
        seen = script(monkeypatch, {'reflect': ['재고 확인', KEEP, '기존 판단 유지', KEEP_LAST]})
        missing = json.loads(controller.reframe(evidence))
        assert not missing['checkpoint'] and 'questions[].change' in missing['directive'] and not seen
        row = {'text': '기한에 맞는 방법은?', 'expected_revision': 0, 'provisional_answer': '픽업부터 본다',
               'next_probes': ['픽업 재고 조회'], 'change': {'nodes': [
                   {'id': 'pick', 'kind': 'judgment', 'subject': '픽업', 'field': 'provisional_answer'}], 'links': []}}
        pin = project_operation(dict(op='thread_update', project_ref=store.uid, thread_ref=tid, questions=[row]))['items'][0]
        with research_context.scope(None):  # MCP 재진입 스레드에서 연구 신원을 보내지 않는다.
            assert json.loads(controller.reframe(evidence))['round'] == '1/2'
            assert pin['revision_digest'] in seen[0][1] and '픽업부터 본다' in seen[0][1]
            assert not json.loads(controller.reframe(evidence))['checkpoint']
        monkeypatch.setattr('research_runner._search', None)
        assert pin['revision_digest'] in _context(store, store.thread(tid), '다음 조사')
