"""판단 앞에 놓는 조회 내역·여력 구획 (설계 docs/EVIDENCE_AND_CAPACITY_AT_JUDGMENT_DESIGN_2026_12_06.md 4.2·4.3·4.5·4.6).

12-01 매물찾기 회차: 덜 받은 넓은 조회가 `??` 로 빈 목록이 됐고, 실행자의 요약("0건")만 의식에 닿았다.
"""
import boot_paths  # noqa: F401
import json

import deep_execution as de
import observation_ledger as ol
from ibl_v2_compile import compile_program
from ibl_v2_ir import Fault
from ibl_v2_runtime import Runtime
from ibl_v2_adapters import Adapter
from test_deep_execution import wrap
from test_deep_execution import make, no_live_config, scope, script  # noqa: F401

CODE = ('$a = [t:used]{query:"넓은 말", limit:60} ?? {items:[]}\n'
        '$b = [t:used]{query:"좁은 말", limit:40} ?? {items:[]}\n'
        '$c = [t:page]{url:"https://example.com/closed"} ?? {items:[]}\n'
        'return {a:$a, b:$b, c:$c, s:[t:search]{query:"찾기"}}')


def registry():
    def used(rt, args):
        if args["query"] == "넓은 말":
            raise Fault("PARTIAL_SOURCE", "절단 사유 scan_limit", kind="partial",
                        partial={"items": [{"title": "하나"}], "scanned": 200})
        return {"items": [], "scanned": 4}

    def page(rt, args):
        raise Fault("HTTP_403", "거절", kind="runtime")

    def search(rt, args):
        return {"items": [{"title": "가", "url": "https://example.com/a"}, {"title": "나", "url": "https://example.com/b"}]}

    def contract(**params):
        return {"version": 1, "params": params, "result": "Record", "effects": ["read_external"]}
    return {"t:used": Adapter(contract(query="Text", limit="Number"), used),
            "t:page": Adapter(contract(url="Text"), page), "t:search": Adapter(contract(query="Text"), search)}


def executed(code=CODE):
    plan = compile_program(code, registry())
    assert not plan.issues, plan.report()
    return Runtime(plan).run()


def test_call_rows_say_what_was_asked_and_what_came_back():
    rows = ol.call_rows(executed(), CODE)
    wide, narrow, page, search = rows
    assert wide["text"] == '[t:used]{query:"넓은 말", limit:60}' and wide["failed"] and wide["code"] == "PARTIAL_SOURCE"
    # 2026-12-06 개정: 바로 그 호출의 부분 값은 `??` 가 살린다.
    assert wide["rows"] == 1 and wide["covered"] == {"by": "??", "kept": True}
    assert not narrow["failed"] and narrow["rows"] == 0 and narrow["counts"] == {"scanned": 4}
    assert page["failed"] and page["rows"] is None and page["covered"] == {"by": "??", "kept": False}
    assert search["rows"] == 2 and search["urls"] == ["https://example.com/a", "https://example.com/b"]


def test_result_shown_to_the_executor_names_the_failed_query_before_the_value(tmp_path, monkeypatch):
    from model_result_view import project_v2_result
    from supervision_store import TurnStore
    monkeypatch.setattr("model_result_view.evidence_store", lambda: TurnStore(tmp_path / "evidence"))
    view = project_v2_result(executed())
    assert list(view)[:3] == ["success", "incomplete_sources", "value"], list(view)
    wide, page = view["incomplete_sources"]["failed_or_partial_calls"]
    assert wide["targets"] == {"query": "넓은 말"} and "1행을 그대로 넘겼다" in wide["fallback"]
    assert page["targets"] == {"url": "https://example.com/closed"} and "대체값이 이 실패를 덮었다" in page["fallback"]
    # 실패가 없는 실행에는 붙지 않는다.
    clean = project_v2_result(executed('return [t:search]{query:"찾기"}'))
    assert "incomplete_sources" not in clean


