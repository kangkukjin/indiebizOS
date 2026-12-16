"""합성 자료와 모델을 써서 실제 대화 종료부터 다음 업무의 회상까지 검사한다."""
from collections import Counter
from contextlib import contextmanager
import json
from unittest.mock import Mock

import pytest

import boot_paths  # noqa: F401
import clue_experience
import clue_learning
import clue_memory
import clue_reading
import consciousness_agent
import delegation_tasks
import dialogue_continuation
import episode_logger
import face_config
import execution_turn
import ibl_registry
import limb_keys
import model_resolver
import principal
import research_context
import runtime_utils
import steer_inbox
import thread_context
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
    def respond(provider, payload, **kwargs):
        if kwargs["system_prompt"] == clue_learning.REVIEW:
            return json.dumps({"accepted": [row["id"] for row in json.loads(payload)]})
        return model.return_value

    model = Mock(return_value=json.dumps(proposal()), side_effect=respond)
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
        from clue_worker import _pool
        _pool.submit(lambda: None).result(timeout=5)
        assert env.call_count == 2
        for call in env.call_args_list:
            assert call.args[0] == "member-model" and "private-canary" not in call.args[1]
            assert call.kwargs["step_role"] == "clue_learning"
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


def test_control_documents_stay_with_driver_across_readers(tmp_path, env, monkeypatch):
    import guide_registry as guides

    data = tmp_path / "data"
    guide = data / "guides" / "robot.md"
    memo = data / "task_memory" / "로봇기록" / "기기" / "휠.md"
    for path in (guide, memo):
        path.parent.mkdir(parents=True)
        path.write_text(A)
    (data / "guide_db.json").write_text(json.dumps({"guides": [
        {"file": guide.name, "driver": {"id": "robot"}, "memory": "로봇기록"}]}))
    monkeypatch.setattr(guides, "DATA_PATH", data)
    monkeypatch.setattr(guides, "GUIDES_DIR", guide.parent)
    monkeypatch.setattr(guides, "TASK_MEMORY_PATH", data / "task_memory")
    native = [dict(type="tool_start", name="Read", id="r", input=dict(file_path=str(guide))),
              dict(type="tool_result", id="r", result=A)]
    with turn(tmp_path, principal.OWNER, "driver"):
        for path in (str(memo), str(memo.relative_to(tmp_path)),
                     "~workspace/" + memo.relative_to(tmp_path).as_posix()):
            clue_experience.observe("sense", "read", {"text": A}, {"path": path}, project_path=tmp_path)
        assert not clue_learning.learn_from_reading(dict(content=ANSWER), "", native)
        env.assert_not_called()
        assert execution_turn.current().clue_private

    with turn(tmp_path, principal.OWNER, "mixed") as ai:
        ai.project_path = data
        native[0]["input"]["file_path"] = str(guide.relative_to(data))
        observe()
        rows = clue_learning.learn_from_reading(dict(content=ANSWER), "", native)
        assert len(rows) == 4
        assert len(json.loads(env.call_args_list[0].args[1])["passages"]) == 2
    with turn(tmp_path, principal.member("a", 4, "d"), "member"):
        assert clue_memory.lookup(dict(op="read", id=rows[0]["id"]))["status"] == "unavailable"

    with turn(tmp_path, principal.OWNER, "other"):
        # 같은 파일 이름과 비슷한 가지는 서로 다른 자료다.
        other = data / "task_memory" / "로봇기록2" / guide.name
        other.parent.mkdir()
        other.write_text(B)
        clue_experience.observe("sense", "read", {"text": B}, {"path": str(other)})
        assert [p.text for p in clue_reading.take(execution_turn.current())] == [B]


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
        assert env.call_count == 3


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


def _read(row):
    return clue_memory.lookup(dict(op="read", id=row["id"]))["items"][0]


