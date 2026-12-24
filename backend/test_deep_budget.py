"""새 작업의 판단 횟수는 관측과 자원에 따라 정해진다."""
import json
from types import SimpleNamespace

import pytest
import boot_paths  # noqa
import deep_budget
import deep_execution as de
import steer_inbox
from test_deep_execution import make, scope, script, SWITCH, KEEP


@pytest.fixture(autouse=True)
def budget_policy(monkeypatch):
    monkeypatch.setattr(de, "_file_settings", lambda: {})


def checkpoint(c, issue, **kw):
    return json.loads(c.reframe(dict(kind="checkpoint", evidence=issue, progress="후보 대조",
                                     chart={"subject": issue, "judgment": "원문 확인"}, **kw)))


@pytest.mark.parametrize("level", [0, 1, 2, 3, 10])
def test_depth(level):
    plan = de.turn_plan({"deep_execution": level}, de.settings())
    assert plan["policy"] == "budget_v1"
    assert plan["allocation"]["reads"] == (10 * (level + 2) if level else 0)
    assert de.turn_plan({}, de.settings())["depth"] == 0
    assert de.turn_plan({"deep_research": True}, de.settings())["depth"] == 1
    assert de.turn_plan({"task_framing": "세 번 점검해"}, de.settings())["depth"] == 1
    assert ("원문" in deep_budget.scope(level)) == (level >= 2)
    assert ("반증" in deep_budget.scope(level)) == (level >= 3)


def test_more_decisions_than_level(tmp_path, monkeypatch, scope):
    _, c = make(tmp_path, monkeypatch, scope, framing={"deep_execution": 3})
    seen = script(monkeypatch, {"reflect": ["대안", KEEP] * 4})
    for n in range(4):
        result = checkpoint(c, f"반례 {n}")
        assert result.get("round") == n + 1, result
        assert result["status"] == "decided"
    assert checkpoint(c, "반례 3") == result
    assert len(seen) == 8 and "공유 가정" in seen[0][1]
    assert all("모두 3번" not in prompt for _, prompt in seen)
    assert not de.tick(c)
    assert not c._language_advice
    assert de.ending(c) == ""
    assert len(seen) == 8


def test_async_once_and_invalidation(tmp_path, monkeypatch, scope):
    with steer_inbox.task_scope(["worker"], "task-deep-test"):
        _, c = make(tmp_path, monkeypatch, scope)
        seen = script(monkeypatch, {"reflect": ["대안", SWITCH]})
        with c.review_lock:
            result = checkpoint(c, "첫 실질 결과", wait=False)
            assert result["status"] == "accepted" and not seen
            assert de.tick(c)
            assert not de.tick(c)
            assert c._language_advice
            steer_inbox.post("worker", "1단계로 낮춰", c.task)
            assert not c._take_language_advice()
            assert not de.tick(c)
            assert len(seen) == 2
            steer_inbox.clear("worker", c.task)


def test_budget_limits_and_level_change(tmp_path, monkeypatch, scope):
    with steer_inbox.task_scope(["worker"], "task-deep-test"):
        _, c = make(tmp_path, monkeypatch, scope, framing={"deep_execution": 2})
        b = c.deep_budget
        b.used.update(input=170000, output=2000, seconds=70, reads=4)
        assert b.snapshot()["remaining"] == dict(input=530000, output=34000, seconds=250, reads=36)
        steer_inbox.post("worker", "1단계로 낮춰", c.task)
        steer_inbox.post("worker", "5단계로 올려", c.task, source="agent")
        b.update(c, de._state(c))
        assert b.snapshot()["remaining"] == dict(input=355000, output=25000, seconds=170, reads=26)
        steer_inbox.clear("worker", c.task)


@pytest.mark.parametrize("resource", ["seconds", "input", "output"])
def test_admission(tmp_path, monkeypatch, scope, resource):
    _, c = make(tmp_path, monkeypatch, scope)
    c.deep_budget.used[resource] = deep_budget.allocation(1)[resource]
    seen = script(monkeypatch, {})
    assert checkpoint(c, "첫 실질 결과")["status"] == "exhausted"
    assert not seen


