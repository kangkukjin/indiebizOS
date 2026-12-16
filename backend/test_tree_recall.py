"""트리 기억 공통 회상(tree_recall) — 가지 먼저·안/밖·색인 재사용·심층기억 어댑터·주입 회귀 (2026-09-17).

실 인코더를 올리지 않는다: 토큰 해시로 만든 결정적 가짜 벡터로 기계 계약만 본다. 실 기억 DB 무접촉.
"""
import os
import re
import sqlite3
import sys
import zlib

import numpy as np
import pytest

sys.path.insert(0, __file__.rsplit('/', 1)[0])
import boot_paths  # noqa: F401

MEM_PKG = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                                        "data", "packages", "installed", "tools", "memory"))
if MEM_PKG not in sys.path:
    sys.path.insert(0, MEM_PKG)


def _fake_encode(texts):
    out = np.zeros((len(texts), 768), dtype="float32")
    for k, t in enumerate(texts):
        for tok in re.findall(r"[0-9A-Za-z가-힣]{2,}", t):
            out[k, zlib.crc32(tok.encode()) % 768] += 1.0
        n = np.linalg.norm(out[k]) or 1.0
        out[k] /= n
    return out


@pytest.fixture
def TR(tmp_path, monkeypatch):
    import tree_recall as T
    monkeypatch.setenv("INDIEBIZ_RECALL_INDEX_DIR", str(tmp_path / "ridx"))
    monkeypatch.setattr(T, "_model_state", "ready")
    calls = []
    monkeypatch.setattr(T, "_encode", lambda texts: (calls.append(len(texts)), _fake_encode(texts))[1])
    T._cache.clear()
    T.calls = calls
    return T


class _Store:
    def __init__(self, T, items, branches, key="t"):
        self.key, self._i, self._b, self._T = key, items, branches, T

    def items(self): return self._i
    def branches(self): return self._b
    def lexical(self, q, items): return self._T.lexical_rank(q, items)


def _world(T):
    I, B = T.Item, T.Branch
    items = [I("a1", ("여행", "속초"), "속초 호텔 예약 체스터톤스"), I("a2", ("여행", "속초"), "속초 점심 생선구이"),
             I("a3", ("여행", "속초"), "속초 출발 시각 아홉시"), I("b1", ("가족",), "어머니 수원 거주"),
             I("c1", ("취향", "음식"), "호텔 조식 대신 시장 음식 선호")]
    branches = [B(("여행",), "여행 계획"), B(("여행", "속초"), "속초 여행 숙소 호텔 일정"),
                B(("가족",), "가족 구성"), B(("취향", "음식"), "음식 취향")]
    return items, branches


def test_branch_first_inside_and_outside(TR):
    items, branches = _world(TR)
    # 가지·안/밖 배치 계약만 보는 가짜 인코더. 실제 모델의 관련성 하한은 별도 검사한다.
    r = TR.recall(_Store(TR, items, branches), "속초 호텔 방에서 요리할 수 있나", n_branches=1, min_sim=0)
    assert r["status"] == "ok" and r["branches"][0] == ("여행", "속초")
    assert len(r["items"]) == 2 and all(it.path == ("여행", "속초") for it in r["items"])
    assert len(r["outside"]) == 1 and r["outside"][0].path != ("여행", "속초")
    assert r["items"][0].id == "a1"


def test_see_also_widens_the_inside(TR):
    items, _ = _world(TR)
    B = TR.Branch
    branches = [B(("여행", "속초"), "속초 여행 숙소 호텔 일정", see_also=(("취향", "음식"),)), B(("가족",), "가족 구성"),
                B(("취향", "음식"), "음식 취향")]
    r = TR.recall(_Store(TR, items, branches), "속초 호텔 조식", n_branches=1, k_in=3, min_sim=0)
    assert ("취향", "음식") in r["branches"] and "c1" in [it.id for it in r["items"]]


def test_branch_filter_skips_routing(TR):
    items, branches = _world(TR)
    r = TR.recall(_Store(TR, items, branches), "호텔", branch_filter=[("가족",)], k_in=1, min_sim=0)
    assert r["branches"] == [("가족",)] and [it.id for it in r["items"]] == ["b1"]