def test_only_reject_invalid_items_and_dependents(tmp_path, env):
    with turn(tmp_path, principal.OWNER, "partial"):
        for field, value in [("premises", [1, 9]), ("answer_quote", "판단이 포함되지 않은 전혀 다른 답변"),
                             ("creator", "fake"), ("text", "private@example.org")]:
            observe()
            bad = proposal()
            bad["judgments"][0][field] = value
            env.return_value = json.dumps(bad)
            rows = finish()
            assert len(rows) == 3 and _read(rows[-1])["basis"] == "hypothesis"
        for quote in ("가짜 근거가 여기에 들어갑니다.", B[:20]):
            observe()
            bad = proposal()
            bad["facts"][0]["quote"] = quote
            env.return_value = json.dumps(bad)
            rows = finish()
            assert len(rows) == 2 and _read(rows[0])["title"] == "야간 녹지"
            assert _read(rows[1])["premises"][0]["id"] == rows[0]["id"]

        observe()
        bad = proposal()
        bad["facts"].insert(0, None)
        bad["facts"].extend([dict(bad["facts"][1], cues=["a", "a"]), dict(bad["facts"][1], title="가" * 121)])
        bad["judgments"][0]["premises"] = [1, 2]
        bad["judgments"][1]["premises"] = [3]
        bad["judgments"].append(dict(bad["judgments"][1], reason="추가 필드"))
        env.return_value = json.dumps(bad)
        rows = finish()
        assert len(rows) == 3 and _read(rows[2])["premises"][0]["id"] == rows[1]["id"]
        cases = json.loads(env.call_args.args[1])
        assert len(cases) == 1 and cases[0]["evidence"][0]["original"] == B
        assert A not in env.call_args.args[1] and URL not in env.call_args.args[1]


def test_explicit_boundary_survives_without_contradictions(tmp_path, env):
    proof = "재검 결과 안정화 뒤 표시가 4칸 이상 이어진 시료만 다음 날 선명했다."
    answer = "표시가 4칸 이상 이어진 결과물만 통과시키는 것이 타당하다."
    good = dict(proposal()["judgments"][0], title="재검", scope="안정화 후", premises=[1],
                answer_quote=answer, text="4칸 이상을 통과 기준으로 삼는다.", reason="이튿날 선명했다.")
    facts = [dict(proposal()["facts"][0], text="4칸 이상에서 선명했다.", quote=proof[:24])]
    judgments = [good, dict(good, text="4칸 초과만 통과시킨다."), dict(good, text="14칸 이상으로 한다."),
                 dict(good, text=good["text"] + " 다만 4칸 자체와 경계 구간의 판정은 명확하지 않다.")]
    with turn(tmp_path, principal.OWNER, "boundary"):
        clue_experience.observe("sense", "crawl", {"items": [{"text": proof}], "url": URL}, {"url": URL})
        env.return_value = json.dumps(dict(facts=facts, judgments=judgments))
        rows = clue_learning.learn_from_reading(dict(content=answer), "", [])
        assert len(rows) == 2 and _read(rows[1])["text"] == good["text"]
        assert len(json.loads(env.call_args.args[1])) == 1


@pytest.mark.parametrize("result", [None, RuntimeError(), '{"accepted":[true]}', '{"accepted":[3]}',
                                    '{"accepted":[1],"creator":"fake"}', '{"accepted":[]}'])
def test_failed_review_only_keeps_reports(tmp_path, env, result):
    with turn(tmp_path, principal.OWNER, "review"):
        observe()
        env.side_effect = [json.dumps(proposal()), result]
        rows = finish()
        assert len(rows) == 2 and all(_read(r)["basis"] == "reported" for r in rows)


def test_review_subset_and_cancellation(tmp_path, env):
    with turn(tmp_path, principal.OWNER, "review"):
        observe()
        env.side_effect = [json.dumps(proposal()), '{"accepted":[2]}']
        rows = finish()
        assert len(rows) == 3 and _read(rows[-1])["basis"] == "hypothesis"

        def cancel(provider, payload, **kwargs):
            if kwargs["system_prompt"] == clue_learning.REVIEW:
                execution_turn.current().cancel_check = lambda: True
                return '{"accepted":[1,2]}'
            return json.dumps(proposal())

        observe()
        env.side_effect = cancel
        assert finish() is None

def test_repeated_anchor_preserves_linked_version_and_remaps(env):
    first = dict(source="one", text="같은 근거 요약", scope="연구")
    other = dict(source="two", text="다른 출처", scope="연구")
    linked = dict(first, text="실제로 판단에 쓴 요약")
    distinct = dict(first, text="수치 5건 포함")
    key = ("one", A, frozenset())
    batches = [
        ([first, other], [(dict(title="판단1"), [1], {})], [key, ("two", A, frozenset())]),
        ([linked, distinct], [(dict(title="판단2"), [0], {})], [key, ("one", A, frozenset(["5"]))])]
    rejected = Counter()
    env.side_effect = ['{"accepted":[1,2]}']
    binding = Mock(principal=principal.OWNER)
    facts, judgments, pair = clue_learning._review(binding, batches, rejected)
    assert pair is None
    assert env.call_count == 1 and rejected == {"repeated_anchor": 1}
    assert facts == [other, linked, distinct]
    assert judgments == [(dict(title="판단1"), [0]), (dict(title="판단2"), [1])]


