"""이미 끝난 작업 결과를 원래 턴에 멱등하게 전달한다."""
import json

from conversation_sessions import connection, now


def schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS conversation_late_results (
        key TEXT PRIMARY KEY, owner TEXT NOT NULL, session_id TEXT NOT NULL, turn_id TEXT NOT NULL,
        message_id INTEGER NOT NULL, kind TEXT NOT NULL, consumed_by TEXT)""")


def deliver(target, key, content, *, kind, metadata=None):
    with connection(target['db_path']) as conn:
        conn.execute('BEGIN IMMEDIATE')
        result = write(conn, target, key, content, kind=kind, metadata=metadata)
    if result.get('payload') and not result['hidden']:
        from websocket_manager import manager
        try:
            manager.push_late(target['owner'], result['payload'])
        except RuntimeError:
            pass  # 종료 중인 루프여도 저장된 사건은 그대로 조회된다.
    return result


def write(conn, target, key, content, *, kind, metadata=None):
    schema(conn)
    table = 'messages' if target['owner'].startswith('pair:') else 'conversations'
    old = conn.execute('SELECT * FROM conversation_late_results WHERE key=?', (key,)).fetchone()
    if old:
        if any(old[k] != target[k] for k in ('owner', 'session_id', 'turn_id')):
            raise PermissionError('결과 영수증의 대화가 일치하지 않습니다')
        return {'message_id': old['message_id'], 'delivered_before': True}
    owner = conn.execute('SELECT owner FROM conversation_sessions WHERE id=?', (target['session_id'],)).fetchone()
    turn = conn.execute('SELECT 1 FROM conversation_turns WHERE id=? AND session_id=?',
                        (target['turn_id'], target['session_id'])).fetchone()
    if not owner or owner[0] != target['owner'] or not turn:
        raise PermissionError('결과를 받을 대화와 턴을 확인하지 못했습니다')
    if table == 'conversations':
        from datetime import datetime
        columns = {r[1] for r in conn.execute('PRAGMA table_info(conversations)')}
        fields = {'role': 'assistant', 'content': content, 'source': target['owner'],
                  'session_id': target['session_id'], 'request_turn_id': target['turn_id']}
        if 'timestamp' in columns:
            fields['timestamp'] = datetime.now().isoformat()
        if 'importance' in columns:
            fields['importance'] = 0
        done = conn.execute(f"INSERT INTO conversations({','.join(fields)}) VALUES ({','.join('?' * len(fields))})",
                            tuple(fields.values()))
    else:
        _, a, b = target['owner'].split(':')
        human = conn.execute("SELECT id FROM agents WHERE name='user'").fetchone()
        if not human or str(human[0]) not in (a, b):
            raise PermissionError('대화의 사용자 신원을 확인하지 못했습니다')
        user = str(human[0])
        agent = b if user == a else a
        done = conn.execute('''INSERT INTO messages(from_agent_id,to_agent_id,content,contact_type,session_id,request_turn_id)
            VALUES (?,?,?,?,?,?)''', (int(agent), int(user), content, 'gui', target['session_id'], target['turn_id']))
    message_id = done.lastrowid
    hidden = conn.execute(f'''SELECT 1 FROM conversation_hidden_messages h JOIN {table} m
        ON m.id=h.message_id AND m.session_id=h.session_id WHERE h.session_id=? AND m.request_turn_id=? LIMIT 1''',
                          (target['session_id'], target['turn_id'])).fetchone()
    if hidden:
        conn.execute('INSERT INTO conversation_hidden_messages VALUES (?,?)', (target['session_id'], message_id))
    payload = {'type': 'response', 'content': content, 'message_id': message_id, 'late': True, 'kind': kind, **(metadata or {}),
               'agent': 'system_ai' if table == 'conversations' else 'agent',
               'session_id': target['session_id'], 'turn_id': target['turn_id']}
    conn.execute('INSERT INTO conversation_events(session_id,turn_id,created_at,payload) VALUES (?,?,?,?)',
                 (target['session_id'], target['turn_id'], now(), json.dumps(payload, ensure_ascii=False)))
    conn.execute('UPDATE conversation_sessions SET updated_at=? WHERE id=?', (now(), target['session_id']))
    receipt = {'message_id': message_id, 'hidden': bool(hidden), 'content': content}
    conn.execute("""INSERT INTO conversation_late_results(key,owner,session_id,turn_id,message_id,kind)
        VALUES (?,?,?,?,?,?)""", (key,target['owner'],target['session_id'],target['turn_id'],message_id,kind))
    conn.execute("UPDATE conversation_turns SET state='completed',error=NULL,progress='' WHERE session_id=? AND id=? AND state='failed'",
                     (target['session_id'], target['turn_id']))
    return {**receipt, 'payload': payload}


def pending(binding):
    if not binding or not binding.turn_id:
        return []
    from turn_checkpoints import visible
    table = 'messages' if binding.owner.startswith('pair:') else 'conversations'
    with connection(binding.db_path) as conn:
        schema(conn)
        rows = conn.execute(f"""SELECT l.key,l.kind,{table}.content FROM conversation_late_results l
            JOIN {table} ON {table}.id=l.message_id AND {table}.session_id=l.session_id
            WHERE l.owner=? AND l.session_id=? AND l.turn_id!=? AND l.consumed_by IS NULL
            AND {visible(table)} ORDER BY l.rowid""", (binding.owner, binding.session_id, binding.turn_id))
        return [dict(r) for r in rows]


def acknowledge(binding, rows):
    with connection(binding.db_path) as conn:
        conn.executemany("""UPDATE conversation_late_results SET consumed_by=? WHERE key=? AND owner=?
            AND session_id=? AND consumed_by IS NULL""", [(binding.turn_id,r['key'],binding.owner,binding.session_id)
                                                          for r in rows])


def deliver_for_task(path, task_id, content):
    with connection(path) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='conversation_task_links'").fetchone():
            return False
        row = conn.execute("""SELECT t.session_id,t.turn_id,s.owner FROM conversation_task_links t
            JOIN conversation_sessions s ON s.id=t.session_id WHERE task_id=?""", (task_id,)).fetchone()
    if not row:
        return False
    deliver({**dict(row), 'db_path':str(path)}, 'delegation:'+task_id, content, kind='delegation')
    return True
