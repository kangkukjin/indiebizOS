"""함수 바깥 ?? 가 조회의 부분 행을 가공하고, 재시도는 실패한 원천만 읽는다."""
import boot_paths  # noqa: F401
import pytest

from ibl_v2_adapters import Adapter
from ibl_v2_compile import compile_program
from ibl_v2_ir import Fault
from ibl_v2_runtime import Runtime
from observation_ledger import call_rows, incomplete_sources, _call_line

# 7603의 반환식과 병렬 조합. 외부 사이트·실제 상품·사용자 자료는 쓰지 않는다.
PRODUCT = """[def:상품]($s,$q){
  $r=[t:read]{site:$s,query:$q}
  return map($r.items,($x)=>[$x.name,$x.price,get($x,"review_count"),$x.link])[:5]
}
return ([fn:상품]{s:"A",q:"가"} ?? "실패") & ([fn:상품]{s:"B",q:"나"} ?? "실패")"""
ROWS = [{"name": str(i), "price": i, "link": str(i)} for i in range(3)]
EXPECTED = [[str(i), i, None, str(i)] for i in range(3)]


def registry(calls, *, effect="read_external", failure="partial", items=ROWS):
    def read(rt, args):
        calls.append(args["site"])
        if args["site"] == "A" and calls.count("A") == 1:
            raise Fault("PARTIAL_SOURCE", "한 원천 누락", kind=failure, partial={"items": items})
        return {"items": ROWS + [{"name": "끝", "price": 4, "link": "4"}]}

    contract = {"version": 1, "params": {"site": "Text", "query": "Text"},
                "result": "Record", "effects": [effect], "implementation_fingerprint": "test-1"}
    return {"t:read": Adapter(contract, read)}


def run(source, reg, **options):
    plan = compile_program(source, reg)
    assert not plan.issues, plan.report()
    return Runtime(plan, **options).run()


def program(expr, *, after="", right='"실패"'):
    return ('[def:f](){ $r=[t:read]{site:"A",query:"가"}; ' + after +
            'return ' + expr + '}\nreturn [fn:f]{} ?? ' + right)


def test_parallel_project_and_replay_preserve_failure_and_shape():
    calls = []
    reg = registry(calls)
    first = run(PRODUCT, reg)
    replay = run(PRODUCT, reg, replay=True, recordings=first["recordings"])
    assert sorted(calls) == ["A", "B"]
    for out in (first, replay):
        assert out["success"] and out["source_complete"] is False
        assert out["value"] == [EXPECTED, EXPECTED + [["끝", 4, None, "4"]]]
        assert [e["projected_rows"] for e in out["evidence"] if e["kind"] == "recovered"] == [3]
        assert [r["failed"] for r in call_rows(out)].count(True) == 1


def test_retry_reuses_only_complete_sibling(tmp_path):
    from test_ibl_turn_reads import run as journal_run
    calls = []
    reg = registry(calls)
    rid, first = journal_run(PRODUCT, reg, tmp_path, turn="T")
    assert first["value"][0] == EXPECTED and first["source_complete"] is False
    from model_result_view import _sources_first
    view = _sources_first(first, first)
    assert "continuation.reuse_args" in view["incomplete_sources"]["retry_hint"]
    assert view["continuation"]["reuse_args"]["reuse"]["run_id"] == rid
    unsafe = {**first, "continuation": {**first["continuation"], "state_change_possible": True}}
    assert "retry_hint" not in _sources_first(unsafe, unsafe)["incomplete_sources"]
    _, second = journal_run(PRODUCT, reg, tmp_path, turn="T", reuse_id=rid)
    assert second["success"] and second.get("source_complete", True)
    assert second["value"][0] == second["value"][1] == first["value"][1]
    assert sorted(calls) == ["A", "A", "B"] and second["reuse"]["reused_calls"] == 1


@pytest.mark.parametrize("n", [0, 1, 2])
def test_partial_row_counts_include_empty_projection(n):
    calls = []
    code = program('map(filter($r.items,($x)=>$x.price<2),($x)=>$x.name)[:' + str(n) + ']',
                   right='[t:read]{site:"B",query:"나"}')
    out = run(code, registry(calls))
    assert out["value"] == ["0", "1"][:n] and calls == ["A"]
    assert out["source_complete"] is False
    row, = call_rows(out)
    note = f"3행을 가공해 {n}행"
    assert note in _call_line(row, [])
    assert note in incomplete_sources(out)[0][0]["fallback"]


@pytest.mark.parametrize("expr,after", [
    ("len($r.items)", ""), ("$r.items[0]", ""), ("$r.items", "$x=1;"),
    ('[t:read]{site:"B",query:"나"}', ""), ("map($r.items,($x)=>$x.missing)", ""),
    ("map($r.items,($x)=>len($r.items))", ""),
    ('map($r.items,($x)=>$x.name)[:len($r.items)]', ""),
])
def test_unrelated_or_unsafe_or_failed_projection_takes_original_right_once(expr, after):
    calls = []
    code = program(expr, after=after, right='[t:read]{site:"C",query:"다"}')
    out = run(code, registry(calls))
    assert out["success"] and out["value"]["items"][-1]["name"] == "끝"
    assert calls == ["A", "C"] and out["source_complete"] is False
    assert not any(e.get("partial_kept") for e in out["evidence"])


@pytest.mark.parametrize("options", [{"effect": "write_external"}, {"effect": "model"},
                                    {"failure": "runtime"}, {"items": []}, {"items": "잘못된 행"}])
def test_only_nonempty_partial_reads_qualify(options):
    out = run(program("$r.items"), registry([], **options))
    assert out["success"] and out["value"] == "실패" and out["source_complete"] is False


def test_no_implicit_catch_no_bypassing_a_permission_fault():
    out = run(program("$r.items").split(" ??")[0], registry([]))
    assert not out["success"] and out["diagnostic"]["partial"]["items"] == ROWS
    calls = []
    out = run(program("$r.items", right='[t:read]{site:"C",query:"다"}'), registry(calls, failure="permission"))
    assert not out["success"] and calls == ["A"]


def test_nested_fallback_does_not_enable_projection_for_argument():
    code = ('[def:f](){ $r=[t:read]{site:"A",query:"가"};return $r.items }\n'
            '[def:g]($x){return len($x)}\nreturn [fn:g]{x:[fn:f]{}} ?? -1')
    assert run(code, registry([]))["value"] == -1


def test_stored_function_and_successful_predicate_do_not_certify_partial_source():
    definition, code = program("$r.items").split("\n")
    reg = registry([])
    plan = compile_program(code, reg, definitions={"f": definition})
    assert not plan.issues, plan.report()
    spec = [{"id": "rows", "predicate": "len($value) == 3",
             "sources": [{"action": "t:read", "targets": {"site": "A"}}]}]
    out = Runtime(plan, completion=spec).run()
    assert out["value"] == ROWS and out["source_complete"] is False
    assert out["completion"]["status"] == "undetermined"
    assert out["completion"]["obligations"][0]["reason"] == "incomplete_source"


def test_partial_budget_failure_does_not_execute_fallback():
    calls = []
    from ibl_v2_runtime import Budget
    code = program('map($r.items,($x)=>$x.name)', right='[t:read]{site:"C",query:"다"}')
    # 순수 map은 each의 행 예산과 별개로 식의 걸음 예산을 쓴다.
    steps = run(code, registry([]))["usage"]["steps"]
    out = run(code, registry(calls), budget=Budget(steps=steps - 1))
    assert calls == ["A"] and not out["success"] and out["diagnostic"]["kind"] == "budget"
