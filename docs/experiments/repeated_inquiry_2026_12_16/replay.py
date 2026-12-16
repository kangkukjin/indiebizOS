"""오송 조사에서 회상 후보가 사라진 위치와 과거 대화의 연결 가능성만 재생한다.

정본 루트에서 PYTHONPATH=backend .venv/bin/python3 -B 로 실행.
저장된 요청 벡터만 사용하고 원문·경로·사용자 식별자를 출력하지 않는다.
"""
import boot_paths  # noqa: F401
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3

import conversation_handoff
import episode_recall as recall
import tree_recall


PULSE = Path("data/world_pulse.db")
THREAD = Path("projects/부동산/conversations.db")
TARGET = "7623"


def readonly(path):
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return closing(conn)


def words(text):
    raw = recall._WORD.findall(recall.normalized(text))
    return {s for w in raw if len(s := recall.strip_particle(w) or w) >= 2}


def baseline(store, query, threshold=recall.AUTO_SIMILARITY):
    store.rank_words(query)
    index = tree_recall._load_disk(store.key)
    if not index:
        raise SystemExit("일화 벡터가 없거나 판본이 다릅니다.")
    vectors = dict(zip(index["hashes"], index["vecs"], strict=True))
    q = vectors.get(tree_recall._sha(query))
    if q is None:
        raise SystemExit("질의 벡터가 만료됐습니다.")
    sims = {item.id: float(vectors[h] @ q) for item in store.entries
            if (h := tree_recall._sha(tree_recall.item_text(item))) in vectors}
    semantic = sorted((k for k, v in sims.items() if v >= threshold),
                      key=sims.get, reverse=True)
    ordered = tree_recall._rrf([semantic, store.ranked])
    ordered.sort(key=lambda k: (k not in store.identifiers, not store.cued(k)))
    seen, result = set(), []
    for k in ordered:
        if not (store.specific(k) or sims.get(k, 0) >= threshold
                or store.cued(k) and sims.get(k, 0) >= recall.CUE_SIMILARITY):
            continue
        text = recall.compact(store.rows[k]["user_message"])
        if text not in seen:
            seen.add(text)
            result.append(k)
    return result, sims


def previous(db, rows):
    # 이번 두 대화의 GUI 경로만. owner와 agent_key는 저장된 결속에서 얻는다.
    sql = """
        SELECT e.episode_id AS ep, e.agent_key, s.id AS sid, s.owner, l.turn_id,
               t.result AS preview, t.task_id, substr(m.content,1,2000) AS answer
        FROM execution_identity e JOIN conversation_task_links l USING(task_id)
        JOIN conversation_sessions s ON s.id=l.session_id
        JOIN conversation_turns u ON u.session_id=s.id AND u.id=l.turn_id
        JOIN tasks t ON t.task_id=e.task_id
        JOIN messages m ON m.session_id=s.id AND m.request_turn_id=u.id
        WHERE u.state='completed' AND t.status='completed' AND t.requester_channel='gui'
          AND s.archived=0 AND s.legacy=0 AND m.from_agent_id=2 AND m.to_agent_id=1
    """
    # 이 표본에서 메시지 방향을 확인한 고정 쌍. 서비스 권한 판정에 쓰지 않는다.
    records = list(db.execute(sql))
    (target,) = [r for r in records if r["ep"] == TARGET]
    counts = Counter(r["ep"] for r in records)
    pool = {}
    for r in records:
        k = r["ep"]
        if k not in rows or counts[k] != 1 or r["owner"] != target["owner"]:
            continue
        if r["agent_key"] != target["agent_key"].split("@session:")[0] + "@session:" + r["sid"]:
            continue
        if conversation_handoff._excluded_turns(db, r["sid"], [r["turn_id"]]):
            continue
        pool[k] = r
    return dict(sorted(pool.items(), key=lambda pair: rows[pair[0]]["started_at"], reverse=True)[:32])


def replay():
    ledger = recall._ledger(PULSE)
    if not {"7623", "7490", "7492", "7245"} <= ledger.keys():
        raise SystemExit("대상 일화가 만료됐습니다.")
    target = ledger[TARGET]
    rows = {k: r for k, r in ledger.items() if r["started_at"] < target["started_at"]}
    store = recall.EpisodeStore(PULSE, rows)
    query = target["user_message"]
    ranked, sims = baseline(store, query)
    with readonly(THREAD) as db, readonly(PULSE) as pulse:
        recorded = pulse.execute("SELECT data FROM trajectory_event WHERE episode_id=? "
                                 "AND kind='recall.presented'", (TARGET,)).fetchone()
        shown = next(b["ids"] for b in json.loads(recorded[0])["blocks"] if b["source"] == "episodes")
        recent = previous(db, rows)
        print("원장 / 벡터", len(rows), len(sims), "실제 / 재생", shown, ranked[:3])
        if not {"7490", "7492", "7245", *shown} <= sims.keys():
            raise SystemExit("비교할 요청의 벡터가 없습니다.")
        for k in ("7490", "7492", "7245", *shown):
            print(k, "의미 %.4f" % sims[k], "덮음 %.4f" % store.coverage.get(k, 0),
                  "낱말후보", k in store.ranked, "순위", ranked.index(k) + 1 if k in ranked else None)
        if ranked[:3] != shown:
            raise SystemExit("저장된 표본 순위가 바뀌어 비교를 중지합니다.")
        relaxed, _ = baseline(store, query, recall.CUE_SIMILARITY)
        print("하한만 변경", recall.CUE_SIMILARITY, relaxed[:3], "7490 순위",
              relaxed.index("7490") + 1 if "7490" in relaxed else None)
        hits = Counter(w for k in shown for w in words(rows[k]["user_message"]) & words(query))
        anchors = {w for w, n in hits.items() if n >= 2}
        freq = Counter(w for row in rows.values() for w in anchors
                       if w in recall.compact(row["user_message"]))
        choices, checked = [], 0
        for k, r in recent.items():
            matched = anchors & words(rows[k]["user_message"])
            if len(matched) < 2 or sims.get(k, 0) < recall.CUE_SIMILARITY:
                continue
            if min(freq[w] for w in matched) > max(2, len(rows) // 100):
                continue
            if checked == 3:
                break
            checked += 1
            if anchors <= matched | words(r["answer"]):
                choices.append(k)
        print("공통어 수", len(anchors), "최근 후보", choices)
        if not choices:
            return
        best = choices[0]
        newer = all(rows[best]["started_at"] > rows[k]["started_at"] for k in shown)
        print("제안", [*shown[:2], best] if newer else shown)
        base = recent[best]
        print("날짜 포함 여부 (요약 / 최종문)", *["12월 21일" in base[col] for col in ("preview", "answer")])
        links = re.findall(r"\]\((/[^)]+)\)", base["answer"])
        following = [(k, r) for k, r in reversed(list(recent.items()))
                     if r["sid"] == base["sid"] and rows[k]["started_at"] > rows[best]["started_at"]]
        for k, r in following[:3]:
            events = pulse.execute("SELECT data FROM trajectory_event WHERE episode_id=? AND task_id=? "
                                   "AND kind='supervision.tool.started'", (k, r["task_id"]))
            excerpts = [json.loads(event[0])["input"]["excerpt"] for event in events]
            print("같은 대화 후속", k, "원 경로 등장", any(p in s for p in links for s in excerpts))


if __name__ == "__main__":
    replay()