def test_charge_and_unknown(tmp_path, monkeypatch, scope):
    _, c = make(tmp_path, monkeypatch, scope)
    b = c.deep_budget
    model = SimpleNamespace(system_prompt="", tools=[], model="probe", context_window_tokens=65536)
    c.call_deadline = float("inf")
    b.start(c, model, "질문", False)
    with pytest.raises(ValueError):
        b.start(c, model, "질문", False)
    b.read(c, 100)
    b.finish(c, SimpleNamespace(total_input_tokens=123, total_output_tokens=20))
    assert b.used["reads"] == 1 and b.used["input"] == 123 and b.used["output"] == 20
    b.start(c, model, "질문", True)
    b.finish(c, SimpleNamespace(total_input_tokens=0, total_output_tokens=0))
    assert not b.allowed(c) and b.reserved["input"] > 0


def test_real_runtime_settles_once_with_cache(tmp_path, monkeypatch, scope):
    from providers.base import ProviderMetrics
    _, c = make(tmp_path, monkeypatch, scope)
    replies = iter(["대안 검토", SWITCH])

    class Agent:
        def __init__(self, config, prompt, **kw):
            self.model, self.provider_name = "probe", "test"
            self._provider = SimpleNamespace(metrics=ProviderMetrics(), system_prompt=prompt,
                                             model=self.model, tools=kw["tools"], context_window_tokens=65536)

        def process_message_stream(self, prompt, **kw):
            assert not kw["cancel_check"]()
            self._provider.metrics.record_usage(5, {"input_tokens": 100, "output_tokens": 20,
                                                    "cache_read_input_tokens": 50})
            yield {"type": "final", "content": next(replies)}

    monkeypatch.setattr("ai_agent.AIAgent", Agent)
    monkeypatch.setattr("model_resolver.resolve", lambda role: {})
    result = checkpoint(c, "검증 결과")
    assert result.get("verdict") == "SWITCH", result
    used = c.deep_budget.snapshot()["used"]
    assert used["input"] == c.phase_usage["reflect"]["input"] == c.usage["input"] == 300
    assert used["output"] == 40


def test_parent_limit_blocks_pair(tmp_path, monkeypatch, scope):
    from task_tree_budget import scope as tree_scope, Tree
    _, c = make(tmp_path, monkeypatch, scope)
    model = SimpleNamespace(system_prompt="", tools=[], model="probe", context_window_tokens=65536)
    with tree_scope(Tree(limit=2700)):
        with pytest.raises(ValueError, match="tree"):
            c.deep_budget.start(c, model, "첫 검토", False)
    assert not c.deep_budget.active
    c.config["budget_mode"] = "hard"
    c.usage["input"] = c.config["max_input_tokens"] - c.config["final_input_reserve"] - c.config["review_input_reserve"]
    with pytest.raises(ValueError, match="input"):
        c.deep_budget.start(c, model, "첫 검토", False)


def test_superseded_before_judgment(tmp_path, monkeypatch, scope):
    with steer_inbox.task_scope(["worker"], "task-deep-test"):
        _, c = make(tmp_path, monkeypatch, scope)
        def revise(*args, **kwargs):
            steer_inbox.post("worker", "선택 조건 정정", c.task)
            return "이전 전제"
        monkeypatch.setattr("supervisor_runtime.invoke", revise)
        result = checkpoint(c, "첫 실질 결과")
        assert result["status"] == "invalid" and "verdict" not in result
        assert not c._language_advice
        steer_inbox.clear("worker", c.task)


def async_issue(c, note, **extra):
    return json.loads(c.reframe(dict(kind="checkpoint", progress="비교", evidence=note,
                                     unchanged_reason="기존 후보만 대조", wait=False, **extra)))


