"""원격 런처 로그인. 코드 세대와 무관한 사용자 데이터에 토큰 지문과 절대 만료만 둔다."""
import hashlib
import hmac
import secrets
import sqlite3
from contextlib import closing
from time import time

from runtime_utils import get_data_path

LIFETIME = 7 * 24 * 60 * 60


def _path():
    return get_data_path() / "tokens" / "launcher_sessions.db"


def _digest(token, config):
    # 비밀번호 변경과 비활성화 이전에 발급된 토큰은 다시 사용할 수 없다.
    key = config["password_hash"] + ":" + config.get("session_epoch", "")
    return hmac.digest(key.encode(), token.encode(), hashlib.sha256)


def issue(config):
    path = _path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=True)
    token = secrets.token_urlsafe(32)
    now = time()
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS sessions "
                   "(digest BLOB PRIMARY KEY, expires REAL NOT NULL)")
        db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
        db.execute("INSERT INTO sessions VALUES (?, ?)", (_digest(token, config), now + LIFETIME))
    return token


def valid(token, config):
    if not config.get("enabled") or not config.get("password_hash"):
        return False
    path = _path()
    if not path.is_file():
        return False
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        row = db.execute("SELECT expires FROM sessions WHERE digest = ?",
                         (_digest(token, config),)).fetchone()
    return bool(row and isinstance(row[0], (int, float)) and time() < row[0])


def revoke(token, config):
    path = _path()
    if not config.get("password_hash") or not path.is_file():
        return
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute("DELETE FROM sessions WHERE digest = ?", (_digest(token, config),))