def test_without_encoder_only_lexical_and_no_branch_claim(TR, monkeypatch):
    monkeypatch.setattr(TR, "_model_state", "failed")
    items, branches = _world(TR)
    r = TR.recall(_Store(TR, items, branches), "생선구이")
    assert r["status"] == "lexical_only" and r["branches"] == [] and r["items"][0].id == "a2"
    assert TR.recall(_Store(TR, items, branches), "전혀없는말")["items"] == []


def test_index_reencodes_only_changed_text(TR):
    items, branches = _world(TR)
    s = _Store(TR, items, branches)
    TR.recall(s, "속초")
    first = sum(TR.calls)
    TR._cache.clear()                                         # 재기동 가정 — 디스크 색인에서 되살린다
    TR.calls.clear()
    TR.recall(s, "속초")
    assert sum(TR.calls) == 1, "질문 1건만 임베딩해야 한다"
    items[0] = TR.Item("a1", ("여행", "속초"), "속초 호텔 예약이 바뀌었다")
    TR._cache.clear(); TR.calls.clear()
    TR.recall(_Store(TR, items, branches), "속초")
    assert sum(TR.calls) == 2 and first > 2


def test_large_delta_goes_background_not_inline(TR, monkeypatch):
    I = TR.Item
    items = [I(str(k), ("가",), f"기억 {k}번") for k in range(TR.INLINE_SYNC_MAX + 5)]
    started = []
    monkeypatch.setattr(TR, "_sync_background", lambda store: started.append(store.key))
    r = TR.recall(_Store(TR, items, [TR.Branch(("가",), "가")], key="big"), "기억")
    assert r["status"] == "lexical_only" and started == ["big"]


def _mk_memory_db(path):
    conn = sqlite3.connect(path)
    conn.executescript("""CREATE TABLE memories (id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT DEFAULT '',
        keywords TEXT DEFAULT '', content TEXT NOT NULL, created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        used_at DATETIME DEFAULT NULL, source_ref TEXT DEFAULT NULL, node TEXT DEFAULT '');""")
    rows = [("의사결정", "호텔,속초", "속초 숙소 예약 완료 체스터톤스 호텔 " + "가" * 400, "2026-09-10T10:00:00", "여행 계획/속초"),
            ("사용자정보", "가족", "어머니는 수원에 거주", "2026-09-01T10:00:00", "가족"),
            ("작업기록", "점심", "속초 점심 후보 생선구이", "2026-09-12T10:00:00", "여행 계획/속초")]
    conn.executemany("INSERT INTO memories (category, keywords, content, created_at, node) VALUES (?,?,?,?,?)", rows)
    conn.commit(); conn.close()


def test_deep_store_truncates_label_and_cuts_by_time(TR, tmp_path):
    from recall_store import DeepMemoryStore, ITEM_CHARS
    db = str(tmp_path / "memory_x.db"); _mk_memory_db(db)
    s = DeepMemoryStore(db)
    long_one = next(it for it in s.items() if it.id == "1")
    assert long_one.path == ("여행 계획", "속초") and "‹#1›" in long_one.label and "…" in long_one.label
    assert len(long_one.label) < ITEM_CHARS + 40
    assert {b.path for b in s.branches()} >= {("여행 계획", "속초"), ("가족",)}
    assert [it.id for it in DeepMemoryStore(db, before="2026-09-05T00:00:00").items()] == ["2"]


def test_branch_entry_reads_cues_and_see_also(tmp_path):
    import memory_tree as MT
    p = tmp_path / "memory.md"
    p.write_text('<!-- memory-node agent="x" node="여행 계획/속초" -->\n# 기억\n> 속초 여행의 숙소·일정\n'
                 '찾는 말: 우리가 가는 호텔, 이번 여행\n함께 볼 가지: 취향/음식, 가족\n\n## 기억\n- [기타] x ‹#1›\n', encoding="utf-8")
    e = MT.entry_of(str(p))
    assert e == {"gist": "속초 여행의 숙소·일정", "cues": "우리가 가는 호텔, 이번 여행", "see_also": ["취향/음식", "가족"]}


