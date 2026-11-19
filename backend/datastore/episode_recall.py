"""몸의 종료된 실사용 요청을 찾아 원문 열람에 필요한 신원을 돌려준다."""
from bisect import bisect_left
import hashlib
import math
import re
import sqlite3
import unicodedata
from pathlib import Path

import principal
import tree_recall
from episode_logger import USAGE_ONLY, current_trajectory_identity
from korean_utils import strip_particle
from trace_read import readonly

QUERY_CHARS = 2000


def normalized(text):
    return unicodedata.normalize("NFC", text).casefold()


def compact(text):
    return "".join(normalized(text).split())


def _ledger(path):
    # 현존 로그가 번호의 정본이다. 재사용된 번호 아래의 옛 요약이나 진행 중인 로그와 섞지 않는다.
    sql = f"""
        SELECT e.id, e.started_at, e.agent,
               COALESCE(NULLIF(e.user_message, ''), (
                   SELECT min(s.user_message) FROM episode_summary s
                   WHERE s.episode_id=e.id AND s.run_id=e.run_id AND e.run_id<>''
                     AND {USAGE_ONLY.replace("source", "s.source")}
                   HAVING count(DISTINCT s.user_message)=1
               )) AS user_message, 1 AS detail
        FROM episode_log e WHERE e.ended_at IS NOT NULL AND {USAGE_ONLY.replace("source", "e.source")}
        UNION ALL
        SELECT episode_id, started_at, agent, max(user_message), 0 FROM episode_summary s
        WHERE episode_id > 0 AND NOT EXISTS (SELECT 1 FROM episode_log WHERE id=s.episode_id)
        GROUP BY episode_id HAVING min(CASE WHEN {USAGE_ONLY} THEN 1 ELSE 0 END)=1
          AND (count(*)=1 OR (min(coalesce(run_id,''))<>'' AND min(run_id)=max(run_id)
            AND min(started_at)=max(started_at) AND count(DISTINCT user_message)=1))
        ORDER BY started_at DESC, id DESC
    """
    with readonly(path, seconds=3) as conn:
        return {str(row["id"]): dict(row) for row in conn.execute(sql) if row["user_message"]}


_WORD = re.compile(r"[^\W_]+(?:[-_.][^\W_]+)*", re.UNICODE)


