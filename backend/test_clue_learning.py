"""합성 자료와 모델을 써서 실제 대화 종료부터 다음 업무의 회상까지 검사한다."""
import json
from unittest.mock import Mock

import pytest

import boot_paths  # noqa: F401
import clue_experience
import clue_learning
import clue_memory
import consciousness_agent
import dialogue_continuation
import execution_turn
import ibl_registry
import limb_keys
import model_resolver
import principal
import research_context
import runtime_utils
import steer_inbox
from test_clue_memory import turn

A = "한낮에 관측한 도심 공원의 기온은 인근 도로보다 낮았다. 첫 연구의 원문이다."
B = "밤에는 바람의 세기에 따라 녹지와 도로 간 기온 차가 뒤집혔다. 둘째 연구의 원문이다."
ANSWER = "시간대와 바람을 통제해야 녹지의 냉각 효과를 비교할 수 있다. 야간에는 방향이 바뀔 가능성도 있다."
URL = "https://journals.example/paper"


def proposal():
    return dict(facts=[
        dict(title="도시 공원", scope="한낮", source=1, quote=A[:20], text="공원이 도로보다 서늘했다.",
             cues=["공원 관측"]),
        dict(title="야간 녹지", scope="밤", source=2, quote=B[:23], text="바람에 따라 온도차가 역전됐다.",
             cues=["야간 관측"])],
        judgments=[
        dict(basis="synthesis", title="녹지 비교", scope="도시 미기후", text="시각과 풍속을 통제해 비교한다.",
             cues=["냉각 비교"], premises=[1, 2], reason="관측 조건에 따라 온도 차의 부호가 바뀐다.",
             answer_quote=ANSWER[:18]),
        dict(basis="hypothesis", title="야간 역전", scope="도시 기온", text="밤에 공원이 더 더울 수 있다.",
             cues=["역전 가설"], premises=[2], check="같은 지점에서 밤에 풍속별로 재측정한다.",
             answer_quote=ANSWER[-19:])])


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: tmp_path)
    monkeypatch.setattr(runtime_utils, "in_test_process", lambda: False)
    monkeypatch.setattr(ibl_registry, "load_nodes_installed", lambda: {"nodes": {"sense": {"actions": {
        "crawl": {"research_coverage": "full"},
        "read": {"callable_contract": {"adapter": {"protocol": "document-value/1"},
                                      "read_resources": {"file": "path"}}}}}}})
    monkeypatch.setattr(model_resolver, "get_provider_for", lambda role, oneshot: ("owner-model", None))
    record = dict(member_id="a", approved=True, web=True, device_id="d", key="fixture", env={"client": "talk"})
    monkeypatch.setattr(limb_keys, "get_by_device", lambda _: record)
    monkeypatch.setattr(limb_keys, "validate", lambda _: record)
    model = Mock(return_value=json.dumps(proposal()))
    monkeypatch.setattr(consciousness_agent, "call_oneshot_provider", model)
    return model


def observe():
    for i, body in enumerate((A, B)):
        url = URL + str(i)
        clue_experience.observe("sense", "crawl", {"items": [{"text": body}], "url": url}, {"url": url})


def finish():
    return clue_learning.learn_from_reading(dict(content=ANSWER, evaluation=dict(
        review_status="NOT_RUN", response_hash=None)), "내용을 비교해줘", [])


def test_read_then_recall_across_turns(tmp_path, env, monkeypatch):
    member = principal.member("a", 4, "d")
    monkeypatch.setattr(steer_inbox, "take_or_seal", lambda *args: [])
    monkeypatch.setattr(steer_inbox, "complete", lambda *args: None)

    def factory(*args):
        observe()
        yield {"type": "final", "content": ANSWER}

    with turn(tmp_path, member, "first"):
        execution_turn.current().runner._role_provider = lambda role: "member-model"
        handoff = Mock()
        handoff.recovery.return_value = ""
        events = list(dialogue_continuation.run(factory, "private-canary", [], member.key(), "first", handoff))
        assert events == [dict(type="final", content=ANSWER)]
        assert env.call_count == 1 and env.call_args.args[0] == "member-model"
        assert "private-canary" not in env.call_args.args[1]
        assert env.call_args.kwargs["step_role"] == "clue_learning"
    graph = clue_experience.store()
    with turn(tmp_path, principal.OWNER, "second"):
        card = clue_memory.lookup(dict(op="search", query="냉각 비교"))["items"][0]
        conclusion = clue_memory.lookup(dict(op="read", id=card["id"]))["items"][0]
        assert conclusion["basis"] == "synthesis" and len(conclusion["premises"]) == 2
        assert len(clue_memory.lookup(dict(op="expand", id=card["id"]))["items"]) == 2
        observe()
        rows = finish()
        assert rows[2]["id"] == card["id"]
        assert env.call_args.args[0] == "owner-model"
        for row in rows:
            origins = graph.origins(row["id"], row["event_key"])
            assert {o.creator for o in origins} == {"owner", member.key()}
        hypothesis = graph.call(dict(op="read", id=rows[3]["id"]))["items"][0]
        assert hypothesis["basis"] == "hypothesis" and hypothesis["check"]
        assert graph.call(dict(op="append", id=rows[0]["id"], expected_revision=rows[0]["revision"],
                          key="withdraw", entry=dict(kind="revise", target_key=rows[0]["event_key"],
                          evidence="error", reason="오류", withdraw=True)),
                          origin=clue_experience.current_origin(), verified={"error"})["saved"]
        assert graph.call(dict(op="read", id=card["id"]))["state"] == "needs_review"
        assert graph.call(dict(op="read", id=rows[3]["id"]))["state"] == "active"
    for text in (A, B, URL, ANSWER):
        assert text.encode() not in graph.path.read_bytes()


