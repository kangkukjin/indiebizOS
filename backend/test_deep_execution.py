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
    # 기존 작업·롤백의 횟수 정책 회귀. 새 작업은 test_deep_budget 에서 별도로 검사한다.
    monkeypatch.setattr(de, "_file_settings", lambda: {"policy": "count_v1"})


@pytest.fixture
def scope():
    previous = tc.snapshot()
    made = []
    yield made
    for controller in made:
        controller.close()
    tc.restore(previous)


def make(tmp_path, monkeypatch, scope, deep=FAST, framing=None, stream=None):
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
    controller.configure(framing or {"task_framing": "문제", "first_step": "먼저 현황을 본다"})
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
    # 심층연구도 말이 없으면 1단계다(2026-12-16 — 그 전에는 0이어서 어려운 문제 다섯 건이 되돌아보기 없이 돌았다)
    assert de.depth_of({"task_framing": "x", "deep_research": True}, cfg) == 1
    assert de.depth_of({"task_framing": "x", "deep_research": True, "deep_execution": 0}, cfg) == 0  # 하지 말라는 주문은 그대로
    assert de.depth_of({"task_framing": "x", "deep_research": True, "deep_execution": 2}, cfg) == 2
    assert de.depth_of({"task_framing": "x", "needs_clarification": True}, cfg) == 0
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
    # 준비만 마치고 돌아오면 의식이 다시 볼 것이 없다(에피소드 6115·6117·6119). 첫 걸음의 끝은 의식이 그 걸음으로
    # 알아 오라고 적은 것이다 — "첫 표본·첫 후보"라는 예시는 사례 하나를 고르게 해 뺐다(2026-12-09).
    assert "준비만 마친 때는 아직 돌아갈 때가 아니다" in block and "알아 오기로 한 것을 얻은 때" in block
    assert "첫 표본" not in block
    assert "마지막 답에도 다음 지점이 적혀 있으면" in block and "한 번 더 돌아가" in block   # 닫는 점검(2026-12-06)
    research = de.execution_block({"task_framing": "x", "deep_research": True, "first_step": "후보를 넓게 본다"})
    assert "심층실행 1단계" in research and "후보를 넓게 본다" in research and 'kind="checkpoint"' in research
    assert de.execution_block({}) == ""


def test_deep_research_turn_gets_its_look_back(tmp_path, monkeypatch, scope):
    """에피소드 7624: 심층연구 턴의 실행자가 스스로 돌아왔는데 "이 턴에는 되돌아보기가 없다"를 받았다(2026-12-16)."""
    runner, controller = make(tmp_path, monkeypatch, scope,
                              framing={"task_framing": "새 지식을 낼 연구 주제를 찾는다", "deep_research": True,
                                       "first_step": "성격이 다른 세 질문을 살핀다"})
    seen = script(monkeypatch, {"reflect": ["1. 아직 없음\n2. 없음\n3. 세 후보 밖의 분야 / 지금 후보 다듬기", SWITCH]})
    work(controller, 1, 1)
    told = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "세 후보 가운데 하나에서 작은 반례를 얻었다",
                                          "progress": "그 후보의 문헌을 더 본다",
                                          "chart": {"subject": "셋째 후보", "judgment": "계산이 바로 돼 먼저 택함"}}))
    assert [phase for phase, _ in seen] == ["reflect", "reflect"]
    assert "성격이 다른 세 질문을 살핀다" in seen[0][1] and "서로 다른 길" in seen[0][1]
    assert told["checkpoint"] is True and told["round"] == "1/1" and told["verdict"] == "SWITCH"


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
    assert "다음 지점: 후보 두 개의 이용 조건을 확인하면 돌아온다" in told["content"]   # 마지막 차례도 돌아와 적을 지점을 받는다
    assert "한 번 더 불러" in told["content"] and "남은 되돌아보기 0번" in told["content"]
    memo = (controller.store.directory / "problem_chart.md").read_text(encoding="utf-8")   # 작업 메모 = 문제공간차트
    assert "먼저 현황을 본다" in memo and "실행자가 적음" in memo and "판정: SWITCH" in memo
    again = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "더 알게 된 것"}))
    assert again["closing"] is True and len(seen) == 2                # 닫는 점검은 기록만 한다. 의식은 주문한 횟수를 넘겨 부르지 않는다
    third = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "또 알게 된 것"}))
    assert third["checkpoint"] is False and len(seen) == 2            # 닫는 점검은 한 번만 받는다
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
    assert three["round"] == "3/3" and "남은 되돌아보기 0번" in three["content"]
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
    assert again["closing"] is True and len(seen) == 3                # 청하지 않았어도 돌아와 적으면 닫는 점검으로 받는다
    third = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "또 알게 된 것"}))
    assert third["checkpoint"] is False and "모두 마쳤다" in third["directive"]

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
    assert "다음 지점: 정답 세트가 나오면 돌아온다" in told["content"] and "확인받는다" not in told["content"]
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


