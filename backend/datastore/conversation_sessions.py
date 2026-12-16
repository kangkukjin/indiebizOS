"""대화 세션의 영속 소유권. 원문은 기존 테이블에, 실행/사건은 세션 아래에 보존한다."""
import turn_followups
import json
import sqlite3
import time
import uuid
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class Binding:
    db_path: str
    session_id: str
    owner: str
    turn_id: str = ""
    revision: int = 0


_UNBOUND = object()
_current = ContextVar("conversation_session", default=_UNBOUND)
_effect = ContextVar("conversation_effect_origin", default=None)
_PROCESS = uuid.uuid4().hex
_task_bindings = {}
_task_lock = threading.RLock()
_loaded_paths = set()


def effect_current():
    return _effect.get() or current()


def scoped():
    """명시적으로 세운 범위(scope)의 binding 과 효과 출처만 — task 신원으로 회수하는 fallback 없이. (binding, effect)."""
    binding = _current.get()
    return (None if binding is _UNBOUND else binding), _effect.get()


@contextmanager
def effect_scope(binding):
    token = _effect.set(binding)
    try:
        yield
    finally:
        _effect.reset(token)


def current():
    binding = _current.get()
    if binding is not _UNBOUND:
        return binding
    # MCP/위임 결과는 별도 요청 스레드에서 돌아온다. 인증된 실행 task 신원으로 원 소속을 회수한다.
    from thread_context import get_current_task_id
    task = get_current_task_id()
    with _task_lock:
        return _task_bindings.get(task)


def running_binding(claim):
    """허브가 띄운 스크립트가 HTTP 로 되돌려준 binding 주장을 이 프로세스의 실행 중 턴과 대조한다.

    맞으면 그 Binding, 아니면 None. 주장만으로 출처를 만들지 않는다 — 같은 저장소에 그 세션·소유자의
    턴이 **지금 이 프로세스에서 실행 중**이어야 한다. 권한 증명이 아니라 실행 출처의 확인이다."""
    try:
        b = Binding(str(claim["db_path"]), str(claim["session_id"]), str(claim["owner"]),
                    str(claim["turn_id"]), int(claim.get("revision") or 0))
        if not b.turn_id or not Path(b.db_path).is_file():
            return None
        with connection(b.db_path) as conn:
            row = conn.execute("""SELECT s.owner FROM conversation_turns t JOIN conversation_sessions s ON s.id=t.session_id
                WHERE t.id=? AND t.session_id=? AND t.state='running' AND t.process=?""",
                               (b.turn_id, b.session_id, _PROCESS)).fetchone()
    except (KeyError, TypeError, ValueError, sqlite3.Error):
        return None
    return b if row and row[0] == b.owner else None


def bind_task(task):
    b = current()
    if not b:
        return
    with connection(b.db_path) as conn:
        conn.execute("INSERT INTO conversation_task_links(task_id,session_id,turn_id,revision) VALUES (?,?,?,?) ON CONFLICT(task_id) DO UPDATE SET turn_id=excluded.turn_id,revision=excluded.revision WHERE conversation_task_links.session_id=excluded.session_id", (task, b.session_id, b.turn_id, b.revision))
    with _task_lock:
        _task_bindings[task] = b


def state_directory(binding):
    return Path(binding.db_path).parent / "conversation_state" / binding.session_id


CLI_SESSION_FILE = "cli_session.json"


def note_cli_session(provider, key):
    """이 대화 세션이 방금 쓴 CLI 세션이 어느 공급자의 어느 열쇠인지 대화 세션 곁에 적는다.

    대화창이 세션 크기를 보일 때 읽는다(chat_session_service.context_size). 크기 자체는 공급자의 크기
    기록(`data/<공급자>_session_sizes.json`)이 정본이고, 여기에는 가리키는 표식만 둔다 — 한 대화 세션에
    열쇠가 여럿 남을 수 있어(도구 정책이 바뀌면 열쇠 끝의 지문이 바뀐다) 어느 것이 지금 것인지 알아야 한다.
    예행 턴은 제 세션을 따로 쓰므로 적지 않는다. 대화 세션에 묶이지 않은 호출도 적지 않는다.
    """
    binding = current()
    if not binding or not key or "@rehearsal" in key or ("@session:" + binding.session_id) not in key:
        return
    path = state_directory(binding) / CLI_SESSION_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps({"provider": provider, "key": key, "at": time.time()}, ensure_ascii=False),
                        encoding="utf-8")
        temp.replace(path)
    except OSError:
        pass  # 표식을 못 적어도 턴은 간다. 대화창은 크기 기록에서 찾아 본다