@pytest.mark.parametrize("chart", [False, True])
def test_queued_independent_issues_and_advice(tmp_path, monkeypatch, scope, chart):
    _, c = make(tmp_path, monkeypatch, scope)
    seen = script(monkeypatch, {"reflect": ["대안", SWITCH, "대안", SWITCH]})
    with c.review_lock:
        submit = (lambda n: checkpoint(c, n, wait=False)) if chart else (lambda n: async_issue(c, n))
        for note in ("품질 A", "비용 B", "비용 B"):
            assert submit(note)["status"] == "accepted"
        wakes = []
        monkeypatch.setattr(c.wake, "set", lambda: wakes.append(True))
        assert de.tick(c) and wakes
        assert de.tick(c) and not de.tick(c)
        assert [m["learned"] for m in c._deep["memo"]] == ["품질 A", "비용 B"]
        assert len(seen) == 4
        first, second = c.boundary(), c.boundary()
        assert first and second and first["id"] != second["id"] and not c.boundary()


def test_queued_replacement_and_sync_join(tmp_path, monkeypatch, scope):
    _, c = make(tmp_path, monkeypatch, scope)
    seen = script(monkeypatch, {"reflect": ["대안", SWITCH]})
    with c.review_lock:
        def send(text, wait):
            return json.loads(c.reframe(dict(kind="checkpoint", chart=dict(branch="비용", judgment="대조"),
                                             evidence=text, progress="비교", wait=wait)))
        for text in ("초안", "정정"):
            assert send(text, False)["status"] == "accepted"
        assert send("정정", True)["status"] == "decided"
        assert not de.tick(c) and len(seen) == 2 and not c.boundary()


def test_queued_user_change_invalidates_old_only(tmp_path, monkeypatch, scope):
    with steer_inbox.task_scope(["worker"], "task-deep-test"):
        _, c = make(tmp_path, monkeypatch, scope)
        seen = script(monkeypatch, {"reflect": ["대안", KEEP]})
        with c.review_lock:
            async_issue(c, "기존 조건")
            steer_inbox.post("worker", "대상 변경", c.task)
            async_issue(c, "새 조건")
            de.tick(c)
            de.tick(c)
            assert len(seen) == 2 and c._deep["memo"][0]["learned"] == "새 조건"
            steer_inbox.clear("worker", c.task)


def test_watcher_reviews_results_and_conflicts_on_same_branch(tmp_path, monkeypatch, scope):
    from reframe import chart_step
    _, c = make(tmp_path, monkeypatch, scope, framing={"task_framing": "성능 비교", "first_step": "실측 대조"})
    seen = script(monkeypatch, {"reflect": ["대안", KEEP] * 2})

    def step(fact, **fields):
        chart_step(c._framing_channel, dict(chart=dict(branch="성능 비교", judgment="수치 대조 필요", **fields),
                                          evidence=fact, progress="원문 확인"), controller=c)
        return de.tick(c)

    with c.review_lock:
        assert not step("준비만 완료. 파일명 목록 조회, 성능 미측정")
        assert step("첫 실측 결과 A 20, B 10")
        assert not step("첫 실측 결과 A 20, B 10")
        assert step("독립 실측은 A 5, B 30으로 앞선 순위와 모순")
        assert not de.tick(c) and len(seen) == 4


def test_chart_signal_distinguishes_progress_from_evidence(tmp_path, monkeypatch, scope):
    from reframe import chart_step
    _, c = make(tmp_path, monkeypatch, scope)
    seen = script(monkeypatch, {"reflect": ["대안", KEEP] * 3})

    def step(fact, signal):
        chart_step(c._framing_channel, dict(chart=dict(branch="A", judgment="검토", review=signal),
                                          evidence=fact, progress="확인"), controller=c)

    with c.review_lock:
        with pytest.raises(ValueError, match="review"):
            step("오입력", "invalid")
        step("inventory", "progress")
        assert not de.tick(c)
        step("x", "result")
        step("page 2", "progress")
        assert de.tick(c)
        step("y", "change")
        assert de.tick(c)
        step("z", "conflict")
        assert de.tick(c)
        assert not de.tick(c) and len(seen) == 6
        assert [m["learned"] for m in c._deep["memo"]] == ["x", "y", "z"]


