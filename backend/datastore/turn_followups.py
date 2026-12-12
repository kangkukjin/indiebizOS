"""대화 DB에서 실행 대기와 배정을 한 트랜잭션에 묶는다. 실행 자체는 기존 서비스가 맡는다."""
import hashlib
import json


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS turn_followups(
        seq INTEGER PRIMARY KEY, sid TEXT NOT NULL, request_id TEXT NOT NULL,
        digest TEXT NOT NULL, revision INTEGER NOT NULL, parent TEXT NOT NULL,
        body TEXT NOT NULL, state TEXT NOT NULL, tid TEXT, UNIQUE(sid,request_id))""")
    conn.execute("CREATE INDEX IF NOT EXISTS followup_order ON turn_followups(sid,state,seq)")


def pending(conn, sid, revision):
    return [{"request_id": key, "after_turn_id": parent, "position": n, "state": state}
            for n, (key, parent, state) in enumerate(conn.execute(
                "SELECT request_id,parent,state FROM turn_followups WHERE sid=? AND revision=? "
                "AND state IN ('queued','held') ORDER BY seq", (sid, revision)), 1)]


def check(conn, sid, revision, key, digest, after, payload, claim):
    """BEGIN IMMEDIATE 안에서만 호출. 반환값 None이면 지금 턴을 연다."""
    old = conn.execute("SELECT * FROM turn_followups WHERE sid=? AND request_id=?", (sid, key)).fetchone()
    if old and (old['digest'] != digest or old['revision'] != revision):
        raise ValueError("요청 내용이나 대화 판본이 달라졌습니다.")
    if old and old['state'] == 'cancelled':
        return {"request_id": key, "state": "cancelled"}
    waiting = pending(conn, sid, revision)
    if old and not claim:
        return next(item for item in waiting if item['request_id'] == key)
    if not after:
        if waiting and waiting[0]['state'] == 'queued':
            raise ValueError("먼저 접수된 요청이 대기 중입니다.")
        return None
    if not key or not payload:
        raise ValueError("후속 요청 키와 내용이 필요합니다.")
    head = conn.execute("SELECT id,state FROM conversation_turns WHERE session_id=? "
                        "ORDER BY started_at DESC,id DESC LIMIT 1", (sid,)).fetchone()
    if claim:
        if not old or not waiting or waiting[0]['request_id'] != key or old['state'] != 'queued':
            raise ValueError("이미 처리되었거나 보류 중인 요청입니다.")
        if not head or head['id'] != old['parent'] or head['state'] != 'completed':
            raise ValueError("선행 작업의 완료를 확인하지 못했습니다.")
        return None
    if not head or head['id'] != after or head['state'] not in ('running', 'completed'):
        raise ValueError("선행 작업 상태가 바뀌었습니다. 확인 후 다시 보내주세요.")
    if waiting and waiting[0]['state'] == 'held':
        raise ValueError("보류된 요청을 먼저 확인해 주세요.")
    if head['state'] == 'completed' and not waiting:
        return None
    if any(not isinstance(doc, dict) or doc.get("filePath") for doc in payload.get("documents", [])):
        raise ValueError("경로로 연결한 문서는 작업이 끝난 뒤 다시 첨부해 주세요.")
    if len(waiting) >= 5:
        raise ValueError("대기 중인 요청이 많습니다. 작업이 끝난 뒤 보내주세요.")
    conn.execute("INSERT INTO turn_followups(sid,request_id,digest,revision,parent,body,state) "
                 "VALUES(?,?,?,?,?,?,'queued')", (sid, key, digest, revision, after, json.dumps(payload, ensure_ascii=False)))
    return pending(conn, sid, revision)[-1]


def assigned(conn, sid, revision, key, tid):
    conn.execute("UPDATE turn_followups SET tid=?,state='assigned' WHERE sid=? AND request_id=?",
                 (tid, sid, key))
    conn.execute("UPDATE turn_followups SET parent=? WHERE sid=? AND revision=? AND state='queued'",
                 (tid, sid, revision))


def close(conn, sid, tid, success):
    if not success:
        conn.execute("UPDATE turn_followups SET state='held' WHERE sid=? AND parent=? AND state='queued'",
                     (sid, tid))
    conn.execute("UPDATE turn_followups SET body='' WHERE sid=? AND tid=? AND state='assigned'", (sid, tid))


def next_request(store, binding):
    from conversation_sessions import connection
    import turn_checkpoints
    with connection(store.path) as conn:
        sid = binding.session_id
        store.require(conn, sid)
        rev = turn_checkpoints.revision(conn, sid)
        row = conn.execute("SELECT body FROM turn_followups WHERE sid=? AND revision=? AND parent=? "
                           "AND state='queued' ORDER BY seq LIMIT 1", (sid, rev, binding.turn_id)).fetchone()
        return json.loads(row[0]) if row else None


def cancel(store, sid, key):
    from conversation_sessions import connection
    import turn_checkpoints
    with connection(store.path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        store.require(conn, sid)
        params = sid, turn_checkpoints.revision(conn, sid), key
        changed = conn.execute("UPDATE turn_followups SET state='cancelled',body='' "
                               "WHERE sid=? AND revision=? AND request_id=? AND state IN ('queued','held')",
                               params).rowcount
        row = conn.execute("SELECT tid FROM turn_followups WHERE sid=? AND revision=? AND request_id=?",
                           params).fetchone()
        return {"cancelled": bool(changed), "turn_id": row[0] if row else None}


def hold(store, binding):
    from conversation_sessions import connection
    with connection(store.path) as conn:
        close(conn, binding.session_id, binding.turn_id, False)
