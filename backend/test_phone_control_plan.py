"""Offline acceptance cases for the installed phone runner. No external devices or messages."""
import boot_paths  # noqa: F401
import copy
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace

import pytest
import phone_native_control as native
import resident_pcs
import resident_store
from test_phone_native_control import setup, hub, phone_env, _client, _enroll_phone  # noqa: F401
from test_android_control import pc, flow  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
PKG = "example.shop"
PLAN = (ROOT / "data/instruments/phone_plan.py").read_text()
LIST = {"action": "ui_read_list", "package": PKG, "within": {"resource_id": "orders"}, "coverage": "to_end"}
FIND = {"action": "ui_find", "package": PKG, "selector": {"label": "상세"}}
TAP = {"action": "tap", "target": {"package": PKG, "selector": {"label": "상세"}},
       "expect": {"package": PKG, "selector": {"label": "열림"}}}


def screen(labels, page=1, forward=False):
    def node(ref, label, path):
        return dict(ref=ref, label=label, path=path, resource_id="row", clickable=True,
                    cls="Button", enabled=True, password=False)
    elements = [dict(node(0, "", "0"), resource_id="orders", scrollable=True, can_forward=forward)]
    elements.extend(node(i, label, f"0/{i}") for i, label in enumerate(labels, 1))
    return dict(success=True, window_id=1, ui_contract=1, package=PKG, truncated=False, width=200, height=300,
                snapshot_id=f"{page:064x}", count=len(elements), elements=elements)


@pytest.fixture
def device(setup, phone_env, monkeypatch):
    impl, _ = setup
    impl.capabilities = lambda: json.dumps(dict(native_control=1, execution_contract=1, plan_control=1))
    impl.beginPlan = lambda *a: "ok"
    impl.planActive = lambda job: True
    d = SimpleNamespace(pages=[screen(["상세"])], sent=[], fail=False, cancelled=threading.Event())
    monkeypatch.setattr(native, "_lease", {"active": False, "owner": "", "until": 0})

    def call(method, *args):
        if method == "snapshot":
            return d.pages[0]
        payload = json.loads(args[0])
        d.sent.append(payload)
        if d.fail:
            raise RuntimeError("connection lost")
        if method == "hardware":
            return {"success": True, "verified": True, "brightness": payload["value"], "brightness_auto": False}
        if method == "notificationReview":
            return {"success": True, "ticket": payload["request_id"], "state": "awaiting_owner"}
        assert method == "uiControl"
        d.pages.pop(0)
        return {"control": {"success": True, "dispatched": True}}

    monkeypatch.setitem(sys.modules, "indiebiz_android", SimpleNamespace(call=call))
    return d


def prepare(req, device="phone", generation="gen"):
    caps = native.capabilities()["android_control"]
    return pc.prepare({"request": req, "source": PLAN,
                       "native_control": dict(caps, device=device, generation=generation)})


def execute(d, req, jid="job"):
    plan = prepare(req)
    cmd = {"op": "control", "inputs": plan["inputs"], "generation": "gen",
           "screen_context": {"available": True, "origin": "test"}}
    return plan, native.execute(jid, cmd, d.cancelled)


def verify(plan, result, recovered_text=None):
    ref = {"kind": "guestpc", "task_id": "job"}
    job = dict(limb="phone", task_ref=ref, request_id=plan["request_id"], generation="gen")
    task = dict(target="phone", task_ref=ref, verification={k: plan[k] for k in
                ("request", "request_id", "platform", "source_sha256")})
    task["recovered_text"] = recovered_text
    ledger = dict(job, state="succeeded", result=result)
    ctx = {"receipts": {"plan_ref": dict(available=True, producer="Android제어부품", value=plan),
                        "job_ref": dict(available=True, action="limbs:guestpc", value=job, task=ledger)}}
    return pc.verify_task(dict(task=task, observation=ledger), ctx)


def sequence(*parts):
    return {"action": "sequence", "steps": list(parts)}


@pytest.mark.parametrize("bad", [
    sequence(), sequence(FIND, {"action": "volume_status"}), sequence(FIND, dict(LIST, package="other.shop")),
    sequence(sequence(FIND)), sequence(*([FIND] * 9)), sequence(dict(TAP, x=12)),
    dict(FIND, selector={"index": 0}), dict(FIND, selector={"within": {"label": "x"}}),
    dict(LIST, max_scrolls=True), dict(LIST, max_items=101), dict(LIST, stop_on="x"),
    {"action": "ui_wait", "until": {"package": PKG, "gone": {}, "selector": {}}},
    sequence({"action": "reply_prepare"}), sequence({"action": "home"}),
])
def test_reject_before_dispatch(bad):
    with pytest.raises(ValueError):
        pc.validate(bad)


