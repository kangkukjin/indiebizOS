"""12-23 — 읽기와 모델 호출의 조합을 쓰기로 세지 않기, 상한에 찬 웹 검색이 '일부 선택'이라고 말하기.

결함 1: self:ask(읽기+모델)가 자원 미상 쓰기로 기록돼 앞선 검색의 영수증이 모두 재사용에서 빠졌다.
결함 2: 웹 검색은 상한에 차도 표식이 없어 명사의 "없음"·차집합이 일부만 보고 답했다.
"""
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import boot_paths  # noqa: F401,E402
from ibl_run_journal import Journal, reusable_receipts
from ibl_v2_adapters import Adapted, Adapter, decode_envelope, load_registry
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime

_WEB = Path(__file__).resolve().parent.parent / "data/packages/installed/tools/web"
ENVELOPE = {"protocol": "legacy-envelope", "value_path": "", "partial_value_path": ""}


def load(name):
    spec = importlib.util.spec_from_file_location("selection_guard_" + name, _WEB / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ── 읽기 + 모델 ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("effects,reused", [
    (["read_external", "model"], True), (["read_external", "write_external"], False),
    (["model", "write_external"], False), (["unknown"], False)])
def test_only_a_real_write_voids_the_earlier_read(tmp_path, effects, reused):
    seen = []

    def read(rt, args, **_):
        seen.append("read")
        return "자료"

    def second(rt, args, **_):
        seen.append(args["q"])
        return "답"

    registry = {
        "test:read": Adapter({"version": 1, "params": {}, "result": "Text", "effects": ["read_external"]}, read),
        "test:ask": Adapter({"version": 1, "params": {"q": "Text"}, "result": "Text", "effects": effects}, second)}

    def run(question, reuse=None):
        plan = compile_program(f'$a=[test:read]{{}}\nreturn [test:ask]{{q:"{question}"}}', registry, definitions={})
        assert not plan.issues, plan.issues
        extra = {"reusable": reusable_receipts(tmp_path, reuse), "reuse_run": reuse} if reuse else {}
        with Journal(tmp_path, question) as journal:
            return Runtime(plan, journal=journal, **extra).run()

    first = run("처음")
    assert first["success"], first
    second_run = run("고친 질문", first["resume"]["run_id"])
    assert second_run["success"], second_run
    assert seen == (["read", "처음", "고친 질문"] if reused else ["read", "처음", "read", "고친 질문"])
    assert first["continuation"]["state_change_possible"] is (not reused)


def test_the_real_ask_word_is_a_read_with_a_model():
    assert set(load_registry()["self:ask"].contract["effects"]) == {"read_external", "model"}


# ── 검색의 표식 ──────────────────────────────────────────────────────────────
def test_a_full_search_is_a_selection_not_a_failure():
    io = load("web_search_io")
    assert io.selection(5, 4) == {} and io.selection(5, 0, cut=True) == {}
    marked = {"success": True, "items": [{"url": str(i)} for i in range(5)], **io.selection(5, 5)}
    value, evidence = decode_envelope(marked, ENVELOPE)      # 기본 개수여도 거절되지 않는다
    assert len(value["items"]) == 5 and evidence["bounded"][0]["scope"] == "selection"
    merged = io.batch_selection([io.selection(5, 5), {}, io.selection(5, 5)])["truncations"]
    assert merged == [{**marked["truncations"][0], "retained": 10, "queries": 2}]
    assert io.batch_selection([{}, {"truncations": None}]) == {}


@pytest.mark.parametrize("asked,found,marked", [(3, 3, True), (3, 2, False), (30, 7, True)])
def test_ddg_marks_a_full_page(monkeypatch, asked, found, marked):
    ddg = load("tool_ddgs_search")
    monkeypatch.setattr(ddg, "DDGS", None)
    monkeypatch.setattr(ddg, "_html_results", lambda q, n, c: [
        {"title": "t", "href": f"https://e.test/{i}", "body": ""} for i in range(found)])
    assert ("truncations" in json.loads(ddg.search_web("x", asked))) is marked


def test_naver_and_its_batch_mark_only_full_answers(monkeypatch):
    web = load("handler")
    io = web.load_module("web_search_io")

    def inner(args, context):
        rows = [{"title": "t", "url": str(i)} for i in range(args["limit"] if args["query"] == "많다" else 1)]
        return json.dumps({"success": True, "items": rows, **io.selection(args["limit"], len(rows))})
    monkeypatch.setattr(web, "execute", inner)
    out = web._batch_search({"queries": ["많다", "적다"], "limit": 4}, "naver_search", "naver", ".")
    assert out["truncations"][0]["queries"] == 1 and out["truncations"][0]["retained"] == 4
    assert "truncations" not in web._batch_search({"queries": ["적다"], "limit": 4}, "naver_search", "naver", ".")


@pytest.mark.parametrize("entries,count,marked", [(12, 5, True), (5, 5, False), (100, 100, True), (0, 5, False)])
def test_gnews_knows_what_it_left_in_the_feed(monkeypatch, entries, count, marked):
    web = load("handler")
    rows = [{"title": f"제목{i}", "link": f"https://e.test/{i}"} for i in range(entries)]

    class Feed(dict):
        pass
    feed = Feed(status=200, version="rss20")
    feed.entries = rows
    monkeypatch.setattr(web, "_read_feed", lambda url: feed)
    out = web.search_gnews("x", count=count)
    assert out["success"], out
    assert ("truncations" in out) is marked


def test_hn_single_and_batch(monkeypatch):
    web = load("handler")
    monkeypatch.setattr(web, "_hn_items", lambda q, n, **_: [{"title": q, "url": str(i)} for i in range(min(n, 3))])
    call = lambda **args: json.loads(web.execute({"source": "hn", **args}, SimpleNamespace(tool_name="search", project_path=".")))
    assert call(query="a", limit=3)["truncations"][0]["limit"] == 3
    assert "truncations" not in call(query="a", limit=4)
    assert call(queries=["a", "b"], limit=2)["truncations"][0]["queries"] == 2


# ── 표식이 닿는 곳 ────────────────────────────────────────────────────────────
def noun_world(found, limit):
    io, spec = load("web_search_io"), load_registry()["sense:search"]
    from dataclasses import replace

    def search(runtime, args, **_):
        rows = [{"title": f"글{i}", "url": f"https://e.test/{i}", "summary": ""}
                for i in range(found if args["query"] == "넓게" else 1)]
        value, evidence = decode_envelope({"success": True, "items": rows, **io.selection(limit, len(rows))}, ENVELOPE)
        return Adapted(value, evidence)
    code = ('$본=[sense:search]{query:"넓게"}.웹문서\n$뺄=[sense:search]{query:"좁게"}.웹문서\n'
            'return difference($본,$뺄)')
    plan = compile_program(code, {"sense:search": replace(spec, run=search)}, definitions={})
    assert not plan.issues, plan.issues
    return Runtime(plan).run()


def test_a_difference_from_a_full_search_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("INDIEBIZ_RUNTIME_STATE_DIR", str(tmp_path))
    refused = noun_world(3, 1)              # 뺄 쪽이 상한 1건에 찼다
    assert not refused["success"] and refused["diagnostic"]["code"] == "INCOMPLETE_NONE"
    assert noun_world(3, 5)["success"]      # 양쪽 다 상한 아래면 답한다
