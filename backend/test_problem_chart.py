"""문제공간차트 — 길을 기억하는가, 대안을 간직하는가, 막힌 자리에서 판단 앞에 놓이는가.

설계: docs/PROBLEM_SPACE_CHART_REDESIGN_2026_11_26.md. 이 묶음은 장치가 설계대로 도는지를 본다.
차트가 다음 행동을 실제로 바꾸는지는 실모델 시험(설계 7절)의 몫이고 여기서 가르지 않는다.
"""
import json

import pytest

import boot_paths  # noqa: F401
import deep_execution as de
from problem_chart import Chart, LIMITS, digest
from test_deep_execution import (EARLIER, HANDOFF, KEEP_LAST, copy_session, logged, make_bound as make,  # noqa: F401
                                 no_live_config, resumed_turn, scope, script)

LISTED = "1. 없음\n2. 택배로 받는다 / 직접 가서 받는다(새로 열림) / 다른 매장(닫힘: 재고 없음)\n3. 픽업 재고"


def write(controller, evidence, progress, **chart):
    from reframe import execute_reframe
    return json.loads(execute_reframe({"kind": "chart", "chart": chart, "evidence": evidence, "progress": progress},
                                      controller.owner, controller.task))


def read(controller):
    from reframe import execute_reframe
    return json.loads(execute_reframe({"kind": "chart"}, controller.owner, controller.task))["chart"]


@pytest.fixture
def turn(tmp_path, monkeypatch, scope):
    import supervision_bus

    def start(framing=None, **kw):
        _, controller = make(tmp_path, monkeypatch, scope, framing=framing or {
            "task_framing": "잠실에서 녹음기 중고를 찾는다", "first_step": "지역 매물부터 본다", "deep_execution": 1}, **kw)
        monkeypatch.setattr(supervision_bus, "current", lambda *args: controller)
        return controller
    return start


def four_steps(controller):
    """2026-11-25 매물찾기 턴의 꼴: 한 길의 판단이 네 번 바뀌었고 옛 차트에는 마지막 것만 남았다."""
    one = write(controller, "동네 검색 목록 2건", "개별 글을 연다", branch="잠실 지역 공급",
                judgment="확인하면 판단이 바뀐다",
                others=[{"branch": "공개 장터의 같은 가격대 후보", "why": "지역 조사가 막히면"}])
    write(controller, "동네 검색 두 건 접근 거부", "공개 장터로 간다", branch="길1",
          judgment="지역 매물을 확인할 수 없다", state="closed", reopen="개별 글 주소를 다른 경로로 얻으면")
    write(controller, "외부 검색 색인 링크로 개별 글이 열림", "네 건을 확인한다", branch="길1",
          judgment="외부 색인으로 다시 열린다")
    write(controller, "네 건 가운데 두 건이 판매 중", "마친다", branch="잠실 지역 공급", judgment="두 건을 후보로 마친다")
    return one


def test_steps_accumulate_and_unchosen_and_closed_paths_are_kept(turn):
    controller = turn()
    one = four_steps(controller)
    assert one == {"recorded": "걸음 1 기록 — 길1 잠실 지역 공급(가는 중). 안 간 길로 적음: 길2 공개 장터의 같은 가격대 후보. "
                               "지금 가는 중 1 · 닫음 0 · 안 감 1."}       # 쓰기의 응답은 영수증 한 줄이다
    view = read(controller)
    for judgment in ("확인하면 판단이 바뀐다", "지역 매물을 확인할 수 없다", "외부 색인으로 다시 열린다", "두 건을 후보로 마친다"):
        assert judgment in view                                         # 길을 기억한다: 덮어쓰지 않는다
    assert "[길1 · 닫음]" in view and "[길1 · 다시 엶]" in view
    assert "다시 열 조건: 개별 글 주소를 다른 경로로 얻으면" in view
    assert "그때 보였지만 가지 않은 길: 길2 공개 장터의 같은 가격대 후보 — 지역 조사가 막히면" in view
    assert "가는 중: 길1 잠실 지역 공급 (걸음 1·2·3·4)" in view
    assert "안 감: 길2 공개 장터의 같은 가격대 후보 — 지역 조사가 막히면 (걸음 1에서 봄)" in view
    assert view.index("## 지나온 걸음") < view.index("## 길의 지금 상태")
    assert view.startswith("# 문제공간차트 — 잠실에서 녹음기 중고를 찾는다\n착수: 첫 걸음 지역 매물부터 본다")
    assert "[도착" not in view and "끝날 때 가던 길" not in view          # 도는 중인 턴에는 끝이 없다
    assert [r["records"] for r in logged(controller, "chart.read")] == [4]   # 읽은 것도 사건으로 남는다
    write(controller, "장터 3건", "시세를 견준다", branch="길2", judgment="가격대를 견준다")
    view = read(controller)
    assert "안 감:" not in view and "가는 중: 길2 공개 장터의 같은 가격대 후보 (걸음 5)" in view
    assert "안 가던 길을 감" in view
    closed = write(controller, "장터 3건 모두 파손품", "마친다", branch="길2", judgment="파손품 호가가 완료 사례보다 높다",
                   state="closed")
    assert "길2 공개 장터의 같은 가격대 후보(닫음)" in closed["recorded"]
    assert "닫음: 길2 공개 장터의 같은 가격대 후보 — 파손품 호가가 완료 사례보다 높다 (걸음 5·6)" in read(controller)
    rows = logged(controller, "chart.step")                              # 걸음마다 사건이 남는다
    assert [(r["step"], r["branch"], r["status"]) for r in rows][:2] == [(1, "길1", "going"), (2, "길1", "closed")]
    assert len(rows) == 6 and "지역 매물을 확인할 수 없다" in controller.store.read_evidence(rows[1]["evidence"]["id"])["text"]
    again = write(controller, "장터 3건 모두 파손품", "마친다", branch="길2", judgment="파손품 호가가 완료 사례보다 높다",
                  state="closed")
    assert "이미 적힌 걸음" in again["recorded"] and len(logged(controller, "chart.step")) == 6