def test_private_book_and_mixed_inference(tmp_path, env):
    with turn(tmp_path, principal.OWNER, "book"):
        clue_experience.observe("sense", "read", {"value": {"text": A}}, {"path": "private-canary.pdf"})
        native = [dict(type="tool_start", name="Read", id="r", input=dict(file_path="notes.md")),
                  dict(type="tool_result", id="r", result=B)]
        rows = clue_learning.learn_from_reading(dict(content=ANSWER), "", native)
        assert len(rows) == 4
        assert "private-canary" not in env.call_args.args[1]
        assert len(clue_memory.lookup(dict(op="expand", id=rows[2]["id"]))["items"]) == 2
    with turn(tmp_path, principal.member("a", 4, "d"), "next"):
        assert not clue_memory.lookup(dict(op="search", query="냉각 비교"))["items"]
        for row in rows:
            for op in ("read", "expand"):
                assert clue_memory.lookup(dict(op=op, id=row["id"]))["status"] == "unavailable"


def test_research_read_receipt_and_withdrawal(tmp_path, env):
    from research_store import ResearchStore
    from research_library import ResearchLibrary
    store = ResearchStore(tmp_path, "study")
    tid = store.create_thread("읽기")["id"]
    run, _ = store.begin_run(tid, "비교", "unique")
    ctx = dict(project_uid=store.uid, epoch=store.epoch, thread_id=tid, run_id=run, path=str(tmp_path))
    library = ResearchLibrary(store, tid)
    with turn(tmp_path, principal.OWNER, run), research_context.scope(ctx):
        for i, body in enumerate((B, A)):
            receipt = library.capture(body, title="test", origin=URL+str(i), run=run, paragraphs=[["p", body]])
            if not i:
                observe()
                assert finish() is None and not env.called
            library.access(receipt["version_ref"], 1, "p", body)
        rows = finish()
        assert len(rows) == 4
        assert clue_memory.lookup(dict(op="read", id=rows[0]["id"]))["items"][0]["source"] == (
            clue_memory.research_source(store, dict(version_ref=receipt["version_ref"],
                                        extraction_revision=1, locator="p", quote=A)))
        def revoke(*args, **kwargs):
            library.exclude(receipt["source_ref"])
            return json.dumps(proposal())
        env.side_effect = revoke
        assert finish() is None
        assert env.call_count == 2


def test_skip_and_fail_closed(tmp_path, env):
    with turn(tmp_path, principal.OWNER, "skip"):
        assert finish() is None
        clue_experience.observe("sense", "crawl", {"error": "fail", "text": A})
        assert finish() is None
        observe()
        assert clue_learning.learn_from_reading(dict(content=ANSWER), "기억하지 마", []) is None
        assert clue_learning.learn_from_reading(dict(content=ANSWER, evaluation={"review_status": "REWORK"}),
                                                "", []) is None
        assert not env.called
        for field, value in [("premises", [1, 9]), ("answer_quote", "판단이 포함되지 않은 전혀 다른 답변"),
                             ("creator", "fake"), ("text", "private@example.org")]:
            observe()
            bad = proposal()
            bad["judgments"][0][field] = value
            env.return_value = json.dumps(bad)
            assert finish() is None
        for quote in ("가짜 근거가 여기에 들어갑니다.", B[:20]):
            observe()
            bad = proposal()
            bad["facts"][0]["quote"] = quote
            env.return_value = json.dumps(bad)
            assert finish() is None
        for bad in ("not JSON", None, '{"facts":[],"judgments":[]}'):
            observe()
            env.return_value = bad
            assert not finish()
        observe()
        env.side_effect = RuntimeError("provider down")
        assert finish() is None
        def cancel(*args, **kwargs):
            execution_turn.current().cancel_check = lambda: True
            return json.dumps(proposal())
        observe()
        env.side_effect = cancel
        assert finish() is None
        assert not clue_experience.store().path.exists()
