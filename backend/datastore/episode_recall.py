"""몸의 종료된 실사용 요청을 찾아 원문 열람에 필요한 신원을 돌려준다.

낱말 후보의 문턱은 겹친 낱말의 수가 아니라 드묾이다. 원장에 몇 건만 나오는 이름 하나는 후보가 되고,
흔한 낱말끼리만 겹친 요청은 질의 정보량의 절반을 덮지 못하면 후보가 아니다(2026-11-19 실측:
'동국대'는 4,050건 중 1건인데 혼자라서 빠지고 'AI'+'에이전트'는 둘이라서 91건이 통과했다).
자동 제시는 여기에 하한을 더한다 — 아래 search 의 history 분기.
"""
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
HALF = 0.5                # 겹친 낱말이 질의 정보량의 절반 이상
AUTO_SIMILARITY = 0.68    # 요청문끼리의 의미 유사도만으로 자동 제시하는 하한
CUE_SIMILARITY = 0.55     # 직접 검색의 의미 하한. 자동 제시에서는 드문 이름·어구가 함께 겹칠 때의 하한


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
        self.exact = set()
        self.identifiers = set()
        self.names = set()
        self.paired = set()
        self.phrases = set()
        self.coverage = {}
        self.anchors = {}

    def items(self):
        return self.entries

    def branches(self):
        return []

    def lexical(self, query, items):
        return self.ranked

    def rank_words(self, query):
        sequence = _WORD.findall(normalized(query))
        words = list(dict.fromkeys(strip_particle(w) or w for w in sequence if len(w) >= 2))
        words = [w for w in words if len(w) >= 2]
        if not words:
            return
        phrase = compact(query)
        # 숫자에 한글 단위가 붙은 날짜·기간·단계('15일', '3단계')는 식별자가 아니다.
        identifiers = {w for w in words if any(c.isdigit() for c in w) and
                       sum(c.isascii() and c.isalnum() for c in w) >= 4}
        pairs = {a + strip_particle(b): pos for pos, (a, b) in
                 reversed(list(enumerate(zip(sequence, sequence[1:])))) if len(a) >= 2 and len(b) >= 2}
        cues = set(words) | pairs.keys()
        hits, frequencies = {}, dict.fromkeys(cues, 0)
        for key, row in self.rows.items():
            text = compact(row["user_message"])
            matched = [w for w in cues if w in text]
            if not matched:
                continue
            if phrase in text:
                self.exact.add(key)
            hits[key] = matched
            for word in matched:
                frequencies[word] += 1
        weights = {w: math.log1p(len(self.rows) / max(1, n)) for w, n in frequencies.items()}
        information = sum(weights[w] for w in words)
        rare, named = max(2, len(self.rows) // 100), max(2, len(self.rows) // 1000)
        scores = {}
        for key, matched in hits.items():
            tokens = None
            if identifiers.intersection(matched):
                tokens = _WORD.findall(normalized(self.rows[key]["user_message"]))
                if identifiers.intersection(tokens):
                    self.identifiers.add(key)
            # 원장 전체에서 몇 건에만 나오는 낱말은 대상의 이름으로 본다. 어절 첫머리에서 일치해야 한다
            # (띄어쓰기를 지운 본문에서는 '문제 작성'이 '제작'과 일치한다).
            names = [w for w in matched if w not in pairs and frequencies[w] <= named]
            if names:
                tokens = tokens or _WORD.findall(normalized(self.rows[key]["user_message"]))
                found = sum(any(t.startswith(w) for t in tokens) for w in names)
                if found:
                    self.names.add(key)
                if found >= 2:
                    self.paired.add(key)
            if key in self.exact or any(w in pairs and len(w) >= 5 and frequencies[w] <= rare for w in matched):
                self.phrases.add(key)
            self.coverage[key] = sum(weights[w] for w in matched if w not in pairs) / information
            # 흔한 낱말 몇 개가 겹친 것만으로는 후보가 아니다. 드문 단서가 있거나 질의의 절반을 덮어야 한다.
            if not (self.specific(key) or self.cued(key)):
                continue
            # 희소한 낱말 및 연속 어구에 가중치를 준다.
            weight = sum(weights[w] * (1 + 8 / (1 + pairs[w]) ** 0.5 if w in pairs else 1) for w in matched)
            self.anchors[key] = max(matched, key=lambda w: (weights[w], len(w), w))
            scores[key] = (key in self.exact, weight)
        self.ranked = sorted(scores, key=scores.get, reverse=True)

    def specific(self, key):
        """그것만으로 같은 대상이라 볼 낱말 근거 — 식별자, 한 요청에 함께 나온 이름 둘, 질의 정보량의 절반 이상."""
        return key in self.identifiers or key in self.paired or self.coverage.get(key, 0.0) >= HALF

    def cued(self, key):
        """드문 단서 — 이름 하나나 연속 어구. 긴 요청에서는 우연히도 겹친다(활용형 '필요할까', 말투 '조사해서 보고')."""
        return key in self.names or key in self.phrases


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
    automatic = history is not None
    try:
        # 짧은 검색어와 긴 요청문 사이의 유사도는 같은 대상이어도 0.6 안팎이다(실측). 직접 검색은 낮은 하한을 쓴다.
        found = tree_recall.search(store, query, limit=len(rows), wait=False, background_index=True,
                                   min_sim=AUTO_SIMILARITY if automatic else CUE_SIMILARITY)
    except Exception:  # 인코더나 파생 벡터 파일 오류가 원장의 낱말 조회를 막지 않는다.
        found = {"status": "unavailable", "ids": []}
    status = "partial" if found["status"] == "unavailable" else found["status"]
    ranked = found["ids"] if found.get("semantic_searched") or status == "ok" else store.ranked
    # 구체적인 식별자와 드문 이름·연속 어구는 높은 의미 유사도만으로 밀려나지 않게 한다.
    ranked = sorted(ranked, key=lambda k: (k not in store.identifiers, not store.cued(k)))
    if automatic:
        # 자동 제시의 하한. 묻지 않은 턴에 싣는 줄이므로 관련이 약하면 0건이 맞다: 요청문끼리 의미가 가깝거나,
        # 낱말 근거가 그것만으로 구체적이거나, 드문 단서가 어느 정도의 의미 유사도와 함께 겹쳐야 한다.
        # 의미 검색이 준비되지 않은 동안에는 구체적인 낱말 근거만 남는다.
        similar = found.get("similarities") or {}
        ranked = [k for k in ranked if store.specific(k) or similar.get(k, 0.0) >= AUTO_SIMILARITY
                  or store.cued(k) and similar.get(k, 0.0) >= CUE_SIMILARITY]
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
        if automatic:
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
