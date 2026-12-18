"""한 본체의 유효한 주장만 찾아가는 글자 색인과 양방향 관계."""
import json
import math
import re
import sqlite3
import unicodedata
from collections import defaultdict

from common.value_semantics import values_equal
from clue_events import CLAIMS, dependencies, effective, require, result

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


def feedback_counts(db, node=None):
    """호출자가 _audience를 설정한 연결에서 유효한 선택별 관측만 센다."""
    usage = {}
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='clue_use'").fetchone():
        return usage
    query = """SELECT u.node,u.basis_key,e.payload FROM clue_use u
        JOIN node n ON n.id=u.node
        JOIN event e ON e.node=u.node AND e.key=u.key
        JOIN event b ON b.node=u.node AND b.key=u.basis_key
        WHERE n.state IN ('active','conflict') AND e.state IN ('active','conflict') AND b.state='active'"""
    if node is not None:
        query += " AND u.node=?"
    for target, basis, payload in db.execute(query, (node,) if node is not None else ()):
        event = json.loads(payload)
        stats = usage.setdefault((target, basis), {})
        previous, current = event["baseline"], event["outcome"]
        change = ("unpaired" if not previous else "unchanged" if previous == current
                  else "improved" if current == "pass" else "worsened")
        for label in (event["decision"], current, change):
            stats[label] = stats.get(label, 0) + 1
    return usage


def read(db, row, event_key=None, cursor=None):
    offset = 0
    if cursor:
        expected = row["id"] + "." + row["revision"] + "." + (event_key or "") + "."
        require(cursor.startswith(expected) and re.fullmatch(r"[0-9]{1,19}", cursor[len(expected):]), "stale_cursor")
        offset = int(cursor[len(expected):])
        require(offset <= 2**63 - 1, "stale_cursor")
    events = []
    size = 0
    for r in db.execute("""SELECT payload,state FROM event WHERE node=?
            ORDER BY key=? DESC, json_extract(payload,'$.kind')='observe'
            AND json_extract(payload,'$.basis_key') IS NOT NULL, state='conflict' DESC,seq DESC LIMIT -1 OFFSET ?""", (row["id"], event_key, offset)):
        if events and size + len(r["payload"]) > 2400:
            break
        size += len(r["payload"])
        entry = json.loads(r["payload"])
        events.append(dict(entry, state=r["state"]))
    else:
        size = 0
    require(events, "unavailable")
    next_page = ".".join((row["id"], row["revision"], event_key or "", str(offset+len(events)))) if size else None
    usage = feedback_counts(db, row["id"])
    for item in events:
        key = (row["id"], item["key"])
        if key in usage:
            item["feedback"] = usage[key]
    return result(items=events, **card(row), summary_stale=bool(row["summary_stale"]),
                  truncated=bool(next_page), complete=not next_page, next=next_page)


# 검색의 최소 단위는 유효 사건이다. 서로 다른 판본의 일치어를 합산하지 않는다.
ACTIVE = "('active','duplicate','conflict')"
SEARCH_CHARS = 6000
RANK_LIMIT = 16
TOPIC_ODDS = 10


def _event(db, node, key):
    row = db.execute(f"""SELECT payload FROM event WHERE node=? AND key=? AND state IN {ACTIVE}""",
                     (node, key)).fetchone()
    if row:
        return effective(json.loads(row[0]))


def _labels(query, title, e, identifiers):
    cues = e.get("cues", ())
    exact = values_equal(query, title) or any(values_equal(query, cue) for cue in cues)
    return exact, bool(identifiers.intersection(cues))


