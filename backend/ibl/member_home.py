"""member_home.py — 회원의 허브 쪽 자리: 자기 기기에 작업 폴더가 없는 회원(대화창)의 파일과 기억.

2026-12-10 주인 결정: "회원앱도 자기 파일을 가질 필요가 있다. 자기 기억이 누적되어야 한다 — 중앙 PC 에서건 그쪽
하드웨어건." 회원 기기가 받던 봉투(read·write·list·…·memory_recall·memory_save)를 같은 모양으로 허브의 회원
폴더에서 처리한다 — 낱말·변환기·턴 흐름은 봉투가 기기로 갔는지 여기로 왔는지 모른다(member_bridge.request).

자리: data/member_home/<회원 id>/files/ (파일) · memory.sqlite3 (대화·지속 기억·턴 원장). 세션이 끝나도 남는다.
턴 원장(세션·턴·사건)은 주인 대화와 같은 conversation_sessions 의 표다 — 회원 턴의 인계가 여기서 읽고 쓴다.
경로는 그 회원의 files/ 안으로만 풀리고, 회원에게는 그 안의 상대 경로만 보인다.
정본: docs/EXTERNAL_SERVICE_APP_HANDOFF.md '회원의 자리'.
"""
import base64
import contextlib
import fnmatch
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from pathlib import Path

DIRNAME = "member_home"
TEXT_LIMIT = 4 * 1024 * 1024          # 기기 쪽 텍스트 읽기 한도와 같다
FILE_LIMIT = 32 * 1024 * 1024         # 한 파일(기기 쪽 base64 한도와 같다)
DEFAULT_QUOTA = 2 * 1024 * 1024 * 1024  # 회원 한 사람의 폴더 전체 — member_policy.json 의 home_quota_bytes 로 바꾼다(다리가 넘긴다)
# 이 자리가 받는 낱말 봉투(limb_op.op) — 파일뿐이다. 재생(media)은 대화창 페이지가 맡는다(member_player),
# 프로그램 실행·화면·위치는 회원 기기가 있어야 한다.
LIMB_OPS = frozenset({"read", "write", "list", "mkdir", "file_move", "document_fill"})
_lock = threading.RLock()


def _base() -> Path:
    from runtime_utils import get_base_path
    return Path(get_base_path())


def serves(record: dict) -> bool:
    """이 기기의 회원은 허브의 자리를 쓰는가 — 자기 기기에 작업 폴더를 둘 수 없는 대화창."""
    return bool(record) and (record.get("env") or {}).get("client") == "talk"


def root(member_id: str, base: Path = None) -> Path:
    member_id = str(member_id or "")
    name = member_id if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", member_id) else (
        "m-" + hashlib.sha256(member_id.encode()).hexdigest()[:32])
    if not member_id:
        raise ValueError("회원 신원 없음")
    return Path(base or _base()) / "data" / DIRNAME / name


def files_root(member_id: str, base: Path = None) -> Path:
    path = root(member_id, base) / "files"
    path.mkdir(parents=True, exist_ok=True)
    return Path(os.path.realpath(path))   # 허브 경로에 링크가 끼어 있어도 안쪽 상대 경로가 같게 나온다


def _fail(kind, text):
    return {"success": False, "error_type": kind, "error": text}


def _resolve(files: Path, raw) -> Path:
    raw = str(raw if raw not in (None, "") else ".").strip()
    for head in ("~/", "./"):
        while raw.startswith(head):
            raw = raw[len(head):]
    path = Path(raw or ".")
    if path.is_absolute() or re.match(r"^[A-Za-z]:[\\/]", raw):
        raise ValueError("회원 폴더 안의 상대 경로를 쓰세요(예: papers/a.pdf)")
    real_root = Path(os.path.realpath(files))
    real = Path(os.path.realpath(real_root / path))
    if real != real_root and real_root not in real.parents:
        raise ValueError("회원 폴더 밖의 경로입니다")
    return real


