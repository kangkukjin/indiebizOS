"""단서 검색 계약. 실제 모델과 운영 원장을 읽지 않는다."""
import json
import threading
from unittest.mock import patch

import boot_paths  # noqa: F401
import numpy as np
import pytest

import clue_vectors
from clue_store import ClueStore, Origin
from clue_vectors import VectorSearch

OWNER = Origin("reader", "test")
QUERY = dict(op="search", query="배송 지연", mode="hybrid")


class Encoder:
    max_seq_length = 128
    tokenizer = type("Tokenizer", (), dict(
        encode=lambda self, text, **kw: list(text),
        decode=lambda self, tokens: "".join(tokens),
        num_special_tokens_to_add=lambda self, pair: 2))()

    def __init__(self):
        self.batches = []

    def encode(self, strings, **kwargs):
        self.batches.append(strings)
        return np.array([[1., 0.] if "배송" in s or "소포" in s else [0., 1.] for s in strings])


@pytest.fixture
def memory(tmp_path, monkeypatch):
    monkeypatch.setattr(clue_vectors, "WAIT_SECONDS", 3)
    encoder = Encoder()
    return ClueStore(tmp_path / "g.db", VectorSearch(lambda: encoder)), encoder


def learn(store, identity, text="소포가 아직 오지 않음"):
    return store.learn(identity, dict(title=identity, text=text, source="src"),
                       origin=OWNER, verified={"src"})


def test_only_changed_events_reencoded_and_no_cross_root_hits(memory, tmp_path):
    graph, model = memory
    row = learn(graph, "a")
    assert graph.call(QUERY)["items"][0]["match"]["event_key"] == row["event_key"]
    assert graph.call(QUERY)["items"][0]["match"]["channels"] == ["semantic"]
    assert len(model.batches) == 3
    learn(graph, "b", "바람")
    graph.call(QUERY)
    assert model.batches[-2] == ["b 바람"]
    other = ClueStore(tmp_path / "other.db", graph.semantic)
    learn(other, "other", "바람")
    assert not other.call(QUERY)["items"]
    graph.call(dict(op="append", key="fix", id=row["id"], expected_revision=row["revision"],
                    entry=dict(kind="revise", target_key=row["event_key"], reason="정정",
                               evidence="src", withdraw=True)), verified={"src"}, origin=OWNER)
    assert not graph.call(QUERY)["items"]


def test_private_vectors_and_parents(memory):
    graph, encoder = memory
    learn(graph, "a", "바람")
    before = graph.call(QUERY, reader="other")
    ref = graph.learn_reading([dict(title="비공개", source="src", basis="reported",
                                    text="소포", scope="private")], [],
                              origin=OWNER, verified={"src"}, private=True)[0]
    assert before == graph.call(QUERY, reader="other")
    assert not any("비공개" in s for batch in encoder.batches for s in batch)
    assert graph.call(QUERY, reader=OWNER.creator)["items"][0]["id"] == ref["id"]
    assert before == graph.call(QUERY, reader="other")
    public = dict(title="연결", basis="synthesis", text="새 판단", scope="공개", reason="비교",
                  premises=[{k: ref[k] for k in ("id", "event_key", "revision")}])
    assert graph.call(dict(op="capture", key="bad", entry=public),
                      origin=OWNER, verified=set())["status"] == "unavailable"


def test_scoring_never_holds_db_and_rechecks_after_write(memory):
    graph, model = memory
    old = learn(graph, "a")
    original = model.encode

    def edit(strings, **kwargs):
        if strings == [QUERY["query"]]:
            edited = graph.call(dict(op="append", key="remove", id=old["id"], expected_revision=old["revision"],
                                     entry=dict(kind="retire", reason="폐기")), origin=OWNER, verified=set())
            assert edited["saved"]
        return original(strings, **kwargs)

    model.encode = edit
    found = graph.call(QUERY)
    assert found["semantic_status"] == "indexing" and not found["items"]
    assert graph.call(dict(op="read", id=old["id"]))["state"] == "retired"


def test_deadline_failure_and_no_queue(memory, monkeypatch):
    graph, model = memory
    learn(graph, "배송 지연")
    entered, release = threading.Event(), threading.Event()

    def slow(*args, **kw):
        entered.set()
        release.wait(3)
        raise RuntimeError

    model.encode = slow
    monkeypatch.setattr(clue_vectors, "WAIT_SECONDS", .01)
    try:
        first = graph.call(QUERY)
        assert first["semantic_status"] == "indexing" and first["items"] and not first["complete"]
        assert entered.wait(1)
        assert graph.call(QUERY)["semantic_status"] == "budget"
    finally:
        release.set()
    assert graph.semantic._slot.acquire(timeout=2)
    graph.semantic._slot.release()
    monkeypatch.setattr(clue_vectors, "WAIT_SECONDS", 2)
    failed = graph.call(QUERY)
    assert failed["items"] and failed["warnings"] == ["semantic_failed"]
    graph.semantic = VectorSearch(lambda: None)
    assert graph.call(QUERY)["semantic_status"] == "unsupported"


def test_preserve_conditions_and_partial_for_oversized_context(memory):
    graph, model = memory
    parts = clue_vectors._parts(model, "판본", dict(scope="구판", outcome="fail", text="글" * 300))
    assert len(parts) > 1 and all(p.startswith("판본 구판 fail") and len(p) <= 126 for p in parts)
    graph.learn("x", dict(title="배송 지연", text="소포", scope="가" * 150, source="src"),
                origin=OWNER, verified={"src"})
    res = graph.call(QUERY)
    assert res["semantic_status"] == "budget" and not res["complete"] and res["items"]


