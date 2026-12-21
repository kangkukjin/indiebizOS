"""학습한 가설과 판정의 분리, 길 간 의존 관계, 동기·비동기 합류."""
import json

import pytest

import boot_paths  # noqa: F401
import advice_delivery
import deep_execution as de
import deep_review
from test_deep_execution import make, scope, script, SWITCH  # noqa: F401

SEND = 'SEND: {"choice":"선정 기준","evidence":"같은 비교군에서 저가법도 동률","action":"복합법의 우선순위를 낮춘다"}'
DECISION = SWITCH.replace("NEXT:", "CLOSE: []\n" + SEND + "\nNEXT:")


@pytest.fixture
def controller(tmp_path, monkeypatch, scope):
    monkeypatch.setattr(de, "_file_settings", lambda: {"policy": "budget_v2"})
    _, c = make(tmp_path, monkeypatch, scope, framing={"deep_execution": 3})
    with c.review_lock:
        yield c


def step(branch="시험", version="a", review="result", source="원본"):
    return dict(branch=branch, judgment="근거 대조", review=review, sources=[dict(id=source, revision=version)])


def checkpoint(c, *, wait=False, version="a"):
    return json.loads(c.reframe(dict(kind="checkpoint", evidence="길1 검산 통과", progress="출처 확인",
                                     chart=step(version=version), wait=wait)))


def test_7844_keep_confirmation_and_refresh_before_comparison(controller, monkeypatch):
    c = controller
    chart = c._framing_channel.chart
    seen = []

    def respond(_, prompt, **kwargs):
        seen.append(prompt)
        if len(seen) == 1:
            chart.add_step(step(review="confirm"), "독립 검산 통과", "비교 계속")
            chart.add_step(step("출처", source="논문", review="progress"), "비교 문서 확보", "자료실 밖 제외")
            return "독립 가설"
        return DECISION

    monkeypatch.setattr("supervisor_runtime.invoke", respond)
    assert checkpoint(c)["status"] == "accepted"
    assert de.tick(c)
    assert "독립 검산 통과" in seen[1] and "자료실 밖 제외" in seen[1]
    assert not de.tick(c)
    text = c.boundary()["instruction"]
    assert "저가법" in text and "독립 가설" not in text and "음원" not in text
    assert not c.boundary()


@pytest.mark.parametrize("when", ["independent", "comparison", "dispatch"])
def test_shared_revision_reversal(controller, monkeypatch, when):
    c = controller
    chart = c._framing_channel.chart

    def reverse():
        chart.add_step(step("다른 길", version="b", review="conflict"), "원문 정정", "재검증")

    def respond(_, prompt, **kwargs):
        phase = "comparison" if kwargs.get("reads") else "independent"
        if when == phase:
            reverse()
        return DECISION if kwargs.get("reads") else "가설"

    monkeypatch.setattr("supervisor_runtime.invoke", respond)
    checkpoint(c)
    assert de.tick(c) == (when == "dispatch")
    if when == "dispatch":
        reverse()
    assert not c.boundary() and not c._language_advice


@pytest.mark.parametrize("same", [True, False])
def test_incomplete_never_sent_or_cached(controller, monkeypatch, same):
    c = controller
    replies = ["독립 가설", ""] + ([] if same else ["새 가설"]) + [DECISION]
    seen = script(monkeypatch, {"reflect": replies})
    checkpoint(c)
    assert not de.tick(c)
    assert not c.boundary() and not c.deep_budget.results
    assert deep_review.summary(c._deep)["incomplete"] == 1
    assert c._deep["memo"][-1]["hypothesis_ref"]
    assert not de.tick(c) and len(seen) == 2
    assert checkpoint(c, wait=True, version="a" if same else "b")["status"] == "decided"
    assert len(seen) == (3 if same else 4)
    assert ("독립 가설" if same else "새 가설") in seen[-1][1]
    assert not c.boundary()


@pytest.mark.parametrize("send", ["", "SEND: null", "SEND: {}", SEND + "\n" + SEND, "SEND: invalid"])
def test_no_fallback_to_entire_report(controller, monkeypatch, send):
    script(monkeypatch, {"reflect": ["독립 가설", DECISION.replace(SEND, send)]})
    checkpoint(controller)
    assert de.tick(controller)
    assert not controller.boundary()
    assert controller._deep["memo"][-1]["verdict"] == "SWITCH"


