"""공개 단서의 첫 검색 및 준비 후 검색을 비교한다. 원문, 이름, ID를 출력하지 않는다."""
import boot_paths  # noqa: F401
from pathlib import Path
from time import perf_counter

from public import PAIRS, ReadOnly, args, model
from clue_vectors import VectorSearch

# 이번 수리의 동기가 된 검색 형태. 정답이 없는지는 당시 원장에 한정한다.
BACKGROUND = "프라이팬 구매 제품 추천 코팅 인덕션 가스레인지 크기 예산 사용 경험 실패 조건"


def run():
    encoder = model()
    search = VectorSearch(lambda: encoder)
    store = ReadOnly(Path("data/task_memory/단서/graph.sqlite3"), search)
    with store.transaction() as db:
        store._audience(db, "")
        titles = [(row["title"], row["id"]) for row in db.execute("""
            SELECT n.title,n.id FROM node n JOIN event e ON e.node=n.id
            WHERE n.identity GLOB 'reading/*' AND e.state='active' ORDER BY e.seq""")]

    def ask(query):
        start = perf_counter()
        answer = store.call(dict(op="search", query=query), automatic=True)
        elapsed = round((perf_counter() - start) * 1000, 1)
        assert answer["status"] == "ok"
        return answer, elapsed

    def drain():
        assert search._slot.acquire(timeout=60)
        search._slot.release()

    if not args.cold:
        start = perf_counter()
        worker = search.prepare(store, "")
        dispatch = round((perf_counter() - start) * 1000, 1)
        worker.join(60)
        assert not worker.is_alive()
        print("dispatch_ms", dispatch, "ready_ms", round((perf_counter() - start) * 1000, 1))
    first, latency = ask(BACKGROUND)
    drain()
    print("first_ms", latency, "semantic", first["semantic_status"],
          "hits", len(first["items"]), "cached_after_worker", len(search._cache))

    # 이전 판본은 한 번에 한 묶음만 채운다. 준비된 때의 글자 후보도 확인한다.
    for _ in range(40):
        answer, latency = ask(BACKGROUND)
        drain()
        if answer["semantic_status"] in ("ok", "off"):
            break
    assert answer["semantic_status"] in ("ok", "off")
    print("warm_ms", latency, "hits", len(answer["items"]), "cached", len(search._cache))
    found = misses = unavailable = 0
    for label, query in PAIRS:
        goal = next((node for title, node in titles if label in title), None)
        if goal is None:
            unavailable += 1
            continue
        answer, _ = ask(query)
        misses += answer["semantic_status"] not in ("off", "ok")
        found += any(item["id"] == goal for item in answer["items"])
    print("public_hits", found, "questions", len(PAIRS) - unavailable, "not_ready", misses)


if __name__ == "__main__":
    run()
