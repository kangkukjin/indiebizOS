# -*- coding: utf-8 -*-
"""결과 모양이 지도(어휘 소개문)에 보이는가 (2026-12-10).

한 달 실행 기록에서 없는 낱말·op 를 지어낸 실패는 0건이고, 결과의 필드를 지어낸 실패는 176건이었다 —
지도에 적힌 것은 틀리지 않고 지도 뒤에 있는 것에서 틀린다. 모양이 빠져 있던 자리 셋을 여기서 지킨다:
계약을 가진 낱말의 줄, 열을 데이터가 정하는 낱말의 줄, op 를 모르던 실사용 수확.
"""
import boot_paths  # noqa: F401
import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

import pytest

import ibl_access

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "scripts"))   # 수확 스크립트가 같은 폴더의 ibl_check_client 를 읽는다


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_sweep = _load("_t1210_shape_sweep", _ROOT / "scripts" / "ibl_shape_sweep.py")

SHAPES = {
    "sense:fetch": {"kind": "items", "keys": ["type", "text", "url"], "source": "fixture"},
    "sense:fetch#links": {"kind": "items", "keys": ["href", "title"], "source": "fixture"},
    "sense:fetch@source=wide": {"kind": "items", "keys": ["type", "text", "url", "rank"], "source": "fixture"},
    "sense:fetch@source=same": {"kind": "items", "keys": ["type", "text", "url"], "source": "fixture"},
    "sense:fetch@source=other": {"kind": "items", "keys": ["name"], "source": "fixture"},
    "self:receipt": {"kind": "scalar", "keys": ["task_ref", "state"], "source": "usage"},
    "self:bare": {"kind": "scalar", "keys": ["path", "size"], "source": "usage"},
    "self:many": {"kind": "items", "keys": list("abcdefghij"), "source": "fixture"},
    "self:runner": {"kind": "items", "keys": ["id", "title"], "source": "fixture"},
    "self:runner#status": {"kind": "items", "keys": ["job_id", "status"], "source": "fixture"},
    "self:book": {"kind": "scalar", "keys": ["path", "range"], "source": "usage"},
}


@pytest.fixture
def shapes(monkeypatch):
    monkeypatch.setattr(ibl_access, "_return_shapes", lambda: SHAPES)
    monkeypatch.setattr(ibl_access, "_partner_suffix", lambda qualified: "")
    monkeypatch.setattr(ibl_access, "_param_suffix", lambda qualified, op=None: "")
    monkeypatch.setattr(ibl_access, "_dormant_reason", lambda node, action: None)


def _contract(result, params=("url", "op")):
    return {"params": {p: "Text" for p in params}, "required": ["url"], "result": result}


def test_contract_word_line_carries_observed_columns_and_op_lines(shapes):
    line = ibl_access.render_action_line("sense", "fetch", {
        "description": "읽기", "callable_contract": _contract({"items": "List<Record>", "url": "Text"}),
        "ops": {"default": "content", "values": {"content": "본문", "links": "링크 목록"}}})
    head, *ops = line.split("\n")
    assert '→ {"items": "List<Record>", "url": "Text"} ⟨열: type·text·url |' in head
    assert "source=wide: +rank" in head            # 기본 열을 다 가진 변이는 더해지는 열만
    assert "source=same" not in head               # 더해지는 것이 없으면 적지 않는다
    assert "source=other: name" in head            # 다른 열을 가진 변이는 그대로
    assert ops == ["    .content* 본문", "    .links 링크 목록 ⟨열: href·title⟩"]


def test_declared_envelope_fields_are_not_repeated_but_bare_types_get_keys(shapes):
    named = ibl_access.render_action_line("self", "receipt", {
        "description": "접수증", "callable_contract": _contract({"task_ref": "Record", "state": "Text"})})
    assert "⟨키" not in named
    bare = ibl_access.render_action_line("self", "bare", {
        "description": "쓰기", "callable_contract": _contract("Record")})
    assert '→ "Record" ⟨키: path·size⟩' in bare


def test_truncated_columns_are_marked(shapes):
    line = ibl_access.render_action_line("self", "many", {"description": "많다"})
    assert "⟨열: a·b·c·d·e·f·g·h…⟩" in line


@pytest.mark.parametrize("contract", [None, _contract("Unknown", ("id", "op"))])
def test_data_column_word_puts_columns_on_the_op_line(shapes, contract):
    config = {"description": "실행", "columns_from": "data",
              "ops": {"default": "list", "values": {"list": "목록", "run": "실행", "status": "상태"}}}
    if contract:
        config["callable_contract"] = contract
    head, *ops = ibl_access.render_action_line("self", "runner", config).split("\n")
    assert "⟨열" not in head                        # run 결과가 list 의 열로 읽히지 않는다
    assert ops[0].endswith("⟨열: id·title⟩") and "⟨열" not in ops[1] and ops[2].endswith("⟨열: job_id·status⟩")