def _rel(files: Path, path: Path) -> str:
    relative = os.path.relpath(path, os.path.realpath(files))
    return "." if relative == "." else Path(relative).as_posix()


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _usage(files: Path) -> int:
    total = 0
    for folder, _, names in os.walk(files):
        for name in names:
            try:
                total += os.lstat(os.path.join(folder, name)).st_size
            except OSError:
                pass
    return total


def _walk(start: Path):
    """심볼릭 링크를 따라가지 않고 일반 파일만 돈다."""
    walked = 0
    for folder, dirs, names in os.walk(start, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not os.path.islink(os.path.join(folder, d)))
        for name in sorted(names):
            walked += 1
            if walked > 20000:
                return
            path = Path(folder) / name
            if path.is_symlink() or not path.is_file():
                continue
            yield path


# ---- 파일 ----

def _read(files, c, quota=DEFAULT_QUOTA):
    path = _resolve(files, c.get("path"))
    if not path.is_file():
        return _fail("read_failed", "일반 파일을 읽을 수 없습니다")
    size = path.stat().st_size
    if c.get("encoding") == "base64":
        if size > FILE_LIMIT:
            return _fail("size_limit", "파일이 32MB를 넘습니다")
        return {"success": True, "content": base64.b64encode(path.read_bytes()).decode("ascii"),
                "encoding": "base64", "path": _rel(files, path)}
    if size > TEXT_LIMIT:
        return _fail("read_limit", "텍스트로는 4MB 이하 파일을 읽습니다 — 문서는 [self:read] 의 pages·blocks 로 나눠 읽으세요")
    data = path.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return _fail("text_required", "UTF-8 텍스트가 아닙니다 — PDF·문서는 [self:read] 로 읽으세요")
    return {"success": True, "op": "read", "path": _rel(files, path), "content": text, "sha256": _digest(data)}


def _write_bytes(files, raw_path, data: bytes, expected=None, quota=DEFAULT_QUOTA):
    path = _resolve(files, raw_path)
    if path == Path(os.path.realpath(files)) or path.is_dir():
        return _fail("no_path", "파일 경로가 필요합니다")
    if len(data) > FILE_LIMIT:
        return _fail("size_limit", "파일이 32MB를 넘습니다")
    with _lock:
        current = path.read_bytes() if path.is_file() else None
        if expected not in (None, ""):
            if expected == "missing" and current is not None:
                return _fail("conflict", "파일이 이미 있습니다 — 읽은 뒤 그 sha256 을 expected_hash 로 주세요")
            if expected != "missing" and (current is None or _digest(current) != expected):
                return _fail("conflict", "읽은 뒤에 파일이 바뀌었습니다 — 다시 읽고 쓰세요")
        if _usage(files) - (len(current) if current is not None else 0) + len(data) > quota:
            return _fail("quota", "회원 폴더의 용량 한도에 닿았습니다")
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            temporary.write_bytes(data)
            os.replace(temporary, path)
        finally:
            if temporary.exists():
                temporary.unlink()
    return {"success": True, "op": "write", "path": _rel(files, path), "bytes": len(data), "size": len(data),
            "sha256": _digest(data), "saved": True, "on": "hub_home"}


def _write(files, c, quota=DEFAULT_QUOTA):
    content = c.get("content", "")
    try:
        data = base64.b64decode(content, validate=True) if c.get("encoding") == "base64" else str(content).encode("utf-8")
    except (ValueError, TypeError):
        return _fail("invalid_base64", "base64 내용이 아닙니다")
    return _write_bytes(files, c.get("path"), data, c.get("expected_hash"), quota)


def _edit(files, c, quota=DEFAULT_QUOTA):
    path = _resolve(files, c.get("path"))
    if not path.is_file() or path.stat().st_size > FILE_LIMIT:
        return _fail("read_limit", "32MB 이하 일반 파일만 편집합니다")
    data = path.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return _fail("text_required", "UTF-8 텍스트가 아닙니다")
    old, new = str(c.get("old_string") or ""), str(c.get("new_string") or "")
    count = text.count(old) if old else 0
    if count == 0 or (count > 1 and not c.get("replace_all")):
        return _fail("match", "old_string은 파일 안에서 고유해야 합니다. 전부 바꾸려면 replace_all을 사용하세요")
    changed = text.replace(old, new) if c.get("replace_all") else text.replace(old, new, 1)
    return _write_bytes(files, c.get("path"), changed.encode("utf-8"), _digest(data), quota)


