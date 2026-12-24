"""회원 대화창 접수·대기 기록. 원문은 같은 회원 DB의 conversations에서만 찾는다.

접수(요청 키·대기·정정)는 여기서, 턴의 실행 사건과 다음 턴으로의 인계는 같은 DB 의 턴 원장
(conversation_sessions)에서 맡는다. 두 기록은 같은 턴 번호를 쓴다."""
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager

import member_home

_PROCESS = uuid.uuid4().hex


@contextmanager
def journal(member):
    with member_home.talk_database(member) as db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS talk_receipts(
            seq INTEGER PRIMARY KEY, device TEXT, chat TEXT, request TEXT, digest TEXT,
            turn TEXT UNIQUE, task TEXT, state TEXT, process TEXT, created REAL, payload TEXT,
            attachments INTEGER, image_read INTEGER DEFAULT 0, notice TEXT DEFAULT '',
            UNIQUE(device,chat,request))""")
        if 'files' not in {column[1] for column in db.execute("PRAGMA table_info(talk_receipts)")}:
            # 턴이 회원 폴더에 놓은 파일(경로·지문) — 요청한 쪽이 그 턴의 결과물만 골라 받는다(2026-12-24).
            db.execute("ALTER TABLE talk_receipts ADD COLUMN files TEXT DEFAULT ''")
        db.execute("CREATE INDEX IF NOT EXISTS talk_recent ON talk_receipts(device,chat,seq)")
        db.execute("CREATE INDEX IF NOT EXISTS talk_execution ON talk_receipts(chat,task)")
        db.execute("BEGIN IMMEDIATE")
        for row in db.execute("SELECT * FROM talk_receipts WHERE state='running' AND process!=?", (_PROCESS,)):
            done = answer(db, row)
            db.execute("UPDATE talk_receipts SET state=?,payload='' WHERE seq=?",
                       ('completed' if done else 'interrupted', row['seq']))
        db.execute("UPDATE talk_receipts SET state='held' WHERE state='queued' AND process!=?", (_PROCESS,))
        yield db


def answer(db, row):
    result = db.execute("SELECT assistant FROM talk_answers WHERE id=? AND task_id=?",
                        (row['task'], row['chat'])).fetchone()
    return result[0] if result else ''


def pending(db, device, chat):
    return [{"request_id": key, "state": state, "position": i} for i, (key, state) in enumerate(
        db.execute("SELECT request,state FROM talk_receipts WHERE device=? AND chat=? "
                   "AND state IN ('queued','held') ORDER BY seq", (device, chat)), 1)]


def stop_receipt(db, device, chat, turn):
    db.execute("UPDATE talk_receipts SET state='cancelled',payload='' WHERE turn=?", (turn,))
    # 취소한 턴 아래에서 기다리던 일반 후속 요청만 보류한다.
    db.execute("UPDATE talk_receipts SET state='held' WHERE device=? AND chat=? AND state='queued'",
               (device, chat))


def admit(db, device, chat, key, digest, after, prepare, replace=""):
    old = db.execute("SELECT * FROM talk_receipts WHERE device=? AND chat=? AND request=?",
                     (device, chat, key)).fetchone()
    if old:
        if old['digest'] != digest:
            raise ValueError("같은 요청 키로 다른 내용을 보낼 수 없습니다.")
        if old['state'] in ('queued', 'held'):
            return next(item for item in pending(db, device, chat) if item['request_id'] == key), None
        return {"turn_id": old['turn'] or "", "state": old['state']}, None
    active = db.execute("SELECT * FROM talk_receipts WHERE device=? AND state='running'", (device,)).fetchone()
    if replace:
        # 취소와 새 영수증은 같은 트랜잭션이다. 분류 중 끝난 턴을 다른 턴으로 바꾸지 않는다.
        target = db.execute("SELECT * FROM talk_receipts WHERE device=? AND chat=? AND turn IS NOT NULL "
                            "ORDER BY seq DESC LIMIT 1", (device, chat)).fetchone()
        if (not target or target['turn'] != replace or not target['request'].startswith('voice-')
                or target['attachments'] or target['state'] not in ('running', 'completed', 'waiting_input')
                or (active and active['turn'] != replace)):
            raise ValueError("정정할 음성 요청이 바뀌었습니다. 상태를 확인해 주세요.")
        if active:
            stop_receipt(db, device, chat, replace)
            active = None
    if active and (active['turn'] != after or active['chat'] != chat):
        raise ValueError("앞 요청이 아직 진행 중입니다.")
    if after and not active:
        prev = db.execute("SELECT turn,state FROM talk_receipts WHERE device=? AND chat=? "
                          "AND turn IS NOT NULL ORDER BY seq DESC LIMIT 1", (device, chat)).fetchone()
        if not prev or prev['turn'] != after or prev['state'] not in ('completed', 'waiting_input'):
            raise ValueError("선행 작업이 바뀌었습니다. 상태를 확인해 주세요.")
    if active and len(pending(db, device, chat)) >= 5:
        raise ValueError("대기 중인 요청이 많습니다.")
    payload = prepare()
    tid = None if active else uuid.uuid4().hex
    state = 'queued' if active else 'running'
    db.execute("""INSERT INTO talk_receipts(device,chat,request,digest,turn,state,process,created,payload,attachments)
        VALUES(?,?,?,?,?,?,?,?,?,?)""", (device, chat, key, digest, tid, state, _PROCESS, time.time(),
                                         json.dumps(payload, ensure_ascii=False), payload['count']))
    if active:
        return pending(db, device, chat)[-1], None
    return {"turn_id": tid, "state": state}, payload


def finish(row, result, allowed):
    """실행 종료와 다음 한 건 배정을 원자적으로 잇는다."""
    device, chat = row["device"], row["conversation"]
    with journal(row['member']) as db:
        task = result.get('task_id')
        notice = row['response'] if row['state'] == 'failed' else ''
        if not task and row['state'] in ('completed', 'waiting_input'):
            # 별도 실행 기록이 없는 짧은 응답도 원문 한 벌만 저장한다.
            task = row['id']
            db.execute("INSERT OR IGNORE INTO conversations VALUES(?,?,?,?,?)",
                       (task, row['message'], row['response'], time.time(), chat))
        # 원래 요청과 첨부는 비우고, 응답을 기다리는 동안 공개 질문만 보관한다.
        panel = (json.dumps({"questions": result["questions"]}, ensure_ascii=False)
                 if row['state'] == 'waiting_input' and result.get("questions") else '')
        db.execute("UPDATE talk_receipts SET state=?,task=coalesce(?,task),notice=?,payload=?,files=? WHERE turn=?",
                   (row['state'], task, notice, panel, delivered(result), row['id']))
        if row.get('stop_requested'):
            return  # 보류 처리는 취소 접수 때 끝났다. 새 턴의 대기열을 건드리지 않는다.
        if row['state'] != 'completed' or not allowed or result.get('memory_saved') is False:
            db.execute("UPDATE talk_receipts SET state='held' WHERE device=? AND chat=? AND state='queued'",
                       (device, chat))
            return
        item = db.execute("SELECT * FROM talk_receipts WHERE device=? AND chat=? AND state='queued' "
                          "ORDER BY seq LIMIT 1", (device, chat)).fetchone()
        if item:
            turn = uuid.uuid4().hex
            db.execute("UPDATE talk_receipts SET turn=?,state='running' WHERE seq=?", (turn, item['seq']))
            return turn, item['request'], json.loads(item['payload'])


def delivered(result):
    """턴 결과의 전달 기록에서 회원 폴더에 실제로 놓인 파일만 — 같은 경로는 마지막 판본 하나."""
    files = {}
    for item in result.get('files') or []:
        if (isinstance(item, dict) and item.get('on') == 'hub_home' and item.get('saved')
                and isinstance(item.get('path'), str)):
            files[item['path']] = {"path": item['path'], "sha256": item.get('sha256') or ''}
    return json.dumps(list(files.values()), ensure_ascii=False) if files else ''


def history(member, chat, limit=200):
    """회원 앱의 지난 대화. 같은 회원·대화·실행 ID의 공개 발화만 답변과 함께 읽는다."""
    from conversation_sessions import interim_texts
    with journal(member) as db:
        rows = db.execute("""SELECT a.user, a.assistant, a.created, r.turn
            FROM talk_answers a LEFT JOIN talk_receipts r ON r.chat=a.task_id AND r.task=a.id
            WHERE a.task_id=? ORDER BY a.created, a.rowid LIMIT ?""", (chat, limit)).fetchall()
        interim = interim_texts(db, {tid: answer for _, answer, _, tid in rows if tid})
    turns = []
    for user, answer, created, tid in rows:
        item = {"user": user, "assistant": answer, "created": int(created or 0)}
        if tid in interim:
            item["interim"] = interim[tid]
        turns.append(item)
    return {"id": chat, "turns": turns}


def status(rec, turn, chat, restore=False):
    with journal(rec['member_id']) as db:
        device = rec['device_id']
        row = db.execute("""SELECT * FROM talk_receipts WHERE device=? AND turn IS NOT NULL
            AND (?='' OR turn=?) AND (?='' OR chat=?) ORDER BY seq DESC LIMIT 1""",
                         (device, turn, turn, chat, chat)).fetchone()
        if not row:
            return None
        full = answer(db, row) if row['state'] in ('completed','waiting_input') else row['notice']
        if row['state'] == 'completed' and not full:
            full = '답변 저장을 확인하지 못했습니다.'
        if row['state'] == 'interrupted':
            full = '서버가 다시 시작되어 작업이 중단됐습니다. 실행 결과를 확인해 주세요.'
        following = db.execute(
            "SELECT turn FROM talk_receipts WHERE device=? AND chat=? AND seq>? AND turn IS NOT NULL "
            "ORDER BY seq LIMIT 1", (device, row['chat'], row['seq'])).fetchone() if turn else None
        from conversation_sessions import interim_texts
        interim = interim_texts(db, {row['turn']: full})
        read_payload = restore or (row['state'] == 'waiting_input' and not following)
        payload = json.loads(row['payload']) if read_payload and row['payload'] else {}
        return {"conversation": row['chat'], "turn_id": row['turn'], "state": row['state'],
                "interim": interim.get(row['turn'], []),
                "next_turn_id": following[0] if following else "",
                "response": full, "attachments": row['attachments'], "image_read": bool(row['image_read']),
                "files": json.loads(row['files']) if row['files'] else [],
                "pending": pending(db, device, row['chat']), "continuity": 1,
                **({"questions": payload['questions']} if row['state'] == 'waiting_input'
                   and not following and payload.get('questions') else {}),
                "question": payload.get('message', '') if restore else ''}


def cancel_pending(rec, chat, key):
    with journal(rec['member_id']) as db:
        params = rec['device_id'], chat, key
        changed = db.execute("UPDATE talk_receipts SET state='cancelled',payload='' "
                             "WHERE device=? AND chat=? AND request=? AND state IN ('queued','held')", params)
        row = db.execute("SELECT turn FROM talk_receipts WHERE device=? AND chat=? AND request=?", params).fetchone()
        return {"cancelled": bool(changed.rowcount), "turn_id": row[0] if row else None}


@contextmanager
def preparing(member_id):
    """예약 실패 때 이번 요청이 새로 만든 파일만, 내용이 그대로인 경우 회수한다."""
    import hashlib
    created = []
    try:
        yield created
    except Exception:
        for saved in created:
            try:
                path = member_home.file_path(member_id, saved['path'])
                if hashlib.sha256(path.read_bytes()).hexdigest() == saved['sha256']:
                    path.unlink()
            except (ValueError, OSError):
                pass
        raise


def upload(rec, key, name, data, quota):
    import hashlib
    member = rec['member_id']
    digest = hashlib.sha256(data).hexdigest()
    with preparing(member) as created, journal(member) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS talk_uploads(
            device TEXT, request TEXT, name TEXT, digest TEXT, path TEXT, PRIMARY KEY(device,request))""")
        args = (rec['device_id'], key)
        old = db.execute("SELECT name,digest,path FROM talk_uploads WHERE device=? AND request=?", args).fetchone()
        if old:
            if old['name'] != name or old['digest'] != digest:
                raise ValueError("같은 업로드 키로 다른 파일을 보낼 수 없습니다.")
            path = member_home.file_path(member, old['path'])
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError("첨부 파일이 달라졌습니다. 다시 선택해 주세요.")
            return {"success": True, "path": old['path']}
        saved = member_home.save_upload(member, name, data, quota=quota)
        if saved.get('success'):
            created.append(saved)
            db.execute("INSERT INTO talk_uploads VALUES(?,?,?,?,?)", (*args, name, digest, saved['path']))
        return saved


def active_chat(rec):
    with journal(rec['member_id']) as db:
        row = db.execute("SELECT chat,created FROM talk_receipts WHERE device=? AND state='running'",
                         (rec['device_id'],)).fetchone()
        if row:
            return {"id": row['chat'], "title": "진행 중인 작업", "count": 1, "updated": row['created']}
