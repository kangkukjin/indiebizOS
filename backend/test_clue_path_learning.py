"""턴이 지나온 길(문제공간차트)에서 경험을 골라 단서로 남기고 다른 턴에서 다시 찾는다. 모델은 합성 응답이다."""
import json
from unittest.mock import Mock

import pytest

import boot_paths  # noqa: F401
import clue_experience
import clue_learning
import clue_memory
import consciousness_agent
import dialogue_continuation
import execution_chart
import execution_turn
import limb_keys
import model_resolver
import principal
import runtime_utils
import steer_inbox
from test_clue_memory import turn

SEEN = "사용 계측은 명시적으로 연 기억만 센다. 주입만으로 판단이 바뀐 경우는 3건 가운데 0건이 잡혔다."
JUDGED = "계측 수치만으로는 기억의 영향을 말할 수 없으니 끈 판과 켠 판을 견준 기록부터 찾는다."
WHY = "계측이 세지 못하는 영향이라 수치로는 가를 수 없다"
ANSWER = "기억이 쓰였는지는 계측으로 보이지만 판단을 바꿨는지는 따로 견줘야 합니다."


def proposal():
    return dict(trials=[
        dict(step=1, quote=SEEN[:22], title="사용 계측이 세는 범위", method="사용 계측의 집계 조건을 원장에서 확인했다.",
             text="명시적으로 연 기억만 세고 주입만으로 바뀐 판단은 3건 가운데 0건이 잡혔다.",
             scope="열람 사건으로 사용을 세는 계측", cues=["기억 효과 측정", "계측이 못 세는 것"])],
        judgments=[
        dict(step=2, premises=[1], answer_quote=JUDGED[:24], title="계측 수치와 영향의 구분",
             text="계측 수치로 영향을 말하려던 판단을 견준 기록부터 찾는 쪽으로 바꿨다.", scope="기억의 효과를 재는 일",
             reason="계측은 명시적 열람만 세어 주입의 영향을 가르지 못했다.", cues=["효과 판정 근거"])])


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: tmp_path)
    monkeypatch.setattr(runtime_utils, "in_test_process", lambda: False)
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


def walk(*, forked=True):
    """실행자가 일하며 적는 걸음. forked 면 길 하나를 닫고 가지 않은 길을 적는다."""
    chart = execution_chart.attach(execution_turn.current()).ensure_chart()
    chart.add_step(dict(branch="계측으로 영향 재기", judgment="수치가 영향을 말해 주는지 본다"), SEEN, "원장을 연다")
    if forked:
        chart.add_step(dict(branch="계측으로 영향 재기", judgment=JUDGED, state="closed", reopen="주입 영향까지 세는 계측이 생기면",
                            others=[dict(branch="새 비교 실험", why=WHY)]), "원장의 집계 조건", "견준 기록을 찾는다")
    return chart


def finish(query="기억이 실제로 쓰이는지 봐줘"):
    return clue_learning.learn_from_path(dict(content=ANSWER), query)


def test_walked_path_becomes_private_experience_and_is_recalled(tmp_path, env):
    with turn(tmp_path, principal.OWNER, "first"):
        walk().end(ANSWER)
        rows = finish()
        assert len(rows) == 2 and env.call_count == 2
        sent = json.loads(env.call_args_list[0].args[1])
        assert [row["step"] for row in sent["steps"]] == [1, 2]
        assert ANSWER not in env.call_args_list[0].args[1]          # 도착(최종 답변)은 재료가 아니다
        assert WHY in sent["steps"][1]["text"]                      # 가지 않은 길과 까닭은 재료다
        assert env.call_args_list[0].kwargs["step_role"] == "clue_learning"
    graph = clue_experience.store()
    with turn(tmp_path, principal.OWNER, "second"):
        card = clue_memory.lookup(dict(op="search", query="기억 효과 측정"))["items"][0]
        trial = clue_memory.lookup(dict(op="read", id=card["id"]))["items"][0]
        assert trial["basis"] == "measured" and trial["method"] and trial["observed_at"]
        lesson = graph.call(dict(op="read", id=rows[1]["id"]), reader="owner")["items"][0]
        assert lesson["basis"] == "synthesis" and len(lesson["premises"]) == 1
    with turn(tmp_path, principal.member("a", 4, "d"), "other"):
        assert not clue_memory.lookup(dict(op="search", query="기억 효과 측정"))["items"]
    for text in (SEEN, JUDGED, ANSWER):
        assert text.encode() not in graph.path.read_bytes()