def test_a_step_over_the_size_or_out_of_shape_is_rejected_whole(turn):
    controller = turn()
    chart = controller._framing_channel.chart
    cases = [
        (dict(branch="가", judgment="나"), "다" * (LIMITS["evidence"] + 1), "라", "2000"),
        (dict(branch="가", judgment="나" * (LIMITS["judgment"] + 1)), "다", "라", "1000"),
        (dict(branch="가" * (LIMITS["branch"] + 1), judgment="나"), "다", "라", "200"),
        (dict(branch="가", judgment="나", others=[{"branch": f"길 {i}", "why": "이유"} for i in range(9)]), "다", "라", "8개"),
        (dict(branch="가", judgment="나", others=[{"branch": "마"}]), "다", "라", "why"),       # 이유 없는 대안은 받지 않는다
        (dict(branch="가", judgment="나", others=[{"branch": "가", "why": "이유"}]), "다", "라", "다른 길"),
        (dict(branch="가", judgment="나", reopen="조건"), "다", "라", "closed"),
        (dict(branch="가", judgment="나", state="paused"), "다", "라", "going"),
        (dict(branch="길3", judgment="나"), "다", "라", "없는 번호"),
        (dict(branch="가", judgment="나", note="바"), "다", "라", "note"),
        (dict(branch="가", judgment="나"), "", "라", "evidence"),
        (dict(branch="가", judgment="나"), "다", "", "progress"),
    ]
    for delta, evidence, progress, expected in cases:
        told = write(controller, evidence, progress, **delta)
        assert expected in told["error"], (delta, told)
    assert chart.records == [] and chart.branches == []                # 거절은 아무것도 남기지 않는다
    from reframe import execute_reframe
    stray = json.loads(execute_reframe({"kind": "chart", "evidence": "본 것만 있다"}, controller.owner, controller.task))
    assert "chart가 필요합니다" in stray["error"]
    assert "(아직 없음)" in read(controller)                           # 읽을 때는 evidence 를 요구하지 않는다
    old = write(controller, "본 것", "다음", subject="옛 계약의 대상", judgment="옛 이름도 길로 받는다")
    assert "길1 옛 계약의 대상" in old["recorded"]
    for index in range(40):                                            # 걸음 수에는 상한이 없다
        assert "recorded" in write(controller, f"관측 {index}", "다음", branch="길1", judgment=f"판단 {index}")
    assert chart.steps == 41


def test_reading_through_the_mcp_bridge_needs_no_evidence(tmp_path, monkeypatch, turn):
    import asyncio
    import mcp_server
    from api_ibl import router
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    controller = turn()
    properties = mcp_server.REFRAME_SCHEMA["input_schema"]["properties"]["chart"]["properties"]
    assert set(properties) == {"branch", "judgment", "state", "reopen", "others"}
    app = FastAPI()
    app.include_router(router)
    monkeypatch.setattr(mcp_server, "_http_identity", lambda ctx: (controller.owner, "", controller.task, ""))
    with TestClient(app) as client:
        monkeypatch.setattr(mcp_server, "_post_backend", lambda path, body, timeout: client.post(path, json=body).text)
        told = json.loads(asyncio.run(mcp_server.reframe(
            kind="chart", evidence="목록 2건", progress="개별 글을 연다",
            chart={"branch": "지역 공급", "judgment": "가까운 곳부터", "others": [{"branch": "장터", "why": "막히면"}]})))
        assert "걸음 1 기록" in told["recorded"]
        view = json.loads(asyncio.run(mcp_server.reframe(kind="chart")))["chart"]
    assert "가까운 곳부터" in view and "안 감: 길2 장터 — 막히면" in view


