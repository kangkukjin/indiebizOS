"""과거 요청 검색의 두 진입점, 권한, 실제로 보이는 이력의 경계."""
import importlib.util
import json
import sqlite3
import unicodedata
from pathlib import Path
from xml.etree import ElementTree

import boot_paths  # noqa: F401
import pytest

import associative_recall
import conversation_sessions as sessions
import episode_recall
import principal


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    path = data / "world_pulse.db"
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE episode_log (id INTEGER PRIMARY KEY, started_at TEXT, agent TEXT,
                user_message TEXT, ended_at TEXT, source TEXT, run_id TEXT);
            CREATE TABLE episode_summary (episode_id INTEGER, started_at TEXT, agent TEXT,
                user_message TEXT, source TEXT, run_id TEXT);
        """)
        for i in range(1, 126):
            request = "일상 요청" if i > 10 else f"도예 가마 기록 {i}"
            if i in (2, 3):
                request = "도예 가마 열전대 A-105"
            conn.execute("INSERT INTO episode_log VALUES (?, ?, ?, ?, ?, ?, NULL)",
                         (i, f"2026-01-01T00:{i:03}", "작업자<&", request,
                          None if i == 4 else "done", {5: "training", 6: "test"}.get(i)))
        conn.executemany("INSERT INTO episode_summary VALUES (?,'old','숙련자',?,NULL,NULL)",
                         [(1, "옛 레거시 요청"), (126, "도예 가마 유약 A-105"),
                          (127, "모호한 사건"), (127, "같은 번호의 다른 사건")])
    monkeypatch.setenv("INDIEBIZ_BASE_PATH", str(tmp_path))
    monkeypatch.setattr(episode_recall.tree_recall, "search",
                        lambda *a, **kw: {"status": "indexing", "ids": []})
    return tmp_path


def load_body():
    path = Path(__file__).parents[1] / "data/packages/installed/tools/system_essentials/body_ops.py"
    spec = importlib.util.spec_from_file_location("body_for_episode_search", path)
    body = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(body)
    return body


def test_search_retention_unicode_collisions_and_permissions(catalog):
    body = load_body()
    query = unicodedata.normalize("NFD", "도예가마")
    result = body.op_trajectory({"view": "search", "query": query, "limit": 100})
    assert result["coverage"] == "lexical" and result["status"] == "indexing"
    items = {i["episode_id"]: i for i in result["items"]}
    assert set(items) == {1, 2, 3, 7, 8, 9, 10, 126}
    assert items[2]["trace_args"]["episode_id"] == 2
    assert "trace_args" not in items[126] and items[126]["availability"] == "요청 요약만 남음"
    assert not body.op_trajectory({"view": "search", "query": "  "})["success"]
    assert not body.op_trajectory({"view": "search", "query": "x", "episode_id": 3})["success"]
    with principal.narrow(principal.ANONYMOUS):
        denied = body.op_trajectory({"view": "search", "query": query})
        assert "items" not in denied and "count" not in denied
        assert denied["status"] == "forbidden"


@pytest.mark.parametrize("route", ["THINK", "EXECUTE"])
def test_automatic_visible_excerpt_duplicates_refill_and_budget(catalog, monkeypatch, route):
    source = next(s for s in associative_recall.SOURCES if s.name == "episodes")
    monkeypatch.setattr(associative_recall, "SOURCES", (source,))
    monkeypatch.setattr(episode_recall, "current_trajectory_identity", lambda: {"episode_id": 10})
    with_history = [sessions.HistoryMessage({"role": "user", "content": "도예 가마 열전대 A-105"}, ["3"]),
                    sessions.HistoryMessage({"role": "user", "content": "앞뒤만 보임"}, ["9"])]
    r = associative_recall.begin(None, "도예 가마", history=with_history).route(route)
    block = r.blocks[0]
    assert len(block.ids) == 3 and "3" not in block.ids and "10" not in block.ids
    assert "9" in block.ids and len(block.text) <= 600
    assert ElementTree.fromstring(block.text).tag == "episodic_memory"
    auto = episode_recall.search(catalog, "A-105", history=[])["items"]
    assert {i["episode_id"] for i in auto} == {126, 3}
    manual = episode_recall.search(catalog, "A-105")["items"]
    assert {i["episode_id"] for i in manual} == {126, 2, 3}


def test_no_match_and_semantic_failures(catalog, monkeypatch):
    q = "해파리"
    def broken(*args, **kwargs):
        raise RuntimeError("encoder offline")
    monkeypatch.setattr(episode_recall.tree_recall, "search", broken)
    assert episode_recall.search(catalog, q)["status"] == "partial"
    monkeypatch.setattr(episode_recall.tree_recall, "search",
                        lambda *a, **kw: {"status": "ok", "ids": []})
    out = episode_recall.search(catalog, q)
    assert out["status"] == "empty" and not out["items"]


def test_saved_history_carries_only_linked_session_identity(tmp_path):
    from conversation_db import ConversationDB
    import execution_identity
    db = ConversationDB(str(tmp_path / "conversations.db"))
    user = db.get_or_create_agent("user", "human")
    agent = db.get_or_create_agent("assistant")
    store = sessions.SessionStore(db.db_path, "messages", sessions.pair_owner(user, agent))
    for label, eid in [("A", 11), ("B", 12)]:
        sid = store.create(label)["id"]
        binding = store.begin(sid)
        with sessions.scope(binding):
            sessions.bind_task(label)
            db.save_message(user, agent, "서로 같은 요청")
            execution_identity.record(db.db_path, "agent@session:" + sid, label, eid)
            history = db.get_history_for_ai(agent, user)
            assert history[-1].episode_ids == [str(eid)]
            assert set(json.loads(json.dumps(history[-1]))) == {"role", "content"}
        store.finish(binding)


def test_usage_only_counts_actual_opens_in_original_turn(catalog):
    with sqlite3.connect(catalog / "data/world_pulse.db") as conn:
        conn.execute("CREATE TABLE trajectory_event(episode_id INTEGER,kind TEXT,data TEXT)")
        conn.executemany("INSERT INTO trajectory_event VALUES (?,?,?)", [
            (42, "episode.opened", '{"episode_id":2,"view":"document"}'),
            (42, "episode.searched", '{"episode_ids":[3]}'),
            (43, "episode.opened", '{"episode_id":3,"view":"trace"}')])
    evidence = associative_recall._used_episodes(["2", "3"], {"episode_id": 42}, {})
    assert evidence == {"used": ["2"], "evidence": "opened", "views": {"2": ["document"]}}


def test_only_matching_run_supplies_a_missing_request(catalog):
    with sqlite3.connect(catalog / "data/world_pulse.db") as conn:
        conn.execute("UPDATE episode_log SET user_message=NULL,run_id='confirmed' WHERE id=1")
        conn.executemany("INSERT INTO episode_summary VALUES (1,'old','a',?,'usage',?)",
                         [("서로 다른 신원", "another"), ("같은 실행의 복원", "confirmed")])
    assert episode_recall.search(catalog, "복원")["items"][0]["episode_id"] == 1
    assert not episode_recall.search(catalog, "다른 신원")["items"]
