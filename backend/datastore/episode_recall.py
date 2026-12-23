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


def _request_words(sequence):
    """어절에서 조사를 뗀 두 글자 이상의 낱말(순서 유지, 중복 없음)."""
    words = list(dict.fromkeys(strip_particle(w) or w for w in sequence if len(w) >= 2))
    return [w for w in words if len(w) >= 2]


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
        self.words = set()       # 질의의 낱말(조사 뗀 두 글자 이상)
        self.frequencies = {}    # 그 낱말이 나온 요청 수
        self.rare = 0            # 드문 낱말의 빈도 상한

    def items(self):
        return self.entries

    def branches(self):
        return []

    def lexical(self, query, items):
        return self.ranked

    def rank_words(self, query):
        sequence = _WORD.findall(normalized(query))
        words = _request_words(sequence)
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
        self.words, self.frequencies, self.rare = set(words), frequencies, rare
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


def recorded_stores(root):
    """사건 기록(supervision.turn.opened)이 남아 있는 실행의 턴 저장소 id. 읽지 못하면 None(모름).

    일화가 상한을 넘어 지워질 때 그 사건 기록도 같이 지워진다(episode_logger._cleanup_old_episodes).
    그 뒤에는 저장소에 닿는 길이 없다.
    """
    try:
        with readonly(Path(root) / "data" / "world_pulse.db", seconds=10) as conn:
            rows = conn.execute("""SELECT DISTINCT json_extract(data,'$.store') FROM trajectory_event
                WHERE kind='supervision.turn.opened' AND json_valid(data) AND episode_id IS NOT NULL""").fetchall()
    except (OSError, sqlite3.Error):
        return None
    return {Path(str(store)).name for (store,) in rows if store}


def path_record_keep(root):
    """7일 청소(common.spill.gc_evidence)가 남길 파일 — 문제공간차트는 그 실행의 일화가 남아 있는 동안 남는다.

    2026-11-27 사용자 판정. 차트는 턴마다 수 KB 이고 턴 저장소의 나머지(근거 원문·사건 파일)는 수 MB 다.
    지난 턴이 어디까지 갔는지는 7일이 지나도 물을 일이 있고, 그 답은 차트에만 있다. 일화가 지워지면 닿을 길이
    없으므로 차트도 다음 청소에서 지워진다. 사건 기록을 읽지 못한 날에는 차트를 가리지 않고 전부 남긴다.
    """
    from common import spill
    from supervision_store import path_record_files
    # 청소가 걷는 바로 그 폴더에서 센다(스필 루트 시임). 다른 곳을 세면 남기려던 파일이 지워진다.
    return path_record_files(Path(spill.spill_dir()) / "supervision", recorded_stores(root))


def path_records(root, episode_ids):
    """이 실행들 가운데 길 기록(문제공간차트)이 턴 저장소에 남아 있는 것의 번호.

    차트는 걸음이나 되돌아보기가 있었던 턴에만 있고, 턴 저장소의 보존 기간이 지나면 사라진다. 없는 것이 정상이다.
    여기서는 있는지만 본다. 읽기는 실행 기록 조회(execution_trace)가 권한·해시 검사를 거쳐 한다.
    """
    ids = [int(key) for key in episode_ids if str(key).isdigit()]
    if not ids:
        return set()
    base = (Path(root) / "data" / "spill" / "supervision").resolve()
    found = set()
    try:
        with readonly(Path(root) / "data" / "world_pulse.db", seconds=3) as conn:
            rows = conn.execute(
                f"""SELECT episode_id, json_extract(data,'$.store') FROM trajectory_event
                    WHERE kind='supervision.turn.opened' AND json_valid(data)
                    AND episode_id IN ({','.join('?' for _ in ids)})""", ids).fetchall()
    except (OSError, sqlite3.Error):
        return found
    for episode_id, store in rows:
        try:
            folder = Path(str(store)).resolve()
            if folder.parent == base and (folder / "problem_chart.json").is_file():
                found.add(int(episode_id))
        except (OSError, ValueError):
            continue
    return found


def learned_counts(root, episode_ids):
    """이 실행들이 단서 원장에 남긴 경험(해 본 방법과 결과)의 수. 지금 주체에게 보이는 것만 센다. 없는 것이 정상이다."""
    try:
        from clue_store import ClueStore
        graph = ClueStore(Path(root) / "data" / "task_memory" / "단서" / "graph.sqlite3")
        found = graph.learned_in([int(key) for key in episode_ids if str(key).isdigit()],
                                 principal.current().key(), limit=0)
    except Exception:   # 보탬은 기존 제시를 막지 않는다
        return {}
    return {episode: row["experience"] for episode, row in found.items() if row["experience"]}