def test_long_charts_are_shortened_for_a_judge_but_no_step_is_dropped():
    chart = Chart()
    chart.begin({"first_step": "현황을 본다"})
    for index in range(30):
        chart.add_step({"branch": f"후보 {index % 3}", "judgment": f"판단 {index} " + "가" * 300,
                        "others": [{"branch": "미뤄 둔 길", "why": "앞의 셋이 다 막히면"}]},
                       f"관측 {index} " + "나" * 600, "다음 " + "다" * 200)
    full = chart.render({"task_framing": "목표"})
    assert len(full) > 30000 and "줄여 실었다" not in full                 # 실행자가 읽을 때는 전체다
    short = chart.render({"task_framing": "목표"}, goal=False, budget=12000)
    assert len(short) <= 12000 and "목표" not in short.splitlines()[0]      # 규정을 따로 받는 독자에게 목표를 되풀이하지 않는다
    assert all(f"\n{n}. [" in short for n in range(1, 31))                 # 걸음을 빼지 않는다
    assert "한 줄로 줄여 실었다" in short and "관측 29 " in short            # 가장 최근 걸음은 온전히
    assert "안 감: 길2 미뤄 둔 길 — 앞의 셋이 다 막히면 (걸음 1에서 봄)" in short   # 길의 지금 상태는 전부
    tiny = chart.render({}, goal=False, budget=100)                        # 예산이 아무리 작아도 빼지 않는다
    assert all(f"\n{n}. [" in tiny for n in range(1, 31))


def test_checkpoint_step_points_at_its_reflection_and_the_map_is_kept_verbatim(turn, monkeypatch):
    controller = turn({"task_framing": "배송 방법 비교", "first_step": "배송표를 본다", "deep_execution": 2})
    seen = script(monkeypatch, {"reflect": [LISTED, "1. 픽업 길이다\n2. 없음\n3. 없음\nNEXT: 재고를 보면 돌아온다\nVERDICT: KEEP — 픽업이 맞다",
                                            "", ""]})
    note = "배송표에서 택배 3일·픽업 당일을 확인했다. " + "상세 " * 600      # 점검의 관측문은 걸음의 크기 상한을 받지 않는다
    payload = {"kind": "checkpoint", "evidence": note, "progress": "픽업 재고 조회"}
    missing = json.loads(controller.reframe(payload))
    assert missing["checkpoint"] is False and not seen
    rejected = logged(controller, "deep.checkpoint_rejected")              # 거절도 사건으로 남는다
    assert [(r["round"], r["reason"], r["research"]) for r in rejected] == [(1, "record_missing", False)]
    told = json.loads(controller.reframe({**payload, "chart": {
        "branch": "픽업", "judgment": "당일이라 기한에 맞는다",
        "others": [{"branch": "택배", "why": "3일이라 기한을 넘는다"}]}}))
    assert told["round"] == "1/2"
    first = seen[0][1]
    assert first.count(note.strip()) == 1 and "이번에 적어 낸 '알게 된 것'" in first   # 관측문을 두 번 싣지 않는다
    assert "택배 — 3일이라 기한을 넘는다" in first and "배송표를 본다" in first
    assert "실행자가 부른 도구의 목록은 아직 보지 않는다" in first
    view = read(controller)
    assert "직접 가서 받는다(새로 열림)" in view and "다른 매장(닫힘: 재고 없음)" in view   # 의식의 지도는 원문 그대로
    assert "[의식의 지도 · 되돌아보기 1/2 · 계속]" in view and "판정: KEEP — 픽업이 맞다" in view
    assert "본 것: 되돌아보기 1에 적어 낸 '알게 된 것'" in view and view.count(note.strip()) == 1
    assert view.index("[길1 픽업]") < view.index("[의식의 지도")              # 쌓인 순서대로
    snapshots = logged(controller, "chart.snapshot")
    assert [r["reason"] for r in snapshots] == ["reflection"] and snapshots[0]["records"] == 2
    pointer = json.loads((controller.store.directory / "problem_chart.json").read_text(encoding="utf-8"))
    assert pointer["id"] == snapshots[0]["evidence"]["id"] and pointer["records"] == 2
    assert pointer["task_id"] == controller.task and controller.task     # 7일 청소 뒤 이 저장소가 누구의 것인지 말할 기록
    # 의식이 답하지 못한 차례도 길에 남고, 적어 온 것은 버리지 않는다
    failed = json.loads(controller.reframe({**payload, "evidence": "재고 3개를 확인했다", "unchanged_reason": "픽업을 이어 간다"}))
    assert failed["checkpoint"] is False
    view = read(controller)
    assert "[되돌아보기 2/2 · 이루어지지 않음]" in view and "재고 3개를 확인했다" in view


