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
    assert plan["allocation"]["reads"] == (3 * (level + 2) if level else 0)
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
    assert c._language_advice is None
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
        assert b.snapshot()["remaining"] == dict(input=110000, output=2000, seconds=50, reads=8)
        steer_inbox.post("worker", "1단계로 낮춰", c.task)
        steer_inbox.post("worker", "5단계로 올려", c.task, source="agent")
        b.update(c, de._state(c))
        assert b.snapshot()["remaining"] == dict(input=40000, output=1000, seconds=20, reads=5)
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