def test_no_501_cliff_and_exact_title_survives_cap(memory):
    graph, _ = memory
    with graph.transaction(write=True) as db:
        for i in range(501):
            with patch("clue_store.uid", return_value=f"n{i:04}"):
                graph._learn(db, str(i), dict(title="공통어" if i == 500 else str(i),
                                              text="공통어 소포" if i == 500 else "공통어", source="src"),
                             OWNER, {"src"})
    res = graph.call(QUERY)
    assert res["semantic_status"] == "ok" and res["items"][0]["title"] == "공통어"
    exact = graph.call(dict(op="search", query="공통어"))
    assert exact["items"][0]["title"] == "공통어" and exact["truncated"]
    assert len(json.dumps(exact, ensure_ascii=False)) <= 6000


def test_automatic_exact_fast_path_and_enforced_cache_purge(memory):
    graph, model = memory
    row = learn(graph, "결과")
    assert graph.call(dict(op="search", query="결과"), automatic=True)["semantic_status"] == "off"
    assert not model.batches
    alt = graph.call(dict(op="search", query=QUERY["query"]), automatic=True)
    assert alt["items"][0]["match"]["channels"] == ["semantic"]
    assert graph.semantic._cache
    retired = graph.call(dict(op="append", id=row["id"], key="retire",
                              expected_revision=row["revision"], entry=dict(kind="retire", reason="폐기")),
                         origin=OWNER, verified=set())
    assert retired["saved"] and not graph.semantic._cache


def test_turn_prepares_multiple_batches_without_query_and_keeps_readers_separate(memory):
    graph, model = memory
    with graph.transaction(write=True) as db:
        for i in range(67):
            graph._learn(db, f"entry-{i}", dict(title=str(i), text="소포", source="src"), OWNER, {"src"})
    graph.learn_reading([dict(title="비공개", source="src", basis="reported",
                              text="소포", scope="private")], [],
                        origin=OWNER, verified={"src"}, private=True)
    worker = graph.semantic.prepare(graph, "other")
    worker.join(3)
    assert not worker.is_alive()
    assert [len(batch) for batch in model.batches] == [64, 3]
    assert not any("비공개" in text for batch in model.batches for text in batch)
    assert graph.call(QUERY, reader="other")["semantic_status"] == "ok"
    assert model.batches[2:] == [[QUERY["query"]]]
    graph.semantic.prepare(graph, "other").join(3)
    assert len(model.batches) == 3
    graph.semantic.prepare(graph, OWNER.creator).join(3)
    assert any("비공개" in text for batch in model.batches for text in batch)
    graph.semantic.prepare(graph, "other").join(3)
    assert not graph.semantic._preparing


def test_prepare_coalesces_and_timeout_preserves_lexical_fallback(memory, monkeypatch):
    graph, model = memory
    row = learn(graph, "배송 지연")
    entered, release = threading.Event(), threading.Event()
    original = model.encode

    def slow(strings, **kw):
        entered.set()
        assert release.wait(3)
        return original(strings, **kw)

    model.encode = slow
    monkeypatch.setattr(clue_vectors, "WAIT_SECONDS", .01)
    worker = graph.semantic.prepare(graph, "other")
    try:
        assert entered.wait(1)
        assert graph.semantic.prepare(graph, "other") is None
        reply = graph.call(QUERY, reader="other")
        assert reply["semantic_status"] == "indexing" and not reply["complete"]
        assert reply["items"][0]["id"] == row["id"]
        graph.call(dict(op="append", id=row["id"], key="retire", expected_revision=row["revision"],
                        entry=dict(kind="retire", reason="폐기")), origin=OWNER, verified=set())
    finally:
        release.set()
        worker.join(3)
    assert not graph.semantic._cache and not graph.semantic._preparing
    assert not graph.call(QUERY, reader="other")["items"]


def test_expired_query_finishes_more_than_one_batch_without_encoding_query(memory, monkeypatch):
    graph, model = memory
    monkeypatch.setattr(clue_vectors, "BATCH_EVENTS", 2)
    monkeypatch.setattr(clue_vectors, "BACKGROUND_EVENTS", 4)
    for i in range(5):
        learn(graph, str(i))
    original = model.encode
    release = threading.Event()

    def slow(strings, **kw):
        assert release.wait(3)
        return original(strings, **kw)

    model.encode = slow
    monkeypatch.setattr(clue_vectors, "WAIT_SECONDS", .01)
    try:
        assert graph.call(QUERY)["semantic_status"] == "indexing"
    finally:
        release.set()
    assert graph.semantic._slot.acquire(timeout=3)
    graph.semantic._slot.release()
    assert list(map(len, model.batches)) == [2, 2]
    monkeypatch.setattr(clue_vectors, "WAIT_SECONDS", 3)
    assert graph.call(QUERY)["semantic_status"] == "ok"
    assert list(map(len, model.batches)) == [2, 2, 1, 1]


def test_prepare_fills_the_whole_ledger_beyond_one_background_round(memory, monkeypatch):
    graph, model = memory
    monkeypatch.setattr(clue_vectors, "BATCH_EVENTS", 2)
    monkeypatch.setattr(clue_vectors, "BACKGROUND_EVENTS", 4)
    for i in range(11):
        learn(graph, str(i))
    worker = graph.semantic.prepare(graph, "")
    worker.join(3)
    assert not worker.is_alive() and not graph.semantic._preparing
    # 원장이 한 묶음(4건)보다 커도 준비가 끝까지 채워, 준비 뒤 첫 검색이 색인 없이 돌지 않는다.
    assert list(map(len, model.batches)) == [2, 2, 2, 2, 2, 1]
    assert graph.call(QUERY)["semantic_status"] == "ok"
    assert model.batches[6:] == [[QUERY["query"]]]