def test_wrap_needs_checked_original(controller, monkeypatch):
    c = controller
    script(monkeypatch, {"reflect": ["가설", DECISION.replace("SWITCH", "WRAP")]})
    assert checkpoint(c, wait=True)["status"] == "held"
    c.deep_budget.read_ids.add("checked")
    with pytest.raises(ValueError):
        deep_review.parse('CLOSE: ["other"]', c.deep_budget, "WRAP")
    assert deep_review.parse('CLOSE: ["checked"]\nSEND: null', c.deep_budget, "WRAP")[1] == "no_change"


@pytest.mark.parametrize("submitted", [False, True])
def test_sync_joins_async_once(controller, monkeypatch, submitted):
    c = controller
    seen = script(monkeypatch, {"reflect": ["가설", DECISION]})
    checkpoint(c)
    assert de.tick(c)
    notice = advice_delivery.reserve(c, "api")
    if submitted:
        assert advice_delivery.submit(c, notice["id"])
    result = checkpoint(c, wait=True)
    assert result["status"] == ("already_dispatched" if submitted else "decided")
    assert not advice_delivery.submit(c, notice["id"]) and len(seen) == 2
    assert not c.boundary()


@pytest.mark.parametrize("reason", ["cancel", "finalize", "authority", "goal", "source", "action"])
def test_invalidate_reserved(controller, monkeypatch, reason):
    c = controller
    script(monkeypatch, {"reflect": ["가설", DECISION]})
    checkpoint(c)
    assert de.tick(c)
    ident = advice_delivery.reserve(c, "cli")["id"]
    if reason == "cancel":
        monkeypatch.setattr(c, "cancelled", lambda: True)
    elif reason == "finalize":
        c.finalizing = True
    elif reason == "authority":
        c.context["allowed_tools"] = []
    elif reason == "goal":
        c.framing["task_framing"] = "새 목표"
    elif reason == "action":
        c.action_revision += 1
    else:
        c._framing_channel.chart.add_step(step("자료", "b"), "변경", "확인")
    assert not advice_delivery.submit(c, ident)
    assert not c.advice_reservations and not c._language_advice


def test_unverified_rejection_and_summary(controller, monkeypatch):
    import final_evaluator
    c = controller
    script(monkeypatch, {"reflect": ["가설", "0. 자료 없음으로 길을 닫는다\n" + DECISION]})
    assert checkpoint(c, wait=True)["status"] == "held"
    assert "미완료 판단 있음" in str(final_evaluator.work_record(c))
    de.ending(c)
    rows = [json.loads(line) for line in (c.store.directory / "events.jsonl").read_text().splitlines()]
    summary = next(row for row in rows if row["kind"] == "deep.summary")
    assert summary["judgments"] == 0 and summary["incomplete"] == 1


def test_question_revisions_and_unrelated_updates(controller):
    import deep_budget
    c = controller
    records = [dict(question_id="q", revision=1, revision_digest="a")]
    c.context["research"] = {"checkpoint_decisions": records}
    conditions = deep_budget._job(c, 0, None, "관측", "", records)["conditions"]
    records.append(dict(question_id="other", revision=1, revision_digest="x"))
    assert c.conditions_valid(conditions)
    records.append(dict(question_id="q", revision=2, revision_digest="b"))
    assert not c.conditions_valid(conditions)


@pytest.mark.parametrize("verdict", ["KEEP", "SWITCH"])
def test_nonterminal_judgment_without_close_is_recorded_but_not_sent(controller, monkeypatch, verdict):
    # qwen2.5:3b의 실제 대조는 NEXT와 VERDICT만 남기기도 했다.
    reply = f"NEXT: 다시 판단할 근거 변화 또는 없음  \nVERDICT: {verdict} — 남은 길을 탐색해야 함"
    script(monkeypatch, {"reflect": ["독립 검토", reply]})
    checkpoint(controller)
    assert de.tick(controller)
    assert not controller.boundary()
    row = controller._deep["memo"][-1]
    assert row["verdict"] == verdict and row["delivery"] == "missing_close"
    assert row["reason"] == "남은 길을 탐색해야 함"


def test_one_selective_output_contract(controller, monkeypatch):
    seen = script(monkeypatch, {"reflect": ["검토", DECISION]})
    assert checkpoint(controller, wait=True)["status"] == "decided"
    prompt = seen[-1][1]
    assert "마지막 두 줄" not in prompt
    assert "열람할 도구 결과가 없다" in prompt and "길1 검산 통과" in prompt
    assert "아래 목록의 줄마다" not in prompt
    assert prompt.index("CLOSE:") < prompt.index("SEND:") < prompt.index("NEXT:") < prompt.index("VERDICT:")
    assert prompt.count("VERDICT:") == 1


