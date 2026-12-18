"""단서 사건의 입력 계약과 현재 보기. 원문을 열거나 실행하지 않는다."""
import hashlib
import json
import re
import unicodedata
from datetime import datetime, timezone
from uuid import uuid4


class Refused(Exception):
    def __init__(self, status="invalid", **detail):
        self.status = status
        self.detail = detail


def require(ok, status="invalid", **detail):
    if not ok:
        raise Refused(status, **detail)


def uid():
    return uuid4().hex


def now():
    return datetime.now(timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def result(status="ok", items=None, **fields):
    return dict({"status": status, "items": items or [], "complete": status == "ok",
                 "truncated": False, "warnings": []}, **fields)


def string(value, limit=800):
    require(isinstance(value, str) and 0 < len(value.strip()) <= limit and len(value) <= limit
            and not any(ord(c) < 32 for c in value))
    return value


def key(value):
    require(re.fullmatch(r"[A-Za-z0-9_-]{1,96}", string(value, 96)))
    return value


def fields(obj, required, optional=""):
    require(isinstance(obj, dict) and set(required.split()) <= obj.keys()
            <= set((required + " " + optional).split()))


def request(value):
    require(isinstance(value, dict))
    raw = encode(value)
    require(len(raw.encode()) <= 16000)
    obj = json.loads(unicodedata.normalize("NFC", raw))
    op = string(obj.get("op"), 20)
    contracts = {
        "capture": ("key entry", "mode"), "append": ("key id expected_revision entry", ""),
        "read": ("id", "event_key cursor"), "expand": ("id", "event_key query"),
        "search": ("query", "mode"),
        "receipt": ("key operation", "id"),
    }
    require(op in contracts)
    required, optional = contracts[op]
    fields(obj, "op " + required, optional)
    require(obj.get("mode", "lexical") in ("lexical", "hybrid"))
    for name in obj.keys() - {"entry", "query", "cursor"}:
        key(obj[name])
    if "entry" in obj:
        require(isinstance(obj["entry"], dict))
    if "query" in obj:
        string(obj["query"], 300)
    if "cursor" in obj:
        string(obj["cursor"], 96 + 64 + 96 + 3 + 19)  # ID·판본·사건 키·구분자·SQLite offset
    if op == "receipt":
        require(obj["operation"] in ("capture", "append"))
        needed = set() if obj["operation"] == "capture" else {"id"}
        require(obj.keys() & {"id", "receipt_id"} == needed)
    return obj


RELATIONS = ("related", "part_of", "check_with", "alternative", "contradicts")
CLAIMS = ("capture", "claim", "observe")
BASIS = {"reported": "source text", "measured": "source text scope observed_at method",
         "synthesis": "text scope premises reason", "hypothesis": "text scope premises check"}


def reference(ref):
    fields(ref, "id event_key revision")
    for v in ref.values():
        key(v)


def validate(entry, capture=False, replacement=False):
    e = dict(entry)
    title = None
    if capture:
        title = string(e.pop("title", None), 120)
        require("kind" not in e)
        e["kind"] = "capture"
    kind = string(e.get("kind"), 16)
    if kind in ("capture", "claim"):
        require(capture == (kind == "capture"))
        basis = string(e.setdefault("basis", "reported"))
        require(basis in BASIS)
        fields(e, "kind basis " + BASIS[basis], "subject predicate cues" +
               (" scope" if basis == "reported" else ""))
    elif kind == "observe":
        fields(e, "kind scope observed_at outcome evidence text", "subject predicate cues via decision")
        require(e["outcome"] in ("pass", "fail", "inconclusive"))
        require(e.get("decision", "no_change") in ("applied", "avoided", "no_change"))
        e["basis"] = "observed"
    elif kind == "link":
        fields(e, "kind to rel reason basis_key", "to_key")
        require(e["rel"] in RELATIONS)
    elif kind == "revise":
        fields(e, "kind target_key reason evidence", "withdraw replacement")
        require(("withdraw" not in e and "replacement" in e) or
                (e.get("withdraw") is True and "replacement" not in e))
        if "replacement" in e:
            require(isinstance(e["replacement"], dict) and e["replacement"].get("kind") in ("claim", "observe"))
            e["replacement"] = validate(e["replacement"], replacement=True)
    elif kind == "summary":
        fields(e, "kind text basis_keys")
    elif kind == "ref":
        fields(e, "kind source", "text")
    elif kind == "retire":
        fields(e, "kind reason", "successor")
    else:
        raise Refused()
    for name, value in e.items():
        if name in ("premises", "cues", "basis_keys"):
            require(isinstance(value, list) and 1 <= len(value) <= 12)
            for v in value:
                if name == "cues":
                    string(v, 80)
                elif name == "basis_keys":
                    key(v)
                elif isinstance(v, dict) and set(v) == {"source"}:
                    key(v["source"])
                else:
                    reference(v)
            require(len(set(map(encode, value))) == len(value))
        elif name in ("source", "evidence", "to", "successor") or name.endswith("_key"):
            key(value)
        elif name not in ("withdraw", "replacement"):
            string(value)
    if "observed_at" in e:
        dt = datetime.fromisoformat(e["observed_at"].replace("Z", "+00:00"))
        require(dt.tzinfo and dt <= datetime.now(timezone.utc))
        e["observed_at"] = dt.astimezone(timezone.utc).isoformat()
    if title:
        e["title"] = title
    require(len(encode(e)) <= (1450 if replacement else 1850))
    return e


def sources(e):
    for name in ("source", "evidence"):
        if name in e:
            yield e[name]
    for ref in e.get("premises", []):
        if "source" in ref:
            yield ref["source"]
    if "replacement" in e:
        yield from sources(e["replacement"])


def effective(event):
    if "replacement" in event:
        return dict(event["replacement"], at=event["at"], key=event["key"])
    return event


def dependencies(node, event):
    e = event.get("replacement", event)
    for ref in e.get("premises", []):
        if "id" in ref:
            yield ref["id"], ref["event_key"]
    for k in e.get("basis_keys", []):
        yield node, k
    if "basis_key" in e:
        yield node, e["basis_key"]
    if "to_key" in e:
        yield e["to"], e["to_key"]


def project(events, blocked=(), subjects=None):
    """보존 이력과 현재 유효한 주장을 분리한다."""
    removed = {e["target_key"] for e in events if e["kind"] == "revise"}
    active = {}
    statuses = {}
    last_summary = None
    outcomes = {}
    duplicate = set()
    for row in events:
        e = effective(row)
        k = e["key"]
        if k in removed:
            statuses[k] = "revised"
        elif k in blocked or any(dep in removed or dep in blocked for dep in e.get("basis_keys", [])):
            statuses[k] = "needs_review"
        elif e["kind"] == "revise":
            statuses[k] = "withdrawal"
        else:
            if e["kind"] in CLAIMS + ("summary",) and last_summary:
                statuses[last_summary] = "stale"
                active.pop(last_summary, None)
                last_summary = None
            if e["kind"] == "summary":
                last_summary = k
            active[k] = e
            if e["kind"] == "observe" and e["outcome"] != "inconclusive":
                group = ((subjects or {}).get(k), e.get("subject"), e.get("predicate"), e["scope"],
                         e.get("basis_key"), e.get("decision") if "basis_key" in e else None)
                outcomes.setdefault(group, {}).setdefault(e["outcome"], []).append(k)
                identity = group, e["evidence"], e["outcome"]
                if identity in duplicate:
                    statuses[k] = "duplicate"
                duplicate.add(identity)
    claims = [e for e in active.values() if e["kind"] in CLAIMS]
    verified = [e["observed_at"] for e in claims if e["kind"] == "observe" and e["outcome"] != "inconclusive"]
    state = "active" if claims else "needs_review"
    conflicts = [g for g in outcomes.values() if len(g) > 1]
    if conflicts:
        state = "conflict"
        for group in conflicts:
            for keys in group.values():
                for key in keys:
                    statuses.setdefault(key, "conflict")
    if events[-1]["kind"] == "retire":
        state = "retired"
    # 후속 적용 기록이 원래 경험의 요약을 밀어내지 않는다.
    primary = [e for e in claims if not (e["kind"] == "observe" and "basis_key" in e)]
    summary = active.get(last_summary) or (primary[-1] if primary else {})
    text = summary.get("text", "")[:180]
    if conflicts:
        text = "같은 조건에서 통과와 실패가 모두 관측됨 · " + active[conflicts[0]["fail"][0]]["scope"][:120]
    return dict(active=active, statuses=statuses, state=state, summary=text,
                last_verified=max(verified, default=None), summary_stale=any(
                    e["kind"] == "summary" for e in events) and not last_summary)