def logged(controller, kind):
    lines = (controller.store.directory / "events.jsonl").read_text(encoding="utf-8").splitlines()
    return [row for row in map(json.loads, lines) if row.get("kind") == kind]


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
    assert "다음 지점: 초안이 나오면 돌아온다" in one["content"] and "남은 되돌아보기 1번" in one["content"]
    work(controller, 2, 1)
    two = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "예시 6개를 완성했다",
                                         "progress": "자료가 있는 다음 문항을 작성한다",
                                         "unchanged_reason": "예정한 확인을 이어간다"}))
    assert "실행자가 점검 때 적은 다음 행동: 자료가 있는 다음 문항을 작성한다" in two["content"]
    assert two["verdict"] == "WRAP" and "실행 가능한 잔여 작업은 같은 턴에서 이어간다" in two["content"]
    # 2026-12-06: 그 줄은 앞 차례와 같은 꼴('다음 지점')로 가고, 실행자는 그것을 마친 뒤 한 번 더 돌아와 적는다(닫는 점검).
    assert "다음 지점: 전달문에 설계 완성과 납품 완성의 구분" in two["content"]
    assert "계획 234개·완성 예시 6개" in two["content"] and "남은 되돌아보기 0번" in two["content"]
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
    assert told["round"] == "1/1" and "다음 지점: 표의 합계가 본문 수치와 같은지 확인한다" in told["content"]
    assert "한 번 더 불러" in told["content"] and "방향 담당자가 답하지 않는다" in told["content"]
    # 확인할 것이 '없음'이면 돌아와 적으라는 줄은 붙지 않는다
    state = {"depth": 1}
    row = {"round": 1, "verdict": "KEEP", "reason": "그대로", "judgment": "1. 같은 길\n2. 없음\n3. 없음", "next": "없음."}
    none = de._guidance(row, state)
    assert "다음 지점" not in none and "되돌아보기를 모두 마쳤다. 끝까지 진행한다." in none
    assert "다음 지점" not in de._guidance({**row, "next": ""}, state)
    # 돌아올 차례가 남은 WRAP 도 실행자가 끝내려는 차례다 — 의식이 적은 것을 그대로 전한다
    early = de._guidance({**row, "verdict": "WRAP", "next": "남은 한계를 보고에 적었는지 본다"}, {"depth": 3})
    assert "다음 지점: 남은 한계를 보고에 적었는지 본다" in early and "한 번 더 불러" in early


def test_harness_substitute_delivers_a_last_round_closing_check(tmp_path, monkeypatch, scope):
    """실행자가 돌아오지 않아 하네스가 대신 되돌아본 마지막 차례도, 끝내기 전에 확인할 것이 있으면 전한다."""
    runner, controller = make(tmp_path, monkeypatch, scope)
    script(monkeypatch, {"reflect": ["알게 된 것", "길", KEEP_WITH_CLOSING]})
    work(controller, 1, 2)
    assert de.reflect(controller, de._state(controller)) is True
    assert controller.pending and "다음 지점: 표의 합계가 본문 수치와 같은지 확인한다" in json.dumps(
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


# ── 마지막 구간의 끝 (2026-12-06, docs/LAST_LEG_END_DESIGN_2026_12_06.md) ─────────────────────────────

def chart_text(controller):
    return (controller.store.directory / "problem_chart.md").read_text(encoding="utf-8")


def test_last_leg_ends_with_a_closing_return_that_calls_no_model(tmp_path, monkeypatch, scope):
    """에피소드 7279: 의식은 마지막 차례에 '정리 전에 새 영역을 받아 맞춘다'고 판정했고, 실행자는 이미 본 품목을 다시
    조회한 뒤 정리했다. 그 판정과 그 뒤의 일을 나란히 보는 자리가 없었다. 마지막 구간도 '돌아와 적는다'로 끝난다 —
    돌아오는 곳은 하네스다. 의식을 부르지 않고 판정도 보완 요구도 내지 않는다(2026-11-16 에 없앤 끝 확인과 다르다)."""
    runner, controller = make(tmp_path, monkeypatch, scope, framing={"task_framing": "문제", "deep_execution": 2})
    seen = script(monkeypatch, {"reflect": ["길 하나", KEEP, "길 둘", SWITCH]})
    work(controller, 1, 1)
    controller.reframe({"kind": "checkpoint", "evidence": "첫 결과", "unchanged_reason": "예정한 확인을 이어간다"})
    work(controller, 2, 1)
    last = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "둘째 결과", "unchanged_reason": "예정한 확인을 이어간다"}))
    assert last["round"] == "2/2" and "다음 지점: 후보 두 개의 이용 조건을 확인하면 돌아온다" in last["content"]
    work(controller, 3, 2)
    told = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "후보 하나의 조건만 확인했다. 둘째는 접근이 막혔다",
                                          "progress": "정리한다"}))
    assert told["closing"] is True and told["round"] == "2/2 뒤" and len(seen) == 4   # 모델을 부르지 않았다
    assert "verdict" not in told                                                      # 판정을 내지 않는다
    assert "방향 담당자의 마지막 판정: 방향 전환 — 음원부터 찾아본다" in told["content"]
    assert "그때 적은 다음 지점: 후보 두 개의 이용 조건을 확인하면 돌아온다" in told["content"]
    assert "도구 호출 2회 가운데 바깥을 본 호출은 없다" in told["content"]             # 하네스가 센 것
    assert "더 갈지 여기서 정리할지는 실행자가 정한다" in told["content"]
    assert "사용자가 받는 답 끝에도 붙는다" in told["content"]                        # 단계를 주문한 턴이다
    row = logged(controller, "deep.closing")
    assert len(row) == 1 and row[0]["calls_after"] == 2 and row[0]["outside_after"] == 0
    assert row[0]["calls"] == 4                                                       # 되돌아보기와 같은 기준으로 센 호출 번호
    text = chart_text(controller)
    assert "[마지막 되돌아보기 뒤 · 하네스가 적음]" in text and "닫는 점검(마지막 되돌아보기 뒤 도구 호출 2회, 그 가운데 바깥을 본 호출 0회, " in text
    assert "후보 하나의 조건만 확인했다. 둘째는 접근이 막혔다" in text and "그때 적은 다음 행동: 정리한다" in text
    work(controller, 5, 6)
    controller.tick()
    assert controller.pending is None and not logged(controller, "deep.nudged")       # 닫는 점검 뒤로는 끼어들지 않는다
    # 답 끝의 줄: 실행자의 메모는 싣지 않고, 시킨 걸음에 쓴 호출과 그 뒤 정리에 쓴 호출을 나눠 적는다(에피소드 7281)
    final = [e["content"] for e in controller.finalize("정리했습니다.", [], lambda ev: None) if e["type"] == "final"][0]
    assert "그 뒤 실행자는 도구 호출 2회(그 가운데 바깥을 본 호출 0회, " in final
    assert "뒤에 닫는 점검으로 돌아와 적었고, 이어 6회를 더 쓰고 답을 냈습니다. 적은 글은 문제공간차트의 끝 기록에 있습니다." in final
    assert "후보 하나의 조건만 확인했다" not in final and "후보 하나의 조건만 확인했다" in chart_text(controller)


