"""2026-12-05: 실행 기록에서 되풀이된 '첫 작성 실패' 꼴의 수리.

보간 안의 같은 따옴표·join 인자 순서·문자열 목록 filter(언어 개정), 값으로 인자를 짚는 오류문,
self:download 의 쓰기 자원 선언. 신고 원천 = data/recurring_failure_flags.json.
"""
from dataclasses import replace

import boot_paths  # noqa: F401
import pytest

from ibl_v2_adapters import load_registry
from ibl_v2_compile import compile_program
from ibl_v2_ir import Fault
from ibl_v2_runtime import Runtime


@pytest.fixture(scope="module")
def registry():
    return load_registry()


def run(source, registry):
    plan = compile_program(source, registry)
    assert not plan.issues, plan.report()
    out = Runtime(plan).run()
    assert out["success"], out
    return out["value"]


@pytest.mark.parametrize("source,expected", [
    ('$r={title:"제목",url:"u"}\nreturn f"### ${$r.title}\\n${get($r,"url","")}"', "### 제목\nu"),
    ('$xs=["a","b"]\nreturn f"합: ${join(", ", $xs)}!"', "합: a, b!"),
    ('return f"${true ? "예" : "아니오"}"', "예"),
    ("return f'${'작은따옴표'}'", "작은따옴표"),
    ('return f"괄호 ${ {a:"}"}.a } 끝"', "괄호 } 끝"),
    ('$xs=["a","b"]\nreturn f"중첩: ${f"[${join("+", $xs)}]"} 끝"', "중첩: [a+b] 끝"),
    ('return f"""삼중 ${"안"} 끝"""', "삼중 안 끝"),
    # 개정 전에도 되던 꼴은 그대로다.
    ('return f"a ${1+2} b"', "a 3 b"),
    ("return f'다른 ${\"따옴표\"}'", "다른 따옴표"),
    ('return "평문 ${1+2}"', "평문 ${1+2}"),
    ('return f"글자 안 \\" 이스케이프 ${1}"', '글자 안 " 이스케이프 1'),
])
def test_interpolation_reads_strings_written_with_the_outer_quote(source, expected, registry):
    assert run(source, registry) == expected


@pytest.mark.parametrize("source,needle", [
    ('return f"x ${a + \\"b\\"} y"', "이스케이프하지 않습니다"),
    ('return f"닫히지 않음 ${1"', "닫는 }가 없습니다"),
])
def test_interpolation_mistakes_stay_syntax_errors(source, needle, registry):
    with pytest.raises(Fault) as info:
        compile_program(source, registry)
    assert info.value.code == "SYNTAX" and needle in str(info.value)


@pytest.mark.parametrize("source", [
    'return join(", ", ["가","나"])',
    'return join(["가","나"], ", ")',
    'return ["가","나"] >> join(", ")',
    '$sep=", "\n$xs=["가","나"]\nreturn join($xs, $sep)',
])
def test_join_reads_separator_and_list_in_either_order(source, registry):
    assert run(source, registry) == "가, 나"


@pytest.mark.parametrize("source", [
    'return join(", ", [1,2])',
    'return join([1,2], ", ")',
    'return join("a", "b")',
    'return join(["a"], ["b"])',
])
def test_join_still_rejects_what_is_not_text_and_text_list(source, registry):
    issues = compile_program(source, registry).issues
    assert issues
    assert any("순서는 어느 쪽이든" in issue.get("hint", "") for issue in issues)


def test_filter_keeps_any_element_and_its_type(registry):
    assert run('return ["사과","배","바나나"] >> [table:filter]{where:($x)=>contains($x,"바")}',
               registry) == ["바나나"]
    assert run('return [1,5,9,12] >> [table:filter]{where:($n)=>$n>4} >> [table:take]{n:2}',
               registry) == [5, 9]
    assert run('return [{a:1},{a:5}] >> [table:filter]{where:($r)=>$r.a>2} >> [table:select]{columns:["a"]}',
               registry) == [{"a": 5}]
    # 원소 타입은 그대로 흐른다 — 문자열 목록을 레코드 연산에 이으면 여전히 거절한다.
    plan = compile_program('return ["a","b"] >> [table:filter]{where:($x)=>$x=="b"} >> [table:select]{columns:["a"]}',
                           registry)
    assert any(issue["code"] == "TYPE" for issue in plan.issues)
    plan = compile_program('return "글자" >> [table:filter]{where:($x)=>true}', registry)
    assert plan.issues


