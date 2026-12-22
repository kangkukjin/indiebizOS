"""맥 로컬에서 관측한 LAN 목록과 카운터 차이. 원본 API 응답과 인증 정보는 저장하지 않는다."""
import http.client
import json
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from urllib.parse import urlsplit

from common.currency import bounded_selection
from common.value_semantics import text_match
from iptime_local import RouterError
from runtime_utils import get_base_path

DAY = 86400
INTERVAL = 300
RETENTION = 30
LABELS = {"baseline": "기준 기기", "new": "처음 관측", "return": "다시 등장",
          "left": "목록에서 사라짐", "changed": "주소·연결 변경", "restart": "다시 연결",
          "gap": "수집 공백", "resumed": "수집 재개", "observed": "재개 시 확인",
          "failed": "수집 실패", "blocked": "인증 중지", "network": "공유기 확인 불가"}


def folder():
    return get_base_path() / "data" / "part_state" / "iptime"


def mac(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{1,2}([:-][0-9a-fA-F]{1,2}){5}", value):
        return ":".join(part.zfill(2).upper() for part in value.replace("-", ":").split(":"))
    return None


def model(address):
    """인증 정보를 보내기 전 관리 화면의 제품 코드만 확인한다. 리다이렉트 금지."""
    url = urlsplit(address)
    cls = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    conn = cls(url.hostname, url.port, timeout=4)
    try:
        conn.request("GET", "/ui/")
        resp = conn.getresponse()
        if resp.status == 200:
            match = re.search(rb'\bproduct\s*:\s*"([A-Za-z0-9_-]+)"', resp.read(65536), re.I)
            if match:
                return match[1].decode("ascii")
    except (OSError, http.client.HTTPException):
        pass
    finally:
        conn.close()
    raise RouterError("ipTIME 관리 화면에서 모델을 확인할 수 없습니다.")


def _open():
    path = folder()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    file = path / "history.db"
    if not file.exists():
        file.touch(mode=0o600)
    db = sqlite3.connect(file, timeout=10)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS polls(t INTEGER PRIMARY KEY, state TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS samples(
            t INTEGER, mac TEXT, ip TEXT, name TEXT, interface TEXT, duration INTEGER,
            down_bytes INTEGER, up_bytes INTEGER, received INTEGER, sent INTEGER,
            PRIMARY KEY(t,mac));
        CREATE INDEX IF NOT EXISTS seen ON samples(mac,t);
        CREATE TABLE IF NOT EXISTS events(
            t INTEGER, event TEXT, mac TEXT, ip TEXT, name TEXT, interface TEXT, since INTEGER);
        CREATE INDEX IF NOT EXISTS recent ON events(t);
    """)
    return db


def _stamp(t):
    return datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds") if t else None


def _number(v):
    return v if type(v) is int and 0 <= v < 2**63 else None


def _difference(current, previous):
    if current is not None and previous is not None and current >= previous:
        return current - previous
    return None


def _save(db, now, state, rows):
    """한 번의 관측 전체를 한 트랜잭션으로 반영한다. 실패와 정상 빈 목록을 구별한다."""
    for table in ("polls", "samples", "events"):
        db.execute(f"DELETE FROM {table} WHERE t < ?", (now - RETENTION * DAY,))
    last = db.execute("SELECT * FROM polls ORDER BY t DESC LIMIT 1").fetchone()
    good = db.execute("SELECT max(t) FROM polls WHERE state='ok'").fetchone()[0]
    db.execute("INSERT INTO polls VALUES(?,?)", (now, state))

    def event(kind, row=None, since=None):
        fields = [row[k] if row else None for k in ("mac", "ip", "name", "interface")]
        db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?)", (now, kind, *fields, since))

    delayed = last and now - last["t"] > INTERVAL * 1.6
    if delayed:
        event("gap", since=last["t"])
    if state != "ok":
        if not last or last["state"] != state or delayed:
            event(state, since=good)
        return
    gap = delayed or (last and last["state"] != "ok")
    if gap:
        event("resumed", since=good)
    previous = {r["mac"]: r for r in db.execute("SELECT * FROM samples WHERE t=?", (good,))}
    for row in rows:
        key = row["mac"]
        old = previous.pop(key, None)
        received = sent = None
        if good is None:
            event("baseline", row)
        elif not old:
            seen = db.execute("SELECT 1 FROM samples WHERE mac=? LIMIT 1", (key,)).fetchone()
            event(("observed" if gap else "return") if seen else "new", row)
        elif gap:
            event("observed", row)
        else:
            restart = (row["duration"] is not None and old["duration"] is not None
                       and row["duration"] < old["duration"])
            if restart:
                event("restart", row)
            elif row["interface"] != old["interface"] or row["ip"] != old["ip"]:
                event("changed", row)
            if not restart and row["interface"] == old["interface"]:
                received = _difference(row["down_bytes"], old["down_bytes"])
                sent = _difference(row["up_bytes"], old["up_bytes"])
        db.execute("""INSERT INTO samples VALUES(:t,:mac,:ip,:name,:interface,:duration,
                      :down_bytes,:up_bytes,:received,:sent)""",
                   dict(row, t=now, received=received, sent=sent))
    if not gap:
        for row in previous.values():
            event("left", row, good)


def _clean(rows):
    devices = {}
    for row in rows:
        key = mac(row.get("mac"))
        if not key or key in devices:
            raise RouterError("기기 식별자를 확인할 수 없습니다.")
        if row.get("online") is False:
            continue
        devices[key] = dict(mac=key, ip=row.get("ip"), name=row.get("name"),
                            interface=row.get("bss") or row.get("port") or row.get("interface"),
                            **{k: _number(row.get(k)) for k in ("duration", "down_bytes", "up_bytes")})
    return list(devices.values())


def record(gateway, profile, client, read):
    try:
        pin = json.loads((folder() / "monitor.json").read_text())
        if not isinstance(pin, dict) or not all(pin.get(k) for k in ("address", "mac", "model")):
            raise ValueError
    except (OSError, ValueError):
        raise RouterError("먼저 맥에서 iptime_monitor.py로 자동 기록을 등록하세요.") from None
    now = int(time.time())
    with closing(_open()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        last = db.execute("SELECT * FROM polls ORDER BY t DESC LIMIT 1").fetchone()
        if last and last["state"] == "blocked" and pin.get("enabled_at", 0) <= last["t"]:
            raise RouterError("인증 중지 상태입니다. 계정 확인 후 기록을 다시 등록하세요.")
        if last and now - last["t"] < 60:
            return {"success": True, "recorded": False, "time": _stamp(last["t"])}
        state, rows = "network", []
        try:
            if mac(gateway) == pin["mac"]:
                settings = profile()
                address = settings["address"]
                if address == pin["address"] and model(address) == pin["model"]:
                    state = "blocked"
                    with client.Router(settings) as router:
                        state = "failed"
                        identity = router.call("product/info")
                        if isinstance(identity, dict) and mac(identity.get("mac")) == pin["mac"]:
                            rows = _clean(read(router, "devices", {}))
                            state = "ok"
                        else:
                            state = "blocked"
        except client.Rejected:
            pass  # 로그인 거절 시 재등록 전까지 정지한다.
        except RouterError:
            state = "failed"
        _save(db, now, state, rows)
    if state != "ok":
        raise RouterError(LABELS[state] + ". 접속 이력에서 확인하세요.")
    return {"success": True, "recorded": True, "time": _stamp(now), "devices": len(rows)}


def _usage(db, cutoff, query):
    grouped = {}
    matches = set()
    for r in db.execute("SELECT * FROM samples WHERE t>=? ORDER BY t", (cutoff,)):
        key = r["mac"]
        row = grouped.setdefault(key, {"mac": key, "first_seen": _stamp(r["t"]),
                                       "down_bytes": None, "up_bytes": None})
        if _matches(r, query):
            matches.add(key)
        if "last_seen" in row:
            for col, delta in (("down_bytes", "received"), ("up_bytes", "sent")):
                if r[delta] is not None:
                    row[col] = (row[col] or 0) + r[delta]
        row.update(ip=r["ip"], interface=r["interface"], last_seen=_stamp(r["t"]),
                   name=r["name"] or row.get("name"))
    for key in matches:
        row = grouped[key]
        row["traffic"] = " · ".join(
            f"{label} {row[k] / 1048576:.2f} MiB" if row[k] is not None else f"{label} 미측정"
            for label, k in (("수신", "down_bytes"), ("송신", "up_bytes")))
    return sorted((grouped[k] for k in matches), key=lambda r: (
        -(r["down_bytes"] or 0) - (r["up_bytes"] or 0), r["mac"]))


def _matches(row, query):
    return not query or any(text_match("contains", row[k], query) for k in ("mac", "ip", "name"))


def lookup(op, args):
    days, query = args.get("days", 1), args.get("query", "")
    if type(days) is not int or not 1 <= days <= RETENTION or not isinstance(query, str):
        raise RouterError("days는 1~30 정수, query는 IP·MAC·이름 검색 문자열입니다.")
    query = query.strip()
    cutoff = int(time.time()) - days * DAY
    if not (folder() / "history.db").is_file():
        return {"success": True, "items": [], "count": 0, "last_sample": None}
    with closing(_open()) as db:
        db.execute("BEGIN")
        last = db.execute("SELECT max(t) FROM polls WHERE state='ok'").fetchone()[0]
        if op == "usage":
            items = _usage(db, cutoff, query)
        else:
            items = []
            for row in db.execute("SELECT * FROM events WHERE t>=? ORDER BY t DESC,rowid DESC", (cutoff,)):
                if _matches(row, query):
                    r = dict(row)
                    r.update(time=_stamp(r.pop("t")), since=_stamp(r["since"]), label=LABELS[r["event"]])
                    items.append(r)
                    if len(items) > 300:
                        break
    return {"success": True, "items": items[:300], "count": min(len(items), 300),
            "last_sample": _stamp(last), **bounded_selection(None, 300, 300, len(items) > 300)}


def presence(args, registered):
    """기기마다 하루 한 줄 — 언제 공유기에 붙어 있었나. registered(): MAC → 이 몸에 등록된 기기."""
    start, before = args.get("start", ""), args.get("before", "")
    if not all(isinstance(v, str) and re.fullmatch(r"(\d{4}-\d{2}-\d{2})?", v) for v in (start, before)):
        raise RouterError("start와 before는 YYYY-MM-DD입니다. before 그날은 뺍니다.")
    if not (folder() / "history.db").is_file():
        return {"success": True, "items": [], "count": 0, "since": None, "last_sample": None}
    known = registered()
    with closing(_open()) as db:
        db.execute("BEGIN")
        first, last = db.execute("SELECT min(t), max(t) FROM polls WHERE state='ok'").fetchone()
        rows = db.execute("""SELECT mac, date(t,'unixepoch','localtime') AS day, min(t) AS first, max(t) AS last,
                count(*) AS seen, sum(received) AS down_bytes, sum(sent) AS up_bytes, max(nullif(name,'')) AS name
            FROM samples WHERE day >= ? AND day < ? GROUP BY mac, day ORDER BY day, mac""",
                          (start, before or "9999")).fetchall()
    items = []
    for r in rows:
        own = known.get(r["mac"]) or {}
        items.append({"device": own.get("device_id") or r["mac"], "kind": own.get("kind"),
                      "label": own.get("alias") or r["name"] or r["mac"], "day": r["day"],
                      "first": _stamp(r["first"]), "last": _stamp(r["last"]),
                      "minutes": r["seen"] * INTERVAL // 60, "down_bytes": r["down_bytes"], "up_bytes": r["up_bytes"]})
    since = _stamp(first)
    # 기록이 시작되기 전을 물었으면 0건이 "없었다"가 아니다.
    short = bool(start) and (since is None or start < since[:10])
    return {"success": True, "items": items, "count": len(items), "since": since, "last_sample": _stamp(last),
            **({"truncations": [{"scope": "selection", "reason": "retention", "limit": RETENTION,
                                 "retained": len(items)}]} if short else {})}
