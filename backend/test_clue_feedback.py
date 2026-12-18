"""단서의 상세 열람 → 선택 → 나중 관측 → 다음 조회. 모델만 대역을 쓴다."""
import json
from unittest.mock import Mock

import pytest

import boot_paths  # noqa: F401
import clue_experience
import clue_feedback
import clue_learning
import clue_memory
import consciousness_agent
import dialogue_continuation
import episode_logger
import execution_chart
import execution_turn
import model_resolver
import principal
import runtime_utils
import steer_inbox
from test_clue_memory import turn

BEFORE = "기존 방식으로 확인한 대조 시험은 누락된 행 때문에 실패했다."
AFTER = "같은 표를 끝까지 확인한 대조 시험이 누락 없이 통과했다."
METHOD = "부분 자료에서 집계하기 전에 미확인 구간을 확인했다."
ANSWER = "최종 응답 원문은 단서의 적용 근거로 저장하지 않는다."


def use(current="pass", previous="fail", decision="applied"):
    return dict(choice=1, decision=decision, scope="분할 표 누락 검사", text="집계 범위를 확인한 뒤 대조했다.",
                before=dict(n=1, quote=BEFORE if previous == "fail" else "기존 방법의 대조 시험은 정상적으로 통과했다.",
                            outcome=previous) if previous else None,
                after=dict(n=3, quote=AFTER if current == "pass" else "같은 표의 대조 시험에서 누락된 행이 확인되어 실패했다.",
                           outcome=current) if current else None)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: tmp_path)
    monkeypatch.setattr(runtime_utils, "in_test_process", lambda: False)
    monkeypatch.setattr(model_resolver, "get_provider_for", lambda *a, **k: ("test", None))
    monkeypatch.setattr(episode_logger, "current_trajectory_identity", lambda: {"episode_id": 111})
    monkeypatch.setattr(episode_logger, "record_trajectory_event", Mock())
    mock = Mock()
    mock.uses = [use()]
    mock.accept = True

    def respond(provider, payload, **kwargs):
        data = json.loads(payload)
        if kwargs["system_prompt"].endswith(clue_feedback.REVIEW):
            assert data[0]["category"] == "clue_use"
            verdict, reason = ("full", "supported") if data[0]["after"] else ("decision_only", "missing_result")
            if not mock.accept:
                verdict, reason = "reject", "unrelated"
            return json.dumps({"accepted": [], "uses": [dict(id=1, verdict=verdict, reason=reason)]})
        assert "choices" in data and ANSWER not in payload
        return json.dumps(dict(trials=[], judgments=[], uses=mock.uses))

    mock.side_effect = respond
    monkeypatch.setattr(consciousness_agent, "call_oneshot_provider", mock)
    graph = mock.graph = clue_experience.store()
    with turn(tmp_path, principal.OWNER, "original"):
        mock.origin = clue_experience.current_origin()
        mock.fact = dict(title="표 대조", method=METHOD, source="proof", text="모든 자료를 본 뒤에야 합계를 판정할 수 있었다.",
                         basis="measured", scope="표 검사", observed_at="2026-01-01T00:00:00Z")
        mock.row = graph.learn_reading([mock.fact], [], origin=mock.origin, private=True,
                                        verified={"proof"}, episode_id=110, answer_hash="a"*64)[0]
    return mock


def read(env):
    return clue_memory.lookup(dict(op="read", id=env.row["id"]))


def walk(env, *, single=False, token=None):
    chart = execution_chart.attach(execution_turn.current()).ensure_chart()
    if not single:
        initial = (env.uses[0]["before"] or {}).get("quote", BEFORE)
        chart.add_step(dict(branch="대조", judgment="기존 방법으로 대조한다"), initial, "누락 원인을 찾는다")
    first = read(env)["items"][0]
    assert read(env)["items"][0]["use_ref"] == first["use_ref"]
    ref = token or first["use_ref"]
    chart.add_step(dict(branch="대조", judgment=f"{ref} 부분 목록 집계를 피하기 위해 범위를 다시 확인한다."),
                   "자료가 여러 구간으로 나뉘어 있다.", "마지막 구간을 확인한다")
    if not single:
        chart.add_step(dict(branch="대조", judgment="결과를 정리한다"), env.uses[0]["after"]["quote"], "답변한다")
    return ref


def finish(query="표 검증", **kwargs):
    return clue_learning.learn_from_path(dict(content=ANSWER, **kwargs), query)


def results(env):
    return env.graph.call(dict(op="read", id=env.row["id"]), reader="owner")["items"]