def test_ending_record_and_the_line_for_the_user_when_the_executor_does_not_come_back(tmp_path, monkeypatch, scope):
    """실행자가 닫는 점검에 돌아오지 않아도 재촉하지 않고 답을 막지 않는다. 턴이 닫힐 때 하네스가 그 사실을 적는다.
    사용자가 단계를 주문한 턴이면 답 끝에 두 줄이 붙는다 — 더 갈지는 까닭을 쥔 사용자가 정한다."""
    runner, controller = make(tmp_path, monkeypatch, scope, framing={"task_framing": "문제", "deep_execution": 2})
    seen = script(monkeypatch, {"reflect": ["길 하나", KEEP, "길 둘", SWITCH]})
    work(controller, 1, 1)
    controller.reframe({"kind": "checkpoint", "evidence": "첫 결과", "unchanged_reason": "예정한 확인을 이어간다"})
    work(controller, 2, 1)
    controller.reframe({"kind": "checkpoint", "evidence": "둘째 결과", "unchanged_reason": "예정한 확인을 이어간다"})
    work(controller, 3, 3)
    controller.tick()
    assert controller.pending is None and not logged(controller, "deep.nudged")       # 닫는 점검은 재촉하지 않는다
    events = list(controller.finalize("보고서를 만들었습니다.", [], lambda ev: None))
    final = [e["content"] for e in events if e["type"] == "final"][0]
    assert final.startswith("보고서를 만들었습니다.") and len(seen) == 4               # 끝에서 의식을 부르지 않는다
    assert "하네스가 적은 것 — 의식의 마지막 되돌아보기(2/2) 판정은 '방향 전환'" in final
    assert "후보 두 개의 이용 조건을 확인하면 돌아온다" in final
    assert "닫는 점검에 돌아오지 않았습니다. (마지막 되돌아보기 뒤 도구 호출 3회, 그 가운데 바깥을 본 호출 0회" in final
    assert controller.store.text == final                                             # 전달한 글과 저장한 글이 같다(지문 대조)
    row = logged(controller, "deep.ending")
    assert len(row) == 1 and row[0]["terminal"] is True and row[0]["returned"] is False and row[0]["calls_after"] == 3
    controller.close()
    text = chart_text(controller)
    assert "닫는 점검: 실행자는 돌아오지 않았다." in text and "마지막 되돌아보기 뒤의 호출(턴이 닫힐 때까지): 도구 호출 3회" in text
    assert text.index("[마지막 되돌아보기 뒤 · 하네스가 적음]") < text.index("[도착 · 최종 답변]")   # 끝 기록이 도착보다 앞이다