def test_oversized_inference_cannot_abort_transaction(tmp_path, env):
    with turn(tmp_path, principal.OWNER, "size"):
        observe()
        data = proposal()
        data["facts"] = [dict(data["facts"][0], scope=scope) for scope in "가나다라마바"]
        data["judgments"][0].update(premises=list(range(1, 7)), text="글 " * 120,
                                    scope="범 " * 120, reason="이 " * 120)
        env.return_value = json.dumps(data)
        rows = finish()
        assert len(rows) == 7 and _read(rows[-1])["basis"] == "hypothesis"

def test_redact_only_destinations_and_sensitive_lines(tmp_path, env):
    link = "[안내서](/Users/private-canary/근거 자료.md)"
    post = "[게시물](https://x.com/user/status/2010123456789123456)"
    contact = "개인 연락처 contact@example.org 010-1234-5678"
    answer = f"{link} {ANSWER} {post}\n{contact}"
    with turn(tmp_path, principal.OWNER, "redact"):
        for i, text in enumerate([A, B]):
            url = URL + str(i)
            clue_experience.observe("sense", "crawl", dict(text=f"{text}\n{contact}", url=url), {"url": url})
        rows = clue_learning.learn_from_reading(dict(content=answer), "", [])
        assert len(rows) == 4
        for call in env.call_args_list:
            for forbidden in ("private-canary", "2010123456789123456", "contact@", "010-", "https://"):
                assert forbidden not in call.args[1]
        payload = json.loads(env.call_args_list[0].args[1])
        assert ANSWER in payload["answer"] and "[안내서]" in payload["answer"]
        assert clue_reading.GAP in payload["answer"]
        assert all(clue_reading.safe(p["text"]) for p in payload["passages"])


def test_gap_cannot_be_an_anchor(tmp_path, env):
    with turn(tmp_path, principal.OWNER, "gap"):
        observe()
        bad = proposal()
        answer = "단일 근거를 [참고](/Users/me/name.md) 후에 비교한 결과입니다."
        bad["judgments"][0]["answer_quote"] = clue_reading.redact(answer)
        env.return_value = json.dumps(bad)
        rows = clue_learning.learn_from_reading(dict(content=answer), "", [])
        assert len(rows) == 2 and env.call_count == 1


@pytest.mark.parametrize("optional", [{}, {"judgments": []}])
def test_shared_material_is_reselected_in_isolation(tmp_path, env, optional):
    public = dict(proposal()["facts"][0], title="낮 관측의 교훈")
    env.side_effect = [json.dumps(proposal()), '{"accepted":[1,2]}',
                       json.dumps(dict(facts=[public], **optional))]
    with turn(tmp_path, principal.OWNER, "mixed"):
        url = URL + "?from=cases"
        clue_experience.observe("sense", "crawl", dict(text=A, url=url), {"url": url})
        clue_experience.observe("sense", "read", {"value": {"text": B}}, {"path": "local.pdf"})
        rows = finish()
        assert len(rows) == 5
        payload = json.loads(env.call_args_list[2].args[1])
        assert set(payload) == {"passages"} and [p["text"] for p in payload["passages"]] == [A]
        assert len(clue_memory.lookup(dict(op="expand", id=rows[2]["id"]))["items"]) == 2
    with turn(tmp_path, principal.member("a", 4, "d"), "next"):
        for r in rows[:4]:
            assert clue_memory.lookup(dict(op="read", id=r["id"]))["status"] == "unavailable"
        assert _read(rows[4])["text"] == public["text"]
        assert not clue_memory.lookup(dict(op="expand", id=rows[4]["id"]))["items"]


@pytest.mark.parametrize("suffix", ["?from=cases&token=abc", "?from=private", "#access", "?key=value",
                                    "/%2FUsers%2Fperson", "?from=search&from=home"])
def test_unknown_and_auth_urls_stay_private(suffix):
    assert not clue_reading.public_url(URL + suffix)


def test_redirect_to_private_url_keeps_observation_private(tmp_path, env):
    with turn(tmp_path, principal.OWNER, "redirect"):
        clue_experience.observe("sense", "crawl", dict(text=A, url=URL, resolved_url=URL+"?access=foo"),
                                {"url": URL})
        assert clue_reading.take(execution_turn.current())[0].private