def test_failed_results_pass_through_filter_and_take(registry):
    """실패 Result 는 Fault 를 품는다 — 그런 목록이 표 연산의 인자 복사에서 내부 오류로 죽었다(take 는 전부터)."""
    prefix = ('$r=[{text:"ok"},{text:""}] >> [table:each]{on_error:"collect"}'
              '{assert len($it.text)>0, "빈 글"; return $it}\n')
    plan = compile_program(prefix + 'return $r >> [table:filter]{where:($r)=>is_ok($r)}'
                           ' >> [table:each]{return unwrap($it).text}', registry)
    assert not plan.issues, plan.report()
    out = Runtime(plan).run()
    # 실패를 걸러 내도 실행 결과는 원천이 완전하지 않았음을 그대로 알린다.
    assert out["success"] and out["value"] == ["ok"] and out["source_complete"] is False
    assert run(prefix + 'return $r >> [table:filter]{where:($r)=>not is_ok($r)}'
               ' >> [table:each]{return error_of($it).message}', registry) == ["빈 글"]
    assert run(prefix + 'return $r >> [table:take]{n:2} >> [table:each]{return is_ok($it)}',
               registry) == [True, False]


def test_fault_and_unit_survive_deepcopy():
    import copy
    from ibl_v2_ir import UNIT
    fault = Fault("PARTIAL_SOURCE", "원문 일부 누락", kind="partial", partial={"items": [1]}, details={"a": 1})
    fault.frames.append({"n": 1})
    clone = copy.deepcopy(fault)
    assert clone is not fault and type(clone) is Fault
    assert (clone.code, str(clone), clone.kind, clone.partial, clone.details, clone.frames) == (
        "PARTIAL_SOURCE", "원문 일부 누락", "partial", {"items": [1]}, {"a": 1}, [{"n": 1}])
    assert clone.partial is not fault.partial
    assert copy.deepcopy(UNIT) is UNIT
    assert copy.deepcopy(Fault("X", "m")).view()["has_partial"] is False


def test_unknown_argument_points_at_the_parameter_that_owns_the_value(registry):
    plan = compile_program('return [sense:crawl]{url:"https://fixture.test", extract:"links"}', registry)
    message = next(i["message"] for i in plan.issues if i["code"] == "UNKNOWN_ARGUMENT")
    assert 'op:"links"' in message
    # 그 인자를 이미 줬거나 값이 어느 인자의 값도 아니면 짚지 않는다.
    plan = compile_program('return [sense:crawl]{url:"https://fixture.test", op:"read", extract:"links"}', registry)
    message = next(i["message"] for i in plan.issues if i["code"] == "UNKNOWN_ARGUMENT")
    assert "로 쓰세요" not in message
    plan = compile_program('return [sense:crawl]{url:"https://fixture.test", extract:"없는값"}', registry)
    message = next(i["message"] for i in plan.issues if i["code"] == "UNKNOWN_ARGUMENT")
    assert "로 쓰세요" not in message


def test_switch_shaped_argument_points_at_the_parameter(registry):
    """`{content:true}` 는 op:"content" 를 스위치로 적은 꼴 — 이름이 선언 값이면 그 인자를 짚는다."""
    plan = compile_program('return [sense:crawl]{url:"https://fixture.test", content:true}', registry)
    message = next(i["message"] for i in plan.issues if i["code"] == "UNKNOWN_ARGUMENT")
    assert 'op:"content"' in message
    plan = compile_program('return [sense:crawl]{url:"https://fixture.test", op:"links", content:true}', registry)
    message = next(i["message"] for i in plan.issues if i["code"] == "UNKNOWN_ARGUMENT")
    assert "로 쓰세요" not in message


def test_task_wait_seconds_are_the_timeout(registry):
    """`[self:task]{op:"wait", wait:30}` 의 30 은 초다 — 밀리초 인자 wait_ms 가 아니라 timeout 에 묶인다."""
    from ibl_callable_contract import normalize
    contract = registry["self:task"].contract
    code = '[self:task]{op:"wait",ref:{kind:"script",task_id:"fixture"},wait:30}'
    assert not compile_program(code, registry).issues
    args = normalize(contract, {"op": "wait", "ref": "script:fixture", "wait": 30})
    assert args["timeout"] == 30 and "wait" not in args and "wait_ms" not in args
    both = compile_program(code[:-1] + ",timeout:10}", registry)
    assert "ARGUMENT_ALIAS" in {issue["code"] for issue in both.issues}