def _item(row, excerpt):
    item = {"episode_id": row["id"], "started_at": row["started_at"], "agent": row["agent"],
            "excerpt": excerpt, "source": "당시 요청",
            "availability": "상세 열람 가능" if row["detail"] else "요청 요약만 남음"}
    if row["detail"]:
        item["trace_args"] = {"op": "trajectory", "view": "trace", "episode_id": row["id"]}
    return item


def _recent_inquiry(root, store, rows, similar, items, visible, current, limit, agent):
    """같은 대화 소유자·에이전트의 최근 조사 한 건을 자동 제시에 보탠다(없으면 그대로). 보고 dict 를 돌려준다.

    요청문 순위는 최근성을 모른다. 같은 대상을 며칠 전에 조사했는데 옛 요청들이 자리를 차지하면 그 조사와
    뒤이은 사용자 지적이 빠진다(2026-12-16 에피소드 7623). 후보는 현재 결속과 같은 소유자·에이전트의 최근 완료 턴
    (recent_inquiry.POOL)으로 좁힌 뒤, 현재 요청과 낱말 둘 이상이 겹치고 그중 하나는 드물며(rank_words 의 rare)
    요청문 의미 유사도가 CUE_SIMILARITY 이상인 가장 최근 것 하나다. 벡터가 아직 없으면 기다리지 않고 뺀다.
    기존 후보보다 최근일 때만 마지막 자리를 바꾸고(빈 자리면 보탠다), 이미 있으면 그 줄을 보강한다.
    """
    import conversation_sessions as sessions
    import recent_inquiry
    report = {"pool": 0, "action": "none"}
    binding = sessions.current()
    pool = [c for c in recent_inquiry.recent_turns(binding, agent) if c["episode_id"] in rows]
    pool.sort(key=lambda c: (rows[c["episode_id"]]["started_at"], int(c["episode_id"])), reverse=True)
    report["pool"] = len(pool)
    picked = matched = None
    for candidate in pool:
        key = candidate["episode_id"]
        if rows[key]["id"] == current or key in visible:
            continue
        overlap = store.words & set(_request_words(_WORD.findall(normalized(rows[key]["user_message"]))))
        if len(overlap) < 2 or min(store.frequencies.get(w, 0) for w in overlap) > store.rare:
            continue
        if similar.get(key, 0.0) < CUE_SIMILARITY:
            continue
        picked, matched = candidate, overlap
        break
    if not picked:
        return report
    key = picked["episode_id"]
    report["episode_id"] = int(key)
    target = next((it for it in items if str(it["episode_id"]) == key), None)
    if target is None:
        request = compact(rows[key]["user_message"])
        if any(compact(rows[str(it["episode_id"])]["user_message"]) == request
               for it in items if str(it["episode_id"]) in rows):
            report["action"] = "duplicate"
            return report
        if items and rows[key]["started_at"] <= max(it["started_at"] for it in items):
            report["action"] = "not_newer"
            return report
        anchor = min(matched, key=lambda w: (store.frequencies.get(w, 0), -len(w), w))
        target = _item(rows[key], _excerpt(rows[key]["user_message"], anchor))
        if len(items) >= limit:
            report["replaced"] = items[-1]["episode_id"]
            items[-1] = target
        else:
            items.append(target)
        report["action"] = "inserted"
    else:
        report["action"] = "enriched"
    target["recent"] = True
    follow = [k for k in recent_inquiry.followups(binding, picked, Path(root) / "data" / "world_pulse.db")
              if k in rows]
    if follow:
        target["followups"] = [int(k) for k in follow]
        target["followup_excerpt"] = _excerpt(rows[follow[-1]]["user_message"], None, width=48)
        report["followups"] = target["followups"]
    return report


def search(root, query, *, limit=5, history=None, agent=None):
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
        items.append(_item(row, excerpt))
        if len(items) == limit:
            break
    recent = None
    if automatic and agent:
        try:
            recent = _recent_inquiry(root, store, rows, found.get("similarities") or {}, items, visible,
                                     current, limit, agent)
        except Exception as exc:   # 보완은 기존 제시를 막지 않는다
            recent = {"action": "error", "error": type(exc).__name__}
    charted = path_records(root, [item["episode_id"] for item in items])
    for item in items:
        if item["episode_id"] in charted:
            item["path_record"] = True   # 그 실행의 길 기록(지나온 걸음·닫은 길·도착)이 trace 응답의 path 에 실린다
    learned = learned_counts(root, [item["episode_id"] for item in items])
    for item in items:
        if learned.get(item["episode_id"]):
            item["experience"] = learned[item["episode_id"]]   # 그 실행에서 해 본 방법과 결과가 trace 응답의 learned 에 실린다
    if status in ("ok", "empty"):
        status = "ok" if items else "empty"
    coverage = "lexical+semantic"
    if status in ("indexing", "partial"):
        coverage = "lexical+partial_semantic" if found.get("semantic_searched") else "lexical"
    out = {"success": True, "items": items, "count": len(items), "status": status, "coverage": coverage}
    if recent is not None:
        out["recent"] = recent
    return out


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