def test_default_one_level_turn_gets_the_record_but_no_line_in_the_answer(tmp_path, monkeypatch, scope):
    """말이 없어 1단계로 돈 턴(102턴 가운데 77턴)의 답에는 줄을 붙이지 않는다. 기록은 차트에 남는다."""
    runner, controller = make(tmp_path, monkeypatch, scope)
    script(monkeypatch, {"reflect": ["길", KEEP_WITH_CLOSING]})
    work(controller, 1, 1)
    controller.reframe({"kind": "checkpoint", "evidence": "표를 만들었다", "unchanged_reason": "예정한 확인을 이어간다"})
    work(controller, 2, 1)
    told = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "합계가 본문과 같다"}))
    assert told["closing"] is True and "사용자가 받는 답 끝" not in told["content"]
    events = list(controller.finalize("표를 만들었습니다.", [], lambda ev: None))
    assert [e["content"] for e in events if e["type"] == "final"] == ["표를 만들었습니다."]
    controller.close()
    text = chart_text(controller)
    assert "[마지막 되돌아보기 뒤 · 하네스가 적음]" in text and "합계가 본문과 같다" in text


def test_wrap_before_the_last_round_ends_the_returns_of_consciousness(tmp_path, monkeypatch, scope):
    """정리 판정은 주문한 횟수가 남아 있어도 의식이 돌아오는 차례의 끝이다(단계는 상한이지 목표가 아니다).
    그 뒤의 점검 호출은 닫는 점검이고, 하네스는 돌아오라고 청하지도 대신 되돌아보지도 않는다."""
    runner, controller = make(tmp_path, monkeypatch, scope, framing={"task_framing": "문제", "deep_execution": 3})
    seen = script(monkeypatch, {"reflect": ["길 하나", WRAP_WITH_CLOSING]})
    work(controller, 1, 1)
    one = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "예시 6개를 완성했다", "unchanged_reason": "예정한 확인을 이어간다"}))
    assert one["verdict"] == "WRAP" and "다음 지점: 전달문에 설계 완성과 납품 완성의 구분" in one["content"]
    work(controller, 2, 6)
    controller.tick()
    assert controller.pending is None and not logged(controller, "deep.nudged")
    assert de.reflect(controller, de._state(controller)) is False and len(seen) == 2
    told = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "전달문에 구분을 적었다"}))
    assert told["closing"] is True and told["round"] == "1/3 뒤" and len(seen) == 2
    events = list(controller.finalize("완성안을 전달합니다.", [], lambda ev: None))
    final = [e["content"] for e in events if e["type"] == "final"][0]
    assert "의식의 마지막 되돌아보기(1/3) 판정은 '마무리'" in final and "닫는 점검으로 돌아와 적었고, 이어 0회를 더 쓰고" in final


def test_turn_that_ends_with_rounds_left_says_so(tmp_path, monkeypatch, scope):
    runner, controller = make(tmp_path, monkeypatch, scope, framing={"task_framing": "문제", "deep_execution": 3})
    script(monkeypatch, {"reflect": ["길 하나", KEEP]})
    work(controller, 1, 1)
    controller.reframe({"kind": "checkpoint", "evidence": "첫 결과", "unchanged_reason": "예정한 확인을 이어간다"})
    work(controller, 2, 1)
    events = list(controller.finalize("끝냈습니다.", [], lambda ev: None))
    final = [e["content"] for e in events if e["type"] == "final"][0]
    assert "주문한 되돌아보기 3번 가운데 1번을 쓰고 끝났습니다." in final
    controller.close()
    assert "남은 되돌아보기를 쓰지 않고 끝났다." in chart_text(controller)


def test_turn_without_a_reflection_leaves_no_ending_record(tmp_path, monkeypatch, scope):
    runner, controller = make(tmp_path, monkeypatch, scope)
    work(controller, 1, 1)
    events = list(controller.finalize("바로 끝냈습니다.", [], lambda ev: None))
    assert [e["content"] for e in events if e["type"] == "final"] == ["바로 끝냈습니다."]
    assert not logged(controller, "deep.ending") and de.ending(controller) == ""


