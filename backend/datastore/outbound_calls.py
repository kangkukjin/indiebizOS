"""070 발신 통화 작업의 원장. 원래 대화 DB 안에 두어 발신·종료·보고가 그 대화와 같은 트랜잭션을 쓴다.

정본 docs/OUTBOUND_070_AI_ASSISTANT_DESIGN_2026_11_20.md. 전화는 한 번 울리면 되돌릴 수 없으므로 모든 전이는
조건부 갱신(지금 상태가 맞을 때만)이고, 발신 키 (owner, session, 원 요청 키, 통화 순번)에 유일 제약을 둔다.
"""
import json
import sqlite3
import uuid

from conversation_sessions import connection, now

# choosing: 수신자·번호 미확정(외부 호출 없음) → ready: 확정, 워커 대기 → submitting: 접수 요청 중
# → submitted: Live 접수 → ringing → answered → closing: 종료 관측, 판정·후속·보고 중
OPEN = ('choosing', 'ready', 'submitting', 'submitted', 'ringing', 'answered', 'closing')
LIVE = ('submitted', 'ringing', 'answered')          # 외부 세션이 살아 있다
TERMINAL = ('ended', 'failed', 'unknown', 'cancelled')  # unknown = 발신 여부 미확인
REPORT = 0  # 효과 순번 0 은 원 대화에 남기는 최종 보고, 1.. 은 사용자가 맡긴 후속 일


def table_for(owner):
    return 'messages' if str(owner).startswith('pair:') else 'conversations'


def schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS outbound_calls (
        call_id TEXT PRIMARY KEY, owner TEXT NOT NULL, session_id TEXT NOT NULL, turn_id TEXT NOT NULL,
        revision INTEGER NOT NULL DEFAULT 0, request_key TEXT NOT NULL, sequence INTEGER NOT NULL DEFAULT 1,
        digest TEXT NOT NULL, state TEXT NOT NULL, job TEXT NOT NULL, number TEXT, external_id TEXT,
        progress TEXT NOT NULL DEFAULT '', outcome TEXT, error TEXT, selection_turn_id TEXT,
        cancel_requested INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        UNIQUE(owner, session_id, request_key, sequence))''')
    conn.execute('CREATE INDEX IF NOT EXISTS outbound_calls_turn ON outbound_calls(session_id, turn_id)')
    conn.execute('''CREATE TABLE IF NOT EXISTS outbound_call_events (
        external_id TEXT NOT NULL, event_id TEXT NOT NULL, call_id TEXT NOT NULL, type TEXT NOT NULL,
        start_ms INTEGER, end_ms INTEGER, body TEXT NOT NULL, received_at TEXT NOT NULL,
        PRIMARY KEY(external_id, event_id))''')
    conn.execute('CREATE INDEX IF NOT EXISTS outbound_call_events_call ON outbound_call_events(call_id, start_ms)')
    conn.execute('''CREATE TABLE IF NOT EXISTS outbound_call_effects (
        call_id TEXT NOT NULL, sequence INTEGER NOT NULL, state TEXT NOT NULL, spec TEXT NOT NULL,
        receipt TEXT, updated_at TEXT NOT NULL, PRIMARY KEY(call_id, sequence))''')


def _row(row, path=None):
    if row is None:
        return None
    value = {**dict(row), 'db_path': str(path)}
    for key in ('job', 'outcome'):
        value[key] = json.loads(value[key]) if value.get(key) else ({} if key == 'job' else None)
    return value


def create(binding, request_key, sequence, digest, job, *, state, number=None):
    """발신 키가 처음이면 만들고 (행, True), 이미 있으면 그 행과 False. 같은 키의 다른 내용은 거절한다."""
    call_id = 'call_' + uuid.uuid4().hex
    with connection(binding.db_path) as conn:
        schema(conn)
        conn.execute('BEGIN IMMEDIATE')
        old = conn.execute('SELECT * FROM outbound_calls WHERE owner=? AND session_id=? AND request_key=? AND sequence=?',
                           (binding.owner, binding.session_id, request_key, sequence)).fetchone()
        if old:
            if old['digest'] != digest:
                raise ValueError('같은 통화 순번으로 다른 전화를 요청했습니다. 새 전화면 순번(order)을 올리세요')
            return _row(old, binding.db_path), False
        stamp = now()
        conn.execute('''INSERT INTO outbound_calls(call_id,owner,session_id,turn_id,revision,request_key,sequence,
            digest,state,job,number,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                     (call_id, binding.owner, binding.session_id, binding.turn_id, binding.revision, request_key,
                      sequence, digest, state, json.dumps(job, ensure_ascii=False), number, stamp, stamp))
        ref = {'kind':'outbound_call', 'task_id':call_id, 'owner':binding.session_id}
        conn.execute("""INSERT OR IGNORE INTO conversation_owned_receipts(session_id,kind,task_id,ref,turn_id)
                        VALUES (?,?,?,?,?)""", (binding.session_id, ref['kind'], call_id, json.dumps(ref), binding.turn_id))
        return _row(conn.execute('SELECT * FROM outbound_calls WHERE call_id=?', (call_id,)).fetchone(), binding.db_path), True