def test_download_to_distinct_paths_runs_in_parallel(registry, tmp_path):
    written = []

    def download(runtime, args):
        written.append(args["path"])
        return {"success": True, "path": args["path"]}

    local = {**registry, "self:download": replace(registry["self:download"], run=download)}
    a, b = str(tmp_path / "a.bin"), str(tmp_path / "b.bin")
    code = ('[self:download]{url:"https://fixture.test/a",path:"%s"}'
            ' & [self:download]{url:"https://fixture.test/b",path:"%s"}')
    plan = compile_program(code % (a, b), local)
    assert not plan.issues, plan.report()
    out = Runtime(plan).run()
    assert out["success"], out
    assert sorted(written) == [a, b]
    plan = compile_program(code % (a, a), local)
    assert "PARALLEL_WRITE_CONFLICT" in {issue["code"] for issue in plan.issues}


# ── 권하는 이름은 왜 비슷한지 말할 수 있는 것만 ───────────────────────────────────────────────

@pytest.mark.parametrize("name,candidates,expected", [
    # 실행 기록의 권고 41꼴에서 — 글자만 비슷하고 뜻이 다른 것은 권하지 않는다.
    ("command", ["format", "code", "cmd", "cwd"], ["cmd"]),
    ("device", ["elevate", "limb"], []),
    ("end_year", ["indicator", "date"], []),
    ("start", ["target", "market", "start_date"], ["start_date"]),
    ("source", ["sort", "scope", "category"], []),
    ("intent", ["content", "items", "target"], []),
    ("project_id", ["job_id"], []),
    # 오타·이름 조각의 포함·줄임은 남는다.
    ("qeury", ["query", "queries"], ["query"]),
    ("task_ref", ["ref", "task_id", "kind"], ["ref"]),
    ("tab_id", ["project_id", "id"], ["id"]),
    ("mapping", ["map"], ["map"]),
    ("values", ["value", "headless"], ["value"]),
    ("radius", ["radius_km"], ["radius_km"]),
])
def test_similar_names_only_offers_what_it_can_explain(name, candidates, expected):
    from ibl_v2_analysis import similar_names
    assert similar_names(name, candidates) == expected


def test_unknown_argument_offers_no_look_alike_with_another_meaning(registry):
    plan = compile_program('return [sense:crawl]{url:"https://fixture.test", locator:"main"}', registry)
    message = next(i["message"] for i in plan.issues if i["code"] == "UNKNOWN_ARGUMENT")
    # 종전엔 글자 거리로 cursor 를 권했다. 전체 인자 목록은 그대로 싣는다.
    assert "비슷한 인자" not in message and "사용 가능한 인자" in message


# ── items 의 타입을 모르는 봉투는 실행 때 확인한다 ────────────────────────────────────────────

def test_envelope_with_unknown_items_feeds_table_ops(registry):
    code = '$r = {note:"x", items:$x.rows}\nreturn $r >> [table:take]{n:1}'
    assert not [i for i in compile_program(code, registry, declared_inputs=["x"]).issues
                if i["code"] != "UNSPECIFIED_INPUT"]
    inputs = {"x": {"rows": [{"a": 1}, {"a": 2}]}}
    plan = compile_program(code, registry, inputs)
    assert not plan.issues, plan.report()
    assert Runtime(plan, inputs).run()["value"] == [{"a": 1}]
    # 목록이 아님을 아는 items 는 여전히 검사에서 거절한다.
    plan = compile_program(code, registry, {"x": {"rows": "글자"}})
    assert any(issue["code"] == "TYPE" for issue in plan.issues)


def test_every_stored_function_that_returns_rows_feeds_table_ops(registry):
    """함수 원장 전수: 반환 Record 에 items 가 있으면 그 결과를 표 연산에 바로 이을 수 있다.

    (2026-12-05 전수에서 한 건이 남아 있었다 — 결과 계약 없는 스크립트의 items 를 그대로 실어 타입이 미상이었다.)"""
    import re
    import function_store
    from ibl_v2_store import definitions
    failed = []
    with function_store.using(function_store.snapshot()):
        library = definitions()
        for name in sorted(library):
            header = re.search(r"\[def:" + re.escape(name) + r"\]\s*\(([^)]*)\)", library[name])
            required = [p.strip()[1:] for p in (header.group(1).split(",") if header else [])
                        if p.strip().startswith("$") and "=" not in p]
            call = "[fn:%s]{%s}" % (name, ", ".join(f"{p}:$입력.{p}" for p in required))
            plan = compile_program("return " + call, registry, {}, library, declared_inputs=["입력"])
            result = plan.result_type
            if result.kind != "Record" or "items" not in dict(result.fields):
                continue
            base = {(i["code"], i["message"]) for i in plan.issues}
            piped = compile_program("return " + call + " >> [table:take]{n:1}", registry, {}, library,
                                    declared_inputs=["입력"])
            extra = [i["message"][:120] for i in piped.issues if (i["code"], i["message"]) not in base]
            if extra:
                failed.append((name, extra[:1]))
    assert not failed, failed
