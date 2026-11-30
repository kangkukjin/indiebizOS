"""예행 문답 보관소 — 끝난 예행(리허설) 대화의 글을 프로젝트 대화 DB 밖에 둔다 (2026-11-30).

왜: 예행 문답은 프로젝트 `conversations.db` 에 예행 표지(contact_type='rehearsal')를 달고 쌓였고, 시스템의 대화 조회는
그 표지를 걸렀다. 그러나 에이전트는 대화 DB 를 셸 sqlite3 나 [sense:sqlite] 로 직접 읽기도 한다(2026-11 실제 턴
1,006개 가운데 56개). 그 읽기에는 표지가 통하지 않아 예행의 답이 지난 대화의 근거로 섞였다 — 예행끼리도, 실제 턴에도.

무엇을: 예행 턴이 끝나면 글이 든 행만 `data/rehearsal_store/<프로젝트>.db` 로 옮긴다.
  - messages            contact_type='rehearsal' 인 행
  - tasks               예행 세션에 연결된 작업과 예행 채널로 접수된 작업, 그 자식(종료된 것만)
  - conversation_events 예행 세션의 턴 이벤트(payload 에 요청문·도구 결과 원문이 있다)
세션·턴·작업 연결·체크포인트의 뼈대는 본체에 둔다 — 예행 대화를 이어 갈 때 턴 기계가 읽는다. 세션의 제목(첫 요청문)만
원본을 보관소에 복사하고 본체에서는 '예행 대화'로 바꾼다. 실행 중인 턴이나 끝나지 않은 작업이 있는 세션은 건드리지 않는다.

읽는 쪽: 예행 이력(conversation_db.get_history_for_ai)과 예행 목록(api_conversations)은 reader() 가 주는 연결로 읽는다 —
그 연결에서 `messages` 는 보관소와 본체를 합친 것이다. 끝난 예행 작업의 상태·결과는 archived_task() 로 찾는다.

보관소의 표는 본체 표의 열만 본뜬 제약 없는 사본이다. 옮기기는 두 걸음(보관소에 복사·커밋 → 본체에서 삭제·커밋)이고,
복사는 이미 있는 행을 다시 넣지 않아 되풀이해도 같다. 중간에 끊기면 행이 양쪽에 남을 뿐 사라지지 않는다.
"""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

NEUTRAL_TITLE = "예행 대화"
TERMINAL = ("completed", "failed", "cancelled")
MOVED = ("messages", "tasks", "conversation_events")


def store_path(db_path):
    """프로젝트 대화 DB(`<뿌리>/projects/<프로젝트>/conversations.db`)의 보관소 파일. 그 꼴이 아니면 None."""
    p = Path(db_path).resolve()
    if p.name != "conversations.db" or p.parent.parent.name != "projects":
        return None
    return p.parent.parent.parent / "data" / "rehearsal_store" / (p.parent.name + ".db")


def _tables(conn, schema="main"):
    return {r[0] for r in conn.execute(f"SELECT name FROM {schema}.sqlite_master WHERE type='table'")}


def _columns(conn, table, schema="main"):
    return [r[1] for r in conn.execute(f'PRAGMA {schema}.table_info("{table}")')]


def _attach(conn, store, create):
    if not create and not store.exists():
        return False
    store.parent.mkdir(parents=True, exist_ok=True)
    conn.execute("ATTACH DATABASE ? AS rstore", (str(store),))
    return True


def _mirror(conn, table):
    """보관소에 본체 표의 열을 본뜬 표를 둔다(제약 없음). 본체에 새로 생긴 열은 보관소에도 더한다. 돌려주는 값 = 열 목록."""
    cols = _columns(conn, table)
    conn.execute(f'CREATE TABLE IF NOT EXISTS rstore."{table}" AS SELECT * FROM main."{table}" WHERE 0')
    have = set(_columns(conn, table, "rstore"))
    for col in cols:
        if col not in have:
            conn.execute(f'ALTER TABLE rstore."{table}" ADD COLUMN "{col}"')
    return cols


def _quiet_sessions(conn, tables):
    """예행 세션을 (끝난 것, 아직 도는 것)으로 가른다. 도는 것 = 실행 중인 턴이 있거나 끝나지 않은 작업이 연결된 세션."""
    if "conversation_sessions" not in tables:
        return [], []
    quiet, busy = [], []
    linked = {"conversation_task_links", "tasks"} <= tables
    for (sid,) in conn.execute("SELECT id FROM conversation_sessions WHERE owner LIKE 'rehearsal:%'").fetchall():
        running = "conversation_turns" in tables and conn.execute(
            "SELECT 1 FROM conversation_turns WHERE session_id=? AND state='running' LIMIT 1", (sid,)).fetchone()
        pending = linked and conn.execute(
            f"""SELECT 1 FROM conversation_task_links l JOIN tasks t ON t.task_id=l.task_id
                WHERE l.session_id=? AND COALESCE(t.status,'pending') NOT IN ({",".join("?" * len(TERMINAL))}) LIMIT 1""",
            (sid, *TERMINAL)).fetchone()
        (busy if running or pending else quiet).append(sid)
    return quiet, busy