def _lexical(db, query, exclude):
    words, pairs = terms(query)
    groups = {word: set.union(*terms(word)) for word in words if len(word) >= 2}
    singles = {word for word in words if len(word) == 1}
    identifiers = set(re.findall(r"(?<![\w-])[A-Za-z0-9_-]{11}(?![\w-])", query))
    own = {}
    for word in groups:
        parts = {part for part in word.split("_") if re.fullmatch(r"(?=.*[a-z])(?=.*[0-9])[a-z0-9]+", part)}
        groups[word].update(parts)
        words.update(parts)
        own[word] = {word} | parts
    count = {t: db.execute("SELECT count(DISTINCT node) FROM posting WHERE term=? AND node!=?",
                           (t, exclude)).fetchone()[0] for t in words | pairs}
    total = max(2, db.execute("SELECT count(DISTINCT node) FROM posting WHERE node!=?", (exclude,)).fetchone()[0])
    # 서로 무관한 낱말들이 한 낱장에 우연히 함께 나올 기대 장수가 0.1장일 때의 근거 크기.
    chance = math.log(total) + math.log(TOPIC_ODDS)

    def rarity(word, found):
        """낱말 하나가 맞은 것이 얼마나 드문 일인가. 조각으로만 맞았으면 가장 흔한 조각으로 센다."""
        whole = [count[t] for t in own[word] & found if count.get(t)]
        seen = min(whole) if whole else max((count[t] for t in groups[word] & found if count.get(t)), default=total)
        return math.log(total / min(total, seen))
    order = sorted((t for t, n in count.items() if n), key=lambda t: (t not in words, count[t], t))
    omitted = order[12:]
    hits = defaultdict(set)
    for t in order[:12]:
        # 한 단어로 너무 많은 사건이 매치되면 명시적으로 잘림을 알린다.
        rows = db.execute("""SELECT node,key FROM posting WHERE term=? AND node!=?
                           ORDER BY node,key LIMIT 101""", (t, exclude)).fetchall()
        if len(rows) > 100:
            omitted.append(t)
        for row in rows[:100]:
            hits[tuple(row)].add(t)

    # 상한에 잘린 항목도 정확 일치 검사는 건너뛰지 않는다. 기존 원장 재색인 불필요.
    if omitted or identifiers or not order:
        for r in db.execute(f"""SELECT n.id,n.title,e.key,e.payload FROM node n JOIN event e ON e.node=n.id
                WHERE n.state IN ('active','conflict') AND n.id!=? AND e.state IN {ACTIVE}""", (exclude,)):
            e = effective(json.loads(r["payload"]))
            if e["kind"] in CLAIMS + ("summary",) and any(_labels(query, r["title"], e, identifiers)):
                hits[r["id"], r["key"]].add(query)

    ranked = {}
    keys = list(hits)
    for start in range(0, len(keys), 200):
        batch = keys[start:start + 200]
        placeholders = ",".join(["(?,?)"] * len(batch))
        for row in db.execute(f"""SELECT n.id,n.title,e.payload,e.seq FROM event e JOIN node n ON n.id=e.node
                WHERE (e.node,e.key) IN (VALUES {placeholders}) AND e.state IN {ACTIVE}
                AND n.state IN ('active','conflict')""", [x for pair in batch for x in pair]):
            node = row["id"]
            e = effective(json.loads(row["payload"]))
            found = hits[node, e["key"]]
            exact, identified = _labels(query, row["title"], e, identifiers)
            labels = " ".join([row["title"], *e.get("cues", [])])
            topical = found & set.union(*terms(labels))
            # 맞은 낱말 하나는 검색어 낱말 하나만 뒷받침한다. '연구'가 맞았다고 '연구자'까지 맞은 것으로 세지 않는다.
            support = {w for w, pieces in groups.items()
                       if own[w] & found or len(pieces & found) >= 2}
            named = any(len(w) >= 4 and w in topical and w in support for w in words)
            # 맞은 낱말의 수가 아니라 그 겹침이 얼마나 드문지로 근거를 잰다.
            # 원장에 흔한 말 셋이 맞은 것보다 드문 주제어 둘이 맞은 것이 더 강한 근거다.
            evidence = round(sum(rarity(w, found) for w in support), 6)
            if not (exact or identified):
                if len(groups) >= 4 and len(support) < 2 and not named:
                    continue
                # 긴 질문의 배경어 두 개만으로 본문 전체를 추천하지 않는다.
                # 제목·찾는 말의 긴 이름과 독립적인 의미 후보는 보존한다.
                # 다만 두 낱말이라도 함께 나올 우연이 문턱보다 드물면 배경어가 아니라 주제어로 본다.
                if (len(groups) >= 8 and len(support) < 3 and not named
                        and not any(len(w) >= 3 and w in found for w in support)
                        and not (len(support) >= 2 and evidence > chance)):
                    continue
                # '때'·'수' 같은 한 글자 낱말만 겹친 사건은 올리지 않는다. 한 글자뿐인 질의는 그대로 찾는다.
                if groups and not support and (len(groups) >= 2 or not (found - singles)):
                    continue
            score = (not exact, not identified, not (identified and e.get("basis") == "synthesis"),
                     -evidence, -len(support), -len(found & words), -len(topical), -len(found & pairs),
                     min(count.get(t, 0) for t in found), node, -row["seq"])
            if node not in ranked or score < ranked[node][0]:
                # 본문의 배경어만 겹친 판단은 질문의 주제로 보지 않는다. 제목·찾는 말에 닿아야 한다.
                subject = bool(topical) and len(support) >= min(2, len(groups))
                ranked[node] = (score, e["key"], sorted(found), exact or identified, subject)
    return sorted(ranked, key=lambda n: ranked[n][0]), ranked, omitted