class EpisodeStore(tree_recall.Store):
    def __init__(self, path, rows):
        self.key = "episodes_" + hashlib.sha256(str(path.resolve()).encode()).hexdigest()[:20]
        self.rows = rows
        self.entries = [tree_recall.Item(i, (), r["user_message"]) for i, r in rows.items()]
        self.ranked = []
        self.identifiers = set()
        self.phrases = set()
        self.anchors = {}

    def items(self):
        return self.entries

    def branches(self):
        return []

    def lexical(self, query, items):
        return self.ranked

    def rank_words(self, query):
        words = list(dict.fromkeys(strip_particle(w) or w for w in _WORD.findall(normalized(query))
                                   if len(w) >= 2))
        words = [w for w in words if len(w) >= 2]
        if not words:
            return
        phrase = compact(query)
        identifiers = {w for w in words if any(c.isdigit() for c in w) and
                       (not w.isdecimal() or len(w) >= 4)}
        sequence = _WORD.findall(normalized(query))
        pairs = {a + strip_particle(b): pos for pos, (a, b) in
                 reversed(list(enumerate(zip(sequence, sequence[1:])))) if len(a) >= 2 and len(b) >= 2}
        cues = set(words) | pairs.keys()
        hits, frequencies = {}, dict.fromkeys(cues, 0)
        exact = set()
        for key, row in self.rows.items():
            text = compact(row["user_message"])
            matched = [w for w in cues if w in text]
            if not matched:
                continue
            if phrase in text:
                exact.add(key)
            hits[key] = matched
            for word in matched:
                frequencies[word] += 1
        weights = {w: math.log1p(len(self.rows) / max(1, n)) for w, n in frequencies.items()}
        scores = {}
        for key, matched in hits.items():
            if identifiers.intersection(matched):
                tokens = _WORD.findall(normalized(self.rows[key]["user_message"]))
                if identifiers.intersection(tokens):
                    self.identifiers.add(key)
            if key not in exact and key not in self.identifiers and len(matched) < min(2, len(words)):
                continue
            # 희소한 낱말 및 연속 어구에 가중치를 준다.
            weight = sum(weights[w] * (1 + 8 / (1 + pairs[w]) ** 0.5 if w in pairs else 1) for w in matched)
            self.anchors[key] = max(matched, key=lambda w: (weights[w], len(w), w))
            if key in exact or any(w in pairs and len(w) >= 5 and frequencies[w] <= max(2, len(self.rows) // 100)
                                   for w in matched):
                self.phrases.add(key)
            scores[key] = (key in exact, weight)
        self.ranked = sorted(scores, key=scores.get, reverse=True)


def _excerpt(text, anchor, width=105):
    # 반환은 저장된 원문의 직접 슬라이스. 정규화·띄어쓰기 차이가 있어도 원래 오프셋을 보존한다.
    offset = compact(text).find(anchor) if anchor else 0
    start = bisect_left(range(len(text) + 1), offset, key=lambda end: len(compact(text[:end]))) if offset > 0 else 0
    left = max(0, min(start - width // 3, len(text) - width))
    right = left + width
    return ("…" if left else "") + text[left:right] + ("…" if right < len(text) else "")


def search(root, query, *, limit=5, history=None):
    if not principal.recall_allowed("associative"):
        return {"success": False, "status": "forbidden", "message": "몸의 실행 이력 열람 권한이 없습니다."}
    if not isinstance(query, str) or not query.strip() or type(limit) is not int or not 1 <= limit <= 100:
        return {"success": False, "status": "invalid", "message": "검색어와 1~100의 정수 limit이 필요합니다."}
    if len(query) > QUERY_CHARS:
        return {"success": False, "status": "invalid", "message": f"검색어는 {QUERY_CHARS}자까지 지정하세요."}
    path = Path(root) / "data" / "world_pulse.db"
    try:
        rows = _ledger(path)
    except (OSError, sqlite3.Error):
        return {"success": False, "status": "unavailable", "message": "에피소드 원장을 읽을 수 없습니다."}
    store = EpisodeStore(path, rows)
    store.rank_words(query)
    try:
        found = tree_recall.search(store, query, limit=len(rows), min_sim=0.68, wait=False,
                                   background_index=True)
    except Exception:  # 인코더나 파생 벡터 파일 오류가 원장의 낱말 조회를 막지 않는다.
        found = {"status": "unavailable", "ids": []}
    status = "partial" if found["status"] == "unavailable" else found["status"]
    ranked = found["ids"] if found.get("semantic_searched") or status == "ok" else store.ranked
    # 구체적인 식별자와 드문 연속 어구는 높은 의미 유사도만으로 밀려나지 않게 한다.
    ranked = sorted(ranked, key=lambda k: (k not in store.identifiers, k not in store.phrases))
    current = current_trajectory_identity()["episode_id"]
    visible = {}
    for msg in history or ():
        if msg.get("role") == "user":
            for key in getattr(msg, "episode_ids", ()):
                visible.setdefault(str(key), []).append(msg["content"])
    items, seen = [], set()
    for key in ranked:
        row = rows[key]
        if row["id"] == current:
            continue
        request = row["user_message"]
        excerpt = _excerpt(request, store.anchors.get(key))
        if history is not None:
            if compact(request) in seen or any(excerpt.strip("…") in text for text in visible.get(key, ())):
                continue
            seen.add(compact(request))
        item = {"episode_id": row["id"], "started_at": row["started_at"], "agent": row["agent"],
                "excerpt": excerpt, "source": "당시 요청",
                "availability": "상세 열람 가능" if row["detail"] else "요청 요약만 남음"}
        if row["detail"]:
            item["trace_args"] = {"op": "trajectory", "view": "trace", "episode_id": row["id"]}
        items.append(item)
        if len(items) == limit:
            break
    if status in ("ok", "empty"):
        status = "ok" if items else "empty"
    coverage = "lexical+semantic"
    if status in ("indexing", "partial"):
        coverage = "lexical+partial_semantic" if found.get("semantic_searched") else "lexical"
    return {"success": True, "items": items, "count": len(items), "status": status, "coverage": coverage}


def opened_candidates(root, reading_episode, candidates):
    """이 실행과 하위 호출이 실제로 열었던 후보 및 원문 종류. 검색·모델의 자기보고는 제외."""
    if not reading_episode or not candidates or not principal.is_owner():
        return {}
    marks = ",".join("?" for _ in candidates)
    path = Path(root) / "data" / "world_pulse.db"
    with readonly(path) as conn:
        rows = conn.execute(f"""SELECT DISTINCT json_extract(data,'$.episode_id'), json_extract(data,'$.view')
            FROM trajectory_event WHERE episode_id=? AND kind='episode.opened' AND json_valid(data)
            AND cast(json_extract(data,'$.episode_id') AS text) IN ({marks})""",
                            (reading_episode, *candidates))
        opened = {}
        for episode_id, view in rows:
            opened.setdefault(str(episode_id), []).append(view)
        return opened
