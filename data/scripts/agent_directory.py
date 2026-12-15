"""Private external agent directory. JSON stdin/stdout, no address-book integration."""
import hashlib
import http.client
import ipaddress
import json
import os
import socket
import sqlite3
import ssl
import sys
import time
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import web_ai_chat
from adot_chat import SITE as ADOT
from eeum_chat import SITE as EEUM

# 연락처나 명함에 적힌 경로를 실행하지 않는다. 검토한 웹 채팅 어댑터만 결속한다.
WEB_SITES = {site.contact: site for site in (ADOT, EEUM)}
HOME = Path.home() / ".indiebiz" / "agent-directory"
STATES = ("후보", "신뢰", "중지")
PROFILE = ("name", "work", "scope", "fee", "region", "source", "caution")
EDITABLE = (*PROFILE, "relation", "note")
REQUEST = ("id", "request_key", "text", "purpose", "disclosure")
PARAMS = {
    "import": ("rows",),
    "add": (*PROFILE, "card_url", "contact"),
    "search": ("query", "fee", "region", "relation", "advantage_only"),
    "detail": ("id",),
    "edit": ("id", "revision", *EDITABLE),
    "refresh": ("id",),
    "record": ("id", "note", "request_key", "verdict", "cost", "purpose", "cue", "comparison"),
    "preview": REQUEST,
    "send": (*REQUEST, "confirmation", "authorization"),
    "poll": ("request_key",),
    "receipt": ("request_key",),
}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False)


