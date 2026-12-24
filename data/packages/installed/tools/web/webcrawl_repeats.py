"""한 사이트의 여러 주소에 똑같이 실리는 문단(메뉴·안내문·추천 목록)을 익혀 본문에서 뺀다.

모델에게 넣지 않을 것은 가져오는 자리에서 코드가 거른다 — 읽는 모델을 한 번 더 부르지 않는다(2026-12-24).
실측(이틀치 크롤 스냅샷 1,083건): 논문 초록 쪽의 41%, 뉴스 기사 쪽의 29%가 그 사이트의 다른 주소에도 글자까지 같은 문단이 줄지은 구간이었다.

- 사이트 이름도 문구도 코드에 두지 않는다. 무엇이 되풀이되는지는 수집하면서 장부에 쌓이는 자료이고,
  한동안 다시 보이지 않으면 잊는다(사이트가 틀을 바꾸면 옛 문구는 사라진다).
- 빼는 것은 되풀이 문단이 줄지어 있는 구간뿐이다. 본문 사이에 홀로 낀 되풀이 문단(날짜·기자 이름·분류)은
  내용일 수 있어 둔다.
- 빼고 남는 것이 너무 적으면(목록 쪽에서는 그 목록이 찾던 내용이다) 하나도 빼지 않는다.
- 말없이 빼지 않는다: 뺀 문단 수와 글자 수를 결과에 싣고, 원문 전체는 언제나 source_ref에 남는다.
"""
import hashlib
import os
import re
import sqlite3
import threading
import time
from urllib.parse import urlsplit

_LOCK = threading.RLock()
_SPACE = re.compile(r"\s+")
_DEFAULTS = {
    "min_pages": 5,          # 같은 사이트의 다른 주소 몇 곳에 똑같이 있어야 되풀이로 보나
    "min_run": 5,            # 되풀이 문단이 몇 개 이상 줄지어야 빼나
    "min_left_ratio": 0.2,   # 빼고 남는 글자가 이 비율보다 적으면 빼지 않는다
    "keep_days": 7,          # 이 기간 다시 보이지 않은 문단은 잊는다
    "learn_edge": 250,       # 한 쪽에서 익히는 문단 수(앞·뒤 각각) — 아주 긴 문서가 장부를 채우지 않게
}
NOTE = ("이 사이트의 여러 주소에 똑같이 실린 문단(메뉴·안내문·추천 목록)이 줄지은 구간을 본문에서 뺐습니다. "
        "전체 원문은 source_ref에 있습니다.")


def _policy():
    from ibl_retyping import load_policy_block
    return load_policy_block("webcrawl_repeats", _DEFAULTS)


def _db_path():
    state = os.environ.get("INDIEBIZ_RUNTIME_STATE_DIR")
    if state:
        os.makedirs(state, exist_ok=True)
        return os.path.join(state, "crawl_repeats.db")
    from runtime_utils import get_base_path
    return str(get_base_path() / "data" / "crawl_repeats.db")


def _connect():
    conn = sqlite3.connect(_db_path(), timeout=5)
    conn.execute("CREATE TABLE IF NOT EXISTS seen (host TEXT NOT NULL, para TEXT NOT NULL, page TEXT NOT NULL, "
                 "day INTEGER NOT NULL, PRIMARY KEY (host, para, page)) WITHOUT ROWID")
    return conn


def _digest(text):
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:20]


def _site(url):
    parts = urlsplit(str(url or ""))
    host = (parts.hostname or "").lower()
    # 쿼리는 주소의 신원에 넣지 않는다. 같은 글이 추적 인자만 달리해 여러 번 들어오면 그 본문이
    # '여러 주소에 되풀이'로 읽힌다. 글 번호가 쿼리에 있는 사이트는 익히지 못할 뿐이다(안전한 쪽).
    return host, _digest(parts.path.rstrip("/"))


def paragraphs(text):
    """webcrawl_store.text_to_blocks 와 같은 문단 나눔."""
    return [para.strip() for para in str(text or "").split("\n\n") if para.strip()]


def _chunks(values, size=400):
    for start in range(0, len(values), size):
        yield values[start:start + size]