def test_chart_is_private_and_requires_an_opened_trace(tmp_path, env, monkeypatch):
    monkeypatch.setattr(ibl_registry, "load_nodes_installed",
                        lambda: {"nodes": {"self": {"actions": {"body": {}}}}})
    result = dict(status="ok", success=True, episode_id=71, path={"text": A}, items=[dict(text="not-used")])
    with turn(tmp_path, principal.OWNER, "chart"):
        for view, n in [("search", 71), ("trace", 72)]:
            clue_experience.observe("self", "body", result, dict(op="trajectory", view=view, episode_id=n))
        assert not clue_reading.take(execution_turn.current())
        clue_experience.observe("self", "body", result, dict(op="trajectory", view="trace", episode_id=71))
        rows = finish()
        assert len(rows) == 1 and "not-used" not in env.call_args.args[1]
    with turn(tmp_path, principal.member("a", 4, "d"), "other"):
        assert clue_memory.lookup(dict(op="read", id=rows[0]["id"]))["status"] == "unavailable"


def test_long_proposal_never_rebinds_dropped_parent(tmp_path, env):
    with turn(tmp_path, principal.OWNER, "overflow"):
        observe()
        data = proposal()
        data["facts"] += [None] * 4 + [data["facts"][0]]
        data["judgments"][0]["premises"] = [1, 7]
        env.return_value = json.dumps(data)
        rows = finish()
        assert len(rows) == 3 and _read(rows[-1])["basis"] == "hypothesis"


def test_evidence_does_not_authorize_unstated_recommendation(tmp_path, env):
    answer = "거래처 선별 보고서에는 직접 조절할 수 있는 손익 계산기가 있습니다."
    data = proposal()
    data["judgments"] = [dict(data["judgments"][0], answer_quote=answer[:20],
                              text="손익 계산기는 별도 추가 비용을 반영해야 한다.")]
    with turn(tmp_path, principal.OWNER, "new-claim"):
        observe()
        env.return_value = json.dumps(data)
        rows = clue_learning.learn_from_reading(dict(content=answer), "", [])
        assert len(rows) == 2 and env.call_count == 1


def test_transcript_identity_and_private_recall(tmp_path, env, monkeypatch):
    video = "X-1abcDEF23"
    config = {"read_resources": {"youtube": []}}
    monkeypatch.setattr(ibl_registry, "load_nodes_installed",
                        lambda: {"nodes": {"limbs": {"actions": {"video": config}}}})
    result = dict(success=True, video_id=video, transcript=A, items=[{"text": A}, {"text": B}])
    params = dict(op="transcript", url=f"https://youtu.be/{video}?si=private-canary")
    with turn(tmp_path, principal.OWNER, "watch"):
        for bad, args in [(result, dict(params, op="info")), (result, dict(params, video_id="wrong")),
                          (result, dict(params, url="https://youtu.be/WrongID1234")),
                          (dict(result, success=False), params), (dict(result, transcript=None), params),
                          (dict(result, truncated=True), params)]:
            clue_experience.observe("limbs", "video", bad, args)
        assert not clue_reading.take(execution_turn.current())
        for args in (params, dict(op="transcript", video_id=video)):
            clue_experience.observe("limbs", "video", result, args)
        obj = proposal()
        obj["facts"] = obj["facts"][:1]
        obj["judgments"] = [dict(obj["judgments"][0], premises=[1])]
        env.return_value = json.dumps(obj)
        rows = finish()
        assert len(rows) == 2
        assert json.loads(env.call_args_list[0].args[1])["passages"] == [
            dict(source=1, coverage="transcript", text=A)]
        assert all("private-canary" not in call.args[1] for call in env.call_args_list)
        assert _read(rows[0])["scope"].startswith("영상 자막")
        assert video in _read(rows[1])["cues"]
    with turn(tmp_path, principal.OWNER, "again"):
        hits = clue_memory.lookup(dict(op="search", query=f"{video} 자체 코딩 영상 원리"))["items"]
        assert [item["id"] for item in hits] == [rows[1]["id"], rows[0]["id"]]
    with turn(tmp_path, principal.member("a", 4, "d"), "other"):
        assert not clue_memory.lookup(dict(op="search", query=video))["items"]


QUESTION = "원래 방법은 완성된 도구가 아니라 직접 코딩하는 것이었는데?"
FIXED = "제가 도구를 추가하면서 핵심을 놓쳤습니다. 화면에 그리는 부분까지 직접 코딩하는 방식으로 수정했습니다."


def correction():
    return dict(report=dict(quote=QUESTION[:23], title="원래 방법 정정", scope="영상 설명",
                            text="사용자는 원래 방법이 직접 코딩이라고 지적했다.", cues=["원래 방법"]),
                lesson=dict(answer_quote=FIXED[:22], title="원리와 추가 도구 구분", scope="모델링 예제",
                            text="도구를 추가해 원리를 놓쳤고 화면 표시까지 직접 코딩으로 고쳤다.",
                            reason="편의 도구가 원래 학습할 구현 단계를 가렸다.", cues=["직접 코딩", "화면 표시"]))


