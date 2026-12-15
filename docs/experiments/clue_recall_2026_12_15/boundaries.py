"""합성 원장에서 판본, 관계, 검색 상한을 관찰한다. 기존 동작 고정 시험이 아니다."""
import boot_paths  # noqa: F401
import tempfile
from pathlib import Path
from unittest.mock import patch

from clue_store import ClueStore, Origin
from probe import FixtureRanks


def save(graph, key, entry, prior=None):
    request = dict(op="capture", key=key, entry=entry)
    if prior:
        request.update(op="append", id=prior["id"], expected_revision=prior["revision"])
    with patch("clue_store.uid", return_value=key):
        row = graph.call(request, origin=Origin("reader", "test"), verified={"source"})
    assert row["saved"], row
    return {k: row[k] for k in ("id", "revision", "event_key")}


def cases(graph):
    a = save(graph, "a", dict(title="변환기", text="구판만 너비가 깨짐", scope="구판", source="source"))
    b = save(graph, "b", dict(title="문서 검증", text="머리말 보존", source="source"))
    c = save(graph, "c", dict(title="출력 검사", text="판본별로 비교", scope="서식",
                               basis="synthesis", premises=[a, b], reason="구조 대조"))
    result = graph.call(dict(op="expand", id=c["id"], event_key="c"))
    print("parent,edge_id", [(r["id"], r["edges"][0]["edge_id"]) for r in result["items"]])
    print("paths", [r["edges"][0]["path"] for r in result["items"]])
    a = save(graph, "new", dict(kind="claim", text="신판은 정상", scope="신판", source="source"), a)
    hit = graph.call(dict(op="search", query="구판"))["items"][0]
    print("구판 검색 일치 사건", hit["match"]["text"], "낱장 요약", hit["summary"], [v["key"] for v in hit["claims"]])
    save(graph, "withdraw", dict(kind="revise", target_key="a", evidence="source",
                                reason="기록 오류", withdraw=True), a)
    print("withdraw", graph.call(dict(op="read", id="c"))["state"],
          len(graph.call(dict(op="expand", id="b"))["items"]))


def paging(graph):
    row = graph.learn("n", dict(title="버전", source="source", text="실험"),
                      origin=Origin("reader", "test"), verified={"source"})
    for i in range(4):
        save(graph, f"k{i}", dict(kind="claim", text="글" * 780, source="source"), row)
        row["revision"] = graph.call(dict(op="read", id=row["id"]))["revision"]
    q = dict(op="read", id=row["id"], event_key=row["event_key"])
    cursor = graph.call(q)["next"]
    print("cursor", len(cursor), graph.call(dict(q, cursor=cursor))["status"])


def limits(graph):
    def search():
        return graph.call(dict(op="search", query="공통어", mode="hybrid"))

    for i in range(1, 502):
        save(graph, f"u{i:03}", dict(title="공통어" if i == 101 else f"낱장{i}",
                                    text="공통어", source="source"))
        if i == 101:
            res = graph.call(dict(op="search", query="공통어"))
            print(i, "exact in top4", any(r["id"] == "u101" for r in res["items"]),
                  "omitted", res["omitted_terms"])
        if i in (499, 500, 501):
            res = search()
            print(i, res["semantic_status"], res["warnings"])


def scan():
    """RAM에 이미 올라온 단일 파티션. 실제 검색·색인 비용과 구별한다."""
    import numpy as np
    from time import perf_counter

    rng = np.random.default_rng(1215)
    for n in (500, 501, 10000, 100000):
        v = rng.standard_normal((n, 768), dtype=np.float32)
        v /= np.sqrt(np.einsum("ij,ij->i", v, v))[:, None]
        times = []
        for index in range(21):
            q = v[index].copy()
            start = perf_counter()
            scores = v @ q
            selected = np.argpartition(scores, -16)[-16:]
            times.append((perf_counter() - start) * 1000)
            assert index in selected
        print(n, "bytes", v.nbytes, "ms p50 p95", np.round(np.percentile(times[1:], [50, 95]), 3))
        del v


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        cases(ClueStore(Path(tmp) / "cases.db"))
        paging(ClueStore(Path(tmp) / "page.db"))
        limits(ClueStore(Path(tmp) / "limits.db", semantic=FixtureRanks(["u101"])))
    scan()