def test_other_turns_read_the_ending_record_whole_in_the_digest():
    """다른 턴이 이 턴의 길을 읽을 때 받는 줄인 글에 끝 기록은 원문으로 실린다 — 다음 회차가 못 간 걸음을 여기서 읽는다."""
    from problem_chart import Chart, digest
    chart = Chart()
    chart.begin({"task_framing": "문제", "first_step": "먼저 현황을 본다"})
    for number in (1, 2, 3):
        chart.add_map({"round": number, "by": "executor", "calls": number * 5, "learned": f"알게 된 것 {number} " + "가" * 2500,
                       "rethink": "다시 생각한 것 " + "나" * 800, "verdict": "SWITCH", "reason": f"이유 {number}",
                       "judgment": "1. 길", "next": f"다음 지점 {number}"}, 3)
    chart.set_ending({"round": 3, "depth": 3, "verdict": "SWITCH", "reason": "이유 3", "next": "새 분류를 받아 맞춘다",
                      "terminal": True, "returned": False, "note": "", "stated": "",
                      "calls_after": 19, "outside_after": 2, "observed": "[지난 되돌아보기 뒤 바깥을 본 호출]\n- [sense:used] 6회",
                      "elapsed_s": 223, "closed": True})
    chart.end("최종 답")
    text = chart.render({"task_framing": "문제"})
    assert text.index("[마지막 되돌아보기 뒤 · 하네스가 적음]") < text.index("[도착 · 최종 답변]")
    out = digest(text, limit=6000)
    assert len(text) > 6000 and len(out) <= 6000
    assert "## 마지막 되돌아보기 뒤 (원문)" in out and "그때의 다음 지점: 새 분류를 받아 맞춘다" in out
    assert "닫는 점검: 실행자는 돌아오지 않았다." in out
    assert "마지막 되돌아보기 뒤의 호출(턴이 닫힐 때까지): 도구 호출 19회, 그 가운데 바깥을 본 호출 2회, 3분 43초." in out
    assert "- [sense:used] 6회" in out
    # 도착이 이미 실린 뒤에 적어도 도착보다 앞에 놓인다
    late = Chart()
    late.begin({"task_framing": "문제"})
    late.add_map({"round": 1, "by": "executor", "calls": 1, "learned": "가", "rethink": "나", "verdict": "KEEP",
                  "reason": "그대로", "judgment": "", "next": "없음"}, 1)
    late.end("답")
    late.set_ending({"round": 1, "depth": 1, "verdict": "KEEP", "reason": "그대로", "next": "", "terminal": True,
                     "returned": False, "calls_after": 0, "outside_after": 0, "observed": "", "elapsed_s": 3, "closed": True})
    assert [r["kind"] for r in late.records] == ["map", "ending", "arrival"] and [r["n"] for r in late.records] == [1, 2, 3]


def test_reason_for_not_following_goes_where_the_executor_comes_back(tmp_path, monkeypatch, scope):
    """돌아올 지점이 있는 차례에는 따르지 않은 이유를 돌아와 적는 글에 둔다(보고서는 사람이 읽는 한 장이다, 2026-11-29).
    돌아올 지점이 없는 마지막 차례에만 최종 보고에 적는다."""
    runner, controller = make(tmp_path, monkeypatch, scope, framing={"task_framing": "문제", "deep_execution": 3})
    script(monkeypatch, {"reflect": ["길 하나", KEEP, "길 둘", SWITCH, "길 셋", KEEP_LAST]})
    assert "따르지 않았으면 다음에 돌아갈 때 이유를 함께 적는다" in de.execution_block({"task_framing": "문제", "deep_execution": 3},
                                                                              research=False)
    told = []
    for number in (1, 2, 3):
        work(controller, number, 1)
        told.append(json.loads(controller.reframe({"kind": "checkpoint", "evidence": f"결과 {number}",
                                                    "unchanged_reason": "예정한 확인을 이어간다"}))["content"])
    assert all("따르지 않았으면 다시 부를 때 이유를 함께 적는다" in text and "최종 보고에 이유" not in text for text in told[:2])
    assert "되돌아보기를 모두 마쳤다. 끝까지 진행한다." in told[2] and "따르지 않으면 최종 보고에 이유를 적는다" in told[2]
    assert "한 번 더 불러" not in told[2]


def test_research_turn_takes_the_closing_return_and_keeps_one_response_fingerprint(tmp_path, monkeypatch, scope):
    """연구 자료실이 붙은 턴: 닫는 점검은 새 판단 기록을 요구하지 않고(의식이 읽지 않는다), 답 끝의 줄은 저장한 응답 안에
    들어가 검수 기록의 지문과 전달하는 글의 지문이 같다(다르면 research_context.finish_review 가 거절한다)."""
    import hashlib
    import research_context
    from research_threads import project_operation
    from research_store import ResearchStore
    from thread_context import get_goal_eval_outcome

    folder = tmp_path / 'project'
    folder.mkdir()
    store = ResearchStore(folder, 'research-ending')
    tid = store.create_thread('배송 방법')['id']
    run, _ = store.begin_run(tid, '납기 비교', 'request')
    identity = dict(path=str(folder), project_uid=store.uid, project_id='project', thread_id=tid,
                    run_id=run, epoch=store.epoch, attached=True)
    with research_context.scope(identity):
        _, controller = make(tmp_path, monkeypatch, scope, framing={'task_framing': '납기 비교', 'deep_execution': 2})
        seen = script(monkeypatch, {'reflect': ['재고 확인', KEEP, '다른 길', SWITCH]})
        row = {'text': '기한에 맞는 방법은?', 'expected_revision': 0, 'provisional_answer': '픽업부터 본다',
               'next_probes': ['픽업 재고 조회'], 'change': {'nodes': [
                   {'id': 'pick', 'kind': 'judgment', 'subject': '픽업', 'field': 'provisional_answer'}], 'links': []}}
        project_operation(dict(op='thread_update', project_ref=store.uid, thread_ref=tid, questions=[row]))
        evidence = {'kind': 'checkpoint', 'evidence': '배송표에서 택배 3일·픽업 당일을 확인', 'progress': '픽업 재고 조회'}
        assert json.loads(controller.reframe(evidence))['round'] == '1/2'
        assert json.loads(controller.reframe({**evidence, 'unchanged_reason': '재고 회신만 기다린다'}))['round'] == '2/2'
        work(controller, 1, 2)
        told = json.loads(controller.reframe({'kind': 'checkpoint', 'evidence': '후보 하나의 조건만 확인했다'}))
        assert told['closing'] is True and len(seen) == 4                 # 새 판단 기록 없이 받는다. 모델도 부르지 않는다
        events = list(controller.finalize('픽업으로 정했습니다.', [], lambda ev: None))
        final = [e['content'] for e in events if e['type'] == 'final'][0]
        assert '닫는 점검으로 돌아와 적었고' in final and '후보 하나의 조건만 확인했다' not in final
        outcome = get_goal_eval_outcome()
        assert outcome['response_hash'] == hashlib.sha256(final.encode()).hexdigest()
        assert research_context.finish_review(final, outcome, [])['response_hash'] == outcome['response_hash']