def test_usage_union_of_unknown_op_is_not_given_to_the_default_op(shapes):
    line = ibl_access.render_action_line("self", "book", {
        "description": "시트", "columns_from": "data",
        "ops": {"default": "find", "values": {"find": "검색", "range_write": "쓰기"}}})
    assert "⟨키" not in line


def test_default_op_observation_wins_over_the_unknown_op_union(monkeypatch, shapes):
    monkeypatch.setattr(ibl_access, "_return_shapes", lambda: {
        "sense:firm": {"kind": "scalar", "keys": ["data", "summary"], "source": "usage"},
        "sense:firm#profile": {"kind": "items", "keys": ["지표", "값"], "source": "fixture"},
        "sense:firm#news": {"kind": "items", "keys": ["title"], "source": "fixture"}})
    head, *ops = ibl_access.render_action_line("sense", "firm", {
        "description": "기업", "ops": {"default": "profile", "values": {"profile": "개요", "news": "공시"}}}).split("\n")
    assert head.endswith("⟨열: 지표·값⟩")
    assert ops == ["    .profile* 개요", "    .news 공시 ⟨열: title⟩"]


def _ledger(tmp_path, rows):
    (tmp_path / "data").mkdir()
    conn = sqlite3.connect(str(tmp_path / "data" / "world_pulse.db"))
    conn.execute("CREATE TABLE action_health (node TEXT, action TEXT, success INTEGER, keys TEXT, shape TEXT, "
                 "timestamp TEXT, source TEXT, op TEXT)")
    conn.executemany("INSERT INTO action_health VALUES (?,?,1,?,?,?,'usage',?)",
                     [(n, a, json.dumps(k), s, t, op) for n, a, k, s, t, op in rows])
    conn.commit()
    conn.close()


def test_harvest_writes_per_op_shapes_and_retires_the_unknown_op_union(tmp_path, monkeypatch):
    nodes = {"nodes": {"self": {"actions": {
        "notebook": {"ops": {"default": "ask", "values": {"ask": "", "read": "", "list": ""}}},
        "plain": {}}}}}
    monkeypatch.setattr(ibl_access, "load_nodes_raw", lambda: nodes)
    _ledger(tmp_path, [
        ("self", "notebook", ["text", "locator"], "dict", "2026-12-10T10:00:00", "read"),
        ("self", "notebook", ["cursor"], "dict", "2026-12-10T09:00:00", "read"),
        ("self", "notebook", ["title", "name"], "items", "2026-12-10T08:00:00", "list"),
        ("self", "notebook", ["answer"], "dict", "2026-12-10T07:00:00", "ask"),
        ("self", "notebook", ["rows_as_keys"], "items", "2026-12-10T06:00:00", "ask"),   # 다른 모양은 섞지 않는다
        ("self", "notebook", ["legacy"], "dict", "2026-12-01T00:00:00", None),           # op 를 적기 전의 줄
        ("self", "notebook", ["bogus"], "dict", "2026-12-10T11:00:00", "no_such_op"),
        ("self", "plain", ["path"], "dict", "2026-12-10T10:00:00", None),
    ])
    shapes = {"self:notebook": {"kind": "scalar", "keys": ["legacy", "answer"], "source": "usage"},
              "self:notebook#list": {"kind": "items", "keys": ["fixture_column"], "source": "fixture"}}
    assert _sweep.harvest_from_health(shapes, tmp_path) == 3
    assert shapes["self:notebook#read"]["keys"] == ["text", "locator", "cursor"]
    assert shapes["self:notebook#read"]["kind"] == "scalar" and shapes["self:notebook#read"]["source"] == "usage"
    assert shapes["self:notebook#ask"]["keys"] == ["answer"]        # 기본 op 도 #op 키
    assert shapes["self:notebook#list"]["keys"] == ["fixture_column"]   # fixture 관측이 이긴다
    assert "self:notebook" not in shapes                              # op 를 모르던 합집합은 내린다
    assert shapes["self:plain"]["keys"] == ["path"]


def test_fixture_of_a_non_default_op_is_recorded_under_that_op():
    nodes = {"self": {"actions": {
        "notebook": {"ops": {"default": "ask", "values": {"ask": "", "list": ""}}},
        "goal": {"ops": {"values": {"list": "", "add": ""}}},
        "plain": {}}}}
    key = _sweep.observed_key
    assert key("self:notebook", '[self:notebook]{op: "list"}', nodes) == "self:notebook#list"
    assert key("self:notebook", '[self:notebook]{query: "x"}', nodes) == "self:notebook"        # op 생략 = 기본 op
    assert key("self:notebook", '[self:notebook]{op: "ask", query: "x"}', nodes) == "self:notebook"
    assert key("self:goal", "[self:goal]{op: 'list'}", nodes) == "self:goal#list"              # 기본 op 가 없는 낱말
    assert key("self:plain", '[self:plain]{op: "x"}', nodes) == "self:plain"
    assert key("self:notebook#list", '[self:notebook]{op: "list"}', nodes) == "self:notebook#list"
    shapes = {"self:notebook": {"kind": "items", "keys": ["title"], "source": "fixture"},
              "self:goal": {"kind": "scalar", "keys": ["x"], "source": "usage"}}
    moved = _sweep.rekey_op_fixtures(shapes, {"self:notebook": '[self:notebook]{op: "list"}',
                                              "self:goal": '[self:goal]{op: "list"}'}, nodes)
    assert moved == 1 and "self:notebook" not in shapes and shapes["self:notebook#list"]["keys"] == ["title"]
    assert "self:goal" in shapes                     # 실사용 합집합은 fixture 의 관측이 아니다