def test_confirmed_turn_then_next_read(tmp_path, env, monkeypatch):
    monkeypatch.setattr(steer_inbox, "take_or_seal", lambda *args: [])
    monkeypatch.setattr(steer_inbox, "complete", lambda *args: None)

    def factory(*args):
        walk(env)
        yield {"type": "final", "content": ANSWER}

    with turn(tmp_path, principal.OWNER, "apply"):
        handoff = Mock()
        handoff.recovery.return_value = ""
        assert list(dialogue_continuation.run(factory, "표", [], "owner", "apply", handoff))[-1]["content"] == ANSWER
        from clue_worker import _pool
        _pool.submit(lambda: None).result(timeout=5)
    assert env.call_count == 2
    with turn(tmp_path, principal.OWNER, "next"):
        original, observation = read(env)["items"]
        assert original["feedback"] == {"applied": 1, "pass": 1, "improved": 1}
        assert original["method"] == METHOD and "use_ref" not in observation
        assert observation["kind"] == "observe" and observation["basis_key"] == original["key"]
    with env.graph.transaction() as db:
        row = db.execute("SELECT * FROM clue_use JOIN reading_episode USING(node,key)").fetchone()
        assert (row["before_step"], row["choice_step"], row["after_step"], row["episode_id"]) == (1, 2, 3, 111)
        assert row["read_revision"] == env.row["revision"]
    for text in (BEFORE, AFTER, ANSWER):
        assert text.encode() not in env.graph.path.read_bytes()
    assert env.graph.call(dict(op="read", id=env.row["id"]), reader="member:b")["status"] == "unavailable"


@pytest.mark.parametrize("current,previous,label", [
    ("pass", None, "unpaired"), ("fail", "pass", "worsened"),
    ("fail", "fail", "unchanged"), (None, None, "unpaired")])
def test_local_outcome_and_paired_change_are_distinct(tmp_path, env, current, previous, label):
    env.uses = [use(current, previous, "avoided")]
    with turn(tmp_path, principal.OWNER, "second"):
        walk(env, single=current is None)
        finish()
        finish()
    first, second = results(env)
    assert first["feedback"] == {label: 1, "avoided": 1, current or "inconclusive": 1}
    assert second["baseline"] == previous


@pytest.mark.parametrize("mode", ["no_step", "unmarked", "different_turn", "declined", "unsettled", "expired",
                                   "no_review", "fabricated", "future", "earlier", "wrong_ref", "conflict"])
def test_no_spurious_feedback(tmp_path, env, mode):
    with turn(tmp_path, principal.OWNER, "earlier"):
        old = read(env)["items"][0]["use_ref"]
    with turn(tmp_path, principal.OWNER, "second"):
        if mode == "no_step":
            read(env)
        else:
            walk(env, single=mode in ("unmarked", "different_turn"),
                 token={"unmarked": "단순 확인", "different_turn": old}.get(mode))
        if mode == "expired":
            execution_turn.current().cancel_check = lambda: True
        if mode == "no_review":
            env.accept = False
        if mode == "fabricated":
            env.uses[0]["after"]["quote"] = "실제 관측에는 없었던 문장을 지어냈다."
        if mode == "future":
            env.uses[0]["before"]["n"] = 3
        if mode == "earlier":
            env.uses[0]["after"] = dict(n=1, outcome="pass", quote=BEFORE)
        if mode == "wrong_ref":
            env.uses[0]["choice"] = 2
        if mode == "conflict":
            assert env.graph.call(dict(op="append", key="other", id=env.row["id"],
                                       expected_revision=env.row["revision"],
                                       entry=dict(kind="ref", source="other")), origin=env.origin, verified={"other"})["saved"]
        finish("기억하지 마" if mode == "declined" else "일반 요청",
               evaluation={"review_status": "REWORK"} if mode == "unsettled" else {})
    assert all(item["kind"] != "observe" for item in results(env))
    if mode in ("no_step", "unmarked", "different_turn", "declined", "unsettled", "expired"):
        env.assert_not_called()


def test_withdrawn_basis_removes_feedback_and_public_has_no_handle(tmp_path, env):
    with turn(tmp_path, principal.OWNER, "use"):
        public = env.graph.learn("common", env.fact, origin=env.origin, verified={"proof"})
        assert "use_ref" not in clue_memory.lookup(dict(op="read", id=public["id"]))["items"][0]
        walk(env)
        finish()
        detail = read(env)
        assert detail["items"][0]["feedback"]
        assert env.graph.call(dict(op="append", key="withdraw", id=env.row["id"],
                                   expected_revision=detail["revision"],
                                   entry=dict(kind="revise", target_key=env.row["event_key"],
                                              withdraw=True, reason="기준 변경", evidence="erratum")),
                              origin=env.origin, verified={"erratum"})["saved"]
    assert env.graph.rebuild() == "ok"
    assert not any("feedback" in row for row in results(env))
    assert next(row for row in results(env) if row["kind"] == "observe")["state"] == "needs_review"