def _counts(conn, host, page, keys):
    """문단마다 이 주소가 아닌 다른 주소 몇 곳에서 보았나."""
    counts = {}
    for chunk in _chunks(keys):
        marks = ",".join("?" * len(chunk))
        counts.update(conn.execute(
            f"SELECT para, COUNT(*) FROM seen WHERE host=? AND page<>? AND para IN ({marks}) GROUP BY para",
            [host, page, *chunk]).fetchall())
    return counts


def repeated_runs(url, text, *, learn):
    """뺄 문단의 위치 집합(0부터)과 문단 목록. 익히기와 판정은 한 잠금 안에서 한다."""
    policy, (host, page), paras = _policy(), _site(url), paragraphs(text)
    if not host or not paras:
        return set(), paras
    keys = [_digest(_SPACE.sub(" ", para)) for para in paras]
    unique = list(dict.fromkeys(keys))
    today = int(time.time() // 86400)
    with _LOCK:
        conn = _connect()
        try:
            counts = _counts(conn, host, page, unique)
            if learn:
                edge = max(1, int(policy["learn_edge"]))
                near = set(keys[:edge]) | set(keys[-edge:])
                known = [key for key in unique if counts.get(key, 0) >= policy["min_pages"]]
                # 익힌 문단에는 주소를 더 쌓지 않는다 — 다시 보았다는 날짜만 미룬다. 한 곳을 더 받는 까닭:
                # 처음 익힌 쪽들을 다시 읽을 때도 '자기 말고 다른 주소' 수가 기준에 닿아야 한다.
                conn.executemany("INSERT OR REPLACE INTO seen VALUES (?,?,?,?)",
                                 [(host, key, page, today) for key in unique
                                  if key in near and counts.get(key, 0) <= policy["min_pages"]])
                for chunk in _chunks(known):
                    conn.execute(f"UPDATE seen SET day=? WHERE host=? AND para IN ({','.join('?' * len(chunk))})",
                                 [today, host, *chunk])
                conn.execute("DELETE FROM seen WHERE day < ?", (today - int(policy["keep_days"]),))
                conn.commit()
        finally:
            conn.close()
    flags = [counts.get(key, 0) >= policy["min_pages"] for key in keys]
    drop, start = set(), 0
    while start < len(flags):
        if not flags[start]:
            start += 1
            continue
        end = start
        while end < len(flags) and flags[end]:
            end += 1
        if end - start >= policy["min_run"]:
            drop.update(range(start, end))
        start = end
    total = sum(len(para) for para in paras)
    left = total - sum(len(paras[index]) for index in drop)
    if drop and left < policy["min_left_ratio"] * total:
        return set(), paras
    return drop, paras


def trim(result, *, learn):
    """크롤 결과(본문 보기)에서 되풀이 구간을 뺀 새 결과. 뺄 것이 없거나 판단할 수 없으면 그대로 돌려준다.

    장부를 읽거나 쓰지 못해도 수집 결과는 바뀌지 않는다 — 걸러 내기는 덤이고, 수집이 일이다.
    """
    if not isinstance(result, dict) or not result.get("success") or not isinstance(result.get("text"), str):
        return result
    if result.get("truncated") or result.get("source_complete") is False or result.get("reason"):
        return result
    try:
        drop, paras = repeated_runs(result.get("resolved_url") or result.get("url"), result["text"], learn=learn)
    except (sqlite3.Error, OSError):
        return result
    if not drop:
        return result
    items = result.get("items")
    kept_items = None
    if isinstance(items, list):
        # items 는 [제목] + 문단들이다. 문단 수가 맞지 않으면 어느 것을 빼야 할지 모르므로 손대지 않는다.
        positions = [index for index, row in enumerate(items)
                     if isinstance(row, dict) and row.get("type") == "paragraph"]
        if len(positions) != len(paras):
            return result
        gone = {positions[index] for index in drop}
        kept_items = [row for index, row in enumerate(items) if index not in gone]
    out = dict(result)
    out["text"] = "\n\n".join(para for index, para in enumerate(paras) if index not in drop)
    if kept_items is not None:
        out["items"] = kept_items
    out["omitted_repeats"] = {"paragraphs": len(drop), "chars": sum(len(paras[index]) for index in drop),
                              "note": NOTE}
    return out