def test_map_falls_back_to_top_level_when_long(tmp_path, monkeypatch):
    import memory_tree as MT
    rows = [{"node": "", "count": 0, "gist": ""}] + [
        {"node": n, "count": c, "gist": g} for n, c, g in
        [("여행", 1, "여행 요약"), ("여행/속초", 8, "속초 요약"), ("여행/서울", 3, ""), ("가족", 4, "가족 요약")]]
    monkeypatch.setattr(MT, "map_lines", lambda db: rows)
    assert "여행/속초 (8)" in MT.map_text("x")
    short = MT.map_text("x", max_chars=10)
    assert short.split("\n") == ["- 여행 (12 · 하위 2가지) — 여행 요약", "- 가족 (4) — 가족 요약"]


def test_injection_block_and_no_block_without_related(TR, tmp_path, monkeypatch):
    import associative_recall as AR
    db = str(tmp_path / "memory_x.db"); _mk_memory_db(db)
    scent = lambda q: AR._recalled_memory(AR.RecallRequest(None, q, [], "pipeline"), None).text
    monkeypatch.setattr(AR, "deep_memory_db", lambda runner: db)
    xml = scent("속초 호텔")
    assert xml.startswith("<recalled_memory ") and "고른 가지:" in xml and "‹#1›" in xml and xml.count("\n- [") <= 3
    monkeypatch.setattr(AR, "deep_memory_db", lambda runner: "")
    assert scent("속초") == ""


def test_auto_recall_does_not_fill_inside_or_outside_slots_with_weak_hits(TR, monkeypatch):
    items = [TR.Item("good", ("여행",), "여행 숙소"),
             TR.Item("weak", ("여행",), "여행 부동산"),
             TR.Item("outside", ("금융",), "여행 금융")]
    store = _Store(TR, items, [TR.Branch(("여행",), "여행")])
    # 같은 글자·같은 가지가 있어도 항목 자체의 의미 유사도 하한을 우회하지 않는다.
    monkeypatch.setattr(TR, "_encode", lambda texts: np.array([[1., 0.]] * len(texts)))
    monkeypatch.setattr(TR, "_build", lambda *a, **kw: {
        "item_vecs": np.array([[.8, .6], [.3, .954], [.1, .995]]),
        "branch_vecs": np.array([[1., 0.]])})
    r = TR.recall(store, "여행", k_in=2, k_out=1)
    assert [it.id for it in r["items"]] == ["good"]
    assert r["outside"] == []
    assert TR.recall(store, "여행", min_sim=.9)["status"] == "no_match"


def test_auto_recall_without_encoder_rejects_incidental_word(TR, monkeypatch):
    monkeypatch.setattr(TR, "_model_state", "failed")
    items = [TR.Item("noise", ("제작",), "나레이션 음량 정렬"),
             TR.Item("match", ("장치",), "본체 음량 제어")]
    r = TR.recall(_Store(TR, items, []), "본체 음량 낮춰")
    assert [it.id for it in r["items"]] == ["match"]


@pytest.mark.parametrize("exists", [False, True])
def test_deep_store_first_read_does_not_depend_on_map_initialization(tmp_path, exists):
    from recall_store import DeepMemoryStore
    path = tmp_path / "memory_new.db"
    if exists:
        sqlite3.connect(path).close()
    assert DeepMemoryStore(str(path)).items() == []
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO memories(content) VALUES ('기억을 보존한다')")
    assert DeepMemoryStore(str(path)).items()[0].text == "기억을 보존한다"


def test_deep_store_migrates_legacy_columns_without_losing_memories(tmp_path):
    from recall_store import DeepMemoryStore
    path = tmp_path / "memory_old.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE memories(id INTEGER PRIMARY KEY, category TEXT, keywords TEXT, content TEXT)")
        conn.execute("INSERT INTO memories VALUES (1, '기타', '', '기존 기억')")
    assert DeepMemoryStore(str(path)).items()[0].text == "기존 기억"