def test_turn_that_never_forked_calls_no_model(tmp_path, env):
    with turn(tmp_path, principal.OWNER, "plain"):
        walk(forked=False)
        assert finish() is None
    with turn(tmp_path, principal.OWNER, "none"):
        assert finish() is None
    with turn(tmp_path, principal.OWNER, "asked-not-to"):
        walk()
        assert finish("이건 기억하지 마") is None
        assert clue_learning.learn_from_path(dict(content=ANSWER, evaluation={"review_status": "REWORK"}), "") is None
    with turn(tmp_path, principal.OWNER, "delegated", direct=False):
        walk()
        assert finish() is None
    assert not env.called and not clue_experience.store().path.exists()


def test_claims_the_step_does_not_carry_are_dropped(tmp_path, env):
    invented = proposal()
    invented["trials"][0]["quote"] = "차트에 없는 문장을 인용으로 낸다"
    grown = proposal()
    grown["trials"][0]["text"] = "주입만으로 바뀐 판단은 9건 가운데 0건이 잡혔다."
    for task, raw in (("invented", invented), ("grown", grown)):
        env.return_value = json.dumps(raw)
        with turn(tmp_path, principal.OWNER, task):
            walk()
            assert finish() is None     # 관측이 떨어지면 그것을 전제로 한 판단도 남지 않는다
    assert not clue_experience.store().path.exists()
    env.return_value = json.dumps(dict(proposal(), judgments=[dict(proposal()["judgments"][0], premises=[2])]))
    with turn(tmp_path, principal.OWNER, "orphan"):
        walk()
        assert len(finish()) == 1


def test_member_walk_is_learned_as_the_members_own(tmp_path, env, monkeypatch):
    member = principal.member("a", 4, "d")
    monkeypatch.setattr(steer_inbox, "take_or_seal", lambda *args: [])
    monkeypatch.setattr(steer_inbox, "complete", lambda *args: None)

    def factory(*args):
        walk()
        yield {"type": "final", "content": ANSWER}

    with turn(tmp_path, member, "member-task"):
        execution_turn.current().runner._role_provider = lambda role: "member-model"
        handoff = Mock()
        handoff.recovery.return_value = ""
        events = list(dialogue_continuation.run(factory, "private-canary", [], member.key(), "member-task", handoff))
        assert events == [dict(type="final", content=ANSWER)]
        from clue_worker import _pool
        _pool.submit(lambda: None).result(timeout=5)
        assert env.call_count == 2
        assert all(call.args[0] == "member-model" and "private-canary" not in call.args[1]
                   for call in env.call_args_list)
        assert clue_memory.lookup(dict(op="search", query="기억 효과 측정"))["items"]
    with turn(tmp_path, principal.OWNER, "owner-task"):
        assert not clue_memory.lookup(dict(op="search", query="기억 효과 측정"))["items"]