def test_ending_lines_name_calls_that_acted_on_the_outside():
    """끝 기록과 답 끝의 줄 — 읽지는 않고 바깥에 작용한 호출이 있으면 그 수를 잇고, 없으면 글이 그대로다."""
    import problem_chart as pc
    base = {"calls_after": 44, "outside_after": 2, "elapsed_s": 799, "closed": True,
            "closing_calls": 44, "closing_outside": 2, "closing_s": 782}
    assert pc.ending_calls(base) == ("닫는 점검 뒤의 호출(턴이 닫힐 때까지): 도구 호출 0회, 그 가운데 바깥을 본 호출 0회, 17초. "
                                     "마지막 되돌아보기 뒤를 합치면 도구 호출 44회, 그 가운데 바깥을 본 호출 2회, 13분 19초.")
    # 에피소드 7286: 닫는 점검까지 6회, 그 뒤 17회 — 합 23회를 '그 뒤'로 적지 않는다
    split = {"calls_after": 23, "outside_after": 3, "elapsed_s": 213, "closed": True,
             "closing_calls": 6, "closing_outside": 2, "closing_s": 54}
    assert pc.ending_calls(split) == ("닫는 점검 뒤의 호출(턴이 닫힐 때까지): 도구 호출 17회, 그 가운데 바깥을 본 호출 1회, 2분 39초. "
                                      "마지막 되돌아보기 뒤를 합치면 도구 호출 23회, 그 가운데 바깥을 본 호출 3회, 3분 33초.")
    assert pc.ending_calls({**split, "closed": False}).startswith("마지막 되돌아보기 뒤의 호출(닫는 점검까지): 도구 호출 23회")
    assert pc.ending_calls({"closed": True}) == "마지막 되돌아보기 뒤의 호출(턴이 닫힐 때까지): 세지 못했다."
    acted = {**base, "acted_after": 2, "closing_acted": 2}
    assert "그 가운데 바깥을 본 호출 2회·바깥에 작용한 호출 2회, 13분 19초." in pc.ending_calls(acted)
    assert pc.closing_when(acted) == "마지막 되돌아보기 뒤 도구 호출 44회, 그 가운데 바깥을 본 호출 2회·바깥에 작용한 호출 2회, 13분 2초 만에"
    fields = {**acted, "round": 1, "depth": 2, "verdict": "KEEP", "next": "폰에서 확인한다", "returned": True,
              "terminal": True}
    assert "도구 호출 44회(그 가운데 바깥을 본 호출 2회·바깥에 작용한 호출 2회, 13분 2초) 뒤에 닫는 점검으로" in de._footer(fields)
    assert "도구 호출 44회(그 가운데 바깥을 본 호출 2회, 13분 2초) 뒤에 닫는 점검으로" in de._footer({**fields, "closing_acted": 0})


# ── 되돌아보기가 기록을 읽는다 (2026-12-16, docs/REFLECTION_READS_THE_RECORD_DESIGN_2026_12_16.md) ──────────

def test_rethink_gets_the_framing_as_a_reading_with_its_sources(tmp_path, monkeypatch, scope):
    """규정을 주어진 문제가 아니라 착수 때의 읽기로 놓고, 앞 대화에서 온 것을 따로 보인다."""
    runner, controller = make(tmp_path, monkeypatch, scope, framing={
        "task_framing": "문제", "first_step": "먼저 현황을 본다", "criteria": [{"text": "기준 하나"}],
        "history_summary": "사용자는 일본에서 10년 살았다고 밝혔다."})
    seen = script(monkeypatch, {"reflect": ["길", KEEP]})
    work(controller, 1, 2)
    controller.reframe({"kind": "checkpoint", "evidence": "알게 된 것", "unchanged_reason": "예정한 확인을 이어간다"})
    first = seen[0][1]
    assert "[문제 규정]" not in first
    order = [first.index(mark) for mark in ("[사용자 요청 원문]", "[앞 대화에서 가져온 것 — 착수 때 요약함]",
                                           "[착수 때 이 요청을 이렇게 읽었다 — 규정]", "[착수 때 정한 완료 기준]")]
    assert order == sorted(order)
    assert "일본에서 10년" in first.split("[앞 대화에서 가져온 것")[1].split("[착수 때 이 요청을")[0]
    assert "\n0. 요청 원문에는 없는데" in first and "누가 더했는지" in first