def test_deep_store_does_not_hide_invalid_schema(tmp_path):
    from recall_store import DeepMemoryStore
    path = tmp_path / "memory_invalid.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE memories(id INTEGER PRIMARY KEY)")
    with pytest.raises(sqlite3.OperationalError):
        DeepMemoryStore(str(path)).items()


def test_deep_store_initializes_metadata_only_db_without_replacing_metadata(tmp_path):
    from recall_store import DeepMemoryStore
    path = tmp_path / "memory_metadata.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE _meta(key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("INSERT INTO _meta VALUES ('existing', 'keep')")
    assert DeepMemoryStore(str(path)).items() == []
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT * FROM _meta").fetchall() == [('existing', 'keep')]


def test_search_floor_drops_unrelated_semantic_hits_but_keeps_lexical(TR):
    items, branches = _world(TR)
    s = _Store(TR, items, branches)
    assert TR.search(s, "전혀상관없는질문", min_sim=0.5)["ids"] == []        # 빈 목록이 정직한 답
    r = TR.search(s, "생선구이", min_sim=0.99)                               # 의미 채널은 다 떨어져도 글자로 잡힌 것은 남는다
    assert r["status"] == "ok" and r["ids"] == ["a2"]
    assert TR.search(s, "호텔", branch_filter=[("가족",)])["ids"] in (["b1"], [])


class _FakeModel:
    calls = 0

    def encode(self, texts, **kw):
        _FakeModel.calls += 1
        single = isinstance(texts, str)
        out = _fake_encode([texts] if single else list(texts))
        return out[0] if single else out


def test_memory_vectors_carry_encoder_stamp_and_rebuild_when_it_differs(tmp_path, monkeypatch):
    """기억의 벡터는 만든 인코더의 표식을 갖는다 — 어긋나면 쓰이기 전에 통째로 다시 만든다(2026-09-17).
    해마 재학습 때 심층기억 재색인이 빠져 옛 공간의 벡터가 남아 있던 결함(코사인 중앙 0.71)의 구조적 봉인."""
    pytest.importorskip("sqlite_vec")
    import memory_db as db
    path = str(tmp_path / "memory_x.db"); _mk_memory_db(path)
    monkeypatch.setattr(db, "_get_model", lambda: _FakeModel())
    monkeypatch.setattr(db, "_vec_stamp_value", lambda: "enc-A#1")
    assert db.get_meta(path, db.VEC_STAMP) is None
    assert db._ensure_vec_current(path) and db.get_meta(path, db.VEC_STAMP) == "enc-A#1"
    assert len(db._load_vectors(path)) == 3
    before = _FakeModel.calls
    assert db._ensure_vec_current(path) and _FakeModel.calls == before          # 표식이 맞으면 다시 만들지 않는다
    monkeypatch.setattr(db, "_vec_stamp_value", lambda: "enc-B#1")              # 인코더가 바뀌었다
    assert db._ensure_vec_current(path) and _FakeModel.calls > before
    assert db.get_meta(path, db.VEC_STAMP) == "enc-B#1" and len(db._load_vectors(path)) == 3


def test_memory_encoder_is_the_shared_base_encoder():
    import inspect
    import memory_db as db
    assert "tree_recall" in inspect.getsource(db._get_model)


if __name__ == '__main__':
    import sys, pytest
    sys.exit(pytest.main([__file__] + sys.argv[1:]))


def test_pending_episode_delta_searches_retained_vectors_under_current_ids(TR, monkeypatch):
    T = TR
    store = _Store(T, [T.Item("old", (), "벽화 복원"), T.Item("removed", (), "포장")], [])
    T.build_now(store)
    # 편입·삭제로 행 위치가 변해도 보존된 텍스트에 대응하는 벡터만 쓴다.
    store._i = [T.Item("new", (), "예산 보고"), T.Item("old", (), "벽화 복원")]
    monkeypatch.setattr(T, "_sync_background", lambda _: None)
    monkeypatch.setattr(store, "lexical", lambda *args: [])
    T._syncing.add(store.key)                       # 배경 동기화가 도는 중 — 즉석으로 겹쳐 맞추지 않는다
    try:
        result = T.search(store, "벽화 복원", wait=False, background_index=True, min_sim=0.9)
    finally:
        T._syncing.discard(store.key)
    assert result["status"] == "indexing" and result["semantic_searched"]
    assert result["ids"] == ["old"]
    # 유사도는 벡터가 남아 있는 현재 항목에만, 하한과 무관하게 실린다.
    assert set(result["similarities"]) == {"old"} and result["similarities"]["old"] >= 0.9