def _list(files, c, quota=DEFAULT_QUOTA):
    folder = _resolve(files, c.get("path"))
    if not folder.is_dir():
        return _fail("list_failed", "폴더가 아닙니다")
    rows = []
    for entry in sorted(folder.iterdir(), key=lambda p: p.name):
        if entry.name.startswith(".") and entry.name.endswith(".tmp"):
            continue
        is_dir = entry.is_dir() and not entry.is_symlink()
        info = entry.lstat()
        row = {"name": entry.name, "path": _rel(files, entry), "dir": is_dir, "bytes": 0 if is_dir else info.st_size,
               "mtime": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(info.st_mtime))}
        if c.get("hash"):
            row["sha256"] = None if is_dir or not entry.is_file() or info.st_size > FILE_LIMIT else _digest(entry.read_bytes())
            if row["sha256"] is None and not is_dir:
                continue  # 내용 지문을 못 내는 항목은 지문 목록에 싣지 않는다
        rows.append(row)
    return {"success": True, "op": "list", "path": _rel(files, folder), "files": rows}


def _find(files, c, quota=DEFAULT_QUOTA):
    start = _resolve(files, c.get("path"))
    pattern = str(c.get("pattern") or "")
    grep = c.get("op") == "grep"
    if grep and not pattern:
        return _fail("input", "pattern 이 필요합니다")
    items, truncated = [], False
    for path in _walk(start) if start.is_dir() else [start]:
        if len(items) >= 500:
            truncated = True
            break
        if not grep:
            if not pattern or fnmatch.fnmatch(path.name, pattern):
                items.append({"path": _rel(files, path), "name": path.name})
            continue
        if path.stat().st_size > 2 * 1024 * 1024:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for number, line in enumerate(text.split("\n"), 1):
            if pattern in line:
                items.append({"path": _rel(files, path), "line": number, "text": line[:400]})
                if len(items) >= 500:
                    truncated = True
                    break
    return {"success": True, "items": items, "count": len(items), "truncated": truncated}


def _mkdir(files, c, quota=DEFAULT_QUOTA):
    path = _resolve(files, c.get("path"))
    path.mkdir(parents=True, exist_ok=True)
    return {"success": True, "path": _rel(files, path)}


def _move(files, c, quota=DEFAULT_QUOTA):
    if not c.get("path") or not c.get("dest"):
        return _fail("path_required", "src와 dest가 필요합니다")
    source, dest = _resolve(files, c.get("path")), _resolve(files, c.get("dest"))
    if not source.exists() or source == Path(os.path.realpath(files)):
        return _fail("move_failed", "옮길 파일이 없습니다")
    if dest.exists():
        return _fail("exists", "대상 파일이 이미 있습니다")
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.rename(source, dest)
    return {"success": True, "path": _rel(files, dest)}


# ---- 기억 ----

@contextlib.contextmanager
def _db(home: Path):
    home.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(home / "memory.sqlite3", timeout=10)
    try:
        with conn:
            _schema(conn)
            yield conn
    finally:
        conn.close()


def _schema(conn):
    conn.executescript(
        "CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY, user TEXT, assistant TEXT, created REAL, task_id TEXT);"
        "CREATE TABLE IF NOT EXISTS episodes(id TEXT PRIMARY KEY, body TEXT);"
        "CREATE TABLE IF NOT EXISTS memories(id TEXT PRIMARY KEY, content TEXT, created REAL);"
        "CREATE INDEX IF NOT EXISTS conversations_task ON conversations(task_id, created);")


    conn.execute("""CREATE TEMP VIEW talk_answers AS
        SELECT c.rowid AS rowid,c.* FROM conversations c LEFT JOIN episodes e ON c.id=e.id
        WHERE coalesce(json_extract(CASE WHEN json_valid(e.body) THEN e.body END,'$.success'),1)!=0""")