def get(path, call_id):
    with connection(path) as conn:
        schema(conn)
        return _row(conn.execute('SELECT * FROM outbound_calls WHERE call_id=?', (call_id,)).fetchone(), path)


def for_turn(conn, sid, turn_id):
    """이 턴이 접수했거나 수신자를 골라 준 통화 가운데 가장 최근 것(없으면 None). 표가 없으면 통화도 없다."""
    try:
        return _row(conn.execute('''SELECT * FROM outbound_calls WHERE session_id=? AND (turn_id=? OR selection_turn_id=?)
            ORDER BY created_at DESC LIMIT 1''', (sid, turn_id, turn_id)).fetchone())
    except sqlite3.OperationalError:
        return None


def unfinished(path):
    """끝나지 않았거나 최종 보고가 남은 통화 — 재기동 복구의 대상."""
    try:
        with connection(path) as conn:
            return [_row(r, path) for r in conn.execute(f'''SELECT c.* FROM outbound_calls c WHERE c.state IN ({','.join('?' * len(OPEN))})
                OR EXISTS (SELECT 1 FROM outbound_call_effects e WHERE e.call_id=c.call_id AND e.state IN ('pending','running'))
                ORDER BY c.created_at''', OPEN)]
    except sqlite3.OperationalError:
        return []  # 통화를 접수한 적 없는 대화 DB — 표를 만들지 않는다


def advance(path, call_id, frm, to, **fields):
    """지금 상태가 frm 가운데 하나일 때만 to 로 옮긴다. 옮겼으면 True — 두 워커 가운데 하나만 이긴다."""
    frm = (frm,) if isinstance(frm, str) else tuple(frm)
    names = ['state', 'updated_at'] + list(fields)
    values = [to, now()] + [json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for v in fields.values()]
    with connection(path) as conn:
        done = conn.execute(f'''UPDATE outbound_calls SET {','.join(n + '=?' for n in names)}
            WHERE call_id=? AND state IN ({','.join('?' * len(frm))})''', (*values, call_id, *frm))
        return done.rowcount == 1


def note(path, call_id, **fields):
    """상태를 바꾸지 않는 기록(진행 문구·취소 요청·누락 구간)."""
    values = [json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for v in fields.values()]
    with connection(path) as conn:
        conn.execute(f"UPDATE outbound_calls SET {','.join(n + '=?' for n in fields)},updated_at=? WHERE call_id=?",
                     (*values, now(), call_id))


def add_event(path, call_id, external_id, event):
    """(외부 세션, event_id)로 한 번만 받는다. 새 사건이면 True — 재접속의 재생분은 False."""
    event_id = event.get('event_id')
    if not event_id:
        return False
    with connection(path) as conn:
        done = conn.execute('INSERT OR IGNORE INTO outbound_call_events VALUES (?,?,?,?,?,?,?,?)',
                            (external_id, str(event_id), call_id, str(event.get('type')), event.get('start_ms'),
                             event.get('end_ms'), json.dumps(event, ensure_ascii=False), now()))
        return done.rowcount == 1


def answered_time(path, call_id):
    with connection(path) as conn:
        row = conn.execute("""SELECT MIN(received_at) FROM outbound_call_events
            WHERE call_id=? AND type='transport.answered'""", (call_id,)).fetchone()
    return row[0]


def transcript(path, call_id):
    """전사 조각을 세션 시간순으로. 화자는 사건 이름이 말한다(input=상대, output=AI 비서)."""
    with connection(path) as conn:
        rows = conn.execute('''SELECT type,start_ms,end_ms,body FROM outbound_call_events WHERE call_id=?
            AND type IN ('session.input_transcript.delta','session.output_transcript.delta')
            ORDER BY start_ms, rowid''', (call_id,)).fetchall()
    return [{'speaker': 'callee' if r['type'].startswith('session.input') else 'assistant',
             'start_ms': r['start_ms'], 'end_ms': r['end_ms'], 'text': json.loads(r['body']).get('delta', '')} for r in rows]


