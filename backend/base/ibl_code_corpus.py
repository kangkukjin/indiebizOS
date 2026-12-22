"""Edition-aware original source ledger; private runtime observations only."""
from datetime import datetime
from ibl_edition import program_hash


_CORPUS_ERROR_CAP = 500
_CORPUS_DDL = """
    CREATE TABLE IF NOT EXISTS ibl_code_corpus (
        code_sha256 TEXT PRIMARY KEY,
        code TEXT NOT NULL,
        code_chars INTEGER NOT NULL,
        masked INTEGER NOT NULL DEFAULT 0,
        first_seen TEXT NOT NULL,
        last_seen TEXT NOT NULL,
        seen_count INTEGER NOT NULL DEFAULT 0,
        success_count INTEGER NOT NULL DEFAULT 0,
        fail_count INTEGER NOT NULL DEFAULT 0,
        last_success INTEGER,
        last_ms INTEGER,
        last_error TEXT,
        last_agent TEXT,
        last_origin TEXT,
        source TEXT,
        edition INTEGER NOT NULL DEFAULT 2,
        first_task TEXT,
        last_task TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_ibl_corpus_last_seen ON ibl_code_corpus(last_seen);
    CREATE TABLE IF NOT EXISTS ibl_naming_offers (
        shape TEXT PRIMARY KEY, tasks INTEGER NOT NULL, task TEXT, at TEXT NOT NULL
    );
"""


def _ensure_corpus_table() -> None:
    """ibl_code_corpus 표 보장 (idempotent) — _ensure_episode_tables 가 부팅마다 함께 부른다."""
    import episode_logger as el
    try:
        conn = el._get_db()
        try:
            conn.executescript(_CORPUS_DDL)
            have = {r[1] for r in conn.execute("PRAGMA table_info(ibl_code_corpus)")}
            for column, kind in (("edition", "INTEGER"), ("first_task", "TEXT"), ("last_task", "TEXT")):
                if column not in have:
                    conn.execute(f"ALTER TABLE ibl_code_corpus ADD COLUMN {column} {kind}")
            conn.execute('CREATE INDEX IF NOT EXISTS idx_ibl_corpus_current ON ibl_code_corpus(last_seen) WHERE edition=2 AND masked=0')
            conn.commit()
        finally:
            conn.close()
    except Exception as e:
        try:
            if el.EpisodeLogger._original_stdout:
                el.EpisodeLogger._original_stdout.write(f"[EpisodeLogger] 코퍼스 표 보장 실패: {e}\n")
        except Exception:
            pass


def record_ibl_code(code: str, success: bool, elapsed_ms=None, error="",
                    agent: str = "", origin: str = "", edition: int = 2) -> bool:
    """IBL 문장 원문 한 건을 코퍼스에 누적(upsert). 관측 훅 — 실패해도 실행을 깨지 않는다.

    반환 True=기록됨, False=빈 코드이거나 기록 실패(호출자는 무시해도 된다)."""
    import episode_logger as el
    from member_runtime import is_member
    if is_member():
        return False
    code = code if isinstance(code, str) else str(code or "")
    if not code.strip():
        return False
    try:
        sha = program_hash(code, edition)
        safe_code = el.mask_secrets(code)
        err = ""
        if error:
            err = el.mask_secrets(el.truncate_for_log(str(error), _CORPUS_ERROR_CAP))
        now = datetime.now().isoformat()
        ok = 1 if success else 0
        try:
            ms = int(elapsed_ms) if elapsed_ms is not None else None
        except (TypeError, ValueError):
            ms = None
        trace = el._current_trace()
        task = (getattr(trace, "task_id", "") or "") or None    # 되풀이를 글의 수가 아니라 일의 수로 세려고
        conn = el._get_db()
        try:
            conn.execute(
                """INSERT INTO ibl_code_corpus
                   (code_sha256, code, code_chars, masked, first_seen, last_seen, seen_count,
                    success_count, fail_count, last_success, last_ms, last_error,
                    last_agent, last_origin, source, edition, first_task, last_task)
                   VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(code_sha256) DO UPDATE SET
                     last_seen=excluded.last_seen,
                     seen_count=seen_count+1,
                     success_count=success_count+excluded.success_count,
                     fail_count=fail_count+excluded.fail_count,
                     last_success=excluded.last_success,
                     last_ms=excluded.last_ms,
                     last_error=CASE WHEN excluded.last_success=1
                                     THEN last_error ELSE excluded.last_error END,
                     last_agent=excluded.last_agent,
                     last_origin=excluded.last_origin,
                     first_task=COALESCE(first_task, excluded.first_task),
                     last_task=COALESCE(excluded.last_task, last_task),
                     source=CASE WHEN source='usage' THEN 'usage' ELSE excluded.source END""",
                (sha, safe_code, len(code), 0 if safe_code == code else 1, now, now,
                 ok, 1 - ok, ok, ms, err, str(agent or "")[:80], str(origin or "")[:40],
                 el._episode_source(), edition, task, task),
            )
            conn.execute('CREATE INDEX IF NOT EXISTS idx_ibl_corpus_current ON ibl_code_corpus(last_seen) WHERE edition=2 AND masked=0')
            conn.commit()
        finally:
            conn.close()
        return True
    except Exception:
        return False


def noun_programs(name=None, *, task=None, source=None, limit=400):
    """성공한 적 있는 프로그램 가운데 명사를 부른 것 — [{code, tasks}], 새것부터. 회원의 글은 이 원장에 없다."""
    import episode_logger as el
    where, args = ["edition=2", "masked=0", "success_count>0", "code LIKE ?"], [f"%[noun:{name or ''}%"]
    if task:
        where.append("last_task=?")
        args.append(task)
    if source:
        where.append("source=?")
        args.append(source)
    conn = el._get_db()
    try:
        rows = conn.execute("SELECT code, first_task, last_task, first_seen, last_seen FROM ibl_code_corpus WHERE "
                            + " AND ".join(where) + " ORDER BY last_seen DESC LIMIT ?", (*args, limit)).fetchall()
    finally:
        conn.close()
    # 일의 번호를 적기 전의 글은 날짜로 센다 — 같은 날의 여러 글이 한 일인지 알 수 없다.
    return [{"code": r[0], "tasks": {t for t in r[1:3] if t} or {r[3][:10], r[4][:10]}} for r in rows]


def naming_offers():
    """{명사 결합의 꼴: 이름을 제안했을 때의 일 수}."""
    import episode_logger as el
    conn = el._get_db()
    try:
        return dict(tuple(r) for r in conn.execute("SELECT shape, tasks FROM ibl_naming_offers"))
    finally:
        conn.close()


def record_naming_offer(shape, tasks, task=""):
    import episode_logger as el
    conn = el._get_db()
    try:
        conn.execute("INSERT OR REPLACE INTO ibl_naming_offers VALUES (?,?,?,?)",
                     (shape, tasks, task, datetime.now().isoformat()))
        conn.commit()
    finally:
        conn.close()