def database(member_id: str, base: Path = None) -> Path:
    """이 회원의 기억 저장소 파일. 회원 턴의 턴 원장(세션·턴·사건)도 여기 둔다 — 회원의 것은 회원의 자리에."""
    home = root(member_id, base)
    home.mkdir(parents=True, exist_ok=True)
    return home / "memory.sqlite3"


@contextlib.contextmanager
def talk_database(member_id):
    with _lock, _db(root(member_id)) as db:
        yield db


def _memory_save(home, c):
    record = c.get("record") or {}
    identifier = record.get("id")
    if not isinstance(identifier, str) or not identifier:
        return _fail("id_required", "기억 ID가 필요합니다")
    with _lock, _db(home) as conn:
        if isinstance(record.get("content"), str):
            content = record["content"].strip()
            # 같은 문장을 두 번 쌓지 않는다 — 선별은 턴마다 돌아 같은 사실을 다시 고를 수 있다.
            if content and not conn.execute("SELECT 1 FROM memories WHERE content=?", (content,)).fetchone():
                conn.execute("INSERT OR REPLACE INTO memories VALUES(?,?,?)", (identifier, content, time.time()))
        else:
            conn.execute("INSERT OR IGNORE INTO conversations(id,user,assistant,created,task_id) VALUES(?,?,?,?,?)",
                         (identifier, str(record.get("user") or ""), ("" if (record.get("episode") or {}).get("success") is False else str(record.get("assistant") or "")), time.time(),
                          str(c.get("task_id") or "")))
            conn.execute("INSERT OR IGNORE INTO episodes VALUES(?,?)",
                         (identifier, json.dumps(record.get("episode"), ensure_ascii=False, default=str)))
    return {"success": True, "saved": True, "id": identifier}


FILES_SHOWN = 60   # 회상에 싣는 파일 경로 수 — 넘치면 files_count 가 전체 수를 말한다


def _words(text):
    return {w for w in re.findall(r"[0-9A-Za-z가-힣]{2,}", str(text or "").lower())}


def _memory_recall(home, files, c):
    limit = c.get("limit") if isinstance(c.get("limit"), int) and 1 <= c["limit"] <= 100 else 40
    task = str(c.get("task_id") or "")
    with _lock, _db(home) as conn:
        pairs = conn.execute("SELECT user,assistant FROM talk_answers WHERE task_id=? ORDER BY created DESC, rowid DESC LIMIT ?",
                             (task, limit)).fetchall()
        memories = conn.execute("SELECT id,content,created FROM memories ORDER BY created DESC").fetchall()
        # 다른 대화에서 나눈 최근 말 — 새 대화를 열어도 이 회원을 처음 보는 사람처럼 대하지 않게 한다.
        earlier = conn.execute("SELECT user,assistant,created FROM talk_answers WHERE task_id!=? ORDER BY created DESC LIMIT 6",
                               (task,)).fetchall()
    history = []
    for user, assistant in reversed(pairs):
        history += [{"role": "user", "content": user}, {"role": "assistant", "content": assistant}]
    query = _words(c.get("query"))
    ranked = sorted(memories, key=lambda row: (len(query & _words(row[1])), row[2]), reverse=True)[:limit]
    # 회원 폴더에 지금 있는 파일(최근 것부터) — 전에 적어 둔 기록이 어디 있는지 턴이 처음부터 안다.
    kept = []
    for path in _walk(files):
        if not (path.name.startswith(".") and path.name.endswith(".tmp")):
            kept.append((path.stat().st_mtime, _rel(files, path)))
    kept.sort(reverse=True)
    day = lambda moment: time.strftime("%Y-%m-%d", time.localtime(moment))
    return {"success": True, "history": history,
            # when = 회원이 그 말을 한 날. 기억은 회원의 말 그대로라 "이번 달"·"내일"은 이 날짜를 기준으로 읽는다.
            "memories": [{"id": i, "content": text, "when": day(created)} for i, text, created in ranked],
            "files": [{"path": rel, "modified": day(moment)} for moment, rel in kept[:FILES_SHOWN]],
            "files_count": len(kept),
            "context_truncated": len(memories) > limit,
            "earlier_conversations": [{"when": time.strftime("%Y-%m-%d %H:%M", time.localtime(created)),
                                       "user": user[:300], "assistant": assistant[:600] + (" …(이하 생략)" if len(assistant) > 600 else "")}
                                      for user, assistant, created in reversed(earlier)],
            "recent_results": [], "sentences": [], "workspace": "허브에 있는 이 회원의 폴더 — 경로는 그 안의 상대 경로로 쓴다(예: papers/a.pdf)",
            "files_available": True, "shell_available": False, "screen_available": False,
            "javascript_available": False, "environment": {"body": "hub_home"}}