def test_action_health_records_op(tmp_path, monkeypatch):
    import pulse_db
    db = tmp_path / "pulse.db"
    monkeypatch.setattr(pulse_db, "_get_pulse_db", lambda: sqlite3.connect(str(db)))
    monkeypatch.setattr(pulse_db, "_AH_COLS_ENSURED", False)
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE action_health (node TEXT, action TEXT, success INTEGER, response_ms INTEGER, "
                 "source TEXT, timestamp TEXT)")
    conn.commit()
    conn.close()
    pulse_db.record_action_health("self", "notebook", True, 5, source="self_check", shape="items",
                                  keys=["title", "name"], op="list")
    row = sqlite3.connect(str(db)).execute("SELECT keys, shape, op FROM action_health").fetchone()
    assert json.loads(row[0]) == ["title", "name"] and row[1:] == ("items", "list")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__] + sys.argv[1:]))


def test_brief_line_carries_the_result_shape(shapes):
    """실행자가 받는 것은 간략판이다 — 결과 모양이 전체판에만 있으면 아무에게도 닿지 않는다."""
    fetch = {"description": "웹 수집", "callable_contract": _contract({"items": "List<Record>", "url": "Text"})}
    assert ibl_access.render_action_brief("sense", "fetch", fetch).startswith("[sense:fetch] 웹 수집 ⟨열: type·text·url")
    bare = {"description": "쓰기", "callable_contract": _contract("Record")}
    assert ibl_access.render_action_brief("self", "bare", bare) == "[self:bare] 쓰기 ⟨키: path·size⟩"
    assert ibl_access.render_action_brief("self", "none", {"description": "관측 없음"}) == "[self:none] 관측 없음"


def test_brief_line_of_data_shaped_word_names_declared_fields_not_another_ops_columns(shapes):
    runner = {"description": "파일 읽기", "columns_from": "data",
              "ops": {"default": "list", "values": {"list": "목록", "status": "상태"}},
              "callable_contract": _contract({"text": "Text", "blocks": "List<Record>", "data": "Unknown"})}
    assert ibl_access.render_action_brief("self", "runner", runner) == (
        "[self:runner] 파일 읽기 ⟨키: text·blocks·data⟩ 추가 op list,status")
    undeclared = {**runner, "callable_contract": _contract("Unknown")}
    assert ibl_access.render_action_brief("self", "runner", undeclared) == "[self:runner] 파일 읽기 추가 op list,status"


def test_op_contract_keys_do_not_leak_across_modes(shapes):
    ops = {"values": {"lookup": "조회", "save": "저장"}}
    variants = [{"when": {"op": "lookup"}, "result": {"items": "List<Record>", "count": "Number"}}]
    config = {"description": "관리", "ops": ops, "callable_contract": dict(_contract("Record"), variants=variants)}
    brief = ibl_access.render_action_brief("self", "receipt", config)
    assert "op=lookup → items·count" in brief and "task_ref" not in brief
    head, lookup, save = ibl_access.render_action_line("self", "receipt", config).splitlines()
    assert "task_ref" not in head and "items·count" in lookup and "items" not in save
    variants.append({"when": {"op": "save"}, "result": {"id": "Text"}})
    assert ibl_access.render_action_brief("self", "receipt", config) == "[self:receipt] 관리 추가 op lookup,save"
    ops["default"] = "save"
    assert "task_ref" in ibl_access.render_action_brief("self", "receipt", config)


def test_workflow_brief_teaches_the_search_contract():
    from ibl_registry import load_nodes_installed
    workflow = load_nodes_installed()["nodes"]["self"]["actions"]["workflow"]
    brief = ibl_access.render_action_brief("self", "workflow", workflow)
    assert 'query' in brief and '주인 직접 대화' in brief
    assert "op=search → items·count" in brief and 'value_wire' not in brief


def test_compact_environment_explains_only_the_notation_it_uses():
    assert "⟨열" in ibl_access.COMPACT_LEGEND and "⟨키" in ibl_access.COMPACT_LEGEND
    assert "⟨인자" not in ibl_access.COMPACT_LEGEND and "⟨동반" not in ibl_access.COMPACT_LEGEND
    assert "⟨키" in ibl_access.CATALOG_LEGEND
