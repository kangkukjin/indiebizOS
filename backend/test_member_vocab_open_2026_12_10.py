"""회원 낱말 개방(2026-12-10) — 시스템을 고치지 않는 조회·계산 낱말은 회원에게 열고,
주인 자료·주인 이름으로 하는 일·허브 디스크에 닿는 길은 닫혀 있다."""
import boot_paths  # noqa: F401
import importlib.util
import os
import sys
from pathlib import Path

import pytest
import principal as P
import member_profile as MP

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "data/packages/installed/tools"


def _module(package, name):
    spec = importlib.util.spec_from_file_location(f"_probe_{package.replace('-', '_')}_{name}", TOOLS / package / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(TOOLS / package))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(TOOLS / package))
    return module


def _cfg(node, action):
    from ibl_registry import load_nodes_installed
    return load_nodes_installed()["nodes"][node]["actions"][action]


@pytest.mark.parametrize("q", ["sense:stock", "sense:weather", "sense:legal", "sense:realty", "table:filter",
                               "table:groupby", "table:ai", "self:time", "self:ask", "sense:paper"])
def test_lookup_and_table_words_are_open_to_members(q):
    node, action = q.split(":")
    with P.narrow(P.member("A", 4, "devA")):
        assert MP.visible(node, action, _cfg(node, action)), q
        assert MP.gate(node, action, _cfg(node, action)) is None, q


@pytest.mark.parametrize("q", ["self:package", "self:install_lib", "self:patch", "self:limb", "self:memory", "self:struct",
                               "self:finance", "sense:http", "sense:feed", "sense:sqlite", "others:channel_send",
                               "others:channel_read", "limbs:screen", "limbs:guestpc", "table:document"])
def test_owner_side_words_stay_closed(q):
    node, action = q.split(":")
    with P.narrow(P.member("A", 4, "devA")):
        assert not MP.visible(node, action, _cfg(node, action)), q
        assert MP.gate(node, action, _cfg(node, action))["error_type"] == "permission", q


def test_paper_download_goes_to_the_members_place(monkeypatch):
    """검색은 허브에서 돌고, 내려받기는 회원의 자리(기기 또는 허브의 회원 폴더)가 있을 때 그리로 간다."""
    import member_bridge
    cfg = _cfg("sense", "paper")
    download = {"op": "download", "source": "arxiv", "arxiv_id": "1706.03762"}
    with P.narrow(P.member("A", 4, "devA")):
        assert MP.gate("sense", "paper", cfg, params={"op": "search", "query": "attention"}) is None
        assert MP.entry("sense", "paper", op="search")["lands_on"] == "hub"
        assert MP.entry("sense", "paper", op="download")["lands_on"] == "body"
        monkeypatch.setattr(member_bridge, "has_body", lambda device: False)
        assert MP.gate("sense", "paper", cfg, params=download)["error_type"] == "no_body"
        monkeypatch.setattr(member_bridge, "has_body", lambda device: True)
        assert MP.gate("sense", "paper", cfg, params=download) is None


def test_paper_download_hands_the_file_to_the_member(tmp_path, monkeypatch):
    paper = _module("study", "member_paper")
    written = {}

    class Handler:
        @staticmethod
        def _paper_download(args, context):
            folder = Path(context.resolve_path("papers"))
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "attention.pdf").write_bytes(b"%PDF-1.4 body")
            return {"success": True, "path": str(folder / "attention.pdf")}

    def exchange(command):
        written.update(command)
        return {"success": True, "saved": True, "path": command["path"]}
    monkeypatch.setattr(paper, "load_singleton", lambda *a, **k: Handler)
    out = paper.download({"op": "download", "arxiv_id": "1706.03762", "source": "arxiv"}, {}, exchange, tmp_path)
    assert out["success"] and out["path"] == "papers/attention.pdf" and out["files"][0]["on"] == "body"
    import base64
    assert written["op"] == "write" and base64.b64decode(written["content"]) == b"%PDF-1.4 body"
    assert not list(tmp_path.rglob("*.pdf"))                 # 허브의 턴 폴더에 남기지 않는다
    refused = paper.download({"arxiv_id": "x"}, {}, lambda c: {"success": False, "error_type": "quota", "error": "한도"}, tmp_path)
    assert refused == {"success": False, "error_type": "quota", "error": "한도"}


def test_paper_download_filename_stays_in_the_download_folder():
    study = _module("study", "handler")
    assert study._plain_filename("attention.pdf") == "attention.pdf"
    for bad in ("/tmp/x.pdf", "../x.pdf", "a/b.pdf", "..", ""):
        with pytest.raises(ValueError):
            study._plain_filename(bad)


def test_hub_results_are_scrubbed_for_members(monkeypatch):
    monkeypatch.setenv("SAMPLE_API_KEY", "sk-live-1234567890abcdef")
    base = str(MP._root())
    raw = {"error": "400 for url: https://x.test/v1?q=a&key=sk-live-1234567890abcdef",
           "data": {"file_path": base + "/outputs/investment/a.json", "rows": [1, 2.5, None, True]}}
    assert MP.scrub_hub_result("sense", "stock", {}, raw) is raw          # 주인 주체에는 무영향
    with P.narrow(P.member("A", 4, "devA")):
        out = MP.scrub_hub_result("sense", "stock", {}, raw)
        assert "sk-live" not in out["error"] and out["error"].endswith("key=***")
        assert out["data"]["file_path"] == "<hub>/outputs/investment/a.json"
        assert out["data"]["rows"] == [1, 2.5, None, True]
        # 회원 기기에서 온 값(body 착지)은 회원의 것이라 그대로 둔다
        own = {"text": "sk-live-1234567890abcdef"}
        assert MP.scrub_hub_result("self", "read", {"path": "a.txt"}, own) is own


def test_member_search_sources():
    web = _module("web", "member_web")
    assert web.owner_path("search", {"source": "naver", "query": "코스피"})
    assert web.owner_path("naver_search", {"query": "코스피"})
    assert not web.owner_path("search", {"query": "코스피"})                       # ddg 는 회원 전용 구현
    assert web.owner_path("search", {"source": "google", "query": "코스피"})       # 주인 결정으로 연 것(임시 탭의 검색 결과 쪽)
    assert not web.owner_path("search", {"source": "gnews", "query": "AI", "curate": True})   # 주인의 관점 노트
    assert not web.owner_path("crawl_website", {"url": "https://example.com"})
    assert "ddg·naver·google" in web.execute("search", {"source": "bing", "query": "코스피"})["error"]
    assert "curate" in web.execute("search", {"source": "gnews", "query": "AI", "curate": True})["error"]


def test_navigation_does_not_default_to_owner_location_for_members(tmp_path, monkeypatch):
    """회원 턴에서 출발지를 비우면 주인의 선언 위치를 채우지 않고 출발지를 묻는다."""
    import json
    import threading
    import member_runtime as MR
    from system_tools import _execute_ibl_unified
    from runtime_utils import get_base_path
    if not (Path(get_base_path()) / "data/body_location.json").is_file():
        pytest.skip("이 몸에 선언 위치가 없다")
    with P.narrow(P.member("A", 4, "devA"), "t"), MR.turn_scope(tmp_path, "devA", "t", threading.Event(), {}):
        out = _execute_ibl_unified({"edition": 2, "code": '[sense:navigate_route]{to: "강남역"}'}, str(tmp_path), agent_id="member:A")
    text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
    assert '"success": false' in text and "출발지" in text, text[:400]
