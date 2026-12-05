"""General composition contracts across reference, function and reuse boundaries."""
import json

import boot_paths  # noqa: F401
import pytest

from ibl_v2_adapters import Adapter, Adapted
from ibl_v2_compile import compile_program
from ibl_v2_ir import pack
from ibl_v2_runtime import Runtime
from ibl_run_journal import Journal, reusable_receipts
from test_ibl_v2_assets import memory  # noqa: F401 -- isolated existing memory/workflow fixture


def adapter(run, *, result="Number", effects=None, **extra):
    return Adapter({"version": 1, "params": {}, "result": result,
                    "effects": effects or ["read_external"],
                    "implementation_fingerprint": "same", **extra}, run)


@pytest.fixture
def boundary(tmp_path, monkeypatch):
    import ibl_v2_adapters
    import ibl_v2_store
    import ibl_v2_learning
    import ibl_run_journal
    import model_result_view
    from supervision_store import TurnStore
    store = TurnStore(tmp_path / "evidence")
    monkeypatch.setattr(model_result_view, "evidence_store", lambda: store)
    monkeypatch.setattr(ibl_run_journal, "journal_root", lambda _: tmp_path / "runs")
    monkeypatch.setattr(ibl_v2_adapters, "load_registry", lambda *a: {})
    monkeypatch.setattr(ibl_v2_store, "definitions", lambda: {})
    monkeypatch.setattr(ibl_v2_learning, "record_functions", lambda *a: None)
    return store


@pytest.mark.parametrize("path", [None, ["value", "rows"], ["value", "rows", 0]])
def test_reference_roundtrip_retains_partial_source_and_origin(boundary, tmp_path, path):
    from system_tools_ibl import _execute_ibl_unified_impl
    rows = {"rows": [{"n": 2}]}
    original = Runtime(compile_program("return [t:read]{}", {
        "t:read": adapter(lambda *_: Adapted(rows, {"incomplete": True}), result="Record")
    })).run()
    ref = boundary.evidence(json.dumps(original))
    input_ref = {"$ref": ref["id"], **({"path": path} if path is not None else {})}
    for _ in range(2):
        result = json.loads(_execute_ibl_unified_impl({
            "edition": 2, "code": "[def:pass]($v){return $v}\nreturn [fn:pass]{v:$x}",
            "inputs": {"x": input_ref}}, str(tmp_path)))
        assert result["success"] is True and result["source_complete"] is False
        stored = json.loads(boundary.read_evidence(result["result_ref"]["id"], 0, None)["text"])
        origin = next(e for e in stored["evidence"] if e["kind"] == "input_ref")["origin"]
        assert origin["id"] == input_ref["$ref"]
        assert origin["evidence"]["fingerprint"]
        input_ref = {"$ref": result["result_ref"]["id"]}
    expected = rows if path is None else rows["rows"] if len(path) == 2 else rows["rows"][0]
    assert result["value"] == expected


def test_reference_business_flags_stay_data_and_evidence_is_queryable(boundary, tmp_path):
    from system_tools_ibl import _execute_ibl_unified_impl
    value = {"error": "traceback", "source_complete": False}
    original = {"edition": 2, "success": True, "source_complete": True,
                "value": value, "value_wire": {"protocol": "ibl-value/1", "data": pack(value)}}
    ref = boundary.evidence(json.dumps(original))
    result = json.loads(_execute_ibl_unified_impl({
        "edition": 2, "code": "return {value:$x, proof:evidence($x)}",
        "inputs": {"x": {"$ref": ref["id"]}}}, str(tmp_path)))
    assert result["success"] and result["source_complete"]
    assert result["value"]["value"] == value
    assert any(e["kind"] == "input_ref" for e in result["value"]["proof"]["events"])


