"""study 수리설계 §5. 기록의 관측값만 재생한다. 중단 뒤 소비량은 추정하지 않는다."""
from types import SimpleNamespace

import pytest

import boot_paths  # noqa: F401
import deep_execution as de
import deep_pair as pair
from deep_budget import Budget
from test_deep_execution import make, scope  # noqa: F401

MODEL = SimpleNamespace(system_prompt="", tools=[], model="probe", context_window_tokens=65536)
USAGE = SimpleNamespace(total_input_tokens=120, total_output_tokens=100)


@pytest.fixture
def setup(tmp_path, monkeypatch, scope):
    now = [1000.]
    monkeypatch.setattr(pair, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(pair, "UNIT", pair.FORMER_UNIT)   # 기록 당시의 배정으로 재생한다
    monkeypatch.setattr(de, "_file_settings", lambda: {"policy": pair.V2})
    _, c = make(tmp_path, monkeypatch, scope, framing={"deep_execution": 1})
    c.call_deadline = float("inf")
    c.call_usage = {}
    return c, c.deep_budget, now


@pytest.mark.parametrize("level", [0, 1, 2, 3, 4, 5, 10])
def test_trials_are_local(level):
    for name in pair.VARIANTS:
        with pair.trial(name):
            plan = de.turn_plan({"deep_execution": level}, de.DEFAULTS)
            a = plan["allocation"]
            seconds = (60 * (level + 1) if name in ("time", "paired_time", "paired_full")
                       else 80 * (level + 2))
            assert a["seconds"] == (seconds if level else 0)
            if name == "paired_full" and level == 3:
                assert a == dict(seconds=240, input=450000, output=7000, reads=21)
            else:
                unit = 70000 if name in ("time", "paired_time", "paired_full") else 175000
                assert a["input"] == (unit * (level + 2) if level else 0)
    assert pair.variant_for(pair.V1) == "current"


@pytest.mark.parametrize("variant,seconds,output,allowed", [
    ("paired", 78.006, 2036, False), ("paired_time", 78.006, 2036, False),  # 7840
    ("paired", 75.1786, 1137, False), ("paired_time", 75.1786, 1137, True),  # 7841
    ("paired", 50, 1800, True), ("paired", 50.001, 1800, False), ("paired", 50, 1801, False)])
def test_pair_admission(setup, variant, seconds, output, allowed):
    c, b, now = setup
    b.variant = variant
    b.used.update(seconds=seconds, output=output)
    if not allowed:
        with pytest.raises(ValueError, match="seconds|output"):
            b.start(c, MODEL, "질문", False)
        assert not b.active and not any(b.reserved.values())
        return
    b.start(c, MODEL, "질문", False)
    assert b.limit["output"] == 3000 - output - 400
    assert b.limit["seconds"] == pytest.approx(pair.allocation(1, variant)["seconds"] - seconds - 15)
    assert b.reserved["output"] == 1200
    now[0] += 25
    ident = b.pair_id
    b.finish(c, USAGE)
    assert b.reserved == b.pending and b.pending["seconds"] == 15
    c.call_deadline = float("inf")
    b.start(c, MODEL, "대조", True)
    assert b.pair_id == ident and not any(b.pending.values())
    b.finish(c, USAGE)
    assert b.used["reads"] == 0 and not any(b.reserved.values())


@pytest.mark.parametrize("variant,allowed", [("paired", 4), ("paired_time", 10), ("paired_full", 10)])
def test_7846_read_window(setup, variant, allowed):
    c, b, now = setup
    b.level, b.variant = 3, variant
    b.used.update(seconds=99.1603, reads=5)
    b.reusing = True
    b.start(c, MODEL, "대조", True)
    # seq 322로부터의 실제 열람 기록 시각. 발송 검사 시각의 근사값이다.
    elapsed = (5.823547, 9.112175, 13.296296, 17.491358, 21.106207,
               24.254082, 30.490145, 33.328928, 37.150147, 40.526265)
    for i, seconds in enumerate(elapsed):
        c.call_tools = i
        now[0] = b.started + seconds
        if i < allowed:
            b.read(c, 30)
        else:
            with pytest.raises(ValueError, match="conclusion_time"):
                b.read(c, 30)
    c.call_tools = 10
    assert b.used["reads"] == 5 + allowed
    assert b.read_limit(c)
    assert b.allowed(c)


def test_7848_second_pair_and_parent_limits(setup):
    c, b, now = setup
    from task_tree_budget import scope as tree_scope, Tree
    with tree_scope(Tree(limit=3000)):
        with pytest.raises(ValueError, match="tree"):
            b.start(c, MODEL, "질문", False)
    c.config["budget_mode"] = "hard"
    c.usage["input"] = c.config["max_input_tokens"] - c.config["final_input_reserve"] - c.config["review_input_reserve"]
    with pytest.raises(ValueError, match="input"):
        b.start(c, MODEL, "질문", False)
    c.usage["input"] = 0
    for reads, seconds, inp, out in [(False, 24.5513, 12730, 760), (True, 9.7413, 13758, 253),
                                     (False, 20.0045, 14084, 790), (True, 10.5681, 14977, 231)]:
        c.call_deadline = float("inf")
        b.start(c, MODEL, "근거", reads)
        now[0] += seconds
        b.finish(c, SimpleNamespace(total_input_tokens=inp, total_output_tokens=out))
    assert b.used == dict(seconds=64.8652, input=55549, output=2034, reads=0)


@pytest.mark.parametrize("status", ["partial", "unknown", "unsent"])
def test_receipt_restart_and_rollback(setup, status):
    c, b, now = setup
    rows = []
    store = SimpleNamespace(record=lambda kind, value: rows.append(value), deep_balance=lambda task: rows[-1] if rows else None)
    b.attach(store, c.task)
    b.start(c, MODEL, "질문", False)
    ident = b.call_id
    b.finish(c, USAGE if status == "partial" else None, status=status, complete=False, causes=["seconds", "cancelled"])
    resumed = Budget(dict(depth=5, ordered=True, policy=pair.V1))
    resumed.attach(store, c.task)
    assert resumed.policy == pair.V2 and resumed.level == 1
    assert resumed.causes == ["seconds", "cancelled"]
    if status == "unsent":
        assert not resumed.unknown and not any(resumed.reserved.values())
        return
    assert resumed.unknown and not resumed.allowed(c) and resumed.reserved["output"]
    assert not resumed.confirm("other", input_tokens=200, output_tokens=110)
    assert resumed.confirm(ident, input_tokens=200, output_tokens=110)
    assert not resumed.confirm(ident, input_tokens=200, output_tokens=110)
    assert resumed.used["input"] == 200 and resumed.used["output"] == 110
    assert not any(resumed.reserved.values())
    rows[-1]["policy"] = "future"
    with pytest.raises(ValueError):
        resumed.attach(store, c.task)



def test_limits_on_each_read_and_multiple_causes(setup, monkeypatch):
    c, b, now = setup
    b.reusing = True
    b.start(c, MODEL, "대조", True)
    c.call_usage = {"output": b.limit["output"] - 400}
    assert not b.read_limit(c, 1)
    c.call_usage["output"] += 1
    with pytest.raises(ValueError, match="conclusion_output"):
        b.read(c, 1)
    assert b.used["reads"] == 0
    now[0] += 95
    c.call_usage["output"] += 400
    monkeypatch.setattr(c, "cancelled", lambda: True)
    c.phase = "reflect"
    assert c.call_cancelled()
    assert {"seconds", "output", "cancelled"} <= set(c.call_stop["causes"])


def test_reprice_comparison_on_actual_input(setup):
    c, b, now = setup
    b.start(c, MODEL, "기준", False)
    b.finish(c, USAGE)
    with pytest.raises(ValueError, match="입력 예산"):
        b.start(c, MODEL, "실제 입력" * 40000, True)
    b.release_comparison()
    assert not any(b.reserved.values()) and b.used["input"] == 120


@pytest.mark.parametrize("remaining,accepted", [(30.001, True), (30, True), (29.999, False)])
def test_conclusion_boundary(setup, remaining, accepted):
    c, b, now = setup
    b.reusing = True
    b.start(c, MODEL, "원문", True)
    now[0] = c.call_deadline - remaining
    assert (not b.read_limit(c, 1)) == accepted
