"""시작한 되돌아보기는 끝까지 가서 전달된다. 실행자가 그 사이에 일했다는 것은 버릴 까닭이 아니다.

2026-12-22 의 실제 기록(감독 사건 26턴)에서 판단이 버려진 세 자리를 재생한다 — 판단하는 동안 적힌 걸음,
못 끝낼 만큼 적은 배정 시간, 전달을 기다리는 동안 적힌 걸음.
"""
import time
from types import SimpleNamespace

import pytest

import boot_paths  # noqa: F401
import deep_execution as de
import deep_pair as pair
import steer_inbox
from reframe import chart_step
from test_deep_execution import make, scope, SWITCH  # noqa: F401

MODEL = SimpleNamespace(system_prompt="", tools=[], model="probe", context_window_tokens=65536)


def usage(output=800):
    return SimpleNamespace(total_input_tokens=14000, total_output_tokens=output)


@pytest.fixture
def controller(tmp_path, monkeypatch, scope):  # noqa: F811
    monkeypatch.setattr(de, "_file_settings", lambda: {})
    with steer_inbox.task_scope(["worker"], "task-deep-test"):
        _, c = make(tmp_path, monkeypatch, scope)
        assert c.deep_budget.variant == "current"
        with c.review_lock:
            yield c
        steer_inbox.clear("worker", c.task)


def step(c, fact, branch="길 A", review="result"):
    chart_step(c._framing_channel, dict(chart=dict(branch=branch, judgment="대조", review=review),
                                       evidence=fact, progress="다음 확인"), controller=c)


def respond(monkeypatch, during):
    """during = {"independent"|"comparison": 그 호출이 도는 동안 일어나는 일}. 실제 호출처럼 중단 여부를 묻는다."""
    seen = []

    def invoke(c, prompt, **kw):
        stage = "comparison" if kw.get("reads") else "independent"
        seen.append((stage, prompt))
        during.pop(stage, lambda: None)()
        assert kw["phase"] == "reflect"
        if not c.conditions_valid(c._deep["conditions"]):
            return ""
        return SWITCH if kw.get("reads") else "다시 꼽은 길"
    monkeypatch.setattr("supervisor_runtime.invoke", invoke)
    return seen


@pytest.mark.parametrize("stage", ["independent", "comparison"])
@pytest.mark.parametrize("branch", ["길 A", "길 B"])
def test_steps_during_judgment_do_not_discard_it(controller, monkeypatch, stage, branch):
    c = controller
    seen = respond(monkeypatch, {stage: lambda: step(c, "도는 동안 얻은 결과", branch, "change")})
    step(c, "첫 결과")
    assert de.tick(c)
    # 대조 전에 적힌 걸음은 대조가 읽는다. 대조 중에 적힌 걸음은 조언에 붙어 간다.
    assert ("도는 동안 얻은 결과" in seen[1][1]) == (stage == "independent")
    text = c.boundary()["instruction"]
    assert ("도는 동안 얻은 결과" in text) == (stage == "comparison")
    assert "첫 결과" not in text.split("이 판단 뒤에 적힌 걸음")[-1] or stage == "independent"
    if stage == "comparison":
        # 대조가 보지 못한 걸음은 사라지지 않고 자기 차례의 판단을 받는다.
        assert de.tick(c) and "도는 동안 얻은 결과" in seen[2][1]
    else:
        # 대조가 통째로 본 걸음은 그 판단이 본 것이다(에피소드 8000). 같은 길에 새 근거가 적히면 그때 판단한다.
        assert not de.tick(c) and len(seen) == 2
        step(c, "그 뒤에 얻은 결과", branch, "change")
        assert de.tick(c) and "그 뒤에 얻은 결과" in seen[2][1]


def test_steps_before_delivery_travel_with_the_advice(controller, monkeypatch):
    c = controller
    respond(monkeypatch, {})
    step(c, "첫 결과")
    assert de.tick(c)
    step(c, "전달 전에 끝낸 일", review="progress")
    text = c.boundary()["instruction"]
    assert "이 판단 뒤에 적힌 걸음" in text and "전달 전에 끝낸 일" in text
    assert not c.boundary()


def test_undelivered_advice_without_new_steps_is_unchanged(controller, monkeypatch):
    c = controller
    respond(monkeypatch, {})
    step(c, "첫 결과")
    assert de.tick(c)
    assert "이 판단 뒤에 적힌 걸음" not in c.boundary()["instruction"]


def test_research_decisions_during_judgment_do_not_discard_it(controller, monkeypatch):
    c = controller
    records = []
    c.context["research"] = {"checkpoint_decisions": records}
    pin = dict(question_id="q", revision=1, revision_digest="a", answer_excerpt="저장한 답")
    respond(monkeypatch, {"comparison": lambda: records.append(pin)})
    step(c, "첫 결과")
    assert de.tick(c)
    assert c._language_advice


@pytest.mark.parametrize("stage", ["independent", "comparison"])
@pytest.mark.parametrize("change", ["user", "goal"])
def test_user_and_goal_changes_still_discard(controller, monkeypatch, stage, change):
    c = controller

    def turn():
        if change == "user":
            steer_inbox.post("worker", "대상을 바꿔", c.task)
        else:
            c.framing = {**c.framing, "task_framing": "다른 목표"}
    respond(monkeypatch, {stage: turn})
    step(c, "첫 결과")
    assert not de.tick(c)
    assert not c._language_advice and not c.deep_budget.results