@pytest.mark.parametrize("line", ["", "CLOSE: []\nCLOSE: []", "CLOSE: null", "CLOSE: [bad]", 'CLOSE: ["unread"]'])
def test_closing_must_always_have_one_verified_list(controller, monkeypatch, line):
    c = controller
    c.deep_budget.read_ids.add("other")
    script(monkeypatch, {"reflect": ["검토", DECISION.replace("CLOSE: []", line).replace("SWITCH", "WRAP")]})
    assert checkpoint(c, wait=True)["status"] == "held"
    assert not c.boundary() and not c.deep_budget.results


@pytest.mark.parametrize("line", ["CLOSE: x", "CLOSE: []\nCLOSE: []", 'CLOSE: ["unread"]'])
def test_explicit_invalid_closure_is_not_an_omission(controller, monkeypatch, line):
    script(monkeypatch, {"reflect": ["검토", DECISION.replace("CLOSE: []", line)]})
    assert checkpoint(controller, wait=True)["status"] == "held"
    assert not controller.boundary()


@pytest.mark.parametrize("reply", ["VERDICT: KEEP 또는 SWITCH 또는 WRAP — 이유 한 문장",
                                   "VERDICT: KEEP — 유효\nVERDICT: SWITCH — 중복",
                                   "VERDICT: KEEP", "VERDICT: KEEPING — 잘못된 표지"])
def test_invalid_verdict_does_not_turn_into_keep(controller, monkeypatch, reply):
    script(monkeypatch, {"reflect": ["검토", "CLOSE: []\nSEND: null\nNEXT: 없음\n" + reply]})
    assert checkpoint(controller, wait=True)["status"] == "held"
    assert not controller.deep_budget.results


def test_missing_close_with_send_never_injects(controller, monkeypatch):
    c = controller
    script(monkeypatch, {"reflect": ["검토", DECISION.replace("CLOSE: []\n", "")]})
    checkpoint(c)
    assert de.tick(c)
    assert not c.boundary()
    result = checkpoint(c, wait=True)
    assert result["status"] == "decided" and SEND not in result["content"]
    assert c._deep["memo"][-1]["delivery"] == "missing_close"


def test_empty_next_does_not_eat_verdict(controller, monkeypatch):
    c = controller
    reply = "검산: 다시 확인\nCLOSE: []\nSEND: null\nNEXT:  \nVERDICT: KEEP — 관측 필요"
    script(monkeypatch, {"reflect": ["검토", reply]})
    assert checkpoint(c, wait=True)["status"] == "decided"
    assert c._deep["memo"][-1]["next"] == ""


def test_markdown_labels_and_numbered_next(controller, monkeypatch):
    c = controller
    reply = ("검산: 새 반례\n**CLOSE:** []\n" + SEND +
             "\n4. NEXT: 원문 재검산\n**VERDICT:** SWITCH — 새 검증 필요\n\n")
    script(monkeypatch, {"reflect": ["검토", reply]})
    checkpoint(c)
    assert de.tick(c)
    assert c._deep["memo"][-1]["next"] == "원문 재검산"
    assert "저가법" in c.boundary()["instruction"] and not c.boundary()


def test_legacy_rejection_without_close_is_held(controller, monkeypatch):
    c = controller
    reply = "0. 자료 없음으로 길을 닫는다\n" + DECISION.replace("CLOSE: []\n", "")
    script(monkeypatch, {"reflect": ["검토", reply]})
    assert checkpoint(c, wait=True)["status"] == "held"
    assert not c.boundary()


def test_actual_tool_evidence_remains_available(controller, monkeypatch):
    c = controller
    key = c._start("inspect", {"task": "원문 확인"})
    c._finish(key, "검산 원문")
    seen = script(monkeypatch, {"reflect": ["가설", DECISION]})
    assert checkpoint(c, wait=True)["status"] == "decided"
    prompt = seen[-1][1]
    assert "열람할 도구 결과가 없다" not in prompt
    assert "inspect" in prompt and 'op="evidence"' in prompt


def test_empty_template_and_verified_close(controller, monkeypatch):
    c = controller
    c.deep_budget.read_ids.add("checked")
    reply = ('검산: 검증을 마침\nCLOSE: ["checked"]\nSEND: null\n'
             'NEXT: <다시 판단할 관측 또는 없음>\nVERDICT: WRAP — 원문 확인 완료')
    script(monkeypatch, {"reflect": ["가설", reply]})
    assert checkpoint(c, wait=True)["verdict"] == "WRAP"
    assert not c._deep["memo"][-1]["next"]