def test_report_excludes_other_readers_and_counts_only_comparisons(tmp_path, env, monkeypatch):
    import importlib.util
    from pathlib import Path
    import limb_keys

    script = Path(__file__).resolve().parents[1] / "scripts/clue_feedback_report.py"
    spec = importlib.util.spec_from_file_location("clue_feedback_report", script)
    report = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(report)
    assert not report.summarize(env.graph.path)["claims"]
    with turn(tmp_path, principal.OWNER, "owner"):
        walk(env)
        finish()
    with turn(tmp_path, principal.OWNER, "again"):
        env.uses = [use("pass", None, "no_change")]
        walk(env)
        finish()
    member = principal.member("a", 4, "d")
    record = dict(member_id="a", approved=True, web=True, device_id="d", key="fixture", env={"client": "talk"})
    monkeypatch.setattr(limb_keys, "get_by_device", lambda _: record)
    monkeypatch.setattr(limb_keys, "validate", lambda _: record)
    with turn(tmp_path, member, "member"):
        execution_turn.current().runner._role_provider = lambda role: "member-model"
        assert read(env)["status"] == "unavailable"
        env.row = env.graph.learn_reading([env.fact], [], origin=clue_experience.current_origin(),
                                           private=True, verified={"proof"})[0]
        walk(env)
        finish()
        assert read(env)["items"][0]["feedback"]["pass"] == 1
    counts = report.summarize(env.graph.path)
    assert counts == {"claims": 1, "applied": 1, "pass": 2, "improved": 1, "no_change": 1, "unpaired": 1}
    assert "전후 비교 1건 중 개선 1" in report.render(counts)


def test_mcp_reentry_and_non_step_numbers(tmp_path, env):
    from contextvars import Context
    from api_ibl import ClueRequest, clue_memory_bridge

    with turn(tmp_path, principal.OWNER, "bridge"):
        chart = execution_chart.attach(execution_turn.current()).ensure_chart()
        chart._append(dict(kind="receipt"))
        request = ClueRequest(agent_id="owner", task_id="bridge", request=dict(op="read", id=env.row["id"]))
        result = Context().run(clue_memory_bridge, request)
        assert "_private_read" not in result
        ref = result["items"][0]["use_ref"]
        chart.add_step(dict(branch="확인", judgment=f"{ref} 경험을 적용해 마지막 페이지까지 본다."),
                       BEFORE, "끝까지 확인한다")
        chart._append(dict(kind="receipt"))
        chart.add_step(dict(branch="확인", judgment="결과를 정리한다"), AFTER, "답한다")
        env.uses[0]["before"]["n"] = 2
        env.uses[0]["after"]["n"] = 4
        finish()
        assert read(env)["items"][0]["feedback"]["improved"] == 1
        assert ref not in str(env.call_args_list)
        with env.graph.transaction() as db:
            assert tuple(db.execute("SELECT choice_step,after_step FROM clue_use").fetchone()) == (2, 4)


def test_rollback_when_permission_expires_before_commit(tmp_path, env):
    from clue_events import Refused, now

    checks = iter([True, True, False])
    with pytest.raises(Refused, match="cancelled"):
        env.graph.learn_feedback(env.row["id"], env.row["event_key"], env.row["revision"], origin=env.origin,
                                 turn="turn", step=1, entry=dict(kind="observe", text="확인", evidence="receipt",
                                 scope="조건", decision="applied", outcome="inconclusive", observed_at=now()),
                                 before=None, after=None, episode_id=3, answer_hash="a"*64, allowed=lambda: next(checks))
    assert len(results(env)) == 1


def review_events():
    return [c.args[1] for c in episode_logger.record_trajectory_event.call_args_list
            if c.args[0] == "clue.feedback.reviewed"]


@pytest.mark.parametrize("source", ["map", "ending"])
def test_executor_checkpoint_is_visible_to_selector_and_reviewer(tmp_path, env, source):
    """선택 이후에 실행자가 점검에만 남긴 관측도 같은 차트 번호로 연결한다."""
    env.uses = [use("pass", None)]
    env.uses[0]["after"]["n"] = 2
    with turn(tmp_path, principal.OWNER, "checkpoint"):
        walk(env, single=True)
        chart = execution_turn.current().chart.chart
        if source == "map":
            chart.add_map(dict(by="executor", learned=AFTER, round=1, rethink="계획은 근거 아님",
                               verdict="KEEP", reason="유지", next="다음 시도"), 1)
        else:
            chart.set_ending(dict(returned=True, note=AFTER, stated="계획은 근거 아님"))
        finish()
        original, observation = results(env)
        assert original["feedback"] == {"applied": 1, "pass": 1, "unpaired": 1}
        assert observation["outcome"] == "pass"
        selection, review = env.call_args_list
        assert json.loads(selection.args[1])["observations"][-1] == dict(n=2, source=source, evidence=AFTER)
        candidate = json.loads(review.args[1])[0]
        assert "answer" not in candidate and "evidence를 가리고" not in review.kwargs["system_prompt"]
        assert candidate["choice"]["n"] == 1 and candidate["choice"]["evidence"]
        assert candidate["after"]["source"] == source and candidate["after"]["quote"] == AFTER
        assert "계획은 근거 아님" not in review.args[1]
        assert review_events() == [dict(id=1, step=1, before_step=None, after_step=2, after_source=source,
                                        verdict="full", reason="supported")]