def test_correction_without_read_and_verified_speaker(tmp_path, env):
    member = principal.member("a", 4, "d")
    with turn(tmp_path, member, "correction"):
        execution_turn.current().runner._role_provider = lambda role: "member-model"
        env.return_value = json.dumps(correction())
        report, lesson = clue_learning.learn_from_reading(
            dict(content=FIXED), QUESTION + " https://example.org/private-canary", [])
        assert env.call_count == 2
        assert all("private-canary" not in call.args[1] for call in env.call_args_list)
        graph = clue_experience.store()
        for row, speaker in [(report, member.key()), (lesson, "")]:
            origins = graph.origins(row["id"], row["event_key"])
            assert {(o.creator, o.speaker) for o in origins} == {(member.key(), speaker)}
        assert _read(lesson)["premises"][0]["event_key"] == report["event_key"]
        assert _read(report)["scope"].startswith("사용자 정정")
        assert clue_memory.lookup(dict(op="expand", id=lesson["id"]))["items"][0]["id"] == report["id"]
    with turn(tmp_path, principal.OWNER, "separate"):
        assert not clue_memory.lookup(dict(op="search", query="직접 코딩"))["items"]


def test_correction_is_all_or_nothing(tmp_path, env):
    def learn(question=QUESTION, answer=FIXED):
        return clue_learning.learn_from_reading(dict(content=answer), question, [])

    with turn(tmp_path, principal.OWNER, "bad"):
        assert not learn(answer="좋은 제안입니다. 다음에 참고하겠습니다.")
        assert not learn(question=QUESTION + " 학습하지 마")
        assert not env.called
        for part, key in (("report", "quote"), ("lesson", "answer_quote"), ("report", "speaker")):
            obj = correction()
            obj[part][key] = "검증할 수 없는 사용자 발언"
            env.return_value = json.dumps(obj)
            assert not learn()
        env.side_effect = [json.dumps(correction()), '{"accepted":[]}']
        assert not learn()
        assert not clue_experience.store().path.exists()


@contextmanager
def work_turn(origin, chain, *, calendar=False):
    with principal.narrow(principal.OWNER), delegation_tasks.received(dict(origin=origin, chain=chain)):
        with thread_context.actor_context("worker", "study-run"):
            if calendar:
                thread_context.set_task_origin_for_author("schedule")
            token = execution_turn.enter(Mock(), owner_turn=False)
            try:
                yield execution_turn.current()
            finally:
                execution_turn.leave(token)
                thread_context.clear_task_origin()


@pytest.mark.parametrize("source,chain,calendar,kind", [
    ("scheduler", ["scheduler"], False, "scheduler"),
    ("scheduler", [], False, "scheduler"),
    (None, [], True, "scheduler"),
    ("user", ["system_ai", "project:agent"], False, "delegation"),
    (None, ["project:agent"], False, "delegation"),
])
def test_work_learning_and_provenance(tmp_path, env, monkeypatch, source, chain, calendar, kind):
    monkeypatch.setattr(episode_logger, "current_trajectory_identity", lambda: {"episode_id": 71})
    monkeypatch.setattr(episode_logger, "record_trajectory_event", lambda *args: None)
    query = dict(op="search", query="냉각 비교")
    with work_turn(source, chain, calendar=calendar) as binding:
        assert not binding.owner_turn and not clue_experience.current_origin()
        assert clue_experience.learning_origin().work_kind == kind
        # HTTP 재진입에서는 호출자의 위임 사슬을 다시 받지 않아도 서버의 턴을 사용한다.
        with delegation_tasks.received({}), execution_turn.adopt_session("worker", "study-run"):
            assert not clue_experience.current_origin()
            assert clue_experience.learning_origin().delegators == tuple(chain)
            observe()
        thread_context.clear_task_origin()
        rows = finish()
        assert len(rows) == 4
        assert clue_memory.lookup(query)["items"][0]["id"] == rows[2]["id"]
        assert not clue_memory.remember({"op": "capture"}, evidence={})["saved"]
        # 위임문은 사용자 정정이 아니다.
        assert not clue_learning.learn_from_reading(dict(content=FIXED), QUESTION, [])
        assert env.call_count == 2
    graph = clue_experience.store()
    with graph.transaction() as db:
        attrs = db.execute('''SELECT w.creator,w.executor,w.task,w.kind,w.delegators,o.speaker,r.episode_id
            FROM work_origin w JOIN origin o USING(node,key,creator,executor)
            JOIN reading_episode r USING(node,key,creator,executor)''').fetchall()
        assert len(attrs) == 4
        assert {tuple(row) for row in attrs} == {
            ("owner", "worker", "study-run", kind, json.dumps(chain, separators=(",", ":")), "", 71)}
    with turn(tmp_path, principal.OWNER, "later"):
        result = clue_memory.lookup(query)
        assert result["items"][0]["id"] == rows[2]["id"]
        assert "study-run" not in json.dumps(result)