def _neighbors(db, node, event_key, *, premises=False):
    # 사건·방향·대상 조건을 적용한 뒤에만 소비자별 표시 상한을 적용한다.
    directions = (("out", "src", "dst"), ("in", "dst", "src"))
    for direction, start, end in directions[:1] if premises else directions:
        where = " AND e.rel='dependency'" if premises else ""
        if event_key:
            where += " AND ? IN (e.key,e.basis_key)" if direction == "out" else " AND e.to_key=?"
        args = (node, event_key) if event_key else (node,)
        for r in db.execute(f"""SELECT n.*,e.* FROM edge e JOIN node n ON n.id=e.{end}
                WHERE e.{start}=? AND n.state IN ('active','conflict') {where}
                ORDER BY e.rel IN ('contradicts','check_with') DESC,n.id,e.key,e.to_key""", args):
            path = [r[k] for k in ("src", "key", "basis_key", "dst", "to_key", "rel")]
            edge = dict(edge_id=r["src"] + "/" + r["key"], path=path, direction=direction,
                        rel=r["rel"], reason=r["reason"], basis_key=r["basis_key"], to_key=r["to_key"])
            yield r, edge


def expand(db, node, event_key=None, query=""):
    candidates = {}
    query_terms = set.union(*terms(query))
    for r, edge in _neighbors(db, node, event_key):
        item = candidates.setdefault(r["id"], dict(card(r), edges=[]))
        item["edges"].append(edge)

    def score(item):
        priority = any(e["rel"] in ("contradicts", "check_with") for e in item["edges"])
        overlap = query_terms & set.union(*terms(item["title"] + " " + item["summary"]))
        return not priority, -len(overlap), item["id"]

    items = sorted(candidates.values(), key=score)
    truncated = len(items) > 6 or any(len(i["edges"]) > 6 for i in items[:6])
    for item in items[:6]:
        item["edges"] = item["edges"][:6]
    return result(items=items[:6], complete=not truncated, truncated=truncated)


def _card(db, node, key, channels, matched=()):
    row = db.execute("SELECT * FROM node WHERE id=? AND state IN ('active','conflict')", (node,)).fetchone()
    e = _event(db, node, key) if row else None
    if not e:
        return None
    brief = {k: e[k] for k in ("basis", "observed_at", "scope", "outcome") if k in e}
    match = dict(brief, event_key=key, channels=channels, text=e.get("text", ""))
    item = dict(card(row), matched=list(matched), claims=[dict(brief, key=key)], match=match)
    if row["state"] == "conflict":
        for other in db.execute("""SELECT payload FROM event WHERE node=? AND key!=?
                AND state='conflict' ORDER BY seq DESC LIMIT 2""", (node, key)):
            conflict = effective(json.loads(other[0]))
            item["claims"].append({k: conflict[k] for k in ("key", "scope", "outcome", "basis") if k in conflict})
    return item