def run_tool(runner, controller, raw, monkeypatch):
    """실제 경로처럼: 실행기는 모델에게 보일 사본을 돌려주고, 원문(근거 사건·영수증)은 턴 저장소에 남는다."""
    from model_result_view import project_v2_result
    monkeypatch.setattr("model_result_view.evidence_store", lambda: controller.store)
    shown = project_v2_result(raw)
    controller._execute = lambda name, payload, **kw: shown
    return wrap(controller._execute)("inspect", {"code": CODE})


def test_ledger_block_counts_from_tool_results_not_from_the_note(tmp_path, monkeypatch, scope):
    runner, controller = make(tmp_path, monkeypatch, scope)
    run_tool(runner, controller, executed(), monkeypatch)
    block = ol.observed_since(controller.store, 0)
    assert block.startswith(ol.HEAD)
    assert '[t:used]{query:"넓은 말", limit:60}: 실패(PARTIAL_SOURCE' in block and "받은 1행을 그대로 넘겼다(부분)" in block
    assert '[t:used]{query:"좁은 말", limit:40}: 0행 (scanned=4)' in block
    assert "실패(HTTP_403" in block and "대체값으로 바꿨다" in block and "같은 조회를 다시 부르지 않았다" in block
    assert "결과에 실려 온 주소 2개 가운데 뒤의 호출이 연 것: 0개" in block
    assert "그 안의 조회 4건(실패 2건)" in block
    assert ol.observed_since(controller.store, 1) == ""          # 지난 되돌아보기 뒤로 바깥을 본 호출이 없다
    assert ol.source_failure_count(controller.store) == 2


def test_long_ledger_keeps_failures_and_zero_rows_and_groups_the_rest(tmp_path, monkeypatch, scope):
    runner, controller = make(tmp_path, monkeypatch, scope)
    for _ in range(12):
        run_tool(runner, controller, executed(), monkeypatch)
    block = ol.observed_since(controller.store, 0)
    assert len(block) <= ol.BUDGET + len(ol.HEAD) + 80, len(block)
    assert "[t:search] 12회" in block and block.splitlines()[-1].startswith("- 합계")
    assert "실패(PARTIAL_SOURCE" in block and "(같은 줄 12번)" in block


def test_round_puts_both_blocks_after_the_note_and_leaves_the_question_as_is(tmp_path, monkeypatch, scope):
    runner, controller = make(tmp_path, monkeypatch, scope,
                              framing={"task_framing": "문제", "first_step": "먼저 본다", "deep_execution": 2})
    seen = script(monkeypatch, {"reflect": ["다시 생각", "판정\nNEXT: 다음\nVERDICT: KEEP — 계속"]})
    run_tool(runner, controller, executed(), monkeypatch)
    controller.reframe({"kind": "checkpoint", "evidence": "좁은 말 0건", "unchanged_reason": "예정한 확인을 이어간다"})
    prompts = [p for phase, p in seen if phase == "reflect"]
    r1, r2 = prompts[0], prompts[1]
    note_at, ledger_at, capacity_at, ask_at = (r1.index(x) for x in ("좁은 말 0건", ol.HEAD, ol.CAPACITY_HEAD, "다음을 쓴다"))
    assert note_at < ledger_at < capacity_at < ask_at
    assert "되돌아보기 횟수(2)는 의식이 돌아오는 횟수다" in r1 and "도구 호출은 1회" in r1
    assert r1[ask_at:] == de.R1[de.R1.index("다음을 쓴다"):]             # 묻는 말은 그대로다
    assert "그중 실패 0회. 오류 없이 끝난 호출 안에서 실패했거나 덜 받은 조회는 2건]" in r2
    # 차트와 메모에 남는 '알게 된 것'은 실행자가 적은 글 그대로다 — 구획은 이 차례의 입력에만 붙는다.
    learned = controller._deep["memo"][-1]["learned"]
    assert learned.startswith("좁은 말 0건") and ol.HEAD not in learned and ol.CAPACITY_HEAD not in learned
    events = [json.loads(line) for line in (controller.store.directory / "events.jsonl").read_text().splitlines()]
    assert next(e for e in events if e["kind"] == "deep.reflection")["observed"]["chars"] > 100