@pytest.mark.parametrize("source,chain", [("test", ["agent"]), ("training", ["scheduler"]),
                                          ("user", []), (None, [])])
def test_no_work_by_default_or_from_rehearsal(tmp_path, env, source, chain):
    with work_turn(source, chain):
        thread_context.clear_task_origin()
        assert not clue_experience.learning_origin()
        observe()
        assert not finish() and not env.called
        assert not clue_experience.store().path.exists()


def test_work_cancel_mismatched_actor_and_do_not_save(tmp_path, env):
    with work_turn("scheduler", ["scheduler"]) as binding:
        with thread_context.actor_context("different", "study-run"):
            assert not clue_experience.learning_origin()
        with delegation_tasks.received(dict(chain=["another"])):
            assert not clue_experience.learning_origin()
        observe()
        assert not clue_learning.learn_from_reading(dict(content=ANSWER), "기억하지 마", [])
        binding.cancel_check = lambda: True
        assert not finish() and not env.called


def test_work_delivery_is_answer_only(tmp_path, env, monkeypatch):
    base = "https://reports.example.org"
    monkeypatch.setattr(face_config, "get_public_base", lambda: base)
    url = base + "/f?path=report.html"
    final = dict(content=f"보고서를 발행했습니다. [결과]({url})")
    with work_turn("scheduler", ["scheduler"]):
        observe()
        clue_experience.observe("sense", "crawl", {"url": url, "text": ANSWER}, {"url": url})
        env.side_effect = [json.dumps(proposal()), '{"accepted":[1,2]}', '{"facts":[]}']
        rows = clue_learning.learn_from_reading(final, "조사 보고", [])
        assert len(rows) == 4
        first, _, last = [json.loads(call.args[1]) for call in env.call_args_list]
        assert ANSWER in first["answer"] and url not in first["answer"]
        for data in (first, last):
            assert [p["text"] for p in data["passages"]] == [A, B]
        assert "answer" not in last
    with turn(tmp_path, principal.OWNER, "verify"):
        assert _read(rows[2])["basis"] == "synthesis"
    with turn(tmp_path, principal.member("a", 4, "d"), "outsider"):
        assert not clue_memory.lookup(dict(op="search", query="냉각 비교"))["items"]


def test_work_does_not_follow_links_or_promote_external_reports(tmp_path, env, monkeypatch):
    base = "https://reports.example.org"
    monkeypatch.setattr(face_config, "get_public_base", lambda: base)
    url = base + "/f?path=test.html"
    final = f"보고서를 발행했습니다. [결과]({url})"
    with work_turn("scheduler", []):
        for path in (url, "https://other.example.org/f?path=test.html"):
            clue_reading.collect("full", {"url": path}, dict(text=A, url=path))
        passages = clue_reading.take(execution_turn.current())
        assert clue_reading.split_delivery(passages, final.replace("발행했습니다", "읽었습니다"))[1] is None
        assert clue_reading.split_delivery(passages, final.replace("test.html", "missing.html"))[1] is None
        assert clue_reading.split_delivery(passages, final.replace("reports.", "other."))[1] is None
        assert clue_reading.split_delivery(passages, final)[1].text == A
        assert not env.called


def test_long_work_protects_full_reads_from_snippet_flood(tmp_path, env):
    with work_turn("scheduler", []):
        observe()
        for i in range(clue_reading.MAX_READS * 2):
            clue_reading.collect("snippet", {"url": URL + str(i)}, {"text": "검색 발췌입니다. " * 5})
        passages = clue_reading.take(execution_turn.current())
        assert len(passages) == clue_reading.MAX_READS
        assert [p.text for p in passages if p.coverage == "full"] == [A, B]