def _select(conn, tables):
    """옮길 행을 고른다 — 임시 표 _rs_session·_rs_message·_rs_task·_rs_event 에 열쇠를 담는다. 돌려주는 값 = 행 수."""
    for name, kind in (("_rs_session", "TEXT"), ("_rs_message", "INTEGER"), ("_rs_task", "TEXT"), ("_rs_event", "INTEGER")):
        conn.execute(f"CREATE TEMP TABLE IF NOT EXISTS {name}(k {kind} PRIMARY KEY)")
        conn.execute(f"DELETE FROM {name}")
    quiet, busy = _quiet_sessions(conn, tables)
    conn.executemany("INSERT OR IGNORE INTO _rs_session VALUES (?)", [(s,) for s in quiet])
    marks = ",".join("?" * len(busy)) or "''"
    message_cols = set(_columns(conn, "messages"))
    if "contact_type" in message_cols:
        # 세션에 묶이지 않은 예행 문답(기존 예행 이력·예행 중의 에이전트 사이 문답)은 도는 예행 턴이 하나도 없을 때만 옮긴다.
        bound = (f"AND (session_id IS NULL OR session_id NOT IN ({marks}))" if "session_id" in message_cols else "")
        loose = "AND session_id IS NOT NULL" if busy and "session_id" in message_cols else ""
        conn.execute(f"INSERT INTO _rs_message SELECT id FROM messages WHERE contact_type='rehearsal' {bound} {loose}",
                     busy if bound else [])
    if "tasks" in tables:
        terminal = ",".join("?" * len(TERMINAL))
        if "conversation_task_links" in tables:
            conn.execute(f"""INSERT OR IGNORE INTO _rs_task SELECT l.task_id FROM conversation_task_links l
                JOIN tasks t ON t.task_id=l.task_id WHERE l.session_id IN (SELECT k FROM _rs_session)
                AND t.status IN ({terminal})""", TERMINAL)
            linked_busy = f"AND task_id NOT IN (SELECT task_id FROM conversation_task_links WHERE session_id IN ({marks}))"
        else:
            linked_busy = ""
        conn.execute(f"""INSERT OR IGNORE INTO _rs_task SELECT task_id FROM tasks
            WHERE requester_channel='rehearsal' AND status IN ({terminal}) {linked_busy}""",
                     [*TERMINAL, *(busy if linked_busy else [])])
        while True:   # 예행 작업이 낳은 자식(위임)도 끝났으면 함께 옮긴다
            added = conn.execute(f"""INSERT OR IGNORE INTO _rs_task SELECT task_id FROM tasks
                WHERE parent_task_id IN (SELECT k FROM _rs_task) AND status IN ({terminal})""", TERMINAL).rowcount
            if not added:
                break
    if "conversation_events" in tables:
        conn.execute("INSERT INTO _rs_event SELECT id FROM conversation_events WHERE session_id IN (SELECT k FROM _rs_session)")
    return {name: conn.execute(f"SELECT COUNT(*) FROM _rs_{name}").fetchone()[0]
            for name in ("session", "message", "task", "event")}


_KEYS = {"messages": ("id", "_rs_message"), "tasks": ("task_id", "_rs_task"), "conversation_events": ("id", "_rs_event")}


