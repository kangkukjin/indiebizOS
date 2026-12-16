"""운영 코드(episode_recall.search + recent_inquiry + associative_recall._episodes)로 7623 시점의 자동 제시를 재생한다.

정본 루트에서 PYTHONPATH=backend .venv/bin/python3 -B 로 실행. 읽기 전용이다.
의미 유사도는 저장된 일화 벡터로 계산하고(인코더를 부르지 않는다), 대화 결속은 7623 의 것으로 고정한다.
두 조건을 돈다: 실제 원장 / 같은 대상의 옛 요청(12월 이전 '오송' 요청)을 지운 원장(첫 반복 조사).
요청 원문은 출력하지 않는다.
"""
import boot_paths  # noqa: F401
import re
from pathlib import Path

import associative_recall as ar
import conversation_sessions as sessions
import episode_logger
import episode_recall as recall
import principal
import runtime_utils
import thread_context
import tree_recall

ROOT = Path(".").resolve()
PULSE = ROOT / "data" / "world_pulse.db"
TARGET = "7623"
LEDGER = recall._ledger
BINDING = sessions.Binding(str(ROOT / "projects/부동산/conversations.db"), "94b5bb423e6d4554b10c8466da5d2dbc",
                           "pair:1:2", "ea97d8478a2e43c3bf58c20b73acb24e", 0)


def run(label, keep):
    ledger = LEDGER(PULSE)
    target = ledger[TARGET]
    rows = {k: r for k, r in ledger.items() if r["started_at"] < target["started_at"] and keep(r)}
    index = tree_recall._load_disk(recall.EpisodeStore(PULSE, ledger).key)
    vectors = dict(zip(index["hashes"], index["vecs"], strict=True))

    def search(store, query, *, limit, min_sim, **kw):
        q = vectors[tree_recall._sha(query)]
        sims = {it.id: float(vectors[h] @ q) for it in store.entries
                if (h := tree_recall._sha(tree_recall.item_text(it))) in vectors}
        semantic = sorted((k for k, v in sims.items() if v >= min_sim), key=sims.get, reverse=True)
        return {"status": "ok", "semantic_searched": True, "similarities": sims,
                "ids": tree_recall._rrf([semantic, store.ranked])[:limit]}

    recall._ledger = lambda path: rows
    recall.tree_recall.search = search
    recall.current_trajectory_identity = lambda: {"episode_id": int(TARGET)}
    episode_logger.current_trajectory_identity = lambda: {"episode_id": int(TARGET)}
    principal.recall_allowed = lambda *a: True
    sessions.current = lambda: BINDING
    thread_context.get_current_agent_id = lambda: "agent_001"
    runtime_utils.get_base_path = lambda: ROOT

    class Runner:
        config = {"id": "agent_001"}
    block = ar._episodes(ar.RecallRequest(Runner(), target["user_message"], []), None)
    print(label, "제시", block.ids, "보완", block.meta.get("recent"), "글자", len(block.text))
    print(re.sub(r"“[^”]*”", "“…”", block.text.split(">\n", 1)[1]))


if __name__ == "__main__":
    run("실제 원장", lambda r: True)
    run("첫 반복 조사", lambda r: not ("오송" in (r["user_message"] or "") and r["started_at"] < "2026-12-01"))