def test_turn_without_reflection_still_leaves_its_chart_when_it_closes(turn, scope):
    controller = turn({"task_framing": "납기 비교", "deep_execution": 0})
    write(controller, "제작표 A: 2일", "점자판을 본다", branch="보통판", judgment="기한 안에 된다")
    assert not logged(controller, "chart.snapshot")
    controller.close()
    scope.remove(controller)
    rows = [json.loads(line) for line in (controller.store.directory / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    snapshots = [r for r in rows if r["kind"] == "chart.snapshot"]
    assert [r["reason"] for r in snapshots] == ["turn_closed"]
    assert "기한 안에 된다" in (controller.store.directory / "problem_chart.md").read_text(encoding="utf-8")


def test_a_finished_turn_s_chart_ends_with_where_it_arrived(turn, scope):
    """길 기록에는 끝이 있다. 에피소드 6654(2026-11-26): 15분 턴의 차트가 6분 30초의 걸음에서 끊겨, 차트만 보고는
    어디에 닿았는지 알 수 없었고 끝난 턴의 길이 '가는 중'으로 남았다. 끝은 몸이 아는 사실이라 실행자에게 시키지 않는다."""
    controller = turn({"task_framing": "공식 과제로 시험한다", "deep_execution": 0})
    write(controller, "부록에는 파일 180개 중 7개만 있다", "배포본을 찾는다", branch="부록으로 재현",
          judgment="부록만으로는 못 돌린다", state="closed", reopen="빠진 173개 파일을 구하면")
    write(controller, "공식 배포본에 과제 20건", "코드 채점 두 건부터 돌린다", branch="공식 배포본으로 실행",
          judgment="코드로 채점되는 두 건을 먼저 잰다",
          others=[{"branch": "심사 모델이 필요한 18건", "why": "심사 키가 설정되면"}])
    answer = "공식 과제 20개 중 3개를 실행했습니다. 채점된 2개는 모두 통과했고 1개는 미채점입니다."
    controller.store.put_response(answer)
    during = read(controller)
    assert "가는 중: 길2 공식 배포본으로 실행 (걸음 2)" in during and "[도착" not in during
    controller.close()
    scope.remove(controller)
    final = (controller.store.directory / "problem_chart.md").read_text(encoding="utf-8")
    assert "3. [도착 · 최종 답변]\n   " + answer in final                  # 어떻게 여기까지 왔는가의 '여기'
    assert "끝날 때 가던 길: 길2 공식 배포본으로 실행 (걸음 2)" in final and "가는 중:" not in final
    assert "닫음: 길1 부록으로 재현 — 부록만으로는 못 돌린다 (걸음 1) · 다시 열 조건: 빠진 173개 파일을 구하면" in final
    assert "안 감: 길3 심사 모델이 필요한 18건 — 심사 키가 설정되면 (걸음 2에서 봄)" in final
    assert final.index("[도착") < final.index("## 길의 지금 상태")
    pointer = json.loads((controller.store.directory / "problem_chart.json").read_text(encoding="utf-8"))
    assert pointer["records"] == 3


def test_arrival_carries_the_head_of_a_long_answer_and_says_where_the_rest_is():
    from problem_chart import ARRIVAL_CHARS
    chart = Chart()
    chart.add_step({"branch": "가", "judgment": "나"}, "다", "라")
    long_answer = "결과 " + "마" * (ARRIVAL_CHARS + 500)
    chart.end(long_answer)
    chart.end(long_answer + " 고침")                                       # 고쳐진 답변이 와도 도착은 하나다
    assert [r["kind"] for r in chart.records] == ["step", "arrival"]
    text = chart.render({})
    assert f"(앞 {ARRIVAL_CHARS}자. 전문 {len(long_answer) + 3}자는 이 턴의 최종 답변 문서)" in text
    assert "마" * ARRIVAL_CHARS not in text and "마" * (ARRIVAL_CHARS - 10) in text
    empty = Chart()
    empty.add_step({"branch": "가", "judgment": "나"}, "다", "라")
    empty.end("")                                                          # 답변 없이 끝난 턴: 도착은 없고 길 상태만 끝난 말로
    assert [r["kind"] for r in empty.records] == ["step"] and "끝날 때 가던 길: 길1 가" in empty.render({})
    later = Chart()
    later.load(chart.export())                                             # 이어받은 턴은 다시 도는 중이다
    assert later.ended is False and "가는 중: 길1 가" in later.render({})


def test_a_turn_that_wrote_nothing_leaves_no_chart(turn, scope):
    controller = turn({"task_framing": "현재 가격 확인", "deep_execution": 0})
    controller.close()
    scope.remove(controller)
    assert not (controller.store.directory / "problem_chart.json").exists()
    assert "chart.snapshot" not in (controller.store.directory / "events.jsonl").read_text(encoding="utf-8")


def test_stuck_review_is_given_the_chart_and_shared_state_is_left_alone(turn, monkeypatch):
    from supervisor_runtime import ROLE_PROMPT
    controller = turn()
    seen = script(monkeypatch, {"review": ['{"status": "CONTINUE", "reason": "진행 중"}'] * 2})
    controller.failures = 2
    controller.review("repeated_failure")
    assert "problem_chart" not in json.loads(seen[0][1])                # 적은 것이 없으면 칸도 없다
    four_steps(controller)
    controller.failures, controller.last_review = 2, 0
    controller.reviews = 0
    controller.review("repeated_failure")
    state = json.loads(seen[1][1])
    assert seen[1][0] == "review" and state["trigger"] == "repeated_failure"
    chart = state["problem_chart"]
    assert chart.splitlines()[0] == "# 문제공간차트"                      # 목표는 framing 칸에 이미 있다
    assert "지역 매물을 확인할 수 없다" in chart and "안 감: 길2 공개 장터의 같은 가격대 후보" in chart
    assert "problem_chart" not in controller.state()                    # 다른 의식 호출의 입력은 그대로다
    assert "problem_chart" in ROLE_PROMPT
    # 막힌 자리의 판정도 길에 쌓인다. 다음 검토와 실행자가 차트에서 읽는다(에피소드 6654 에서는 빠져 있었다).
    assert "[감독 검토 · 실패 반복 · 계속] 진행 중" in chart          # 첫 검토의 판정을 둘째 검토가 받았다
    rework = {"status": "REWORK", "reason": "링크 조회가 두 번 같은 인자로 실패했다", "findings": [
        {"scope": "trigger", "reason": "인자 조합", "instruction": "이미 받은 검색 결과를 쓰고 실패한 조회만 다른 인자로 다시 한다"}]}
    seen = script(monkeypatch, {"review": [json.dumps(rework, ensure_ascii=False)]})
    controller.failures, controller.last_review, controller.reviews = 2, 0, 0
    controller.review("repeated_failure")
    view = read(controller)
    assert "[감독 검토 · 실패 반복 · 재작업] 링크 조회가 두 번 같은 인자로 실패했다" in view
    assert "교정: 이미 받은 검색 결과를 쓰고 실패한 조회만 다른 인자로 다시 한다" in view
    assert view.index("[길1 · 다시 엶]") < view.index("[감독 검토 · 실패 반복 · 재작업]")   # 쌓인 순서대로


def test_reframing_reads_the_chart_and_becomes_a_place_on_the_path(tmp_path, monkeypatch):
    import execution_turn
    import execution_chart
    from thread_context import actor_context
    monkeypatch.setattr("common.spill.spill_dir", lambda: str(tmp_path))
    import reframe
    from consciousness_agent import ConsciousnessAgent
    from test_reframe import _BASE, _NEW, _Runner
    runner = _Runner([_NEW])
    with actor_context(agent_id="agent_chart", task_id="reframe-chart"):
        token = execution_turn.enter(runner, request="m")
        channel = reframe.open_turn("agent_chart", runner, "m", [], "", _BASE)
        execution_chart.attach(execution_turn.current(), channel)
        try:
            told = json.loads(reframe.execute_reframe({
                "kind": "chart", "evidence": "원장 경로가 비어 있다", "progress": "원장 없이 가는 길을 본다",
                "chart": {"branch": "원장 대조", "judgment": "대조할 원장이 없다", "state": "closed",
                          "reopen": "원장 파일이 생기면",
                          "others": [{"branch": "전체를 신규로 본다", "why": "원장을 만들 수 없으면"}]}}, "agent_chart"))
            assert "걸음 1 기록" in told["recorded"]
            out = json.loads(reframe.execute_reframe({"broken_assumption": "원장 파일이 있다", "evidence": "경로가 비어 있다",
                                                      "kind": "impossible"}, "agent_chart"))
            assert out["revised"] is True
            revision = runner.calls[0]["revision"]
            assert "대조할 원장이 없다" in revision["problem_chart"] and "안 감: 길2 전체를 신규로 본다" in revision["problem_chart"]
            agent = ConsciousnessAgent.__new__(ConsciousnessAgent)
            text = agent._build_input("m", [], "", "", "sys", "", "", None, revision=revision)
            assert "<problem_chart" in text and "다시 열 조건: 원장 파일이 생기면" in text
            assert text.index("<problem_chart") < text.index("</framing_revision>")
            bare = agent._build_input("m", [], "", "", "sys", "", "", None, revision={**revision, "problem_chart": ""})
            assert "<problem_chart" not in bare
            view = json.loads(reframe.execute_reframe({"kind": "chart"}, "agent_chart"))["chart"]
            assert "[재규정 1 · 실행자가 청함] 깨진 것: 원장 파일이 있다" in view
            assert _BASE["task_framing"] in view and _NEW["task_framing"] in view     # 앞선 규정과 새 규정
            assert view.index("대조할 원장이 없다") < view.index("[재규정 1")           # 앞선 길은 그대로 남는다
            assert view.startswith("# 문제공간차트 — " + _NEW["task_framing"])
            assert "착수: 첫 걸음 (적지 않음)\n착수: 접근 원장부터 읽어라" in view       # 착수는 첫 규정의 것이다
        finally:
            execution_turn.leave(token)
            reframe.close_turn("agent_chart", expected=channel)


@pytest.mark.parametrize("shape", ["general", "research_talk_without_plan", "project_deep_research",
                                   "deep_research_without_library"])
def test_guidance_and_gate_agree_on_whether_the_turn_is_research(tmp_path, monkeypatch, scope, shape):
    """네 진입 꼴에서 명령의 차트 안내, 점검 안내, 점검 관문이 같은 답을 쓴다.

    2026-11-26 이전: 연구계획 없는 연구 대화는 차트를 쓰라는 안내를 따라도 점검이 거절됐고, 자료실이 붙지 않는
    심층연구(시스템 AI·회원)는 점검이 차트를 받는데 명령에 차트 문단이 없었다.
    """
    import research_context
    from prompt_builder import compile_user_command
    attached = shape in ("research_talk_without_plan", "project_deep_research")
    framing = {"task_framing": "납기 비교", "deep_execution": 1}
    if shape in ("project_deep_research", "deep_research_without_library"):
        framing.update(deep_research=True, _research_plan={"path": "plan.md"},
                       _research_coverage={"library_attached": shape == "project_deep_research"})
    identity = dict(path=str(tmp_path), project_uid="p", project_id="p", thread_id="t", run_id="r", epoch=1,
                    attached=True) if attached else None
    with research_context.scope(identity):
        command = compile_user_command("납기 비교", framing)             # 처음 조립: 자료실 연결 직후의 같은 스레드
        _, controller = make(tmp_path, monkeypatch, scope, framing=framing)
    assert de.research_turn(controller) is attached
    again = compile_user_command("납기 비교", controller.framing, deep_plan=controller._deep_plan)   # 턴 도중, 다른 스레드
    for text in (command, again):
        assert ("chart={branch:길의 이름이나 번호" in text) is (not attached)      # 차트에 걸음을 쓰라는 문단
        assert ("chart={branch:길,judgment" in text) is (not attached)          # 점검 때 함께 내라는 안내
        assert ("questions[].change에 근거·선택 이유" in text) is attached
        assert "reframe(kind=chart)로 문제공간차트를 읽고" in text                # 막혔을 때 읽는 법은 어디서나 같다
    seen = script(monkeypatch, {"reflect": ["길", KEEP_LAST]})
    payload = {"kind": "checkpoint", "evidence": "배송표를 확인했다", "progress": "재고 조회"}
    missing = json.loads(controller.reframe(payload))
    assert missing["checkpoint"] is False and not seen
    assert ("questions[].change" in missing["directive"]) is attached
    followed = json.loads(controller.reframe({**payload, "chart": {"branch": "픽업", "judgment": "당일이다"}}))
    assert followed["checkpoint"] is (not attached)                      # 안내받은 대로 적으면 통과한다


def test_saved_research_judgments_ride_the_chart_as_receipt_lines(tmp_path, monkeypatch, scope):
    import research_context
    from research_store import ResearchStore
    from research_threads import project_operation
    folder = tmp_path / "project"
    folder.mkdir()
    store = ResearchStore(folder, "chart-receipt")
    tid = store.create_thread("배송 방법")["id"]
    run, _ = store.begin_run(tid, "납기 비교", "request")
    identity = dict(path=str(folder), project_uid=store.uid, project_id="project", thread_id=tid, run_id=run,
                    epoch=store.epoch, attached=True)
    with research_context.scope(identity):
        _, controller = make(tmp_path, monkeypatch, scope, framing={"task_framing": "납기 비교", "deep_execution": 1})
        seen = script(monkeypatch, {"reflect": ["재고 확인", KEEP_LAST]})
        row = {"text": "기한에 맞는 방법은?", "expected_revision": 0, "provisional_answer": "픽업부터 본다",
               "next_probes": ["픽업 재고 조회"], "gaps": ["매장의 납기 확답"], "change": {"nodes": [
                   {"id": "pick", "kind": "judgment", "subject": "픽업", "field": "provisional_answer"}], "links": []}}
        pin = project_operation(dict(op="thread_update", project_ref=store.uid, thread_ref=tid, questions=[row]))["items"][0]
        with research_context.scope(None):   # MCP 재진입 스레드는 연구 신원을 실어 오지 않는다
            told = json.loads(controller.reframe({"kind": "checkpoint", "evidence": "배송표를 확인했다", "progress": "재고 조회"}))
    assert told["round"] == "1/1"
    line = f"[연구 판단 저장 · 질문 {pin['question_id']} 판본 {pin['revision']}] 대상: 픽업 → 판단: 픽업부터 본다 → 다음: 픽업 재고 조회"
    assert line in seen[0][1] and pin["revision_digest"] in seen[0][1]
    assert seen[0][1].count("픽업부터 본다") == 1                          # 영수증은 차트에만 실린다
    view = controller._framing_channel.chart.render(controller.framing)
    assert view.index("[연구 판단 저장") < view.index("[의식의 지도") and view.count("[연구 판단 저장") == 1
    # 연구 턴에서 갈 수 있는 길은 연구 질문에 적어 둔 다음 조사다. "적은 길이 없다"로 비워 두지 않는다.
    state = view[view.index("## 길의 지금 상태"):]
    assert f"연구 질문에 적어 둔 다음 조사: 질문 {pin['question_id']} 판본 {pin['revision']} — 픽업 재고 조회" in state
    assert "실행자가 적은 길이" not in state
    # 확인하지 못한 것(연구 질문의 빈자리)도 영수증을 타고 온다.
    assert f"연구 질문에 적어 둔 확인하지 못한 것: 질문 {pin['question_id']} 판본 {pin['revision']} — 매장의 납기 확답" in state


def test_the_path_record_crosses_a_repair_restart(tmp_path, monkeypatch, scope):
    import supervision_bus
    row = {"task_id": "prior", "staging_task_id": "prior", "phase": "execution",
           "deep": {"depth": 3, "done": 1, "ordered": True, "memo": [EARLIER]}}   # 2026-11-26 이전의 인계: 메모만 있다
    copy_session("prior", "staging")
    framing = {**HANDOFF, "first_step": "남은 검사를 돌린다"}
    with resumed_turn(row, by_user=True):
        _, controller = make(tmp_path, monkeypatch, scope, framing=framing, repair=True)
    monkeypatch.setattr(supervision_bus, "current", lambda *args: controller)
    assert controller.deep_record()["memo"] == [EARLIER]                  # 앞선 턴의 되돌아보기는 그대로 넘어간다
    write(controller, "캐시를 비워도 같은 오류", "설정 파일을 본다", branch="캐시 비우기", judgment="캐시가 원인이 아니다",
          state="closed", reopen="같은 오류가 캐시 경로에서 다시 보이면",
          others=[{"branch": "의존성 판본 고정", "why": "설정에서 원인이 안 나오면"}])
    write(controller, "설정의 경로가 옛 폴더를 가리킨다", "경로를 고친다", branch="설정 경로", judgment="여기가 원인이다")
    carried = controller.deep_record()
    json.dumps(carried)                                                  # 인계 기록(JSON)에 그대로 실린다
    assert [r["kind"] for r in carried["chart"]["records"]] == ["map", "step", "step"]
    assert "rethink" not in json.dumps(carried["chart"], ensure_ascii=False)   # 지도의 본문은 memo 가 한 번만 나른다
    controller.close()
    scope.remove(controller)
    with resumed_turn({**row, "deep": carried}, by_user=True):
        _, later = make(tmp_path / "next", monkeypatch, scope, framing=framing, repair=True)
    monkeypatch.setattr(supervision_bus, "current", lambda *args: later)
    view = read(later)
    assert "캐시가 원인이 아니다" in view and "원인은 캐시였다" in view and "앞선 턴" in view
    assert "닫음: 길1 캐시 비우기 — 캐시가 원인이 아니다 (걸음 2) · 다시 열 조건: 같은 오류가 캐시 경로에서 다시 보이면" in view
    assert "안 감: 길2 의존성 판본 고정 — 설정에서 원인이 안 나오면 (걸음 2에서 봄)" in view
    assert later._framing_channel.chart.steps == 0                       # 이어받은 걸음은 이 턴의 기록으로 세지 않는다
    assert later.deep_record()["chart"] == carried["chart"]              # 쓰지 않은 기록은 그대로 다음으로 넘어간다
    told = write(later, "경로를 고친 뒤 검사 통과", "마친다", branch="길3", judgment="고쳐졌다")
    assert "걸음 4 기록 — 길3 설정 경로" in told["recorded"]


def test_a_research_receipt_keeps_what_could_not_be_confirmed():
    """연구 턴에서 막혀 확인하지 못한 것은 연구 질문의 빈자리(gaps)에 적힌다. 차트는 그것을 다음 조사와 나란히 싣는다."""
    chart = Chart()
    chart.add_receipts([{"question_id": "q1", "revision": 2, "revision_digest": "d2", "answer_excerpt": "일본 낙찰로 상한을 잡는다",
                         "next_probes": ["국내 완품을 찾는다"], "subjects": ["매입 상한"],
                         "gaps": ["미국 eBay 동일품 체결가", "실제 운임"]}])
    chart.add_receipts([{"question_id": "q2", "revision": 1, "revision_digest": "d1", "answer_excerpt": "보류",
                         "next_probes": [], "subjects": [], "gaps": []}])
    view = chart.render({"task_framing": "되팔 물건을 찾는다"})
    body, state = view.split("## 길의 지금 상태")
    assert "   확인하지 못한 것: 미국 eBay 동일품 체결가; 실제 운임" in body and body.count("확인하지 못한 것") == 1
    assert "연구 질문에 적어 둔 확인하지 못한 것: 질문 q1 판본 2 — 미국 eBay 동일품 체결가; 실제 운임" in state
    assert "질문 q2 판본 1 — (적지 않음)" in state and state.count("확인하지 못한 것") == 1


def test_the_state_says_where_the_last_map_is():
    """의식이 다시 꼽은 길(닫힌 길·새로 열린 길)은 지도의 산문에 있다. 길의 지금 상태는 그 자리를 가리킨다."""
    chart = Chart()
    assert "다시 꼽은 길" not in chart.render()
    chart.add_step({"branch": "지역 공급", "judgment": "가까운 곳부터"}, "목록 2건", "글을 연다")
    chart.add_map({"round": 1, "by": "executor", "calls": 3, "failed": "의식이 답하지 못했다"}, 2)
    assert "다시 꼽은 길" not in chart.render()                      # 이루어지지 않은 차례는 지도가 아니다
    chart.add_map({"round": 2, "by": "executor", "calls": 5, "learned": "재고 없음", "rethink": LISTED,
                   "verdict": "SWITCH", "reason": "택배로", "judgment": "", "next": "택배 조회"}, 2)
    state = chart.render().split("## 길의 지금 상태")[1]
    assert "의식이 마지막으로 다시 꼽은 길(닫힌 길·새로 열린 길 포함): 걸음 3의 '다시 생각한 것' — 되돌아보기 2/2" in state
    assert "그 뒤에 쌓인 기록" not in state
    chart.add_step({"branch": "택배", "judgment": "택배로 옮긴다"}, "배송 가능", "주문한다")
    chart.end("택배로 받기로 했다")
    state = chart.render().split("## 길의 지금 상태")[1]
    assert "되돌아보기 2/2. 그 뒤에 쌓인 기록: 걸음 4" in state        # 도착은 세지 않는다


def test_digest_for_another_turn_leads_with_where_it_ended_and_drops_no_record():
    """다른 턴이 읽는 줄인 글: 닿은 곳과 길의 상태가 먼저, 마지막 지도는 원문, 지나온 걸음은 머리 한 줄씩."""
    chart = Chart()
    chart.begin({"first_step": "첫 표본을 본다", "capability_focus": {"hint": "낙찰가에서 거꾸로"}})
    for index in range(1, 7):
        chart.add_step({"branch": f"후보 {index}", "judgment": f"후보 {index}를 본다" + " 근거" * 150,
                        **({"state": "closed", "reopen": "값이 내리면"} if index == 2 else {})},
                       f"후보 {index}의 표본" + " 관측" * 250, "다음 후보")
        chart.add_map({"round": index, "by": "executor", "calls": index * 4, "learned": f"알게 된 것 {index}",
                       "rethink": f"다시 생각 {index}\n- [닫힘] 옛길 {index}\n1. [새로 열림] 새길 {index}",
                       "verdict": "KEEP", "reason": f"이유 {index}", "judgment": "1. 그대로", "next": "다음"}, 6)
    chart.end("후보 6을 권한다." + " 근거" * 200)
    whole = chart.render({"task_framing": "되팔 물건을 찾는다"})
    short = digest(whole)
    assert len(whole) > 9000 > len(short)
    order = [short.index(t) for t in ("## 닿은 곳", "## 길의 지금 상태", "## 의식이 마지막으로 다시 꼽은 길 (원문)",
                                      "## 지나온 걸음")]
    assert order == sorted(order) and short.startswith("# 문제공간차트 — 되팔 물건을 찾는다")
    assert "후보 6을 권한다." in short and "닫음: 길2 후보 2" in short and "다시 열 조건: 값이 내리면" in short
    assert "[새로 열림] 새길 6" in short and "새길 5" not in short        # 마지막 지도만 원문이다
    steps = short.split("## 지나온 걸음")[1].strip().splitlines()
    assert [line.split(".")[0] for line in steps] == [str(n) for n in range(1, 14)]   # 기록 13개, 빠진 것 없음
    assert steps[1].endswith("판정: KEEP — 이유 1") and steps[12].startswith("13. [도착 · 최종 답변]")
    assert digest(chart.render(budget=1)[:500]) == chart.render(budget=1)[:500].strip()   # 짧은 글은 그대로
    assert digest("꼴이 없는 글 " * 2000).startswith("(앞부분 생략)")
