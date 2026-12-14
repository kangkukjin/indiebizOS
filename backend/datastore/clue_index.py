"""한 본체의 유효한 주장만 찾아가는 글자 색인과 양방향 관계."""
import json
import re
import unicodedata
from collections import defaultdict

from common.value_semantics import values_equal
from clue_events import CLAIMS, dependencies, require, result

SCHEMA = """
CREATE TABLE IF NOT EXISTS node(
 id TEXT PRIMARY KEY, title TEXT NOT NULL, revision TEXT, state TEXT, summary TEXT,
 last_verified TEXT, summary_stale INTEGER, identity TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS event(
 seq INTEGER PRIMARY KEY, node TEXT, key TEXT, payload TEXT, state TEXT, UNIQUE(node,key));
CREATE TABLE IF NOT EXISTS receipt(
 operation TEXT, target TEXT, key TEXT, node TEXT, input_hash TEXT, PRIMARY KEY(operation,target,key));
CREATE TABLE IF NOT EXISTS origin(
 node TEXT, key TEXT, creator TEXT, executor TEXT, speaker TEXT, subject TEXT,
 PRIMARY KEY(node,key,creator,executor,speaker,subject));
CREATE INDEX IF NOT EXISTS creator_events ON origin(creator,node,key);
CREATE TABLE IF NOT EXISTS dependency(
 node TEXT, key TEXT, parent TEXT, basis_key TEXT, PRIMARY KEY(node,key,parent,basis_key));
CREATE INDEX IF NOT EXISTS incoming ON dependency(parent,basis_key);
CREATE TABLE IF NOT EXISTS posting(
 term TEXT, node TEXT, key TEXT, PRIMARY KEY(term,node,key));
CREATE INDEX IF NOT EXISTS terms ON posting(node);
CREATE TABLE IF NOT EXISTS edge(
 src TEXT, dst TEXT, key TEXT, basis_key TEXT, to_key TEXT, rel TEXT, reason TEXT,
 PRIMARY KEY(src,key,dst,to_key));
CREATE INDEX IF NOT EXISTS back ON edge(dst,rel);
CREATE INDEX IF NOT EXISTS forward ON edge(src,rel);
"""


def terms(text):
    words = set(re.findall(r"[\w]+", unicodedata.normalize("NFC", text).casefold()))
    pairs = {word[i:i+2] for word in re.findall("[가-힣]+", text) for i in range(len(word)-1)}
    return words, pairs - words


def index(db, node, title, view):
    db.execute("DELETE FROM posting WHERE node=?", (node,))
    db.execute("DELETE FROM edge WHERE src=?", (node,))
    if view["state"] not in ("active", "conflict"):
        return
    for k, e in view["active"].items():
        if e["kind"] == "link":
            db.execute("INSERT INTO edge VALUES(?,?,?,?,?,?,?)",
                       (node, e["to"], k, e["basis_key"], e.get("to_key", ""), e["rel"], e["reason"]))
        if e["kind"] not in CLAIMS + ("summary",):
            continue
        for parent, basis in dependencies(node, e):
            if node != parent:
                db.execute("INSERT INTO edge VALUES(?,?,?,?,?,?,?)",
                           (node, parent, k, k, basis, "dependency", e.get("reason", "필수 근거")))
        content = [e.get(f, "") for f in ("subject", "predicate", "scope", "text", "reason", "method", "check")]
        words, pairs = terms(" ".join([title, *content, *e.get("cues", [])]))
        db.executemany("INSERT INTO posting VALUES(?,?,?)", ((w, node, k) for w in words | pairs))


def card(row):
    return {k: row[k] for k in ("id", "title", "revision", "summary", "state", "last_verified")}