def test_small_delta_is_indexed_in_place_so_the_latest_item_is_searchable(TR, monkeypatch):
    # 2026-12-16: 색인이 검색 뒤 배경에서만 맞춰져 턴마다 한 박자 늦었다 — 방금 끝난 항목일수록 벡터가 없었다.
    T = TR
    store = _Store(T, [T.Item("old", (), "벽화 복원")], [])
    T.build_now(store)
    started = []
    monkeypatch.setattr(T, "_sync_background", lambda s: started.append(s.key))
    monkeypatch.setattr(store, "lexical", lambda *args: [])
    store._i = [T.Item("old", (), "벽화 복원"), T.Item("new", (), "예산 보고 마감")]
    T.calls.clear()
    result = T.search(store, "예산 보고", wait=False, background_index=True, min_sim=0.5)
    assert result["status"] == "ok" and result["ids"][0] == "new" and not started
    assert set(result["similarities"]) == {"old", "new"}
    assert T.calls == [1, 1]                          # 새 항목 하나 + 질의 하나만 임베딩


def test_empty_cache_restores_from_disk_and_large_delta_still_uses_old_vectors(TR, monkeypatch):
    T = TR
    old = [T.Item(f"o{k}", (), f"오래된 기록 {k} 벽화") for k in range(5)]
    store = _Store(T, list(old), [])
    T.build_now(store)
    started = []
    monkeypatch.setattr(T, "_sync_background", lambda s: started.append(s.key))
    monkeypatch.setattr(store, "lexical", lambda *args: [])
    T._cache.clear(); T.calls.clear()                 # 재기동 — 메모리 캐시는 비고 디스크 색인은 남았다
    restored = T.search(store, "벽화", wait=False, background_index=True, min_sim=0.1)
    assert restored["status"] == "ok" and T.calls == [1] and not started
    # 변경분이 즉석 상한을 넘으면 배경으로 넘기되, 디스크에 남은 옛 벡터로는 지금 찾는다.
    store._i = old + [T.Item(f"n{k}", (), f"새 기록 {k}") for k in range(T.INLINE_SYNC_MAX + 1)]
    T._cache.clear(); T.calls.clear()
    partial = T.search(store, "벽화", wait=False, background_index=True, min_sim=0.1)
    assert partial["status"] == "indexing" and started == [store.key]
    assert set(partial["similarities"]) == {o.id for o in old} and T.calls == [1]


def test_search_never_loads_the_encoder_on_the_question_path(TR, monkeypatch):
    T = TR
    store = _Store(T, [T.Item("a", (), "벽화 복원")], [])
    monkeypatch.setattr(T, "_model_state", "loading")
    monkeypatch.setattr(T, "_sync_background", lambda s: None)
    T.calls.clear()
    assert T.search(store, "벽화", wait=False, background_index=True)["status"] == "indexing" and not T.calls


def test_waiting_for_ready_model_never_starts_idle_encoder(monkeypatch):
    import tree_recall as tree
    model = object()
    calls = []

    def finish(block):
        calls.append(block)
        tree._model_state = "ready"

    monkeypatch.setattr(tree, "ensure_model", finish)
    monkeypatch.setattr(tree, "_model", model)
    monkeypatch.setattr(tree, "_model_state", "idle")
    assert tree.ready_model(wait_loading=True) is None and not calls
    tree._model_state = "loading"
    assert tree.ready_model() is None and not calls
    assert tree.ready_model(wait_loading=True) is model and calls == [True]