def close(path, call_id, frm, state, outcome, followups, error=None):
    """종료 전이 한 곳: 상태를 끝으로 옮기면서 후속 일·최종 보고의 대기 행을 같은 트랜잭션에 만든다."""
    frm = (frm,) if isinstance(frm, str) else tuple(frm)
    stamp = now()
    with connection(path) as conn:
        conn.execute('BEGIN IMMEDIATE')
        done = conn.execute(f'''UPDATE outbound_calls SET state=?,outcome=?,error=?,progress='',updated_at=?
            WHERE call_id=? AND state IN ({','.join('?' * len(frm))})''',
                            (state, json.dumps(outcome, ensure_ascii=False), error, stamp, call_id, *frm))
        if done.rowcount != 1:
            return False
        for index, spec in enumerate([{'kind': 'final_report'}] + list(followups)):
            conn.execute('INSERT OR IGNORE INTO outbound_call_effects VALUES (?,?,?,?,?,?)',
                         (call_id, index, 'pending', json.dumps(spec, ensure_ascii=False), None, stamp))
        return True


def effects(path, call_id):
    with connection(path) as conn:
        return [{**dict(r), 'spec': json.loads(r['spec']), 'receipt': json.loads(r['receipt']) if r['receipt'] else None}
                for r in conn.execute('SELECT * FROM outbound_call_effects WHERE call_id=? ORDER BY sequence', (call_id,))]


def effect(path, call_id, sequence, frm, to, receipt=None):
    with connection(path) as conn:
        done = conn.execute('UPDATE outbound_call_effects SET state=?,receipt=?,updated_at=? WHERE call_id=? AND sequence=? AND state=?',
                            (to, json.dumps(receipt, ensure_ascii=False) if receipt is not None else None, now(),
                             call_id, sequence, frm))
        return done.rowcount == 1


def deliver_report(call, content):
    """최종 보고를 원 대화에 한 번만 남긴다 — assistant 메시지, 같은 message_id 의 response, 전달 영수증이 한 트랜잭션.

    소유자·원 턴을 다시 확인한다. 원 턴이 대화 되감기로 숨겨졌으면 보고도 같은 가시성을 따른다(기록은 남는다).
    이미 전달했으면 그 영수증을 돌려준다."""
    with connection(call['db_path']) as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT state,receipt FROM outbound_call_effects WHERE call_id=? AND sequence=?',
                           (call['call_id'], REPORT)).fetchone()
        if row is None:
            raise ValueError('종료하지 않은 통화에는 최종 보고가 없습니다')
        if row['state'] == 'done':
            return {**json.loads(row['receipt']), 'delivered_before': True}
        from late_results import write
        delivered = write(conn, call, 'outbound:' + call['call_id'], content, kind='outbound_call',
                          metadata={'call_id': call['call_id']})
        receipt = {k:v for k,v in delivered.items() if k != 'payload'}
        conn.execute('UPDATE outbound_call_effects SET state=?,receipt=?,updated_at=? WHERE call_id=? AND sequence=?',
                     ('done', json.dumps(receipt), now(), call['call_id'], REPORT))
        return delivered


def user_text(binding):
    """현재 세션의 보이는 사용자 발화. 서로 다른 발화의 숫자를 이어 붙이지 않는다."""
    from turn_checkpoints import visible
    table = table_for(binding.owner)
    with connection(binding.db_path) as conn:
        actor = "role='user'" if table == 'conversations' else "from_agent_id=(SELECT id FROM agents WHERE name='user')"
        rows = conn.execute(f'SELECT content FROM {table} WHERE session_id=? AND {actor} AND {visible(table)}',
                            (binding.session_id,))
        return [r[0] or '' for r in rows]


def prune_transcripts(path, days):
    if not days:
        return
    with connection(path) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='outbound_calls'").fetchone():
            return
        conn.execute("""DELETE FROM outbound_call_events WHERE type IN
            ('session.input_transcript.delta','session.output_transcript.delta') AND call_id IN (
              SELECT c.call_id FROM outbound_calls c JOIN outbound_call_effects e ON e.call_id=c.call_id
              AND e.sequence=0 AND e.state='done' WHERE c.state IN ('ended','failed','unknown','cancelled')
              AND julianday(e.updated_at)<julianday('now')-?
              AND NOT EXISTS (SELECT 1 FROM outbound_call_effects f WHERE f.call_id=c.call_id
              AND f.state IN ('pending','running')))""", (days,))