def test_real_hub_submission_is_bound_to_generation_and_deduplicated(hub, device):
    rec = _enroll_phone()
    c = _client(hub, rec, lambda *a: pytest.fail("fallback"))
    c.step(inline=True, wait=0)
    step = {"action": "brightness", "value": 120}
    plan = prepare(sequence(step, dict(step, value=130)), rec["device_id"], rec["registration"]["generation"])
    cmd = {"op": "control", "inputs": plan["inputs"], "timeout": 30}
    first = resident_pcs.submit(rec["device_id"], cmd)
    assert resident_pcs.submit(rec["device_id"], cmd)["job_id"] == first["job_id"]
    c.step(inline=True, wait=0)
    c.step(inline=True, wait=0)
    observed = resident_store.wait_result(first["job_id"], 0)
    assert observed.get("value", {}).get("completed_steps") == [1, 2], observed
    assert len(device.sent) == 2


def test_public_ibl_refuses_old_device_before_submit(flow, installed_functions):
    run, state = flow
    out = run('return [fn:Android연속제어]{대상:"pc-1",요청들:[{action:"status"}]}')
    assert out["status"] == "failed" and out["failure"]["code"] == "CONTROL_UPDATE_REQUIRED"
    assert not any(k == "limbs:guestpc" for k, _ in state["calls"])


def test_tap_wait_and_verify_original_observations(device):
    device.pages.append(screen(["열림"], 2))
    plan, result = execute(device, sequence(FIND, TAP, {"action": "ui_snapshot", "package": PKG}))
    out = verify(plan, result)
    assert out["verified"], out
    assert out["result"]["elements"][0]["ref"] == 0
    assert len(device.sent) == 1 and device.sent[0]["ref"] == 1
    result["value"]["steps"][0]["observation"]["package"] = "other.shop"
    assert not verify(plan, result)["verified"]


@pytest.mark.parametrize("truncated", [True, False])
def test_ambiguous_or_truncated_stops_before_action(device, truncated):
    device.pages = [dict(screen(["상세", "상세"]), truncated=truncated)]
    plan, result = execute(device, sequence(FIND, TAP, FIND))
    out = verify(plan, result)
    assert out["status"] == "failed" and not device.sent
    assert out["result"]["completed_steps"] == [1] and out["result"]["not_started_steps"] == [3]


def test_partial_result_after_unacknowledged_input_and_restart(device):
    device.fail = True
    plan, result = execute(device, sequence(FIND, TAP, FIND))
    assert verify(plan, result)["status"] == "unknown"
    recovered = native.interrupted("job", plan["inputs"], "restart")
    assert recovered["steps"][1]["status"] == "unknown" and recovered["not_started_steps"] == [3]
    assert len(device.sent) == 1
    assert not native.execute("job", dict(op="control", inputs=plan["inputs"], generation="gen",
                              screen_context={"available": True}), device.cancelled)["success"]
    assert len(device.sent) == 1


@pytest.mark.parametrize("next_rows,expected", [
    (["B", "C", "B", "D"], ["A", "B", "C", "B", "D"]),
    (["X", "Y"], None), (["C", "D", "C"], None)
])
def test_list_boundary_preserves_repeated_values(device, next_rows, expected):
    device.pages = [screen(["A", "B", "C"], forward=True), screen(next_rows, 2)]
    plan, result = execute(device, LIST)
    out = verify(plan, result)
    assert len(device.sent) == 1
    if expected:
        assert out["verified"] and out["result"]["reached_end"], out
        assert [r["text"] for r in out["result"]["items"]] == expected
    else:
        assert not out["verified"]
        assert out["result"]["steps"][0]["observation"]["stopped_by"] == "overlap_uncertain"


def test_approval_returns_only_a_pending_ticket(device):
    plan, result = execute(device, {"action": "reply_prepare", "reply_ref": "a"*32, "text": "모의 답장"})
    out = verify(plan, result)
    assert out["result"]["state"] == "awaiting_owner" and len(device.sent) == 1
    assert device.sent[0]["action"] == "reply_prepare"