def test_rethink_says_so_when_nothing_came_from_earlier_talk(tmp_path, monkeypatch, scope):
    runner, controller = make(tmp_path, monkeypatch, scope)
    seen = script(monkeypatch, {"reflect": ["길", KEEP]})
    work(controller, 1, 2)
    controller.reframe({"kind": "checkpoint", "evidence": "알게 된 것", "unchanged_reason": "예정한 확인을 이어간다"})
    assert "(없음)" in seen[0][1].split("[앞 대화에서 가져온 것")[1].split("[착수 때 이 요청을")[0]


def reads_of(monkeypatch, replies):
    """script 와 같되, 호출마다 원문을 읽을 수 있는 호출이었는지도 적는다."""
    seen = []

    def fake(controller, prompt, **kw):
        seen.append((bool(kw.get("reads")), kw.get("planning_prompt"), prompt))
        return replies.pop(0) if replies else ""
    monkeypatch.setattr("supervisor_runtime.invoke", fake)
    return seen


def test_only_the_judgment_call_can_read_and_each_line_names_its_record(tmp_path, monkeypatch, scope):
    runner, controller = make(tmp_path, monkeypatch, scope)
    seen = reads_of(monkeypatch, ["길", KEEP])
    work(controller, 1, 3)
    controller.reframe({"kind": "checkpoint", "evidence": "알게 된 것 한 줄", "unchanged_reason": "예정한 확인을 이어간다"})
    (first_reads, first_system, _), (second_reads, second_system, second) = seen
    assert first_reads is False and "도구를 쓰지 않고" in first_system          # 다시 생각하기는 그대로 도구가 없다
    assert second_reads is True and 'op="evidence"' in second_system
    assert "\n0. [다시 생각한 것]이 닫았거나" in second and "닫는 길 없음" in second
    block = second.split("[메모와 원문]")[1].split("[지금까지 한 일")[0]
    rows = controller.store.tool_index(limit=400)
    total = sum(row["result"]["chars"] for row in rows)
    memo = block.split("메모:\n")[1].strip()
    assert memo.startswith("알게 된 것 한 줄")
    assert f"실행자가 적어 온 메모는 {len(memo):,}자" in block and f"원문은 {total:,}자다" in block
    listed = second.split("[지금까지 한 일")[1].split("[실행자가 다음에 하려는 것]")[0]
    for index, row in enumerate(rows, 1):
        line = next(text for text in listed.splitlines() if text.startswith(f"[{index}] "))
        assert f"→ 원문 {row['result']['chars']}자 {row['result']['id']}" in line   # 판정 호출이 이 ID 로 연다
        assert controller.store.read_evidence(row["result"]["id"])["text"]


def test_span_counts_only_the_record_since_the_last_reflection(tmp_path, monkeypatch, scope):
    runner, controller = make(tmp_path, monkeypatch, scope,
                              framing={"task_framing": "문제", "first_step": "본다", "deep_execution": 2})
    seen = reads_of(monkeypatch, ["길", KEEP, "길", KEEP_LAST])
    work(controller, 1, 3)
    controller.reframe({"kind": "checkpoint", "evidence": "첫 구간", "unchanged_reason": "예정한 확인을 이어간다"})
    work(controller, 4, 2)
    controller.reframe({"kind": "checkpoint", "evidence": "둘째 구간", "unchanged_reason": "예정한 확인을 이어간다"})
    rows = controller.store.tool_index(limit=400)
    later = sum(row["result"]["chars"] for row in rows[3:])
    assert f"원문은 {later:,}자다" in seen[3][2].split("[메모와 원문]")[1].split("[지금까지 한 일")[0]