def test_resume_identity_includes_reference_evidence():
    from ibl_run_journal import identity
    plan = compile_program("return $x", inputs={"x": 1})
    a = identity(plan, {"x": 1}, ".", None, input_evidence={"x": {"id": "one"}})
    b = identity(plan, {"x": 1}, ".", None, input_evidence={"x": {"id": "two"}})
    assert a != b


def test_function_contracts_expose_scoped_transitive_effects_and_defaults():
    registry = {"t:read": adapter(lambda *_: 1),
                "t:write": adapter(lambda *_: 2, effects=["write_external"])}
    source = ('[def:read]($x=3){return [t:read]{} + $x}\n'
              '[def:outer](){return [fn:read]{}}\n'
              '[def:pure]($x=4){return $x + 1}\n'
              '[def:write](){return [t:write]{}}\n'
              'return [fn:outer]{}')
    # Calls in arithmetic are deliberately rejected; use explicit bindings.
    source = source.replace('return [t:read]{} + $x', '$v=[t:read]{}; return $v + $x')
    plan = compile_program(source, registry)
    assert not plan.issues, plan.report()
    contracts = {c["name"]: c for c in plan.function_contracts.values()}
    assert contracts["outer"]["effects"] == ["read_external"]
    assert contracts["outer"]["actions"] == ["t:read"]
    assert contracts["pure"]["effects"] == ["pure"]
    assert contracts["pure"]["actions"] == []
    assert contracts["read"]["default_expressions"] == {"x": "3"}
    assert contracts["read"]["pipe_input"] == "x"
    assert contracts["write"]["effects"] == ["write_external"]
    assert Runtime(plan).run()["value"] == 4


def receipts(tmp_path, registry, source="return [t:read]{}"):
    with Journal(tmp_path, "first") as journal:
        out = Runtime(compile_program(source, registry), journal=journal).run()
        run_id = journal.run_id
    assert out["success"], out
    return reusable_receipts(tmp_path, run_id), run_id


def test_changed_contract_invalidates_read_reuse_with_same_implementation(tmp_path):
    calls = []
    registry = {"t:read": adapter(lambda *_: 1)}
    reusable, run_id = receipts(tmp_path, registry)
    changed = {"t:read": adapter(lambda *_: calls.append(1) or {"n": 2}, result="Record")}
    out = Runtime(compile_program("return [t:read]{}", changed),
                  reusable=reusable, reuse_run=run_id).run()
    assert out["success"] and out["value"] == {"n": 2}
    assert calls == [1] and out["reuse"]["reused_calls"] == 0


def test_changed_dependency_invalidates_read_reuse_without_contract_change(tmp_path):
    state = {"revision": 1}
    contract = adapter(None).contract
    registry = {"t:read": Adapter(contract, lambda *_: state["revision"],
                                 dependency=lambda _: dict(state))}
    reusable, run_id = receipts(tmp_path, registry)
    state["revision"] = 2
    out = Runtime(compile_program("return [t:read]{}", registry),
                  reusable=reusable, reuse_run=run_id).run()
    assert out["success"] and out["value"] == 2
    assert out["reuse"]["reused_calls"] == 0


@pytest.mark.parametrize("effects", [["write_external"], ["model", "write_external"], ["unknown"]])
def test_effect_barrier_invalidates_later_reads_even_through_functions(tmp_path, effects):
    # A model that mutates external state must declare that effect as well.
    state = {"n": 1}
    calls = []
    def read(*_):
        calls.append(state["n"])
        return state["n"]
    def write(*_):
        state["n"] += 1
        return state["n"]
    registry = {"t:read": adapter(read), "t:write": adapter(write, effects=effects)}
    reusable, run_id = receipts(tmp_path, registry)
    calls.clear()
    source = ('[def:change](){return [t:write]{}}\n'
              '$before=[t:read]{}; $write=[fn:change]{}; '
              'return {before:$before, after:[t:read]{}}')
    out = Runtime(compile_program(source, registry), reusable=reusable, reuse_run=run_id).run()
    assert out["success"] and out["value"] == {"before": 1, "after": 2}, out
    assert calls == [2] and out["reuse"]["reused_calls"] == 1