def test_checkpoint_cannot_repeat_current_observation_or_promote_plan(tmp_path, env):
    with turn(tmp_path, principal.OWNER, "combined"):
        walk(env, single=True)
        chart = execution_turn.current().chart.chart
        step = chart.records[0]
        chart.mark_round(step, 1)
        chart.add_map(dict(by="executor", round=1, learned=step["evidence"] + "\n판단을 유지한 이유: " + AFTER), 1)
        chart.add_map(dict(by="harness", round=2, learned=AFTER), 2)
        chart.add_map(dict(by="executor", failed="timeout", round=3, learned=AFTER), 3)
        chart.set_ending(dict(returned=True, note=step["evidence"], stated=AFTER))
        chart.end(AFTER)
        _, steps = clue_feedback.choices(execution_turn.current())
        assert [s.number for s in steps] == [1]
        assert AFTER not in steps[0].evidence


def test_mixed_review_keeps_choice_but_discards_unconfirmed_comparison(tmp_path, env):
    from test_clue_path_learning import SEEN, JUDGED, proposal

    def respond(provider, payload, **kwargs):
        data = json.loads(payload)
        if not isinstance(data, list):
            return json.dumps(dict(proposal(), uses=[use()]))
        assert len(data) == 2 and data[1]["category"] == "clue_use"
        assert data[0]["answer"] and data[1]["choice"]["judgment"]
        return json.dumps(dict(accepted=[1], uses=[dict(id=2, verdict="decision_only", reason="different_test")]))

    env.side_effect = respond
    with turn(tmp_path, principal.OWNER, "mixed"):
        chart = execution_chart.attach(execution_turn.current()).ensure_chart()
        chart.add_step(dict(branch="검사", judgment="대조"), SEEN + BEFORE, "검토한다")
        ref = read(env)["items"][0]["use_ref"]
        chart.add_step(dict(branch="검사", judgment=f"{ref} {JUDGED}"), "적용 조건 확인", "기록을 본다")
        chart.add_step(dict(branch="검사", judgment="후속 발견"), AFTER, "정리")
        saved = finish()
    assert len(saved) == 2 and env.call_count == 2
    original, observation = results(env)
    assert original["feedback"] == {"applied": 1, "inconclusive": 1, "unpaired": 1}
    assert observation["baseline"] is None and observation["text"] != use()["text"]
    assert observation["scope"] != use()["scope"]
    assert review_events()[0]["reason"] == "different_test" and review_events()[0]["id"] == 2
    with env.graph.transaction() as db:
        assert tuple(db.execute("SELECT before_step,after_step FROM clue_use").fetchone()) == (None, None)


@pytest.mark.parametrize("rows,reason", [
    ([dict(id=1, verdict="reject", reason="plan_only")], "plan_only"),
    ([dict(id=1, verdict="reject", reason="private-canary")], "invalid_review"),
    ([dict(id=1, verdict="full", reason="supported")], "invalid_review"),
    ([dict(id=1, verdict="decision_only", reason="missing_result")]*2, "invalid_review"),
    ([dict(id=True, verdict="decision_only", reason="missing_result")], "missing_review"),
    ([], "missing_review"),
    (None, "review_unavailable"),
])
def test_rejection_diagnostics_are_bounded_and_fail_closed(tmp_path, env, rows, reason):
    env.side_effect = [json.dumps(dict(trials=[], judgments=[], uses=[use(None, None)])),
                       None if rows is None else json.dumps(dict(accepted=[], uses=rows))]
    with turn(tmp_path, principal.OWNER, "unconfirmed"):
        walk(env, single=True)
        finish()
    assert len(results(env)) == 1
    assert review_events()[0]["verdict"] == "reject" and review_events()[0]["reason"] == reason
    assert "private-canary" not in str(episode_logger.record_trajectory_event.call_args_list)


def test_reference_without_choice_is_not_a_proposal(tmp_path, env):
    with turn(tmp_path, principal.OWNER, "tag-only"):
        chart = execution_chart.attach(execution_turn.current()).ensure_chart()
        ref = read(env)["items"][0]["use_ref"]
        chart.add_step(dict(branch="확인", judgment=ref), BEFORE, "상태를 본다")
        finish()
    env.assert_not_called()
    assert len(results(env)) == 1