def listing(member_id: str, base: Path = None) -> dict:
    """회원 화면의 '내 파일' — 폴더 안 파일 전부(최근 것부터)."""
    files = files_root(member_id, base)
    rows = []
    for path in _walk(files):
        if path.name.startswith(".") and path.name.endswith(".tmp"):
            continue
        info = path.stat()
        rows.append({"path": _rel(files, path), "bytes": info.st_size, "mtime": int(info.st_mtime)})
    rows.sort(key=lambda row: row["mtime"], reverse=True)
    return {"files": rows[:500], "count": len(rows), "usage_bytes": sum(row["bytes"] for row in rows)}


def file_path(member_id: str, raw, base: Path = None) -> Path:
    """회원 화면이 내려받을 파일의 실제 자리. 폴더 밖이거나 일반 파일이 아니면 ValueError."""
    path = _resolve(files_root(member_id, base), raw)
    if not path.is_file():
        raise ValueError("파일이 없습니다")
    return path


UPLOAD_DIR = "uploads"


def save_upload(member_id: str, name: str, data: bytes, base: Path = None, quota: int = None) -> dict:
    """대화창에서 회원이 올린 파일·사진을 회원 폴더 uploads/ 에 둔다(같은 이름이면 번호를 붙인다).

    돌려주는 path 는 회원 폴더 안 상대 경로 — 에이전트가 그 경로로 읽는다."""
    stem = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", "_", Path(str(name or "")).name).strip(" .") or "file"
    stem = stem[-120:]
    files = files_root(member_id, base)
    folder = time.strftime("%Y-%m-%d")
    candidate = f"{UPLOAD_DIR}/{folder}/{stem}"
    base_name, dot, ext = stem.rpartition(".")
    n = 2
    while (files / candidate).exists():
        candidate = f"{UPLOAD_DIR}/{folder}/{(base_name or stem)}-{n}{dot + ext if base_name else ''}"
        n += 1
    return _write_bytes(files, candidate, data, "missing", int(quota or DEFAULT_QUOTA))