def test_watcher_and_explicit_checkpoint_share_chart_evidence(tmp_path, monkeypatch, scope):
    from reframe import chart_step
    _, c = make(tmp_path, monkeypatch, scope)
    seen = script(monkeypatch, {"reflect": ["대안", SWITCH]})
    with c.review_lock:
        chart_step(c._framing_channel, dict(chart=dict(branch="A", judgment="대조", review="result"),
                                          evidence="실측 1", progress="확인"), controller=c)
        result = json.loads(c.reframe(dict(kind="checkpoint", evidence="실측 1", progress="확인")))
        assert result["status"] == "decided"
        assert not de.tick(c) and len(seen) == 2 and not c.boundary()


def test_step_handed_to_comparison_is_not_judged_again(tmp_path, monkeypatch, scope):
    """에피소드 8000: 다시 생각하는 동안 적힌 걸음이 대조에 놓여 판정까지 받았는데, 판단이 끝나자 그 걸음만으로 한 번 더 돌았다.
    대조가 통째로 본 걸음은 따로 다시 판단하지 않는다. 같은 길에 새 근거가 적히면 그때 판단한다."""
    from reframe import chart_step
    _, c = make(tmp_path, monkeypatch, scope)
    seen, replies = [], ["대안", SWITCH, "대안", KEEP]

    def step(branch, fact, **fields):
        chart_step(c._framing_channel, dict(chart=dict(branch=branch, judgment="대조", review="result", **fields),
                                          evidence=fact, progress="확인"), controller=c)

    def fake(controller, prompt, **kw):
        seen.append(prompt)
        if len(seen) == 1:   # 감독이 다시 생각하는 동안 실행자가 다른 길을 닫는다
            step("B", "B는 값이 맞는 매물 0건 " + "가" * 400, state="closed", reopen="25만원 아래로 나오면")
        return replies.pop(0)

    monkeypatch.setattr("supervisor_runtime.invoke", fake)
    with c.review_lock:
        step("A", "A 첫 결과")
        assert de.tick(c)
        handed = seen[1].split("[다시 생각하는 동안 실행자가 적은 걸음]")[1]
        assert "가" * 400 in handed and "길을 닫음(다시 열 조건: 25만원 아래로 나오면)" in handed
        assert not de.tick(c) and len(seen) == 2
        merged = [e for path in (tmp_path / "store").rglob("events.jsonl")
                  for e in map(json.loads, path.read_text(encoding="utf-8").splitlines()) if e["kind"] == "deep.merged"]
        assert len(merged) == 1 and merged[0]["step"] == 2
        step("B", "B 본문 9건 중 5건은 부품이 없다")
        assert de.tick(c) and len(seen) == 4
        assert [m["learned"] for m in c._deep["memo"]] == ["A 첫 결과", "B 본문 9건 중 5건은 부품이 없다"]


def test_failed_judgment_hands_nothing_over(tmp_path, monkeypatch, scope):
    """판단이 성립하지 않았으면 그 대조에 놓였던 걸음은 본 것이 아니다. 제 몫의 판단이 남는다."""
    from reframe import chart_step
    _, c = make(tmp_path, monkeypatch, scope)
    seen, replies = [], ["대안", "", "대안", KEEP]

    def step(branch, fact):
        chart_step(c._framing_channel, dict(chart=dict(branch=branch, judgment="대조", review="result"),
                                          evidence=fact, progress="확인"), controller=c)

    def fake(controller, prompt, **kw):
        seen.append(prompt)
        if len(seen) == 1:
            step("B", "B 첫 결과")
        return replies.pop(0)

    monkeypatch.setattr("supervisor_runtime.invoke", fake)
    with c.review_lock:
        step("A", "A 첫 결과")
        assert not de.tick(c) and len(seen) == 2
        assert de.tick(c) and c._deep["memo"][-1]["learned"] == "B 첫 결과"