def settle(db_path):
    """끝난 예행 대화의 글을 보관소로 옮긴다. 옮길 것이 없으면 아무것도 쓰지 않는다. 돌려주는 값 = 옮긴 행 수."""
    store = store_path(db_path)
    moved = {"messages": 0, "tasks": 0, "conversation_events": 0, "sessions": 0}
    if store is None or not Path(db_path).exists():
        return moved
    conn = sqlite3.connect(str(db_path), timeout=10, isolation_level=None)   # 트랜잭션은 아래에서 직접 연다
    try:
        tables = _tables(conn)
        if "messages" not in tables:
            return moved
        counts = _select(conn, tables)
        retitle = ("conversation_sessions" in tables and conn.execute(
            "SELECT 1 FROM conversation_sessions WHERE id IN (SELECT k FROM _rs_session) AND title!=? LIMIT 1",
            (NEUTRAL_TITLE,)).fetchone())
        if not (counts["message"] or counts["task"] or counts["event"] or retitle):
            return moved
        _attach(conn, store, create=True)
        # 걸음 1 — 보관소에 복사한다. 이미 있는 행은 다시 넣지 않는다(끊겼다 다시 돌아도 같다).
        conn.execute("BEGIN IMMEDIATE")
        targets = [t for t in MOVED if t in tables] + (["conversation_sessions"] if retitle else [])
        for table in targets:
            cols = ", ".join(f'"{c}"' for c in _mirror(conn, table))
            key, temp = _KEYS.get(table, ("id", "_rs_session"))
            extra = " AND title!=?" if table == "conversation_sessions" else ""
            conn.execute(f"""INSERT INTO rstore."{table}" ({cols})
                SELECT {cols} FROM main."{table}" WHERE "{key}" IN (SELECT k FROM {temp}){extra}
                EXCEPT SELECT {cols} FROM rstore."{table}" """, (NEUTRAL_TITLE,) if extra else ())
        if "session_id" in set(_columns(conn, "messages")):
            conn.execute('CREATE INDEX IF NOT EXISTS rstore.rs_messages_session ON messages(session_id, id)')
        if "tasks" in tables:
            conn.execute('CREATE INDEX IF NOT EXISTS rstore.rs_tasks_id ON tasks(task_id)')
        conn.execute("COMMIT")
        # 걸음 2 — 본체에서 지운다. 그 사이 다시 돌기 시작한 세션의 것은 남긴다(다음 번에 옮긴다).
        conn.execute("BEGIN IMMEDIATE")
        _quiet, busy = _quiet_sessions(conn, tables)
        if busy:
            marks = ",".join("?" * len(busy))
            conn.execute(f"DELETE FROM _rs_session WHERE k IN ({marks})", busy)
            if "session_id" in set(_columns(conn, "messages")):
                conn.execute(f"DELETE FROM _rs_message WHERE k IN (SELECT id FROM messages WHERE session_id IS NULL "
                             f"OR session_id IN ({marks}))", busy)
            if "conversation_events" in tables:
                conn.execute(f"DELETE FROM _rs_event WHERE k IN (SELECT id FROM conversation_events WHERE session_id IN ({marks}))", busy)
            if "conversation_task_links" in tables:
                conn.execute(f"DELETE FROM _rs_task WHERE k IN (SELECT task_id FROM conversation_task_links WHERE session_id IN ({marks}))", busy)
        for table in (t for t in MOVED if t in tables):
            key, temp = _KEYS[table]
            moved[table] = conn.execute(f'DELETE FROM main."{table}" WHERE "{key}" IN (SELECT k FROM {temp})').rowcount
        if "conversation_turns" in tables and "stream_content" in set(_columns(conn, "conversation_turns")):
            # 턴에 남은 응답 흐름 조각은 메시지의 사본이다 — 옮기지 않고 비운다.
            conn.execute("UPDATE conversation_turns SET stream_content='' WHERE session_id IN (SELECT k FROM _rs_session) "
                         "AND COALESCE(stream_content,'')!=''")
        if retitle:
            moved["sessions"] = conn.execute(
                "UPDATE conversation_sessions SET title=? WHERE id IN (SELECT k FROM _rs_session) AND title!=?",
                (NEUTRAL_TITLE, NEUTRAL_TITLE)).rowcount
        conn.execute("COMMIT")
        return moved
    finally:
        conn.close()


def settle_all(root):
    """모든 프로젝트의 끝난 예행 글을 옮긴다(예행 중 다른 프로젝트 에이전트와 주고받은 문답도 여기서 걷힌다)."""
    total = {}
    for db in sorted(Path(root).glob("projects/*/conversations.db")):
        try:
            moved = settle(db)
        except sqlite3.Error as exc:
            print(f"[rehearsal_store] {db.parent.name}: 옮기지 못함 — {exc}")
            continue
        if any(moved.values()):
            total[db.parent.name] = moved
    return total


@contextmanager
def reader(db_path):
    """예행 문답을 읽는 연결. 이 연결에서 `messages` 는 보관소의 예행 문답과 본체의 행을 합친 것이다.

    본체의 다른 표(세션·턴·숨긴 메시지)는 그대로 보인다. 보관소가 아직 없으면 본체만 보이는 연결이다. 읽기 전용으로 쓴다."""
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        store = store_path(db_path)
        if store is not None and _attach(conn, store, create=False) and "messages" in _tables(conn, "rstore"):
            have = set(_columns(conn, "messages", "rstore"))
            cols = _columns(conn, "messages")
            mine = ", ".join(f'"{c}"' for c in cols)
            theirs = ", ".join(f'"{c}"' if c in have else f'NULL AS "{c}"' for c in cols)
            # UNION 은 똑같은 행을 한 번만 낸다 — 옮기다 끊겨 양쪽에 남은 행이 두 번 보이지 않게.
            conn.execute(f"CREATE TEMP VIEW messages AS SELECT {theirs} FROM rstore.messages "
                         f"UNION SELECT {mine} FROM main.messages")
        yield conn
    finally:
        conn.close()


def archived_task(db_path, task_id):
    """보관소로 옮겨진 예행 작업의 행(dict). 없으면 None."""
    store = store_path(db_path)
    if store is None or not store.exists():
        return None
    conn = sqlite3.connect(f"file:{store}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT * FROM tasks WHERE task_id=? ORDER BY rowid DESC LIMIT 1", (task_id,)).fetchone()
    except sqlite3.Error:   # 작업이 한 번도 옮겨지지 않은 보관소 — 표가 없다
        return None
    finally:
        conn.close()
    return dict(row) if row else None