def test_calls_that_act_on_the_outside_are_counted_apart_and_not_called_untouched(tmp_path, monkeypatch, scope):
    """에피소드 7285(12-06) — 폰에 검색·재생을 시킨 호출은 쓰기로 선언된 낱말이라 조회에 들지 않았고,
    합계 줄은 그 호출까지 '바깥을 보지 않았다'고 적었다. 최근 턴 저장소 230개에서 그런 호출은 762회 가운데 98회."""
    def acting():
        def send(rt, args):
            return {"limb": args["limb"], "result": {"value": {"items": [{"title": "곡"}]}}}

        def look(rt, args):
            return {"items": [{"title": "가"}]}

        def contract(effect, **params):
            return {"version": 1, "params": params, "result": "Record", "effects": [effect]}
        return {"t:limb": Adapter(contract("write_external", limb="Text"), send),
                "t:search": Adapter(contract("read_external", query="Text"), look)}

    def run(code):
        from model_result_view import project_v2_result
        plan = compile_program(code, acting())
        assert not plan.issues, plan.report()
        shown = project_v2_result(Runtime(plan).run())
        controller._execute = lambda name, payload, **kw: shown
        return wrap(controller._execute)("inspect", {"code": code})

    runner, controller = make(tmp_path, monkeypatch, scope)
    monkeypatch.setattr("model_result_view.evidence_store", lambda: controller.store)
    act = '$a = [t:limb]{limb:"폰"}\n$b = [t:limb]{limb:"폰"}\nreturn {a:$a, b:$b}'
    run(act)                                         # 작용만 한 호출
    assert ol.after(controller.store, 0)[:3] == (1, 0, 1)
    only = ol.observed_since(controller.store, 0)    # 본 호출이 없어도 구획이 나온다 — '없다'로 뭉치지 않는다
    assert only.startswith(ol.HEAD) and "바깥을 본 도구 호출 0회" in only
    assert "그 밖의 호출 1회 가운데 1회는 바깥에 작용한 호출이다([t:limb] 2건" in only and "닿지 않았다" not in only

    run('return [t:search]{query:"찾기"}')            # 본 호출
    wrap(lambda name, payload, **kw: {"ok": True})("write", {"path": "a.md"})   # 바깥에 닿지 않은 호출
    assert ol.after(controller.store, 0)[:3] == (3, 1, 1)
    block = ol.observed_since(controller.store, 0)
    assert '[t:search]{query:"찾기"}: 1행' in block and "바깥을 본 도구 호출 1회" in block
    assert "그 밖의 호출 2회 가운데 1회는 바깥에 작용한 호출이다" in block and "나머지 1회는 바깥에 닿지 않았다." in block
    # 작용한 호출이 없는 구간의 글은 그대로다.
    assert ol.observed_since(controller.store, 1).endswith("그 밖의 호출 1회는 바깥을 보지 않았다.")


def test_catch_that_passes_the_partial_on_is_not_reported_as_discarding_it():
    """에피소드 7284(12-06) — 읽기 관용구의 catch 는 `$error.partial` 을 넘기는데 실행 결과 앞머리가 "받았던 7행은
    버려졌다"고 적었다. 수리 뒤 실제 턴에서 이 문구가 붙은 여섯 줄이 모두 이 꼴이었다."""
    code = ('$a = [try] { [t:used]{query:"넓은 말", limit:60} } [catch] { $error.partial }\n'
            '$b = [t:used]{query:"넓은 말", limit:60} ?? {items:[]}\n'
            'return {a:$a, b:$b}')
    result = executed(code)
    assert len(result["value"]["a"]["items"]) == 1                 # catch 가 넘긴 부분 값이 값에 있다
    caught, kept = ol.incomplete_sources(result)[0]
    assert "버려졌다" not in caught["fallback"] and "원천이 준 것이 아니다" not in caught["fallback"]
    assert "덜 받은 1행이 실려 있었다" in caught["fallback"] and "알 수 없다" in caught["fallback"]
    assert kept["fallback"] == "?? 가 받은 1행을 그대로 넘겼다. 값은 부분 결과다."       # `??` 는 실행기가 안다
    rows = ol.call_rows(result, code)
    line = ol._call_line(rows[0], rows[1:])
    assert "catch 가 받아 이어 갔다" in line and "버려졌다" not in line