def conversations(member_id: str, base: Path = None, limit: int = 100) -> dict:
    """회원 화면의 '지난 대화' — 대화(task_id=화면의 대화 번호)마다 첫 질문·질문 수·시각, 최근 것부터.

    끝난 턴(답을 받은 질문)만 남는다 — 실패·중단한 질문과 음성모델과 나눈 잡담은 이 기록에 없다."""
    home = root(member_id, base)
    if not (home / "memory.sqlite3").exists():
        return {"conversations": []}
    with _lock, _db(home) as conn:
        rows = conn.execute(
            "SELECT task_id, COUNT(*), MIN(created), MAX(created) FROM talk_answers WHERE task_id!='' "
            "GROUP BY task_id ORDER BY MAX(created) DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for task, count, started, updated in rows:
            first = conn.execute("SELECT user FROM talk_answers WHERE task_id=? ORDER BY created, rowid LIMIT 1",
                                 (task,)).fetchone()
            out.append({"id": task, "title": " ".join(str(first[0] if first else "").split())[:80],
                        "count": count, "started": int(started or 0), "updated": int(updated or 0)})
    return {"conversations": out}


def conversation(member_id: str, conversation_id: str, base: Path = None, limit: int = 200) -> dict:
    """한 대화의 질문과 답(오래된 것부터)."""
    home = root(member_id, base)
    if not (home / "memory.sqlite3").exists():
        return {"id": conversation_id, "turns": []}
    with _lock, _db(home) as conn:
        rows = conn.execute("SELECT user, assistant, created FROM talk_answers WHERE task_id=? "
                            "ORDER BY created, rowid LIMIT ?", (str(conversation_id or ""), limit)).fetchall()
    return {"id": conversation_id,
            "turns": [{"user": user, "assistant": assistant, "created": int(created or 0)} for user, assistant, created in rows]}


_FILE_OPS = {"read": _read, "write": _write, "file_edit": _edit, "list": _list, "file_find": _find, "grep": _find,
             "mkdir": _mkdir, "file_move": _move}


def execute(member_id: str, command: dict, base: Path = None, quota: int = None) -> dict:
    """회원 기기가 받던 봉투 하나를 허브의 회원 자리에서 처리한다."""
    op = command.get("op")
    quota = int(quota or DEFAULT_QUOTA)
    try:
        home = root(member_id, base)
        files = files_root(member_id, base)
        if op == "memory_save":
            return _memory_save(home, command)
        if op == "memory_recall":
            return _memory_recall(home, files, command)
        if op == "info":
            return {"success": True, "body": "hub_home", "usage_bytes": _usage(files), "quota_bytes": quota}
        if op in _FILE_OPS:
            return _FILE_OPS[op](files, command, quota)
    except ValueError as exc:
        return _fail("input", str(exc))
    except OSError as exc:
        return _fail("storage", type(exc).__name__)
    return _fail("no_body", f"이 회원의 자리는 허브의 회원 폴더입니다 — '{op}' 은(는) 회원 기기가 있어야 하는 작업입니다")


def reserved_device_name(name):
    """Windows 장치 이름은 확장자를 붙여도 일반 파일이 아니다."""
    return bool(re.fullmatch(r"(aux|con|prn|nul|com[0-9¹²³]|lpt[0-9¹²³])", name.partition(".")[0].strip(), re.I))


def script_input(files, name, limit):
    """명시한 단일 입력 사본. 링크·기기 파일·회원 폴더 밖은 받지 않는다."""
    import stat
    with _lock:
        path = _resolve(files, name)
        if path != files / name or not path.exists():
            raise ValueError("회원 폴더에서 입력 파일을 찾을 수 없습니다")
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("링크가 아닌 일반 파일만 사용할 수 있습니다")
        if info.st_size > limit:
            raise ValueError("스크립트 입력 크기 한도를 넘었습니다")
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError("스크립트 입력 크기 한도를 넘었습니다")
        return data


def publish_script_files(files, outputs, quota, check):
    """검증한 전체 결과를 회원 파일 트리 밖에서 준비하고 새 디렉터리 한 번으로 게시한다."""
    import tempfile
    import uuid
    if not outputs:
        return []
    with _lock, tempfile.TemporaryDirectory(dir=files.parent) as staging:
        if _usage(files) + sum(map(len, outputs.values())) > int(quota or DEFAULT_QUOTA):
            return _fail("quota", "회원 폴더의 용량 한도에 닿았습니다")
        folder = "results-" + uuid.uuid4().hex[:16]
        receipts = []
        for name, data in outputs.items():
            if (not re.fullmatch(r"[\w()-][\w .()-]{0,119}", name) or name.endswith((".", " "))
                    or reserved_device_name(name)):
                raise ValueError("out/ 파일 이름은 문자·숫자·공백·점·괄호·밑줄·하이픈만 지원합니다")
            with (Path(staging) / name).open("xb") as stream:
                stream.write(data)
            receipts.append({"path": f"{folder}/{name}", "sha256": _digest(data), "bytes": len(data),
                             "saved": True, "on": "hub_home"})
        check()
        os.rename(staging, files / folder)
    return receipts