def test_response_finishes_before_learning_and_retains_trace(tmp_path, env, monkeypatch):
    import threading
    import clue_worker
    from contextlib import closing
    monkeypatch.setattr(episode_logger, "get_base_path", lambda: tmp_path)
    episode_logger._ensure_episode_tables()
    monkeypatch.setattr(steer_inbox, "take_or_seal", lambda *args: [])
    monkeypatch.setattr(steer_inbox, "complete", lambda *args: None)
    started, release = threading.Event(), threading.Event()
    original = env.side_effect
    checks = []

    def blocked(*args, **kwargs):
        started.set()
        checks.append((execution_turn.current(), consciousness_agent.is_oneshot_background(),
                       episode_logger.current_trajectory_identity()["episode_id"]))
        assert release.wait(5)
        return original(*args, **kwargs)

    def generate(*args):
        observe()
        yield {"type": "final", "content": ANSWER}

    env.side_effect = blocked
    handoff = Mock()
    handoff.recovery.return_value = ""
    try:
        with episode_logger.trajectory_scope(task_id="delayed", episode_id=1216) as trace, \
                turn(tmp_path, principal.OWNER, "delayed"):
            assert list(dialogue_continuation.run(generate, "비교", [], "owner", "delayed", handoff)) == [
                dict(type="final", content=ANSWER)]
        assert started.wait(3) and env.call_count == 1
        assert not clue_experience.store().path.exists()
    finally:
        release.set()
        clue_worker._pool.submit(lambda: None).result(timeout=5)
    assert checks == [(None, True, 1216)] * 2
    with closing(episode_logger._get_db()) as db:
        assert db.execute("SELECT count(*) FROM trajectory_event WHERE run_id=? AND kind='clue.reading.saved'",
                          (trace.run_id,)).fetchone()[0] == 1
    with clue_experience.store().transaction() as db:
        assert db.execute("SELECT count(*) FROM reading_episode WHERE episode_id=1216").fetchone()[0] == 4


def test_background_revocation_queue_limit_and_budget(tmp_path, env, monkeypatch):
    import threading
    import clue_worker
    from providers.base import turn_token_scope, _turn_token_ledger
    monkeypatch.setattr(clue_worker, "_slots", threading.BoundedSemaphore(1))
    release = threading.Event()
    clue_worker._pool.submit(release.wait, 5)
    try:
        with turn(tmp_path, principal.member("a", 4, "d"), "revoked"):
            execution_turn.current().runner._role_provider = lambda role: "member-model"
            observe()
            first = clue_learning.learn_from_reading(dict(content=ANSWER), "", [], background=True)
            observe()
            assert clue_learning.learn_from_reading(dict(content=ANSWER), "", [], background=True) is None
        monkeypatch.setattr(limb_keys, "validate", lambda _: None)
    finally:
        release.set()
    assert first.result(timeout=5) is None and not env.called
    release = threading.Event()
    clue_worker._pool.submit(release.wait, 5)
    try:
        with turn(tmp_path, principal.OWNER, "budget"), turn_token_scope("owner", "budget", hard_token_limit=4):
            observe()
            future = clue_learning.learn_from_reading(dict(content=ANSWER), "", [], background=True)
            _turn_token_ledger.get()["input"] = 4
    finally:
        release.set()
    assert future.result(timeout=5) is None and not env.called
    assert not clue_experience.store().path.exists()


def test_learn_once_with_rediscovery_and_withdrawal(tmp_path, env, monkeypatch):
    graph = clue_experience.store()
    with turn(tmp_path, principal.OWNER, "original"):
        observe()
        assert not clue_learning.learn_from_reading(dict(content="요청하신 작업을 완료했습니다."), "", [])
        assert not env.called
        observe()
        rows = finish()
        assert env.call_count == 2
    with turn(tmp_path, principal.OWNER, "repeat"):
        monkeypatch.setattr(episode_logger, "current_trajectory_identity", lambda: {"episode_id": 918})
        observe()
        assert [r["id"] for r in finish()] == [r["id"] for r in rows]
        assert env.call_count == 2
        with graph.transaction() as db:
            assert db.execute("SELECT count(*) FROM reading_episode WHERE episode_id=918").fetchone()[0] == 4
        observe()
        assert clue_learning.learn_from_reading(dict(content=ANSWER+" 새 질문에 대한 결론."), "", [])
        assert env.call_count == 4
        assert graph.call(dict(op="append", id=rows[0]["id"], expected_revision=rows[0]["revision"],
                              key="remove", entry=dict(kind="revise", target_key=rows[0]["event_key"],
                              evidence="err", reason="오류", withdraw=True)),
                          origin=clue_experience.current_origin(), verified={"err"})["saved"]
        observe()
        assert not finish() and env.call_count == 4
        assert graph.call(dict(op="read", id=rows[2]["id"]))["state"] == "needs_review"