@pytest.fixture
def clock(controller, monkeypatch):
    now = [1000.]
    monkeypatch.setattr(pair, "time", SimpleNamespace(monotonic=lambda: now[0]))
    controller.call_usage = {}
    controller.call_deadline = float("inf")
    return controller, controller.deep_budget, now


def leave(b, **left):
    """배정에서 이만큼만 남긴다."""
    b.used.update({k: pair.allocation(b.level)[k] - v for k, v in left.items()})


def test_first_level_holds_five_ordinary_judgments(clock):
    """끝난 판단 30번의 중앙값: 41초·입력 28,852·출력 1,216."""
    c, b, now = clock
    for _ in range(5):
        for reads, seconds, inp, out in [(False, 25, 13500, 800), (True, 16, 15352, 416)]:
            c.call_deadline = float("inf")
            b.start(c, MODEL, "근거", reads)
            now[0] += seconds
            b.finish(c, SimpleNamespace(total_input_tokens=inp, total_output_tokens=out))
    assert not b.unknown and b.used["output"] == 6080


def test_first_level_holds_three_heavy_judgments(clock):
    """ep7944·7945(Claude Opus)의 실제 사용량. 한 번에 출력 8,524~8,560·열람 10회를 써서 두 번째가 시작되지 못했다."""
    c, b, now = clock
    for _ in range(3):
        for reads, seconds, inp, out in [(False, 25, 9158, 2534), (True, 53, 100115, 5990)]:
            c.call_deadline = float("inf")
            b.start(c, MODEL, "근거", reads)
            now[0] += seconds
            b.finish(c, SimpleNamespace(total_input_tokens=inp, total_output_tokens=out))
        b.used["reads"] += 10
    assert not b.unknown and b.used["output"] == 25572
    assert b.used["reads"] <= pair.allocation(1)["reads"]


@pytest.mark.parametrize("unit", pair.PRIOR_UNITS)
def test_work_started_under_a_former_allocation_continues(clock, unit):
    c, b, _ = clock
    prior = dict(b.snapshot(), number=1, attempted=[], allocated=pair.scaled(1, unit),
                 used=dict(input=28395, output=1202, seconds=50.18, reads=0))
    b.recover(prior)
    assert b.used["seconds"] == 50.18 and b.snapshot()["remaining"]["seconds"] == pytest.approx(189.82)
    with pytest.raises(ValueError):
        b.recover({**prior, "allocated": dict(prior["allocated"], seconds=91)})


def test_started_pair_gets_time_to_finish(clock):
    """ep7943 두 번째 판단: 50.2초를 쓰고 시작해 대조에 17.3초가 남았다. 첫 대조는 21.5초 걸렸다."""
    c, b, now = clock
    leave(b, input=181605, output=1798, seconds=39.82)
    spent = b.used["seconds"]
    b.start(c, MODEL, "질문", False)
    now[0] += 22.5
    b.finish(c, usage(759))
    c.call_deadline = float("inf")
    b.start(c, MODEL, "대조", True)
    now[0] += 40
    c.call_usage = {"output": 1100}   # 남은 배정(1,039)을 넘겼다
    assert b.allowed(c)
    now[0] += 20
    assert not b.allowed(c)           # 끝낼 몫도 유한하다
    b.finish(c, usage(1100))
    c.call_usage = {}
    assert b.used["seconds"] == pytest.approx(spent + 82.5)   # 넘겨 쓴 양을 그대로 적는다
    assert not b.allowed(c)           # 새 판단은 시작하지 않는다


@pytest.mark.parametrize("seconds,output,accepted", [
    (25.1, 3000, True), (24.9, 3000, False), (90, 800, True), (90, 799, False)])
def test_pair_that_cannot_finish_does_not_start(clock, seconds, output, accepted):
    c, b, _ = clock
    leave(b, seconds=seconds, output=output)
    if accepted:
        b.start(c, MODEL, "질문", False)
        assert b.limit["seconds"] >= 60 and b.limit["output"] >= 2000
    else:
        with pytest.raises(ValueError, match="seconds|output"):
            b.start(c, MODEL, "질문", False)
        assert not b.active and not b.unknown


def test_finishing_share_never_exceeds_parent_limits(clock):
    from task_tree_budget import scope as tree_scope, Tree
    c, b, _ = clock
    leave(b, seconds=10)
    pair.time.time = time.time
    with tree_scope(Tree(deadline=time.time() + 5)):
        b.start(c, MODEL, "대조", True)
        assert b.limit["seconds"] <= 5


def test_reads_close_in_time_to_conclude(clock):
    c, b, now = clock
    leave(b, seconds=20)
    b.start(c, MODEL, "대조", True)
    now[0] += 29
    b.read(c, 100)
    now[0] += 2
    with pytest.raises(ValueError, match="conclusion_time"):
        b.read(c, 100)
    assert b.allowed(c)               # 열람만 닫혔다. 판정은 이어서 쓴다


def test_stop_reason_names_the_cause(clock):
    c, b, now = clock
    b.start(c, MODEL, "질문", False)
    c._deep = dict(conditions=c.review_conditions("deep"))
    c.phase = "reflect"
    c.call_deadline = float("inf")    # 가짜 시계와 겹치지 않게 호출 시한은 뺀다
    assert not c.call_cancelled()
    now[0] += 241
    assert c.call_cancelled() and "seconds" in c.call_stop["reason"]
    c.call_stop, now[0] = None, now[0] - 241
    c.framing = {**c.framing, "task_framing": "다른 목표"}
    assert c.call_cancelled() and "premise_changed" in c.call_stop["reason"]