def test_skipped_turn_leaves_its_reason(tmp_path, env, monkeypatch):
    """건너뛴 턴은 까닭을 흔적으로 남긴다(2026-12-16: 연구 영수증만 있던 7627 은 흔적 없이 건너뛰었다)."""
    import episode_logger
    seen = []
    monkeypatch.setattr(episode_logger, "record_trajectory_event",
                        lambda kind, data=None, **kw: seen.append((kind, (data or {}).get("reason"))))
    with turn(tmp_path, principal.OWNER, "nothing"):
        assert finish() is None
    with turn(tmp_path, principal.OWNER, "receipts"):
        chart = execution_chart.attach(execution_turn.current()).ensure_chart()
        chart._append({"kind": "receipt"})
        assert finish() is None
    with turn(tmp_path, principal.OWNER, "one"):
        walk(forked=False)
        assert finish() is None
    with turn(tmp_path, principal.OWNER, "declined"):
        walk()
        assert finish("이건 기억하지 마") is None
    with turn(tmp_path, principal.OWNER, "rework"):
        walk()
        assert clue_learning.learn_from_path(dict(content=ANSWER, evaluation={"review_status": "REWORK"}), "") is None
    with turn(tmp_path, principal.OWNER, "delegated", direct=False):
        walk()
        assert finish() is None
    reasons = [r for kind, r in seen if kind == "clue.experience.skipped"]
    assert reasons == ["no_chart", "research_receipts_only", "single_step", "declined", "unsettled", "no_origin"]
    assert not env.called


def test_research_turn_is_told_to_chart_method_steps():
    from problem_chart import executor_guide
    guide = executor_guide(True)
    assert "reframe(kind=chart" in guide and "연구 질문에 저장" in guide


# ── 길 기록이 없는 턴: 실제로 한 호출과 받은 결과에서 배운다 (2026-12-23) ──────────────
TRIED = "폴더 목록을 한 번에 받는 호출이 30초 안에 응답하지 않아 3개 묶음으로 나눠 받았다"
FAILED = '{"success": false, "error": "응답을 30초 안에 못 받았습니다. 목록이 큰 폴더였다."}'
PASSED = '{"success": true, "value": {"count": 3, "note": "묶음 3개가 모두 돌아왔다. 누락 없이 합쳐졌다."}}'


def acted(*, failed=True, calls=3):
    """실행 스트림이 낸 사건 그대로. 실행자는 차트에 아무것도 적지 않았다."""
    events = [dict(type="text", content="먼저 폴더 목록을 한 번에 받아 보겠습니다.")]
    for i in range(calls):
        bad = failed and i == 0
        events += [dict(type="tool_start", id=f"c{i}", name="mcp__indiebizos__execute_ibl", input={"code": f"목록({i})"}),
                   dict(type="tool_result", id=f"c{i}", name="mcp__indiebizos__execute_ibl",
                        result=FAILED if bad else PASSED, is_error=False),
                   dict(type="text", content=TRIED if bad else "다음 묶음을 받습니다.")]
    events += [dict(type="tool_start", id="memo", name="mcp__indiebizos__clue_memory", input={"op": "search"}),
               dict(type="tool_result", id="memo", name="mcp__indiebizos__clue_memory", result="private-ledger-text"),
               dict(type="text", content=ANSWER)]
    return events


def acted_proposal():
    return dict(trials=[dict(step=2, quote=TRIED[:24], title="큰 목록은 나눠 받기", method="한 번에 받던 목록을 묶음으로 나눠 다시 받았다.",
                             text="한 번에 받는 호출은 30초 안에 응답하지 않았고 3개 묶음으로 나누자 모두 돌아왔다.",
                             scope="응답 시간에 상한이 있는 원격 목록 조회", cues=["응답 시간 초과", "나눠 받기"])],
                judgments=[])


def test_turn_without_a_chart_learns_from_what_it_actually_did(tmp_path, env, monkeypatch):
    import episode_logger
    seen = []
    monkeypatch.setattr(episode_logger, "record_trajectory_event", lambda kind, data=None, **kw: seen.append((kind, data)))
    env.return_value = json.dumps(acted_proposal())
    with turn(tmp_path, principal.OWNER, "acted"):
        rows = clue_learning.learn_from_path(dict(content=ANSWER), "외장 폴더 정리해줘", acted())
        assert len(rows) == 1 and env.call_count == 1                   # 판단 후보가 없으면 검토 호출도 없다
        assert env.call_args.kwargs["system_prompt"] == clue_learning.EXPERIENCE_ACTED
        steps = json.loads(env.call_args.args[1])["steps"]
        assert len(steps) == 3 and "[결과 · 실패]" in steps[0]["text"] and "[호출] execute_ibl" in steps[0]["text"]
        assert TRIED in steps[1]["text"]                                # 실패 뒤에 한 말은 다음 호출의 걸음에 실린다
        sent = env.call_args.args[1]
        assert ANSWER not in sent and "private-ledger-text" not in sent  # 도착과 단서 조회 결과는 재료가 아니다
    assert ("clue.experience.saved", {"receipts": 1, "material": "record"}) in seen
    with turn(tmp_path, principal.OWNER, "later"):
        card = clue_memory.lookup(dict(op="search", query="응답 시간 초과"))["items"][0]
        trial = clue_memory.lookup(dict(op="read", id=card["id"]))["items"][0]
        assert trial["basis"] == "measured" and "묶음" in trial["method"]
    with turn(tmp_path, principal.member("a", 4, "d"), "other"):
        assert not clue_memory.lookup(dict(op="search", query="응답 시간 초과"))["items"]