def cli_session_note(db_path, session_id):
    try:
        note = json.loads((Path(db_path).parent / "conversation_state" / session_id / CLI_SESSION_FILE)
                          .read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return note if isinstance(note, dict) and isinstance(note.get("key"), str) else None


@contextmanager
def scope(binding):
    token = _current.set(binding)
    try:
        yield binding
    finally:
        _current.reset(token)


class TurnUnavailable(Exception):
    """대화 턴을 열지 못했다 — 그 요청은 실행하지 않는다(무소유 실행 없음).

    kind 'busy': 같은 세션의 실행 중 턴·판본 잠금·소유 불일치. 세션 채팅 입구와 같은 409 다.
    kind 'storage': 대화 저장소 장애. 다시 시도할 수 있는 서버 오류(503)다.
    kind 'missing': 지정한 세션이 이 소유자의 것이 아니거나 없다(404)."""

    def __init__(self, kind, reason):
        super().__init__(reason)
        self.kind = kind

    @property
    def status_code(self):
        return {"busy": 409, "missing": 404}.get(self.kind, 503)


NEW_SESSION = "new"


def open_turn(path, table, owner, session=None):
    """같은 소유자의 세션에 턴을 연다. 반환 (store, binding).

    세션 id 를 받지 않는 표면(HTTP 채팅)이 모델 호출·작업 접수 **전에** 부른다. session 을 주지 않으면 현재(legacy)
    세션이고, 새 자동 세션이나 별도 큐는 만들지 않는다. session="new" 는 부른 쪽이 청한 새 대화를 만들어 그 첫 턴을
    열고, 그 밖의 값은 그 id 의 세션에 잇는다(같은 소유자의 것만). 새 대화는 앞선 대화의 이력도 CLI 세션도 물려받지
    않는다 — 열쇠가 대화 세션마다 갈린다. (2026-11-26: 예행 턴이 legacy 세션 하나뿐이라, 서로 독립이어야 할 시험
    과제들이 앞 과제의 문답과 CLI 문맥을 보며 돌았다. 10-28 훈련 101회차 L101-1 과 같은 한계다.)"""
    try:
        store = SessionStore(path, table, owner)
        if session == NEW_SESSION:
            sid = store.create()["id"]
        elif session:
            with connection(store.path) as conn:
                try:
                    sid = store.require(conn, str(session))["id"]
                except ValueError as exc:
                    raise TurnUnavailable("missing", str(exc)) from exc
        else:
            with connection(store.path) as conn:
                sid = resolve(conn, store.path, owner, table)
        return store, store.begin(sid)
    except ValueError as exc:
        raise TurnUnavailable("busy", str(exc)) from exc
    except sqlite3.Error as exc:
        raise TurnUnavailable("storage", "대화 저장소를 사용할 수 없습니다(" + (str(exc) or type(exc).__name__) + "). 잠시 뒤 다시 시도하세요.") from exc


def abandon_turn(opened, reason):
    """연 턴의 실행을 시작하지 못했다. 아직 실행 중으로 남아 있을 때만 닫는다(끝난 턴의 결말은 바꾸지 않는다)."""
    store, binding = opened
    try:
        with connection(store.path) as conn:
            conn.execute("UPDATE conversation_turns SET state='failed',finished_at=?,error=?,progress='' "
                         "WHERE id=? AND state='running'", (now(), str(reason)[:2000], binding.turn_id))
    except sqlite3.Error as exc:
        print(f"[conversation_sessions] 턴 정리 실패({store.owner}): {exc}")


@contextmanager
def owned_turn(path, table, owner, task_id, opened=None):
    """같은 소유자의 현재(legacy) 세션의 턴 안에서 실행하고 그 범위를 current() 에 둔다(2026-10-19, 긴문장 79회차 L79-1).

    HTTP 채팅 같이 세션 id 를 받지 않는 표면이 데스크톱 채팅 세션 경로(store.begin + scope)와 같은
    소유권을 갖게 하여 영수증(conversation_events)·작업 연결을 보존한다. opened 는 입구가 미리 연 턴(open_turn)이다.
    턴을 열지 못하면 TurnUnavailable 을 올리고 본문을 실행하지 않는다 — 옛 무소유 실행 경로는 없다(2026-11-11).
    턴은 성공/실패로 닫는다."""
    store, binding = opened or open_turn(path, table, owner)
    error = None
    try:
        with scope(binding):
            try:
                bind_task(task_id)
            except sqlite3.Error as exc:
                raise TurnUnavailable("storage", "대화 작업 연결을 저장하지 못했습니다(" + (str(exc) or type(exc).__name__) + ").") from exc
            yield binding
    except BaseException as exc:
        error = str(exc) or type(exc).__name__
        raise
    finally:
        try:
            store.finish(binding, "failed" if error else "completed", error=error)
        except sqlite3.Error as exc:
            if error is None:
                # 턴 잠금이 남았는데 호출자가 성공을 공개하면 즉시 후속이 소유권을 잃는다.
                raise
            print(f"[conversation_sessions] 턴 마감 실패({owner}): {exc}")


def now():
    return datetime.now(timezone.utc).isoformat()


def pair_owner(a, b):
    return "pair:" + ":".join(map(str, sorted((int(a), int(b)))))


@contextmanager
def connection(path):
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_schema(conn, table):
    """턴 원장의 표. table 은 이 저장소에 있는 원문 표의 이름이다.

    table=None 은 원문을 제 표에 따로 두는 표면(회원 대화창 — 회원 기억의 conversations 는 모양이 다르다)이다.
    그 표에는 손대지 않고 세션·턴·사건만 둔다. 인계 장치는 원문 표를 읽지 않으므로 같은 것이 그대로 돈다."""
    import turn_checkpoints
    turn_checkpoints.schema(conn)
    turn_followups.schema(conn)
    conn.execute('''CREATE TABLE IF NOT EXISTS conversation_owned_receipts (session_id TEXT NOT NULL, kind TEXT NOT NULL, task_id TEXT NOT NULL, ref TEXT NOT NULL, turn_id TEXT NOT NULL, PRIMARY KEY(session_id,kind,task_id))''')
    if table is not None and table not in ("messages", "conversations"):
        raise ValueError("잘못된 대화 테이블")
    conn.execute("""CREATE TABLE IF NOT EXISTS conversation_sessions (
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        legacy INTEGER NOT NULL DEFAULT 0)""")
    conn.execute("CREATE INDEX IF NOT EXISTS session_owner ON conversation_sessions(owner, updated_at)")
    if table is not None:
        _message_table(conn, table)
    conn.execute("""CREATE TABLE IF NOT EXISTS conversation_turns (
        id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES conversation_sessions(id),
        state TEXT NOT NULL, process TEXT NOT NULL, started_at TEXT NOT NULL,
        finished_at TEXT, error TEXT, stream_content TEXT NOT NULL DEFAULT '')""")
    # CREATE IF NOT EXISTS는 기존 세션 DB의 열을 갱신하지 않는다.
    turn_cols = {r[1] for r in conn.execute("PRAGMA table_info(conversation_turns)")}
    if "stream_content" not in turn_cols:
        conn.execute("ALTER TABLE conversation_turns ADD COLUMN stream_content TEXT NOT NULL DEFAULT ''")
    # 실행 중 진행 좌표(IBL 현재 액션·회차·마지막 움직임) — 사건이 아니라 턴의 현재값(마지막 것만 뜻이 있다).
    if "progress" not in turn_cols:
        conn.execute("ALTER TABLE conversation_turns ADD COLUMN progress TEXT NOT NULL DEFAULT ''")
    conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_running_conversation_turn
        ON conversation_turns(session_id) WHERE state='running'""")
    conn.execute("""CREATE TABLE IF NOT EXISTS conversation_events (
        id INTEGER PRIMARY KEY, session_id TEXT NOT NULL REFERENCES conversation_sessions(id),
        turn_id TEXT NOT NULL, created_at TEXT NOT NULL, payload TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS conversation_events_session ON conversation_events(session_id,id)")
    # 한 턴의 사건만 읽는 조회(완료 작업 참조)가 대화 전체를 훑지 않게 한다.
    conn.execute("CREATE INDEX IF NOT EXISTS conversation_events_turn ON conversation_events(turn_id,id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS conversation_task_links (
        task_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, turn_id TEXT NOT NULL)""")
    if 'revision' not in {r[1] for r in conn.execute('PRAGMA table_info(conversation_task_links)')}:
        conn.execute('ALTER TABLE conversation_task_links ADD COLUMN revision INTEGER NOT NULL DEFAULT 0')


def _message_table(conn, table):
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    if "request_turn_id" not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN request_turn_id TEXT")
    if "session_id" not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN session_id TEXT REFERENCES conversation_sessions(id)")
    conn.execute(f"CREATE INDEX IF NOT EXISTS {table}_session ON {table}(session_id, id)")
    # 기존 SQLite 연결들이 foreign_keys를 켜지 않은 경우에도 잘못된 소속은 거절한다.
    for op in ("INSERT", "UPDATE OF session_id"):
        name = "insert" if op == "INSERT" else "update"
        conn.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_session_{name}
            BEFORE {op} ON {table} WHEN NEW.session_id IS NOT NULL AND NOT EXISTS
            (SELECT 1 FROM conversation_sessions WHERE id=NEW.session_id)
            BEGIN SELECT RAISE(ABORT, 'unknown conversation session'); END""")


def _predicate(owner, table):
    if table == "conversations":
        if owner in ("appmaker", "rehearsal"):
            return "source=?", [owner]
        return "(source IS NULL OR source NOT IN ('appmaker','rehearsal'))", []
    if owner.startswith("rehearsal:pair:"):
        # 훈련 HTTP 턴은 실행 소유권만 갖는다. 기존 rehearsal 히스토리는
        # session_id IS NULL 계약으로 읽으므로 일반 대화로 이주하지 않는다.
        return "0", []
    _, a, b = owner.split(":")
    return ("((from_agent_id=? AND to_agent_id=?) OR (from_agent_id=? AND to_agent_id=?)) "
            "AND COALESCE(contact_type,'gui') NOT IN ('research','rehearsal')"), [a, b, b, a]


def legacy_id(owner):
    return "legacy-" + uuid.uuid5(uuid.NAMESPACE_URL, owner).hex


def rehearsal_session(db_path=None, binding=None):
    """지금 턴이 부른 쪽이 청해 연 에이전트 예행 대화(legacy 가 아닌 것)에 묶여 있으면 그 세션 id, 아니면 None.

    binding = 입구가 미리 연 턴. 명령 입구는 턴 범위에 들어가기 전에 이력을 읽고 요청을 저장하므로 그때 건넨다.

    에이전트의 예행 문답은 세션 없이(session_id NULL) 쌓이는 것이 기존 계약이다. 새 예행 대화의 문답만 그 세션에
    묶어, 기존 예행 이력과 서로 보이지 않게 한다(2026-11-27). 시스템 AI 의 예행(owner 'rehearsal')은 문답이 늘
    세션에 묶이므로 여기 해당하지 않는다.
    """
    b = binding or current()
    if not b or not str(b.owner).startswith("rehearsal:"):
        return None
    if db_path is not None and Path(b.db_path).resolve() != Path(db_path).resolve():
        return None
    return None if b.session_id == legacy_id(b.owner) else b.session_id


def legacy(conn, owner, table):
    sid = legacy_id(owner)
    stamp = now()
    conn.execute("""INSERT OR IGNORE INTO conversation_sessions
        (id,owner,title,created_at,updated_at,legacy) VALUES (?,?,?,?,?,1)""",
        (sid, owner, "기존 대화", stamp, stamp))
    where, args = _predicate(owner, table)
    conn.execute(f"UPDATE {table} SET session_id=? WHERE session_id IS NULL AND {where}", [sid, *args])
    return sid


def resolve(conn, path, owner, table):
    """실행 중인 소유권만 계승한다. 다른 대화 상대의 위임 기록은 그 상대의 기존 대화다."""
    b = current()
    if b and Path(b.db_path).resolve() == Path(path).resolve() and b.owner == owner:
        row = conn.execute("SELECT owner FROM conversation_sessions WHERE id=?", (b.session_id,)).fetchone()
        if not row or row[0] != owner:
            raise ValueError("세션 소유자가 일치하지 않습니다")
        from turn_checkpoints import revision
        if revision(conn, b.session_id) != b.revision:
            raise ValueError("대화 판본이 변경돼 이전 턴의 메시지를 추가하지 않습니다")
        return b.session_id
    return legacy(conn, owner, table)


def touch(conn, sid, content=None):
    conn.execute("UPDATE conversation_sessions SET updated_at=? WHERE id=?", (now(), sid))
    if content:
        conn.execute("""UPDATE conversation_sessions SET title=? WHERE id=? AND title='새 세션'""",
                     (" ".join(content.split())[:60], sid))


class SessionStore:
    def __init__(self, path, table, owner, *, create_legacy=True, recover_turns=True):
        self.path, self.table, self.owner = str(path), table, owner
        with connection(path) as conn:
            ensure_schema(conn, table)
            if create_legacy and table is not None:
                legacy(conn, owner, table)
            with _task_lock:
                if self.path not in _loaded_paths:
                    for row in conn.execute("""SELECT t.task_id,t.session_id,t.turn_id,s.owner,t.revision FROM conversation_task_links t
                        JOIN conversation_sessions s ON s.id=t.session_id"""):
                        _task_bindings[row[0]] = Binding(self.path, row[1], row[3], row[2], row[4])
                    _loaded_paths.add(self.path)
            if recover_turns:
                conn.execute("""UPDATE conversation_turns SET state='interrupted',finished_at=?
                WHERE state='running' AND process!=?""", (now(), _PROCESS))
                conn.execute("""UPDATE turn_followups SET state='held' WHERE state='queued'
                    AND EXISTS (SELECT 1 FROM conversation_turns t WHERE t.id=turn_followups.parent
                    AND (t.state='interrupted' OR t.process!=?))""", (_PROCESS,))

    def require(self, conn, sid):
        # 이전 DB의 archived 열은 읽거나 갱신하지 않는다. 모든 대화는 항상 재개할 수 있다.
        row = conn.execute("""SELECT id,owner,title,created_at,updated_at,legacy
            FROM conversation_sessions WHERE id=? AND owner=?""", (sid, self.owner)).fetchone()
        if not row:
            raise ValueError("이 대상에 속한 세션이 아닙니다")
        return dict(row)

    def list(self):
        with connection(self.path) as conn:
            return [dict(r) for r in conn.execute("""SELECT s.id,s.owner,s.title,s.created_at,s.updated_at,s.legacy,
                EXISTS(SELECT 1 FROM conversation_turns t WHERE t.session_id=s.id AND t.state='running') AS running
                FROM conversation_sessions s WHERE owner=? ORDER BY updated_at DESC,id""", (self.owner,))]

    def create(self, title="새 세션", *, reuse_empty=False):
        sid, stamp = uuid.uuid4().hex, now()
        title = title.strip()[:120] or "새 세션"
        with connection(self.path) as conn:
            if reuse_empty and title == "새 세션":
                # 여러 창/연타가 동시에 들어와도 빈 대화 하나만 만든다.
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(f"""SELECT s.id FROM conversation_sessions s
                    WHERE s.owner=? AND s.legacy=0 AND s.title='새 세션'
                    AND NOT EXISTS (SELECT 1 FROM {self.table} m WHERE m.session_id=s.id)
                    AND NOT EXISTS (SELECT 1 FROM conversation_turns t WHERE t.session_id=s.id)
                    AND NOT EXISTS (SELECT 1 FROM conversation_task_links l WHERE l.session_id=s.id)
                    ORDER BY s.created_at DESC,s.id DESC LIMIT 1""", (self.owner,)).fetchone()
                if row:
                    return self.require(conn, row[0])
            conn.execute("""INSERT INTO conversation_sessions
                (id,owner,title,created_at,updated_at) VALUES (?,?,?,?,?)""",
                (sid, self.owner, title, stamp, stamp))
            return self.require(conn, sid)

    def named(self, key, title=""):
        """표면이 제 대화 번호로 가리키는 세션. 같은 소유자의 같은 번호는 늘 같은 세션이다(없으면 만든다)."""
        sid, stamp = uuid.uuid5(uuid.NAMESPACE_URL, self.owner + "\n" + str(key)).hex, now()
        with connection(self.path) as conn:
            conn.execute("""INSERT OR IGNORE INTO conversation_sessions
                (id,owner,title,created_at,updated_at) VALUES (?,?,?,?,?)""",
                (sid, self.owner, str(title).strip()[:120] or "새 세션", stamp, stamp))
            return self.require(conn, sid)

    def update(self, sid, title=None):
        with connection(self.path) as conn:
            self.require(conn, sid)
            if title is not None:
                if not title.strip():
                    raise ValueError("세션 이름을 입력해주세요")
                conn.execute("UPDATE conversation_sessions SET title=? WHERE id=?", (title.strip()[:120], sid))
            return self.require(conn, sid)

    def history(self, sid, before=None, limit=50):
        if not 1 <= limit <= 100:
            raise ValueError("대화 조회 개수는 1~100이어야 합니다")
        with connection(self.path) as conn:
            self.require(conn, sid)
            rows = conn.execute(f"SELECT * FROM {self.table} WHERE session_id=? AND {__import__('turn_checkpoints').visible(self.table)} AND id<? ORDER BY id DESC LIMIT ?",
                                (sid, before or 9223372036854775807, limit + 1)).fetchall()
            messages = []
            human = None
            if self.table == "messages":
                r = conn.execute("SELECT id FROM agents WHERE name='user'").fetchone()
                human = r[0] if r else None
            for row in reversed(rows[:limit]):
                r = dict(row)
                timestamp = r.get("timestamp") or r.get("message_time")
                if timestamp:
                    parsed = datetime.fromisoformat(timestamp)
                    if parsed.tzinfo is None:
                        parsed = parsed.astimezone() if self.table == "conversations" else parsed.replace(tzinfo=timezone.utc)
                    timestamp = parsed.isoformat()
                messages.append({"id": str(r["id"]), "content": r["content"],
                    "turn_id": r.get("request_turn_id"),
                    "role": r.get("role", "user" if r.get("from_agent_id") == human else "assistant"),
                    "timestamp": timestamp,
                    "images": json.loads(r["images"]) if r.get("images") else []})
                if messages[-1]['role'] == 'assistant':
                    event = conn.execute("SELECT payload FROM conversation_events WHERE session_id=? "
                        "AND json_extract(payload,'$.message_id')=? "
                        "AND json_extract(payload,'$.type') IN ('response','auto_report') ORDER BY id DESC LIMIT 1",
                        (sid, r['id'])).fetchone()
                    messages[-1]['evaluation'] = (json.loads(event[0]).get('evaluation') or {}) if event else {}
            return {"messages": messages, "has_older": len(rows) > limit}

    def begin(self, sid):
        return self.begin_request(sid)[0]

    def begin_request(self, sid, request_id=None, digest=None, *, after="", payload=None,
                      claim=False, expected=None, attachments=0, turn_id=None):
        """턴을 열고 (Binding, 새로 열었는가)를 돌려준다. 같은 요청 키·같은 내용의 재전송은 최초 턴의 영수증이다.

        키와 턴은 한 트랜잭션에 남는다 — 턴을 열지 못하면 키도 남지 않는다. 다른 내용에 같은 키는 거절한다.
        turn_id 는 표면이 이미 접수하며 정한 턴 번호다 — 접수 기록과 턴 원장이 한 번호를 쓴다."""
        tid = str(turn_id) if turn_id else uuid.uuid4().hex
        with connection(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            self.require(conn, sid)
            import turn_checkpoints
            current_rev = turn_checkpoints.revision(conn, sid)
            if expected is not None and expected != current_rev:
                raise ValueError("대화 판본이 바뀌었습니다.")
            if request_id:
                conn.execute("""CREATE TABLE IF NOT EXISTS chat_request_keys (
                    sid TEXT NOT NULL, request_id TEXT NOT NULL, digest TEXT NOT NULL, tid TEXT NOT NULL,
                    revision INTEGER NOT NULL, PRIMARY KEY(sid, request_id))""")
                old = conn.execute("SELECT digest,tid,revision FROM chat_request_keys WHERE sid=? AND request_id=?",
                                   (sid, request_id)).fetchone()
                if old:
                    if old["digest"] != digest:
                        raise ValueError("같은 요청 키로 다른 내용을 보낼 수 없습니다")
                    return Binding(self.path, sid, self.owner, old["tid"], old["revision"]), False
            turn_checkpoints.assert_unlocked(conn, sid)
            if turn_id and conn.execute("SELECT 1 FROM conversation_turns WHERE id=?", (tid,)).fetchone():
                raise ValueError("이미 쓰인 턴 번호입니다")
            receipt = turn_followups.check(conn, sid, current_rev, request_id, digest, after, payload, claim)
            if receipt:
                return None, receipt
            if request_id:
                conn.execute("INSERT INTO chat_request_keys VALUES (?,?,?,?,?)",
                             (sid, request_id, digest, tid, turn_checkpoints.revision(conn, sid)))
            try:
                conn.execute("INSERT INTO conversation_turns(id,session_id,state,process,started_at,finished_at,error) VALUES (?,?,?,?,?,?,?)",
                             (tid, sid, "running", _PROCESS, now(), None, None))
            except sqlite3.IntegrityError as exc:
                raise ValueError("이 세션에는 이미 실행 중인 작업이 있습니다") from exc
            if attachments:
                conn.execute("INSERT INTO conversation_events(session_id,turn_id,created_at,payload) VALUES (?,?,?,?)",
                             (sid, tid, now(), json.dumps({"type": "attachments_received", "count": attachments})))
            if claim:
                turn_followups.assigned(conn, sid, current_rev, request_id, tid)
            turn_checkpoints.capture(conn, self.table, sid, tid)
            revision = turn_checkpoints.revision(conn, sid)
        return Binding(self.path, sid, self.owner, tid, revision), True

    def resume_unwritten_report(self, binding):
        """보고 턴을 열고 첫 행을 쓰기 전에 끊긴 경우만 같은 턴의 수신을 재개한다."""
        import turn_checkpoints
        with connection(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            self.require(conn, binding.session_id)
            if turn_checkpoints.revision(conn, binding.session_id) != binding.revision:
                return False
            turn_checkpoints.assert_unlocked(conn, binding.session_id)
            try:
                claimed = conn.execute(f"""UPDATE conversation_turns SET state='running',process=?,
                    finished_at=NULL,error=NULL WHERE session_id=? AND id=? AND state IN ('interrupted','failed')
                    AND NOT EXISTS (SELECT 1 FROM {self.table} WHERE session_id=? AND request_turn_id=?)""",
                    (_PROCESS, binding.session_id, binding.turn_id, binding.session_id, binding.turn_id))
            except sqlite3.IntegrityError as exc:
                raise ValueError("이 세션에는 이미 실행 중인 작업이 있습니다") from exc
            return claimed.rowcount == 1

    def finish(self, binding, state="completed", error=None):
        with connection(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if state == 'failed' and conn.execute("""SELECT 1 FROM conversation_events WHERE turn_id=? AND session_id=?
                    AND json_extract(payload, '$.late')=1 AND json_extract(payload, '$.type')='response' LIMIT 1""",
                    (binding.turn_id, binding.session_id)).fetchone():
                state, error = 'completed', None
            conn.execute("UPDATE conversation_turns SET state=?,finished_at=?,error=?,progress='' WHERE id=?",
                         (state, now(), error, binding.turn_id))
            turn_followups.close(conn, binding.session_id, binding.turn_id, state == 'completed')
            touch(conn, binding.session_id)


def progress_sink(binding, min_beat_interval_s=0.2):
    """HTTP 턴(/system-ai/chat 등)의 진행 수신자 — supervision_bus 진행 신고를 이 턴의 progress 칸에 쓴다 (2026-10-28, 긴문장 100회차 L100-5).

    10-26 이음새는 WS 채팅(chat_streams.make_progress_sink → 런 큐 → record_event)만 받았다. HTTP 턴도 owned_turn 으로
    같은 저장소에 턴을 열지만 수신자가 없어 progress 가 영원히 빈 칸이었다(100회차 독립 AI 턴 433초 전이 0 vs 버스 신고 1).
    규율은 WS 와 같다 — 좌표(step/action)는 바로 쓰고 기억하며, 움직임(detail 만인 beat)은 마지막 좌표를 덧붙여 쓰되 짧은 연속은 접는다.
    실행 스레드(MCP 재진입·병렬 가지)에서 불리므로 current() 가 아니라 받은 binding 으로 쓴다. 턴이 끝나면 clear_progress."""
    from supervision_bus import ProgressSink

    def put(event):
        if not binding or not binding.turn_id:
            return
        try:
            with connection(binding.db_path) as conn:
                conn.execute("UPDATE conversation_turns SET progress=? WHERE id=? AND state='running'",
                             (json.dumps(event, ensure_ascii=False, default=str), binding.turn_id))
        except Exception:
            pass   # 신고가 본 실행을 깨지 않는다
    return ProgressSink(put, min_beat_interval_s)


def clear_progress(binding):
    """턴이 끝났다 — 진행은 현재값이므로 비운다(WS 경로의 response/error 때와 같다)."""
    if not binding or not binding.turn_id:
        return
    try:
        with connection(binding.db_path) as conn:
            conn.execute("UPDATE conversation_turns SET progress='' WHERE id=?", (binding.turn_id,))
    except Exception:
        pass


def record_event(payload):
    b = current()
    if not b or not b.turn_id or payload.get("type") == "pong":
        return
    kind = payload.get("type")
    with connection(b.db_path) as conn:
        if kind == "stream_chunk":
            conn.execute("UPDATE conversation_turns SET stream_content=substr(stream_content || ?, -64000) WHERE id=?",
                         (str(payload.get("content", "")), b.turn_id))
            return
        if kind == "progress":
            # 진행은 턴의 현재값 — 사건으로 쌓지 않는다(초당 수 건·마지막 것만 뜻이 있다). 표면이 폴링으로 읽는다.
            conn.execute("UPDATE conversation_turns SET progress=? WHERE id=?",
                         (json.dumps(payload, ensure_ascii=False, default=str), b.turn_id))
            return
        if kind == "tool_start":
            # 도구 호출 앞의 중간 서술은 사건으로 남긴다 — 최종 응답이 와도 "지나온 과정"이 대화에 보이도록(2026-10-26).
            row = conn.execute("SELECT stream_content FROM conversation_turns WHERE id=?", (b.turn_id,)).fetchone()
            draft = (row[0] if row else "") or ""
            if draft.strip():
                interim = {"type": "interim_text", "content": draft,
                           "session_id": b.session_id, "turn_id": b.turn_id}
                conn.execute("INSERT INTO conversation_events(session_id,turn_id,created_at,payload) VALUES (?,?,?,?)",
                             (b.session_id, b.turn_id, now(), json.dumps(interim, ensure_ascii=False)))
        if kind in ("tool_start", "response", "error", "cancelled"):
            conn.execute("UPDATE conversation_turns SET stream_content='' WHERE id=?", (b.turn_id,))
        if kind in ("tool_result", "response", "error", "cancelled"):
            conn.execute("UPDATE conversation_turns SET progress='' WHERE id=?", (b.turn_id,))
        conn.execute("INSERT INTO conversation_events(session_id,turn_id,created_at,payload) VALUES (?,?,?,?)",
                     (b.session_id, b.turn_id, now(), json.dumps(payload, ensure_ascii=False, default=str)))


def interim_texts(conn, finals, sid=None):
    """화면에 보일 턴의 중간 답변만 모은다. 모델 문맥과 원문 메시지 수는 바꾸지 않는다."""
    if not finals or not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='conversation_events'").fetchone():
        return {}
    marks = ",".join("?" for _ in finals)
    scope_sql = " AND session_id=?" if sid is not None else ""
    params = [*finals, sid] if sid is not None else list(finals)
    rows = conn.execute(f"""SELECT turn_id, json_extract(payload,'$.content') FROM conversation_events
        WHERE turn_id IN ({marks}){scope_sql} AND json_extract(payload,'$.type')='interim_text'
        ORDER BY id""", params)
    result = {}
    for turn, content in rows:
        text = content.strip() if isinstance(content, str) else ""
        if text and text not in (finals[turn] or "") and text not in result.get(turn, ()):
            result.setdefault(turn, []).append(text)
    return result


class HistoryMessage(dict):
    """공급자에는 role/content만 직렬화하고 조립된 메시지의 출처는 내부에 둔다."""

    def __init__(self, message, episode_ids):
        super().__init__(message)
        self.episode_ids = episode_ids


def request_turn(sid):
    binding = current()
    return binding.turn_id if binding and binding.session_id == sid else None


def history_episodes(conn, sid, turns, *, task=None):
    turns = sorted({turn for turn in turns if turn})
    if not turns or not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='execution_identity'").fetchone():
        return {}
    marks = ",".join("?" for _ in turns)
    rows = conn.execute(f"""SELECT l.turn_id,e.episode_id FROM conversation_task_links l
        JOIN execution_identity e ON e.task_id=l.task_id
        WHERE l.session_id=? AND l.turn_id IN ({marks}) AND substr(e.agent_key,-length(?))=?
        AND (? IS NULL OR l.task_id=?)""",
                        (sid, *turns, "@session:" + sid, "@session:" + sid, task, task))
    by_turn = {}
    for turn, episode in rows:
        by_turn.setdefault(turn, []).append(episode)
    return by_turn


def bounded_history(history, max_chars=60000):
    """긴 최근 발화도 상한을 둔다. 원문은 DB에 보존하고 생략을 표시한다."""
    result, remaining = [], max_chars
    for row in reversed(history):
        if remaining <= 0:
            break
        item = HistoryMessage(row, row.episode_ids) if isinstance(row, HistoryMessage) else dict(row)
        content = str(item.get("content", ""))
        if len(content) > min(16000, remaining):
            cap = min(16000, remaining)
            content = content[:cap//2] + "\n[일부 생략 — 세션 원문에서 확인 가능]\n" + content[-cap//2:]
        item["content"] = content
        remaining -= len(content)
        result.append(item)
    return list(reversed(result))


def revision_suffix(binding):
    if not binding:
        return ''
    import turn_checkpoints
    with connection(binding.db_path) as conn:
        value = turn_checkpoints.revision(conn, binding.session_id)
    return '@revision:' + str(value) if value else ''


def record_receipt(value):
    binding = effect_current()
    if not binding:
        return
    ref = value['task_ref']
    with connection(binding.db_path) as conn:
        conn.execute('INSERT OR IGNORE INTO conversation_owned_receipts VALUES (?,?,?,?,?)',
                     (binding.session_id, ref['kind'], ref['task_id'], json.dumps(ref), binding.turn_id))


import task_receipts
# Inversion: base declares the observation hook; the owning datastore supplies it.
task_receipts.register_receipt_sink(record_receipt)