def _attach(db, cards, limit):
    """첫 판단의 직접 전제를 한 단계만 펼친다. 이미 있는 같은 낱장도 사건 키를 보존한다."""
    root = cards[0]
    if root["match"].get("basis") not in ("synthesis", "hypothesis"):
        return False
    evidence = []
    seen = {r["id"]: r for r in cards}
    pinned = [r for r in cards if r.get("protected")]
    front = pinned or [root]
    omitted = False
    for r, edge in _neighbors(db, root["id"], root["match"]["event_key"], premises=True):
        node, key = r["id"], edge["to_key"]
        if len(evidence) >= 2:
            omitted = True
            break
        # 한 낱장의 서로 다른 사건 두 개도 카드 한 장과 근거 키 두 개로 전달한다.
        if not any(item["id"] == node for item in front):
            if len(front) >= limit:
                omitted = True
                break
            item = seen.get(node)
            if not item or item["match"]["event_key"] != key:
                item = _card(db, node, key, ["dependency"])
                if not item:
                    omitted = True
                    continue
            front.append(item)
        evidence.append(dict(id=node, event_key=key, direction="out", rel="dependency"))
    if evidence:
        root["evidence"] = evidence
        front_ids = {r["id"] for r in front}
        cards[:] = front + [r for r in cards if r["id"] not in front_ids]
    return omitted


def _fit(answer):
    def fits():
        return len(json.dumps(answer, ensure_ascii=False)) <= SEARCH_CHARS

    if fits():
        return answer
    answer.update(truncated=True, complete=False)
    answer["warnings"].append("detail_omitted")
    answer["omitted_terms"] = []
    for item in reversed(answer["items"]):
        item["matched"] = []
        item["claims"] = item["claims"][:1]
        item["match"].pop("text", None)
        if fits():
            return answer
    while len(answer["items"]) > 1 and not fits():
        answer["items"].pop()
    if not fits():
        answer["items"] = []
    return answer


def search(db, query, *, exclude="", limit=4, semantic_rows=(), status="off", relations=True, fast_path=False):
    lexical, details, omitted = _lexical(db, query, exclude)
    ranks = {}
    for i, node in enumerate(lexical[:RANK_LIMIT], 1):
        _, key, matched, protected, subject = details[node]
        ranks[node] = dict(lexical_rank=i, lexical_key=key, matched=matched, protected=protected, subject=subject)
    for node, key, revision in semantic_rows:
        if node == exclude:
            continue
        row = db.execute("SELECT revision FROM node WHERE id=? AND state IN ('active','conflict')", (node,)).fetchone()
        if not row or row["revision"] != revision or not _event(db, node, key):
            status = "indexing"
            continue
        entry = ranks.setdefault(node, {})
        entry.update(semantic_rank=1 + sum("semantic_rank" in v for v in ranks.values()), semantic_key=key)

    def score(node):
        r = ranks[node]
        return (not r.get("protected", False),
                -sum(1 / (60 + r[k]) for k in ("lexical_rank", "semantic_rank") if k in r),
                r.get("lexical_rank", RANK_LIMIT + 1), node)

    cards = []
    for node in sorted(ranks, key=score)[:limit]:
        r = ranks[node]
        key = r.get("lexical_key") or r["semantic_key"]
        channels = [k for k in ("lexical", "semantic") if r.get(k + "_key") == key]
        item = _card(db, node, key, channels, r.get("matched", ()))
        if item:
            item.update({k: v for k, v in r.items() if k.endswith("_rank") or k == "protected"})
            if r.get("semantic_key", key) != key:
                item["semantic_event_key"] = r["semantic_key"]
            cards.append(item)
    partial = status not in ("ok", "off")
    warnings = ["semantic_" + status] if partial else []
    more = False
    # 첫 판단이 질문의 주제일 때만 전제를 앞세운다: 정확 일치, 제목·찾는 말에 닿은 글자 일치, 의미 후보.
    # 약한 글자 일치로 오른 판단은 전제를 끌어오지 않고, 빠른 반환도 하지 않아 의미 후보를 보충받는다.
    root = ranks[cards[0]["id"]] if cards else {}
    if relations and (root.get("protected") or root.get("subject") or "semantic_rank" in root):
        try:
            more = _attach(db, cards, limit)
        except sqlite3.Error:
            partial = True
            warnings.append("relations_failed")
    resolved = bool(cards and (cards[0].get("protected") or cards[0].get("evidence")))
    for item in cards:
        item.pop("protected", None)
    truncated = bool(more or omitted or max(len(cards), len(ranks), len(lexical)) > limit)
    answer = _fit(result(items=cards[:limit], complete=not partial and not truncated,
                         omitted_terms=omitted, truncated=truncated, semantic_status=status, warnings=warnings))
    return (answer, resolved) if fast_path else answer