@pytest.mark.parametrize("kind", ["scheduler", "delegation"])
def test_work_reads_shared_and_own_only(tmp_path, env, kind):
    from dataclasses import replace
    graph = clue_experience.store()
    with turn(tmp_path, principal.OWNER, "seed"):
        observe()
        shared = finish()
        direct = clue_experience.current_origin()
    with work_turn("scheduler" if kind == "scheduler" else "user", ["parent"]):
        origin = clue_experience.learning_origin()
        assert origin.work_kind == kind
        assert clue_memory.lookup(dict(op="search", query="냉각 비교"))["items"][0]["id"] == shared[2]["id"]
        assert len(clue_memory.lookup(dict(op="expand", id=shared[2]["id"]))["items"]) == 2
        for index, author in enumerate([origin, direct, replace(origin, work_task="other"),
                                        replace(origin, executor="other"), replace(origin, delegators=("else",)),
                                        replace(origin, creator="member:else")]):
            title = f"검증대상{index}"
            row = graph.learn_reading([dict(title=title, text="specific", scope=title, basis="reported", source="s")],
                                      [], origin=author, verified={"s"}, private=True)[0]
            for op in ("read", "expand"):
                answer = clue_memory.lookup(dict(op=op, id=row["id"]))
                assert answer["status"] == ("ok" if not index else "unavailable")
            result = clue_memory.lookup(dict(op="search", query=title))
            assert any(r["id"] == row["id"] for r in result["items"]) == (index == 0)
        assert clue_memory.lookup(dict(op="search", query="냉각 비교", reader="owner"))["status"] == "invalid"
        assert not clue_memory.remember({"op": "capture"}, evidence={})["saved"]


@pytest.mark.parametrize("withdraw", [False, True])
def test_research_finishes_before_worker(tmp_path, env, withdraw):
    import threading
    import clue_worker
    from research_store import ResearchStore
    from research_library import ResearchLibrary
    store = ResearchStore(tmp_path, "study")
    tid = store.create_thread("읽기")["id"]
    run, _ = store.begin_run(tid, "비교", "unique")
    ctx = dict(project_uid=store.uid, epoch=store.epoch, thread_id=tid, run_id=run, path=str(tmp_path))
    library = ResearchLibrary(store, tid)
    release = threading.Event()
    clue_worker._pool.submit(release.wait, 5)
    try:
        with turn(tmp_path, principal.OWNER, run), research_context.scope(ctx):
            for i, body in enumerate((B, A)):
                receipt = library.capture(body, title="test", origin=URL+str(i), run=run, paragraphs=[["p", body]])
                library.access(receipt["version_ref"], 1, "p", body)
            future = clue_learning.learn_from_reading(dict(content=ANSWER), "", [], background=True)
        store.write_response(tid, run, ANSWER, "completed")
        if withdraw:
            library.exclude(receipt["source_ref"])
    finally:
        release.set()
    result = future.result(timeout=5)
    if withdraw:
        assert not result and not env.called
    else:
        assert len(result) == 4


def test_automatic_mcp_and_vector_cache_use_same_work_scope(tmp_path, env, monkeypatch):
    from contextvars import Context
    from api_ibl import ClueRequest, clue_memory_bridge
    from test_clue_vectors import Encoder
    import clue_vectors
    encoder = Encoder()
    monkeypatch.setattr(clue_vectors, "shared", clue_vectors.VectorSearch(lambda: encoder))
    graph = clue_experience.store()
    with turn(tmp_path, principal.OWNER, "direct"):
        author = clue_experience.current_origin()
        hidden = graph.learn_reading([dict(title="비공개", source="secret", basis="reported",
                                           text="소포 비공개", scope="직접")], [],
                                     origin=author, verified={"secret"}, private=True)[0]
        shared = graph.learn("public", dict(title="공용", text="소포 공용", source="notice"),
                             origin=author, verified={"notice"})
        query = dict(op="search", query="배송 지연")
        assert hidden["id"] in [item["id"] for item in clue_memory.lookup(query)["items"]]
    encoder.batches.clear()
    with work_turn("scheduler", ["scheduler"]) as binding:
        def call(payload):
            request = ClueRequest(agent_id=binding.agent, task_id=binding.task, request=payload)
            return Context().run(clue_memory_bridge, request)

        answer = call(query)
        assert answer == clue_memory.lookup(query)
        assert [item["id"] for item in answer["items"]] == [shared["id"]]
        assert not any("비공개" in text for batch in encoder.batches for text in batch)
        assert call(dict(op="read", id=hidden["id"]))["status"] == "unavailable"
        binding.cancel_check = lambda: True
        assert call(query)["status"] == "unavailable"
    assert call(query)["status"] == "unavailable"
