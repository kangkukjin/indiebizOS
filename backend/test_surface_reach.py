"""표면 문장이 닿는 것(surface_reach) — 포털 관문과 공개 면이 쓰는 판정.

설계: docs/PUBLIC_PAGE_GENERAL_PATH_DESIGN_2026_12_17.md §3.3. 실제 낱말 등록부와 기본 설치 관용구
(`원장행더하기` — data/idioms/ledger_row_add.ibl, conftest 의 installed_functions 가 시험 저장소에 올린다)를
컴파일만 한다. 아무것도 실행하지 않는다.
"""
import importlib.util
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: F401,E402

import surface_reach  # noqa: E402

LEDGER = "outputs/_reach_test/rows.json"
ABS = os.path.normcase(os.path.realpath(ROOT / LEDGER))
ADD = '[fn:원장행더하기]{원장:"%s", 자리:"rows", 키:"id", 행:{name:$name}}' % LEDGER
CLOSED = {"self", "others"}


def _leaf(found, action, mode):
    return next(l for l in found["leaves"] if l["action"] == action and l["mode"] == mode)


def test_reach_sees_through_an_idiom_to_the_ledger_file(installed_functions):
    found = surface_reach.reach(ADD)
    assert found["ok"], found
    assert _leaf(found, "self:ledger", "write")["resources"] == [("file", ABS)]
    assert _leaf(found, "self:ledger", "read")["resources"] == [("file", ABS)]
    assert ("self", "ledger") in surface_reach.reached_actions(ADD)


def test_idiom_reaching_a_closed_node_is_denied_without_a_grant(installed_functions):
    ok, why = surface_reach.judge(ADD, closed_nodes=CLOSED)
    assert not ok and "허용되지 않는 동작" in why


def test_grant_opens_exactly_the_granted_resources(installed_functions):
    full = surface_reach.grant_of(ADD, closed_nodes=CLOSED)
    assert ("file", ABS) in full["write"] and ("clock", "*") in full["read"]
    assert surface_reach.judge(ADD, closed_nodes=CLOSED, grant=full)[0]
    # 쓰기를 열어 준 대상은 읽기도 열린다. 시계는 따로 열어야 한다.
    assert not surface_reach.judge(ADD, closed_nodes=CLOSED, grant={"write": [("file", ABS)]})[0]
    assert surface_reach.judge(ADD, closed_nodes=CLOSED,
                               grant={"write": [("file", ABS)], "read": [("clock", "*")]})[0]
    # 읽기만 열어 준 장부에는 쓰지 못한다. 다른 장부의 승인으로도 못 쓴다.
    assert not surface_reach.judge(ADD, closed_nodes=CLOSED,
                                   grant={"read": [("file", ABS), ("clock", "*")]})[0]
    other = os.path.normcase(os.path.realpath(ROOT / "outputs/_reach_test/other.json"))
    assert not surface_reach.judge(ADD, closed_nodes=CLOSED,
                                   grant={"write": [("file", other)], "read": [("clock", "*")]})[0]


def test_visitor_input_in_the_resource_slot_cannot_be_granted(installed_functions):
    code = '[fn:원장행더하기]{원장:$p, 자리:"rows", 키:"id", 행:{name:$name}}'
    assert surface_reach.grant_of(code, closed_nodes=CLOSED) is None
    wide = {"write": [("file", ABS)], "read": [("file", ABS), ("clock", "*")]}
    assert not surface_reach.judge(code, closed_nodes=CLOSED, grant=wide)[0]


def test_unjudgeable_sentence_fails_closed(installed_functions):
    ok, why = surface_reach.judge('[fn:없는관용구_surface_reach]{q:$q}', closed_nodes=CLOSED)
    assert not ok and "판정할 수 없는" in why


def test_open_node_sentence_passes_and_direct_closed_word_is_denied(installed_functions):
    assert surface_reach.judge('[sense:weather]{city:$q}', closed_nodes=CLOSED)[0]
    assert not surface_reach.judge('[self:ledger]{op:"select", path:"%s", target:"rows"}' % LEDGER,
                                   closed_nodes=CLOSED)[0]
    assert not surface_reach.judge('[self:read]{path:$p}', closed_nodes=CLOSED)[0]


def test_root_based_file_identity_does_not_depend_on_the_project_folder(installed_functions):
    """원장은 상대 경로를 저장소 루트에서 푼다 — 어느 프로젝트 폴더에서 판정해도 같은 파일이어야 한다."""
    a = surface_reach.reach(ADD, str(ROOT / "projects" / "앱모드"))
    b = surface_reach.reach(ADD, str(ROOT))
    assert _leaf(a, "self:ledger", "write")["resources"] == _leaf(b, "self:ledger", "write")["resources"] == [("file", ABS)]


def test_portal_gate_judges_by_reach_not_by_letters(installed_functions):
    spec = importlib.util.spec_from_file_location(
        "_t_portal_core_reach", ROOT / "data/packages/installed/tools/community-portal/portal_core.py")
    pc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pc)
    ok, why = pc.template_allowed(ADD, {"name": "x"}, ["name"], [ADD])
    assert not ok and "허용되지 않는 동작" in why          # 글자 검사 시절에는 통과하던 문장
    assert pc.template_allowed(ADD, {"name": "x"}, ["name"], [ADD], grant=surface_reach.grant_of(ADD, closed_nodes=CLOSED))[0]
    # 관용구로 닫힌 노드에 닿는 계기는 진열 가능 목록에 오르지 않는다.
    inst = {"id": "_t_reach", "name": "t", "modes": [{"name": "새 항목", "action": ADD, "view": []}]}
    reached, unjudged = pc._idiom_reach(inst)
    assert ("self", "ledger") in reached and not unjudged
    assert {n for n, _ in reached} & pc.FORBIDDEN_NODES


def test_file_resource_base_accepts_only_root():
    import pytest
    from ibl_callable_contract import validate_resources
    validate_resources({"file": {"param": "path", "base": "root"}}, {"path": "Text"})
    with pytest.raises(ValueError):
        validate_resources({"file": {"param": "path", "base": "project"}}, {"path": "Text"})


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q"]))


def test_every_file_a_word_reads_is_in_what_it_reaches(installed_functions):
    """파일을 여럿 건드리는 낱말 — 입력 파일도 닿는 것에 든다. 방문자가 고르는 파일이면 열 수 없다."""
    fixed = '[self:ledger]{op:"upsert", path:"%s", target:"rows", key:"id", items_file:"outputs/_reach_test/in.json"}' % LEDGER
    found = surface_reach.reach(fixed)
    reads = {r for l in found["leaves"] if l["mode"] == "read" for r in l["resources"]}
    assert ("file", ABS) in reads and ("file", os.path.normcase(os.path.realpath(ROOT / "outputs/_reach_test/in.json"))) in reads
    picked = '[self:ledger]{op:"upsert", path:"%s", target:"rows", key:"id", items_file:$f}' % LEDGER
    assert surface_reach.grant_of(picked, closed_nodes=CLOSED) is None
    plain = '[self:ledger]{op:"select", path:"%s", target:"rows"}' % LEDGER
    assert surface_reach.grant_of(plain, closed_nodes=CLOSED) == {"read": [("file", ABS)], "write": []}

    from ibl_callable_contract import validate_resources
    import pytest
    validate_resources({"file": [{"param": "a", "base": "root"}, "b"]}, {"a": {}, "b": {}})
    for bad in ([], [{"param": "zz"}], [3]):
        with pytest.raises(ValueError):
            validate_resources({"file": bad}, {"a": {}, "b": {}})