def search(db, query, *, exclude="", limit=4, hybrid=False, semantic=None):
    words, pairs = terms(query)
    # 긴 질의에서 한 낱말의 여러 음절쌍을 서로 다른 문맥 단서로 세지 않는다.
    groups = {word: set.union(*terms(word)) for word in words if len(word) >= 2}
    identifiers = set(re.findall(r"(?<![\w-])[A-Za-z0-9_-]{11}(?![\w-])", query))
    # 파일명에 포함된 버전·기술 표기도 찾되 같은 낱말을 두 번 가산하지 않는다.
    for word in groups:
        parts = {part for part in word.split("_") if re.fullmatch(r"(?=.*[a-z])(?=.*[0-9])[a-z0-9]+", part)}
        groups[word].update(parts)
        words.update(parts)
    count = {t: db.execute("SELECT count(DISTINCT node) FROM posting WHERE term=?", (t,)).fetchone()[0]
             for t in words | pairs}
    # 게시물이 없는 낱말은 후보 조회 예산을 쓰지 않는다. count는 현재 독자에게 보이는 범위다.
    order = sorted((t for t, n in count.items() if n), key=lambda t: (t not in words, count[t], t))
    omitted = order[12:]
    matches = defaultdict(set)
    hits = defaultdict(set)
    for t in order[:12]:
        rows = db.execute("SELECT DISTINCT node FROM posting WHERE term=? AND node!=? ORDER BY node LIMIT 101",
                          (t, exclude)).fetchall()
        if len(rows) > 100:
            omitted.append(t)
        for row in rows[:100]:
            node = row["node"]
            matches[node].add(t)
            hits[node].update(r[0] for r in db.execute(
                "SELECT key FROM posting WHERE term=? AND node=? LIMIT 10", (t, node)))
    cards = {}
    scores = {}
    for node, found in matches.items():
        row = db.execute("SELECT * FROM node WHERE id=?", (node,)).fetchone()
        entries = [json.loads(r[0]) for r in db.execute(
            "SELECT payload FROM event WHERE node=? AND state IN ('active','duplicate','conflict') ORDER BY seq DESC", (node,))]
        entries = [e.get("replacement", e) | {"key": e["key"]} for e in entries if e["key"] in hits[node]]
        exact = values_equal(query, row["title"]) or any(
            values_equal(query, cue) for e in entries for cue in e.get("cues", []))
        labels = " ".join([row["title"], *(cue for e in entries for cue in e.get("cues", []))])
        topical = found & set.union(*terms(labels))
        cues = {cue for e in entries for cue in e.get("cues", [])}
        identified = bool(identifiers & cues)
        # 조사 하나나 흔한 단어 하나만 맞을 때는 빈 결과를 허용한다.
        support = {w for w, pieces in groups.items()
                   if pieces & found & words or len(pieces & found) >= 2}
        named = any(len(w) >= 4 and w in topical and w in support for w in words)
        if len(groups) >= 4 and len(support) < 2 and not (exact or identified or named):
            continue
        synthesis = any(e.get("basis") == "synthesis" for e in entries)
        scores[node] = (not exact, not identified, not (identified and synthesis),
                        -len(support), -len(found & words), -len(topical), -len(found & pairs),
                        min(count[t] for t in found), node)
        cards[node] = dict(card(row), matched=sorted(found),
                           claims=[{k: e[k] for k in ("key", "basis", "observed_at", "scope", "outcome") if k in e}
                                   for e in entries[:3]])
    for rank, node in enumerate(sorted(scores, key=scores.get), 1):
        cards[node]["lexical_rank"] = rank
    status = "off"
    if hybrid:
        status = "unsupported"
        if semantic:
            try:
                corpus = {r["id"]: card(r) for r in db.execute(
                    "SELECT * FROM node WHERE state IN ('active','conflict') AND id!=? ORDER BY id LIMIT 501", (exclude,))}
                status = "budget"
                if len(corpus) <= 500:
                    ranked = list(dict.fromkeys(semantic(query, corpus)))
                    require(all(n in corpus for n in ranked))
                    for rank, n in enumerate(ranked, 1):
                        cards.setdefault(n, dict(corpus[n], matched=[], claims=[]))["semantic_rank"] = rank
                    status = "ok"
            except Exception:
                status = "failed"

    def score(item):
        return -sum(1 / (60 + item[k]) for k in ("lexical_rank", "semantic_rank") if k in item), item["id"]

    partial = status not in ("ok", "off")
    truncated = bool(omitted or len(cards) > limit)
    return result(items=sorted(cards.values(), key=score)[:limit], complete=not partial and not truncated,
                  omitted_terms=omitted, truncated=truncated, semantic_status=status,
                  warnings=["semantic_" + status] if partial else [])


def expand(db, node, event_key=None, query=""):
    candidates = {}
    query_terms = set.union(*terms(query))
    for direction, start, end in (("out", "src", "dst"), ("in", "dst", "src")):
        for r in db.execute(f"""SELECT n.*,e.* FROM edge e JOIN node n ON n.id=e.{end}
            WHERE e.{start}=? AND n.state IN ('active','conflict')
            ORDER BY e.rel IN ('contradicts','check_with') DESC,n.id,e.key""", (node,)):
            if event_key and event_key not in ((r["key"], r["basis_key"]) if direction == "out" else (r["to_key"],)):
                continue
            item = candidates.setdefault(r["id"], dict(card(r), edges=[]))
            item["edges"].append(dict(edge_id=r["src"] + "/" + r["key"], direction=direction,
                                      rel=r["rel"], reason=r["reason"], basis_key=r["basis_key"], to_key=r["to_key"]))

    def score(item):
        priority = any(e["rel"] in ("contradicts", "check_with") for e in item["edges"])
        overlap = query_terms & set.union(*terms(item["title"] + " " + item["summary"]))
        return not priority, -len(overlap), item["id"]

    items = sorted(candidates.values(), key=score)
    truncated = len(items) > 6 or any(len(i["edges"]) > 6 for i in items[:6])
    for item in items[:6]:
        item["edges"] = item["edges"][:6]
    return result(items=items[:6], complete=not truncated, truncated=truncated)


def read(db, row, event_key=None, cursor=None):
    offset = 0
    if cursor:
        expected = row["id"] + "." + row["revision"] + "." + (event_key or "") + "."
        require(cursor.startswith(expected) and cursor[len(expected):].isdigit(), "stale_cursor")
        offset = int(cursor[len(expected):])
    events = []
    size = 0
    for r in db.execute("""SELECT payload,state FROM event WHERE node=?
            ORDER BY key=? DESC,state='conflict' DESC,seq DESC LIMIT -1 OFFSET ?""", (row["id"], event_key, offset)):
        if events and size + len(r["payload"]) > 2400:
            break
        size += len(r["payload"])
        entry = json.loads(r["payload"])
        events.append(dict(entry, state=r["state"]))
    else:
        size = 0
    require(events, "unavailable")
    next_page = ".".join((row["id"], row["revision"], event_key or "", str(offset+len(events)))) if size else None
    return result(items=events, **card(row), summary_stale=bool(row["summary_stale"]),
                  truncated=bool(next_page), complete=not next_page, next=next_page)