def test_reused_recording_can_replay_the_edited_program(tmp_path):
    registry = {"t:read": adapter(lambda *_: 7)}
    reusable, run_id = receipts(tmp_path, registry)
    plan = compile_program("$x=[t:read]{}; return $x + 1", registry)
    out = Runtime(plan, reusable=reusable, reuse_run=run_id).run()
    assert out["success"] and out["reuse"]["reused_calls"] == 1
    replayed = Runtime(plan, recordings=out["recordings"], replay=True).run()
    assert replayed["success"] and replayed["value"] == 8, replayed


def test_local_function_saved_and_recomposed_tracks_transitive_revision(memory, tmp_path, monkeypatch):
    import ibl_run_journal
    import ibl_v2_adapters
    from ibl_v2_store import action, describe, definitions
    from ibl_v2_entry import handle_request
    monkeypatch.setattr(ibl_run_journal, "journal_root", lambda _: tmp_path / "runs")
    monkeypatch.setattr(ibl_v2_adapters, "load_registry", lambda *a: {})
    source = '#!ibl edition=2\n[def:scale]($rows,$factor=2){return $rows >> [table:each]{return $it * $factor}}'
    assert memory.add(source, "scale", "입력 목록 배수") == 1
    outer = '#!ibl edition=2\n[def:compose]($values){return [fn:scale]{rows:$values}}'
    saved = action("save", {"code": outer}, str(tmp_path))
    assert saved["success"], saved
    before = describe("compose")
    assert before["callable_contract"]["required"] == ["values"]
    assert before["callable_contract"]["effects"] == ["pure"]
    request = {"edition": 2, "code": "return [fn:compose]{values:$input}", "inputs": {"input": [1, 2]}}
    first = handle_request(request, str(tmp_path))
    assert first["success"] and first["value"] == [2, 4], first
    import function_store
    from function_library import register
    ref = function_store.resolve('scale')
    register('scale', source.replace('factor=2', 'factor=3'), expected_revision=ref['revision'])
    after = describe("compose")
    assert before["plan_hash"] != after["plan_hash"]
    second = handle_request(request, str(tmp_path))
    assert second["success"] and second["value"] == [3, 6], second
    # A saved function has only its declared inputs, never the caller's locals.
    assert compile_program("return [fn:compose]{}", definitions=definitions()).issues


def test_idiom_map_cache_expires_when_definition_is_retired(tmp_path, monkeypatch):
    import runtime_utils
    import function_exposure
    import ibl_access
    import ibl_registry
    import vocabulary_state
    data = tmp_path / "data"
    (data / "idioms").mkdir(parents=True)
    source = '#!ibl edition=2\n[def:f](){return 1}'
    (data / "idioms" / "curated.json").write_text(json.dumps({"idioms": [
        {"name": "f", "always_on": True, "body": source}]}))
    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: tmp_path)
    monkeypatch.setattr(ibl_registry, "code_is_own", lambda _: True)
    monkeypatch.setattr(vocabulary_state, "revision", lambda: 1)
    monkeypatch.setattr(ibl_access, "_idioms_cache", {"text": None, "t": 0, "key": None})
    from function_library import register, retire
    monkeypatch.setattr('ibl_v2_adapters.load_registry', lambda *a: {})
    register('f', source, 'pure')
    function_exposure.introduce('f')
    assert '[fn:f]' in ibl_access.idioms_map(None)
    assert retire('f')          # 캐시를 손으로 비우지 않는다 — 원장 세대가 열쇠다
    assert '[fn:f]' not in ibl_access.idioms_map(None)
    assert 'f' not in ibl_access.exposed_idiom_names(None)
    assert 'f' in function_exposure.names()     # 선정은 이름에 남고, 가리킬 활성 정의가 없어 서지 않을 뿐이다


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