def test_long_input_shows_its_end_and_where_the_whole_is(tmp_path, monkeypatch, scope):
    """이어 붙인 명령에서 정작 한 일은 끝에 있다(e6a00704 의 호출 19 — 앞 110자만 보여 '돌리지 않았다'로 읽혔다)."""
    runner, controller = make(tmp_path, monkeypatch, scope)
    seen = reads_of(monkeypatch, ["길", KEEP])
    execute = wrap(controller._execute)
    execute("inspect", {"command": "cd projects && python3 - <<'PY'\n" + "print(1)\n" * 60 + "PY\ncd .. && python3 -B finite.py"})
    execute("inspect", {"n": 2})
    controller.reframe({"kind": "checkpoint", "evidence": "알게 된 것", "unchanged_reason": "예정한 확인을 이어간다"})
    listed = seen[1][2].split("[지금까지 한 일")[1].split("[실행자가 다음에 하려는 것]")[0]
    long_line, short_line = [text for text in listed.splitlines() if text.startswith("[")]
    row = controller.store.tool_index(limit=400)[0]
    assert "cd projects" in long_line and "finite.py" in long_line and " … " in long_line
    assert f"전문 {row['input']['id']})" in long_line
    assert "finite.py" in controller.store.read_evidence(row["input"]["id"], 0, None)["text"]
    assert len(long_line) < 420                                       # 전문이 아니라 앞과 끝이다
    assert " … " not in short_line and "전문" not in short_line        # 짧은 입력은 그대로


def test_checked_closure_reaches_the_executor_even_on_keep(tmp_path, monkeypatch, scope):
    """닫는 길을 원문과 맞춰 본 글은 '계속'이고 갈래·질문이 없어도 실행자에게 간다."""
    checked = ("0. 길2 — 14번 원문에 체결가 $33 이 있다. 메모의 $25.40 은 표시가다. 이 길은 닫지 않는다.\n"
               "1. 같은 길이다\n2. 없음\n3. 없음\nNEXT: 초안이 나오면 돌아온다\nVERDICT: KEEP — 그대로 간다")
    none = "### 0. 닫은 길의 근거\n닫는 길 없음\n\n### 1. 현재 길\n같은 길이다\n" + KEEP.split("\n", 1)[1]
    assert de._closures_checked(checked) and not de._closures_checked(none) and not de._closures_checked(KEEP)
    runner, controller = make(tmp_path, monkeypatch, scope,
                              framing={"task_framing": "문제", "first_step": "본다", "deep_execution": 2})
    script(monkeypatch, {"reflect": ["길", checked]})
    work(controller, 1, 2)
    reply = controller.reframe({"kind": "checkpoint", "evidence": "알게 된 것", "unchanged_reason": "예정한 확인을 이어간다"})
    assert "체결가 $33" in json.dumps(reply, ensure_ascii=False)


def test_reflection_reads_only_and_does_not_spend_the_turn_share(tmp_path, monkeypatch, scope):
    """판정 호출이 받는 작업은 원문 읽기뿐이고, 사람이 주문한 횟수라 턴 전체의 감독 도구 몫에서 빼지 않는다."""
    runner, controller = make(tmp_path, monkeypatch, scope)
    work(controller, 1, 1)
    key = controller.store.tool_index(limit=400)[0]["result"]["id"]

    def manager(payload):
        with tc.actor_context(agent_id=controller.supervisor_id):
            controller.call_deadline = time.monotonic() + 60
            return json.loads(controller.tool(payload))

    controller.phase, controller.call_tools = "reflect", 0
    controller.tools_used = controller.config["max_tools_total"]          # 다른 단계가 턴의 몫을 다 썼어도
    page = manager({"op": "evidence", "id": key})
    assert page["success"] and page["result"]["id"] == key
    assert controller.tools_used == controller.config["max_tools_total"] and controller.call_tools == 1
    for op in ("state", "execute", "response", "patch", "calculate"):
        refused = manager({"op": op, "name": "inspect", "input": {}})
        assert not refused["success"] and "원문 읽기" in refused["error"]
    assert not controller.calls[1:]                                       # 대신 실행한 것이 없다
    controller.call_tools = controller.config["max_tools_per_call"]
    assert "읽은 것으로 판정을 마치세요" in manager({"op": "evidence", "id": key})["error"]
    controller.phase, controller.call_tools = "review", 0                 # 다른 단계의 몫은 그대로 센다
    assert not manager({"op": "evidence", "id": key})["success"]


@pytest.mark.parametrize("observation,advice", [
    ("두 ID가 구별됨", "Python의 정수 연산을 유지하면 큰 ID도 정확히 대조할 수 있다."),
    ("가능한 경로 열거가 반복됨", "도로를 간선으로 보고 최단 경로로 정식화하면 전체 경로 열거를 피할 수 있다."),
])
def test_keep_with_only_language_advice_reaches_executor(tmp_path, monkeypatch, scope, observation, advice):
    from supervisor_runtime import LANGUAGE_REVIEW

    _, controller = make(tmp_path, monkeypatch, scope)
    judgment = KEEP_LAST.replace("2. 없음", "2. 언어 조언:\n" + advice)
    seen = script(monkeypatch, {"reflect": [observation, judgment]})
    work(controller, 1, 1)
    told = json.loads(controller.reframe({"kind": "checkpoint", "evidence": observation,
                                          "unchanged_reason": "같은 입력 대조"}))
    assert len(seen) == 2 and LANGUAGE_REVIEW not in seen[0][1]
    assert LANGUAGE_REVIEW in seen[1][1] and observation in seen[1][1]
    assert told["verdict"] == "KEEP" and advice in told["content"]