def digest(obj):
    return hashlib.sha256(dump(obj).encode()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def field(args, key, required=False):
    val = args.get(key, "")
    require(isinstance(val, str) and len(val) <= 16000, f"{key} 문자열을 확인하세요.")
    require(not required or val.strip(), f"{key} 값이 필요합니다.")
    return val.strip()


def address(url):
    require(url.isascii() and not any(ord(c) <= 32 or ord(c) == 127 for c in url)
            and not set(url).intersection("@?#\\%"), "공개 HTTPS 주소를 확인하세요.")
    p = urlsplit(url)
    host = p.hostname
    require(p.scheme == "https" and host and p.port in (443, None)
            and p.netloc.lower() in (host, host + ":443")
            and "." in host and not host.endswith(".")
            and not set(p.path.split("/")).intersection({".", ".."}),
            "인증·쿼리가 없는 HTTPS 기본 포트만 지원합니다.")
    return "https://" + host + (p.path or "/")


def exchange(url, payload=None):
    """Resolve once, connect to a public IP, verify TLS using the original host."""
    p = urlsplit(address(url))
    hosts = socket.getaddrinfo(p.hostname, 443, type=socket.SOCK_STREAM)
    for *_, addr in hosts:
        ip = ipaddress.ip_address(addr[0])
        require(ip.is_global and not ip.is_multicast and not ip.is_reserved,
                "공개 인터넷 주소만 지원합니다.")
    # Prefer IPv4 on hosts without a default IPv6 route. Never replay POST.
    target = min(hosts, key=lambda h: h[0] != socket.AF_INET)[4][0]
    ctx = ssl.create_default_context()
    with closing(http.client.HTTPSConnection(p.hostname, timeout=15, context=ctx)) as conn:
        with socket.create_connection((target, 443), timeout=10) as raw:
            conn.sock = ctx.wrap_socket(raw, server_hostname=p.hostname)
            headers = {"Accept": "application/json", "User-Agent": "AgentDirectory/1"}
            body = None
            if payload is not None:
                headers.update({"Content-Type": "application/json", "A2A-Version": "0.3"})
                body = dump(payload).encode()
            conn.request("POST" if body else "GET", p.path, body, headers)
            with conn.getresponse() as resp:
                require(resp.status == 200, f"HTTP {resp.status} · 이동·인증·결제 미지원")
                data = resp.read(262145)
                require(len(data) <= 262144, "응답이 256 KiB를 초과했습니다.")
                result = json.loads(data)
                require(isinstance(result, dict), "JSON 객체가 필요합니다.")
                dump(result).encode()
                return result


def endpoint(card_url, card):
    require(not any(card.get(k) for k in ("security", "securityRequirements", "authentication"))
            and not any(s.get("security") or s.get("securityRequirements") for s in card["skills"]),
            "인증 필요 명함은 자동 의뢰할 수 없습니다.")
    options = list(card.get("supportedInterfaces") or [])
    if card.get("url"):
        options.append(dict(url=card["url"], protocolVersion=card.get("protocolVersion"),
                            protocolBinding=card.get("preferredTransport", "JSONRPC")))
    for o in options:
        if o.get("protocolVersion") in ("0.3", "0.3.0") and o.get("protocolBinding") == "JSONRPC":
            url = address(o["url"])
            if urlsplit(url).hostname == urlsplit(card_url).hostname:
                return url
    raise ValueError("같은 호스트의 A2A 0.3 JSONRPC 주소가 없습니다.")


def open_db(folder):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / "directory.sqlite3"
    require(not folder.is_symlink() and not path.is_symlink(), "원장 링크를 허용하지 않습니다.")
    if os.name == "posix":
        require(folder.stat().st_uid == os.getuid() and not folder.stat().st_mode & 0o077,
                "개인 원장 폴더 권한을 확인하세요.")
    db = sqlite3.connect(path, timeout=8)
    db.row_factory = sqlite3.Row
    db.executescript("""
    PRAGMA foreign_keys=ON;
    CREATE TABLE IF NOT EXISTS agents(
        id INTEGER PRIMARY KEY, identity TEXT UNIQUE NOT NULL, card_url TEXT, contact TEXT,
        profile TEXT NOT NULL, created TEXT NOT NULL, revision INTEGER DEFAULT 1,
        relation TEXT DEFAULT '후보', note TEXT DEFAULT '', checked TEXT DEFAULT '',
        verified TEXT DEFAULT '', problem TEXT DEFAULT '', card TEXT DEFAULT '',
        changed INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS history(
        seq INTEGER PRIMARY KEY, agent INTEGER REFERENCES agents(id), stamp TEXT,
        kind TEXT, info TEXT, origin TEXT UNIQUE);
    CREATE INDEX IF NOT EXISTS by_agent ON history(agent,seq);
    CREATE TABLE IF NOT EXISTS requests(
        request_key TEXT PRIMARY KEY, agent INTEGER REFERENCES agents(id), fingerprint TEXT, input_digest TEXT,
        created TEXT, updated TEXT, endpoint TEXT, purpose TEXT, disclosure TEXT,
        authorization TEXT, state TEXT, task TEXT DEFAULT '', seconds REAL, result TEXT DEFAULT '',
        problem TEXT DEFAULT '', version TEXT);
    """)
    return db


def log(db, agent, kind, info, origin=None, stamp=None):
    db.execute("""INSERT INTO history(agent,stamp,kind,info,origin) VALUES(?,?,?,?,?)
                  ON CONFLICT(origin) DO NOTHING""", (agent, stamp or now(), kind, dump(info), origin))


def add(db, args):
    profile = {key: field(args, key, key in ("name", "work")) for key in PROFILE}
    profile["fee"] = profile["fee"] or "미확인"
    url = field(args, "card_url")
    contact = field(args, "contact")
    if url:
        url = address(url)
    require(not (url and contact in WEB_SITES), "웹 드라이버와 A2A 명함은 별도 연락처로 등록하세요.")
    identity = url or contact or profile["source"]
    require(identity, "명함·연락 경로·출처 중 하나가 필요합니다.")
    cur = db.execute("""INSERT INTO agents(identity,card_url,contact,profile,created)
                       VALUES(?,?,?,?,?) ON CONFLICT(identity) DO NOTHING""",
                     (identity, url, contact, dump(profile), now()))
    aid = db.execute("SELECT id FROM agents WHERE identity=?", (identity,)).fetchone()[0]
    if cur.rowcount:
        log(db, aid, "최초 등록", profile)
    return aid, bool(cur.rowcount)


def import_rows(db, rows):
    require(isinstance(rows, list) and rows, "기존 목록의 items가 필요합니다.")
    added = 0
    for r in rows:
        aid, created = add(db, dict(name=r["이름"], work=r["업무"], scope=r["범위"],
                                    region=", ".join(r["지원지역"] or []), fee=r["요금"],
                                    source=r["등록정보"], card_url=r["명함"], caution=r["확인사항"]))
        added += created
        log(db, aid, "이전 출처", {"근거": r["근거"], "출처": r["등록정보"]},
            "source:" + digest([aid, r["등록정보"], r["근거"]]))
        for test in r["시험"]:
            log(db, aid, "이전 시험", test, "past:" + digest([aid, test]), test["날짜"])
    return {"items": [], "added": added, "count": len(rows)}


def get_agent(db, aid):
    require(type(aid) is int, "정수 id가 필요합니다.")
    row = db.execute("SELECT * FROM agents WHERE id=?", (aid,)).fetchone()
    require(row, "등록되지 않은 id입니다.")
    a = dict(row)
    a.update(json.loads(a.pop("profile")))
    a["card"] = json.loads(a["card"]) if a["card"] else {}
    return a


def describe(db, aid, detail=False):
    a = get_agent(db, aid)
    kind_filter = "" if detail else "AND kind IN ('이전 시험','경험')"
    history = [dict(x) for x in db.execute(
        f"SELECT seq,stamp,kind,info FROM history WHERE agent=? {kind_filter} ORDER BY seq DESC", (aid,))]
    fields = "*" if detail else "state,updated,request_key,version"
    runs = [dict(x) for x in db.execute(
        f"SELECT {fields} FROM requests WHERE agent=? ORDER BY rowid DESC", (aid,))]
    past = [h for h in history if h["kind"] == "이전 시험"]
    reviews = [h for h in history if h["kind"] == "경험"]
    site = web_site(a)
    current_version = digest(vars(site) if site else a["card"])
    received = {r["request_key"] for r in runs
                if r["state"] == "received" and r["version"] == current_version}
    comparisons = []
    for h in reviews:
        review = json.loads(h["info"])
        if review.get("cue"):
            comparisons.append({"seq": h["seq"], "cue": review["cue"], "verdict": review["verdict"],
                                "comparison": review["comparison"], "stamp": h["stamp"],
                                "current_receipt": review["request_key"] in received})
    a["comparisons"] = comparisons
    card = a.pop("card")
    a.update(transport="browser" if site else "a2a" if a["card_url"] else "manual",
             driver=site.name if site else "", previous=len(past), requests=len(runs), reviews=len(reviews),
             replies=sum(r["state"] == "received" for r in runs),
             last_reply=max((r["updated"] for r in runs if r["state"] == "received"), default=""),
             last_state=runs[0]["state"] if runs else "",
             lesson=json.loads(reviews[0]["info"])["note"] if reviews else "",
             provider=card.get("name", ""), description=card.get("description", ""),
             version=card.get("version", ""), skills=", ".join(s["name"] for s in card.get("skills", [])),
             check=f"웹 대화 · {site.name}" if site else a["problem"] or ("변경 · 재검토 필요" if a["changed"] else
                                   ("명함 확인" if card else "명함 미확인")))
    if detail:
        for h in history:
            if h["kind"] in ("이전 시험", "경험"):
                data = json.loads(h["info"])
                h["summary"] = data.get("note") or data.get("결과", "")
                h["context"] = data.get("입력") or data.get("purpose", "")
                if h["kind"] == "경험" and data.get("cue"):
                    h["context"] = f'{data["cue"]} · {data["verdict"]} · {h["context"]}'
                    h["summary"] += " / " + data["comparison"]
        a.update(card=card, history=history, runs=runs,
                 items=[h for h in history if h["kind"] in ("이전 시험", "경험")])
    return a


def search(db, args):
    terms = field(args, "query").casefold().split()
    advantage_only = args.get("advantage_only", False)
    require(type(advantage_only) is bool and (not advantage_only or terms),
            "이점을 확인한 후보를 찾을 때는 비교한 업무명을 query에 적으세요.")
    fee, region, relation = [field(args, k) for k in ("fee", "region", "relation")]
    rows = []
    for row in db.execute("SELECT id FROM agents ORDER BY id"):
        a = describe(db, row[0])
        if (fee and a["fee"] != fee) or (region and region.casefold() not in a["region"].casefold()):
            continue
        if (a["relation"] != relation if relation else a["relation"] == "중지"):
            continue
        text = " ".join(str(a[k]) for k in (*EDITABLE, "contact", "skills", "description", "lesson"))
        if terms:
            old = db.execute("SELECT info FROM history WHERE agent=? AND kind IN ('경험','이전 시험')",
                             (a["id"],))
            text += " " + " ".join(h[0] for h in old)
        if all(t in text.casefold() for t in terms):
            # 같은 상대의 다른 업무에서 얻은 장점을 옮기지 않는다.
            if terms:
                a["comparisons"] = [c for c in a["comparisons"]
                                    if all(t in (c["cue"] + " " + a["name"]).casefold() for t in terms)]
            if advantage_only:
                exact = [c for c in a["comparisons"] if c["cue"].casefold().split() == terms]
                if (not exact or exact[0]["verdict"] != "이점 확인" or not exact[0]["current_receipt"]
                        or a["relation"] == "중지" or a["fee"] != "무료" or a["problem"] or a["changed"]):
                    continue
                a["comparisons"] = exact
            latest = {}
            for c in a["comparisons"]:
                latest.setdefault(" ".join(c["cue"].casefold().split()), c)
            a["fit"] = " · ".join(f'{c["cue"]} ({c["verdict"]})' for c in list(latest.values())[:3])
            rows.append(a)
    return {"items": rows, "count": len(rows)}


def edit(db, a, args):
    profile = {k: field(args, k, k in ("name", "work", "fee")) if k in args else a[k]
               for k in PROFILE}
    relation = field(args, "relation") if "relation" in args else a["relation"]
    note = field(args, "note") if "note" in args else a["note"]
    require(relation in STATES and (relation == "후보" or note), "신뢰 범위나 중지 사유를 적으세요.")
    require(relation != "신뢰" or not a["changed"] or ("fee" in args and "note" in args),
            "변경된 명함의 업무·요금과 신뢰 범위를 재검토하세요.")
    checked = "fee" in args and "note" in args
    cur = db.execute("""UPDATE agents SET profile=?,relation=?,note=?,revision=revision+1,
                        changed=CASE WHEN ? THEN 0 ELSE changed END WHERE id=? AND revision=?""",
                     (dump(profile), relation, note, checked, a["id"], args.get("revision")))
    require(cur.rowcount, "목록을 다시 열고 최신 판본에서 수정하세요.")
    log(db, a["id"], "정보 수정", {**profile, "relation": relation, "note": note})


def read_card(url):
    card = exchange(url)
    field(card, "name", True)
    field(card, "version")
    field(card, "description")
    require(isinstance(card.get("skills"), list) and all(isinstance(s, dict) and
            field(s, "name", True) for s in card["skills"]), "명함 skills를 확인하세요.")
    return card


def refresh(db, a):
    require(a["card_url"], "명함 주소가 없습니다.")
    stamp = now()
    try:
        card = read_card(a["card_url"])
    except Exception as exc:
        problem = str(exc)[:300]
        db.execute("UPDATE agents SET checked=?,problem=?,revision=revision+1 WHERE id=?",
                   (stamp, problem, a["id"]))
        log(db, a["id"], "명함 확인 실패", {"problem": problem})
        db.commit()
        raise
    changed = bool(a["card"] and card != a["card"])
    if card != a["card"]:
        log(db, a["id"], "명함 변경" if changed else "명함 확인", card)
    db.execute("""UPDATE agents SET checked=?,verified=?,problem='',card=?,revision=revision+1,
                  changed=max(changed,?),relation=CASE WHEN ? THEN '후보' ELSE relation END
                  WHERE id=?""", (stamp, stamp, dump(card), changed, changed, a["id"]))


def receipt(db, key):
    r = db.execute("SELECT * FROM requests WHERE request_key=?", (key,)).fetchone()
    require(r, "해당 요청 키가 없습니다.")
    return dict(r)


def web_site(a):
    return WEB_SITES.get(a["contact"]) if not a["card_url"] else None


def check_terms(a):
    require(a["fee"] == "무료" and a["relation"] != "중지" and not a["changed"]
            and not a["problem"], "무료 조건·관계 상태를 확인하세요.")


def direct_chat(site, *, readers=None):
    """단독 호출도 내 연락처에 저장한 중지·요금 변경을 존중한다."""
    args = json.load(sys.stdin)
    try:
        if (HOME / "directory.sqlite3").exists():
            with closing(open_db(HOME)) as db:
                row = db.execute("SELECT id FROM agents WHERE identity=?", (site.contact,)).fetchone()
                if row:
                    check_terms(get_agent(db, row[0]))
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(dump(web_ai_chat.failure(site, "DIRECTORY_CHECK", str(exc), [], False)))
        return
    op = args.pop("op", "ask") if readers and isinstance(args, dict) else "ask"
    if op != "ask" and (not isinstance(op, str) or op not in readers):
        print(dump(web_ai_chat.failure(site, "INVALID_INPUT", "지원하지 않는 op입니다.", [], False)))
        return
    print(dump(web_ai_chat.run(site, args, reader=(readers or {}).get(op))))


def preview(a, args):
    check_terms(a)
    require(args.get("disclosure") in ("합성", "공개"), "공개 또는 합성 자료만 지원합니다.")
    site = web_site(a)
    if site:
        url = site.home
        version = digest(vars(site))
    else:
        require(a["card"], "확인한 명함 또는 지원하는 웹 드라이버가 필요합니다.")
        url = endpoint(a["card_url"], a["card"])
        version = digest(a["card"])
    text = field(args, "text", True)
    require(text == args["text"], "전송문 앞뒤 공백을 제거한 뒤 다시 확인하세요.")
    key = field(args, "request_key", True)
    purpose = field(args, "purpose", True)
    info = dict(id=a["id"], name=a["name"], endpoint=url, request_key=key, text=text,
                purpose=purpose, disclosure=args["disclosure"], revision=a["revision"],
                version=version)
    return {**info, "confirmation": digest(info)}


def parse_reply(reply, rpc_id, task):
    require(reply.get("jsonrpc") == "2.0" and reply.get("id") == rpc_id, "응답 ID 불일치")
    if "error" in reply:
        return "rpc_error", task, dump(reply["error"])
    result = reply["result"]
    if result.get("kind") == "message":
        require(not task and result.get("role") == "agent", "예상하지 못한 메시지")
        groups = [result]
        state = "completed"
    else:
        require(result.get("kind") == "task" and field(result, "id", True)
                and (not task or task == result["id"]), "작업 ID 불일치")
        task = result["id"]
        state = result["status"]["state"]
        require(state in ("submitted", "working", "completed", "failed", "canceled",
                          "rejected", "input-required", "auth-required", "unknown"), "작업 상태 불명")
        groups = result.get("artifacts", [])
        if result["status"].get("message"):
            groups = [*groups, result["status"]["message"]]
    parts = [p for group in groups for p in group.get("parts", [])]
    text = "\n".join(p["text"] if p.get("kind") == "text" else dump(p["data"])
                     for p in parts if p.get("kind") in ("text", "data"))
    if state == "completed":
        state = "received" if text.strip() else "empty"
    return state, task, text


def transmit(db, r, text=None, *, site=None):
    task = r["task"]
    start = time.monotonic()
    problem = ""
    try:
        if site:
            reply = web_ai_chat.run(site, {"prompt": text})
            if reply["success"] and reply["verified"]:
                state, result = "received", reply["answer"]
            else:
                state = "unknown" if reply["submission_unknown"] else "failed"
                result, problem = "", reply["error"]
        else:
            rpc_id = uuid.uuid4().hex
            payload = {"jsonrpc": "2.0", "id": rpc_id, "method": "tasks/get", "params": {"id": task}}
            if not task:
                payload.update(method="message/send", params={"message": {
                    "kind": "message", "role": "user", "messageId": rpc_id,
                    "parts": [{"kind": "text", "text": text}]}})
            reply = exchange(r["endpoint"], payload)
            state, task, result = parse_reply(reply, rpc_id, task)
    except Exception as exc:
        state, result, problem = "unknown", r["result"], str(exc)[:300]
    elapsed = round(time.monotonic() - start, 3)
    db.execute("""UPDATE requests SET updated=?, state=?,task=?,result=?,problem=?,
                  seconds=coalesce(seconds,?) WHERE request_key=?""",
               (now(), state, task, result, problem, elapsed, r["request_key"]))
    return receipt(db, r["request_key"])


def record(db, a, args, folder):
    review = {k: field(args, k, k == "note") for k in PARAMS["record"] if k != "id"}
    key, cue = review["request_key"], review.pop("cue")
    comparison = review.pop("comparison")
    if key:
        run = receipt(db, key)
        require(run["agent"] == a["id"], "다른 상대의 요청 키입니다.")
    if review["verdict"] == "이점 확인":
        require(cue and comparison, "비교한 업무와 차이가 필요합니다.")
    if cue or comparison:
        require(cue and len(cue) <= 80 and cue.isprintable() and comparison,
                "업무 단서(한 줄 80자 이내)와 자체 처리 대비 차이를 함께 적으세요.")
        require(review["verdict"] in ("이점 확인", "이점 없음", "판단 보류"), "비교 판정을 선택하세요.")
        if review["verdict"] == "이점 확인":
            require(key and run["state"] == "received", "이점 확인에는 수신한 의뢰의 요청 키가 필요합니다.")
        review.update(cue=cue, comparison=comparison)
    ref = "review:" + digest([a["id"], review]) if key or cue else None
    log(db, a["id"], "경험", review, ref)
    if not cue:
        return {}
    # 원장이 정본이다. 색인 장애 시 같은 기록을 다시 제출하면 해당 경험만 재연결한다.
    row = db.execute("SELECT seq,stamp,info FROM history WHERE origin=? AND agent=?",
                     (ref, a["id"])).fetchone()
    db.commit()
    try:
        from agent_review_clue import link_review
        site = web_site(a)
        return {"clue_saved": link_review(a["id"], row, site.name if site else "외부 AI",
                                          local_dir=None if folder == HOME else folder)}
    except Exception:
        return {"clue_saved": False, "warning": "경험은 저장됐습니다. 같은 record로 단서 연결만 재시도하세요."}


def dispatch(db, args, folder):
    op = args["op"]
    require(op in PARAMS, "지원하지 않는 op입니다.")
    extra = set(args) - {"op", *PARAMS[op]}
    require(not extra, f"지원하지 않는 인자 {sorted(extra)}")
    if op in ("search", "detail", "preview"):
        db.execute("BEGIN")
    if op == "search":
        return search(db, args)
    key = field(args, "request_key")
    if op == "receipt":
        return {"items": [receipt(db, key)]}
    if op not in ("detail", "preview"):
        db.execute("BEGIN IMMEDIATE")
    if op == "import":
        return import_rows(db, args.get("rows"))
    if op == "add":
        aid, created = add(db, args)
        return {"items": [describe(db, aid)], "added": created,
                "message": "후보 등록 완료" if created else "기존 항목을 유지했습니다."}
    if op == "poll":
        r = receipt(db, key)
        require(r["task"] and r["state"] in ("submitted", "working", "unknown"),
                "조회할 진행 중 작업이 없습니다.")
        a = get_agent(db, r["agent"])
        require(a["relation"] != "중지" and digest(a["card"]) == r["version"],
                "중지 또는 명함 변경")
        return {"items": [transmit(db, r)]}
    a = get_agent(db, args["id"])
    if op == "edit":
        edit(db, a, args)
    elif op == "record":
        linked = record(db, a, args, folder)
        return {"items": [describe(db, a["id"])], "message": "경험을 저장했습니다.", **linked}
    elif op in ("refresh", "preview", "send"):
        require(a["relation"] != "중지", "사용 중지된 상대입니다.")
        if op == "refresh":
            require(a["card_url"], "A2A 명함 주소가 없습니다.")
            refresh(db, a)
        else:
            if op == "send" and db.execute("SELECT 1 FROM requests WHERE request_key=?", (key,)).fetchone():
                old = receipt(db, key)
                require(old["fingerprint"] == args.get("confirmation")
                        and old["agent"] == a["id"] and old["purpose"] == args["purpose"]
                        and old["disclosure"] == args["disclosure"]
                        and old["input_digest"] == digest(args["text"]), "이미 사용된 요청 키입니다.")
                return {"items": [old], "replayed": True}
            info = preview(a, args)
            if op == "preview":
                return {"items": [info]}
            auth = field(args, "authorization", True)
            require(args.get("confirmation") == info["confirmation"], "전송 전 검토한 내용과 다릅니다.")
            site = web_site(a)
            if not site:
                refresh(db, a)
            if get_agent(db, a["id"])["card"] != a["card"]:
                db.commit()
                raise ValueError("명함 변경 감지. 새 명함을 재검토하세요.")
            stamp = now()
            db.execute("""INSERT INTO requests(request_key,agent,fingerprint,created,updated,
                          endpoint,purpose,disclosure,authorization,state,version,input_digest)
                          VALUES(?,?,?,?,?,?,?,?,?,'unknown',?,?)""",
                       (key, a["id"], info["confirmation"], stamp, stamp, info["endpoint"],
                        info["purpose"], info["disclosure"], auth, info["version"], digest(info["text"])))
            db.commit()  # No resend after a crash or timeout.
            return {"items": [transmit(db, receipt(db, key), info["text"], site=site)], "replayed": False}
    if op in ("edit", "refresh"):
        return {"items": [describe(db, a["id"])], "message": "저장했습니다."}
    return describe(db, a["id"], detail=True)


def run(args, folder=HOME):
    with closing(open_db(folder)) as db, db:
        return dispatch(db, args, folder)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        print(dump(run(json.load(sys.stdin))))
    except Exception as exc:
        print(dump({"success": False, "error": str(exc) or type(exc).__name__}))