def test_changed_plan_and_lease(device):
    plan = prepare(FIND)
    cmd = {"op": "control", "inputs": plan["inputs"], "screen_context": {"owner_key": "a"}}
    altered = copy.deepcopy(cmd)
    altered["inputs"]["request"]["selector"]["label"] = "변조"
    with pytest.raises(ValueError, match="CONTROL_PLAN_MISMATCH"):
        native.validate(altered)
    other = dict(cmd, screen_context={"owner_key": "b"})
    assert not native.busy(cmd, claim=True)
    assert native.busy(other)
    native.release(cmd, True)
    assert native.busy(other) and not native.busy(cmd)


def test_public_ibl_one_dispatch_and_receipt_recheck(flow, installed_functions, device):
    run, state = flow

    def execute_plan(plan):
        command = dict(op="control", inputs=plan["inputs"], generation="gen",
                       screen_context={"available": True, "origin": "test"})
        return native.execute("job", command, device.cancelled)["value"]

    state.update(native_control=native.capabilities()["android_control"], terminal=True,
                 source=PLAN, runner=execute_plan, timeout=30)
    out = run('return [fn:Android연속제어]{대상:"pc-1",요청들:$steps}', {"steps": [FIND, LIST]})
    assert out["verified"] and out["result"]["items"][0]["text"] == "상세", out
    state.pop("runner")
    assert sum(k == "limbs:guestpc" for k, _ in state["calls"]) == 1


def test_queue_refuses_second_screen_job_but_recovers_first_receipt(hub, device):
    from thread_context import actor_context
    rec = _enroll_phone()
    c = _client(hub, rec, lambda *a: pytest.fail("fallback"))
    c.step(inline=True, wait=0)

    def submit(req):
        plan = prepare(req, rec["device_id"], rec["registration"]["generation"])
        return {"op": "control", "inputs": plan["inputs"], "timeout": 30}

    with actor_context(origin="test"):
        first = submit(FIND)
        receipt = resident_pcs.submit(rec["device_id"], first)
        assert resident_pcs.submit(rec["device_id"], first)["job_id"] == receipt["job_id"]
        with pytest.raises(ValueError, match="SCREEN_BUSY"):
            resident_pcs.submit(rec["device_id"], submit(FIND))


def test_cancel_blocks_next_step(device, monkeypatch):
    finish = native.Journal.finish

    def cancel_after_first(journal, row):
        finish(journal, row)
        device.cancelled.set()

    monkeypatch.setattr(native.Journal, "finish", cancel_after_first)
    _, result = execute(device, sequence(FIND, TAP))
    assert result["unknown"] and result["not_started_steps"] == [2] and not device.sent


def test_one_page_and_exact_within(device):
    s = screen(["첫째", "둘째"])
    for i in (1, 2):
        s["elements"].append(dict(s["elements"][i], path=f"0/{i}/1", ref=i+2, label="상세"))
    s["count"] = len(s["elements"])
    device.pages = [s]
    req = dict(FIND, selector={"label": "상세", "within": {"label": "둘째"}})
    plan, result = execute(device, req)
    assert [m["ref"] for m in verify(plan, result)["result"]["matches"]] == [4]
    assert not device.sent


def test_wait_never_infers_gone_from_truncated_tree(device):
    device.pages = [dict(screen(["other"]), truncated=True)]
    plan, result = execute(device, {"action": "ui_wait", "until": {"package": PKG, "gone": {"label": "상세"}}})
    assert verify(plan, result)["status"] == "failed" and not device.sent


def test_large_list_requires_original_file_digest(device):
    device.pages = [screen(["행" * 600 for _ in range(45)])]
    plan, result = execute(device, LIST)
    assert "value_ref" in result and "value" not in result
    assert verify(plan, result)["status"] == "unknown"
    text = Path(result["value_ref"]["path"]).read_text()
    assert not verify(plan, result, text.replace("행", "변"))["verified"]
    checked = verify(plan, result, text)
    assert checked["verified"] and len(checked["result"]["items"]) == 45
    assert "observation" not in checked["result"]["steps"][-1]
    assert not device.sent


def test_same_label_in_two_containers_cannot_trigger_any_input(device):
    device.pages = [screen(["장바구니", "장바구니"])]
    plan, result = execute(device, dict(FIND, selector={"label": "삭제", "within": {"label": "장바구니"}}))
    assert verify(plan, result)["failure"]["code"] == "AMBIGUOUS_TARGET"
    assert device.sent == []