def test_short_or_clean_record_calls_no_model_and_says_why(tmp_path, env, monkeypatch):
    import episode_logger
    seen = []
    monkeypatch.setattr(episode_logger, "record_trajectory_event", lambda kind, data=None, **kw: seen.append((kind, data)))
    with turn(tmp_path, principal.OWNER, "clean"):
        assert clue_learning.learn_from_path(dict(content=ANSWER), "", acted(failed=False)) is None
    with turn(tmp_path, principal.OWNER, "last-call-failed"):
        events = acted(failed=False, calls=1)
        events[2]["is_error"] = True                                    # 실패 뒤에 이어진 일이 없다
        assert clue_learning.learn_from_path(dict(content=ANSWER), "", events) is None
    with turn(tmp_path, principal.OWNER, "talk-only"):
        assert clue_learning.learn_from_path(dict(content=ANSWER), "", [dict(type="text", content=ANSWER)]) is None
    skipped = [data for kind, data in seen if kind == "clue.experience.skipped"]
    assert skipped == [dict(reason="no_chart", record="short_record")] * 2 + [dict(reason="no_chart", record="no_calls")]
    assert not env.called


def test_long_clean_record_is_material_and_a_written_path_still_comes_first(tmp_path, env):
    env.return_value = json.dumps(dict(trials=[], judgments=[]))
    with turn(tmp_path, principal.OWNER, "long"):
        assert clue_learning.learn_from_path(dict(content=ANSWER), "", acted(failed=False, calls=12)) is None
        assert len(json.loads(env.call_args.args[1])["steps"]) == 12
    env.reset_mock()
    env.return_value = json.dumps(proposal())
    with turn(tmp_path, principal.OWNER, "charted"):
        walk().end(ANSWER)
        clue_learning.learn_from_path(dict(content=ANSWER), "", acted())
        assert env.call_args_list[0].kwargs["system_prompt"] == clue_learning.EXPERIENCE   # 실행자가 적은 길이 있으면 그것을 쓴다


def test_record_claims_the_calls_do_not_carry_are_dropped(tmp_path, env):
    grown = acted_proposal()
    grown["trials"][0]["text"] = "한 번에 받는 호출은 90초 안에 응답하지 않았다."
    env.return_value = json.dumps(grown)
    with turn(tmp_path, principal.OWNER, "grown"):
        assert clue_learning.learn_from_path(dict(content=ANSWER), "", acted()) is None
    assert not clue_experience.store().path.exists()


def test_very_long_record_keeps_both_ends_within_budget(tmp_path, env):
    with turn(tmp_path, principal.OWNER, "huge"):
        events = []
        for i in range(140):
            events += [dict(type="tool_start", id=str(i), name="run_command", input={"command": "x" * 900}),
                       dict(type="tool_result", id=str(i), name="run_command", result=f"결과 {i} " + "가" * 4000)]
        passages, why = clue_learning.acted_path(execution_turn.current(), events)
    assert not why and len(passages) == 101 and passages[30].text == clue_learning.GAP
    assert sum(len(p.text) for p in passages) <= clue_learning.PATH_TOTAL
    assert "결과 0 " in passages[0].text and "결과 139 " in passages[-1].text