def test_aggregate_screen_requirement_checked_on_hub_before_queue(hub, device):
    from thread_context import actor_context
    rec = _enroll_phone()
    c = _client(hub, rec, lambda *a: pytest.fail("fallback"))
    c.step(inline=True, wait=0)
    with actor_context(origin="scheduler"):
        for req in [sequence(FIND, TAP), dict(LIST, max_scrolls=0), {"action": "reply_targets", "package": PKG}]:
            plan = prepare(req, rec["device_id"], rec["registration"]["generation"])
            with pytest.raises(PermissionError):
                resident_pcs.submit(rec["device_id"], {"op": "control", "inputs": plan["inputs"],
                                                       "screen_context": {"available": True}})
    assert not resident_store.pending(rec["device_id"], "control")


def test_lost_reply_after_scroll_and_changed_package(device):
    device.pages = [screen(["A", "B"], forward=True), dict(screen(["foreign"], 2), package="other.app")]
    plan, result = execute(device, LIST)
    checked = verify(plan, result)
    assert checked["status"] == "unknown" and "foreign" not in json.dumps(checked)
    assert len(device.sent) == 1


def test_bounded_read_and_incomplete_to_end_are_distinct(device):
    device.pages = [screen(["A", "B"], forward=True)]
    req = dict(LIST, max_scrolls=0, coverage="bounded")
    plan, result = execute(device, req)
    out = verify(plan, result)
    assert out["verified"] and out["result"]["truncated"] and not out["result"]["reached_end"]
    plan, result = execute(device, dict(req, coverage="to_end"), "later")
    assert verify(plan, result)["status"] == "failed" and not device.sent


def test_corrupt_journal_has_no_invented_not_started_steps(device):
    plan, _ = execute(device, FIND)
    file = native._directory("job") / "plan.json"
    record = json.loads(file.read_text())
    record["state"]["steps"] = []
    file.write_text(json.dumps(record))
    recovered = native.interrupted("job", plan["inputs"], "restart")
    assert recovered["unknown"] and "not_started_steps" not in recovered


def test_local_approval_refusal_precedes_launch(device, setup):
    setup[0].beginPlan = lambda *a: "ROUTE_REVIEW_REQUIRED: review locally"
    plan, result = execute(device, sequence({"action": "app_launch", "package": PKG}, TAP))
    assert not result["side_effects_possible"] and not device.sent
    assert result["error"].startswith("ROUTE_REVIEW_REQUIRED")
    assert setup[0].entered == setup[0].released


@pytest.mark.parametrize("error", ["PROTECTED_APP", "APP_NOT_ALLOWED", "WINDOW_CHANGED"])
def test_launch_waits_for_previous_window_without_relaunch(device, monkeypatch, error):
    bridge = sys.modules["indiebiz_android"]
    original = bridge.call
    device.pages = [screen(["이전"]), screen(["상세"], 2)]
    transient = [error]

    def during_transition(method, *args):
        if method == "snapshot" and transient:
            raise RuntimeError(transient.pop())
        return original(method, *args)

    monkeypatch.setattr(bridge, "call", during_transition)
    plan, result = execute(device, sequence({"action": "app_launch", "package": PKG}, FIND))
    assert verify(plan, result)["verified"]
    assert [part["op"] for part in device.sent] == ["app_launch"]


def test_non_launch_wait_still_stops_on_protected_window(device, monkeypatch):
    def protected(method, *args):
        raise RuntimeError("PROTECTED_APP")

    monkeypatch.setattr(sys.modules["indiebiz_android"], "call", protected)
    _, result = execute(device, {"action": "ui_wait", "until": {"package": PKG}})
    assert result["value"]["error"].startswith("PROTECTED_APP")
    assert not device.sent


@pytest.mark.parametrize("action", ["tap", "scroll"])
def test_post_input_window_transition_only_repeats_observation(device, monkeypatch, action):
    bridge = sys.modules["indiebiz_android"]
    original = bridge.call
    pending = ["WINDOW_CHANGED"]

    def transition(method, *args):
        if method == "snapshot" and device.sent and pending:
            raise RuntimeError(pending.pop())
        return original(method, *args)

    monkeypatch.setattr(bridge, "call", transition)
    if action == "tap":
        device.pages = [screen(["상세"]), screen(["열림"], 2)]
        request = sequence(TAP)
    else:
        device.pages = [screen(["A", "B"], forward=True), screen(["B", "C"], 2)]
        request = LIST
    plan, result = execute(device, request)
    assert verify(plan, result)["verified"]
    assert not pending and len(device.sent) == 1
