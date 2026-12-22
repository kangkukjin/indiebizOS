"""관측 원장과 같음 기록 — 동사가 내놓은 명사의 행(docs/IBL_NOUN_LANGUAGE_DESIGN_2026_12_22.md §4.3·4.4).

검색 결과는 실행이 끝나면 사라진다. 정의된 명사의 행만 여기 남고, 본문과 원문은 복사하지 않는다.
이미 우리 디스크에 있는 원천(열람 기록·음악 장서 등)은 옮기지 않는다 — 사본이 둘이면 어긋난다.
같음은 행을 고치지 않는 별도 기록이라 언제든 되돌린다. 원장은 주체마다 따로다.
"""
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

_DDL = """
CREATE TABLE IF NOT EXISTS observed (
    noun TEXT NOT NULL, key TEXT NOT NULL, version TEXT NOT NULL, row TEXT NOT NULL,
    first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, action TEXT NOT NULL, run_id TEXT, call_id TEXT,
    PRIMARY KEY (noun, key, version));
CREATE TABLE IF NOT EXISTS same (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, a TEXT NOT NULL, b TEXT NOT NULL,
    said_by TEXT NOT NULL, basis TEXT NOT NULL, created_at TEXT NOT NULL, revoked_at TEXT);
CREATE INDEX IF NOT EXISTS same_open ON same(kind, a, b) WHERE revoked_at IS NULL;
"""


_member_folder = None      # 회원 신원 → 허브의 그 회원 폴더(boot_paths 가 배선)


def wire(member_folder):
    global _member_folder
    _member_folder = member_folder


def path():
    """지금 주체의 원장. 회원의 것은 그 회원의 폴더에 있다. 시험은 격리된 상태 폴더를 쓴다."""
    import principal
    who = principal.current()
    from runtime_utils import get_base_path
    base = Path(os.environ.get('INDIEBIZ_RUNTIME_STATE_DIR') or Path(get_base_path()) / 'data')
    if who.is_owner:
        return base / 'noun_observations.db'
    if who.kind != 'member' or not who.id or _member_folder is None:
        return None     # 손님·이웃에게는 남길 자기 자리가 없다.
    return Path(_member_folder(who.id)) / 'noun_observations.db'


def _open(write=False):
    target = path()
    if target is None or not write and not target.exists():
        return None
    if write:
        target.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(target), timeout=10)
        conn.execute('PRAGMA journal_mode=WAL')
        conn.executescript(_DDL)
        return conn
    return sqlite3.connect(f'file:{target}?mode=ro', uri=True, timeout=10)


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:40]


def _now():
    return datetime.now().isoformat(timespec='seconds')


def record(noun, roles, rows, *, action, run_id=None, call_id=None, at=None):
    """같은 행은 다시 쌓지 않고 마지막 때만 고친다. 값이 달라지면 새 판이다 — 전에 알던 값은 남는다."""
    at, batch = at or _now(), []
    for row in rows:
        key = _digest([[r, row[r]['kind'], row[r]['id']] for r in sorted(roles)])
        version = _digest({k: v for k, v in row.items() if k not in roles})
        batch.append((noun, key, version, json.dumps(row, ensure_ascii=False, default=str), at, at, action, run_id, call_id))
    if not batch:
        return 0
    with closing(_open(write=True)) as conn, conn:
        conn.executemany('INSERT INTO observed VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(noun, key, version) DO UPDATE SET '
                         'last_seen=max(last_seen, excluded.last_seen), row=excluded.row', batch)
    return len(batch)


def known(noun, at=''):
    """그때까지 알던 행 — 같은 대상에 값이 여럿이면 그때 마지막으로 본 값. 원장이 없으면 빈 목록."""
    limit = at + 'T99' if len(at) == 10 else at or '9999'
    conn = _open()
    if conn is None:
        return []
    with closing(conn):
        found = conn.execute('SELECT key, row, first_seen, last_seen FROM observed WHERE noun=? AND first_seen<=? '
                             'ORDER BY first_seen, rowid', (noun, limit)).fetchall()
    best = {}
    for key, row, first, last in found:
        seen = min(last, limit)
        if key not in best or seen >= best[key][0]:
            best[key] = seen, row
    return [json.loads(row) for _, row in best.values()]


def since(noun):
    """이 명사를 처음 관측한 때. 없으면 None."""
    conn = _open()
    if conn is None:
        return None
    with closing(conn):
        return conn.execute('SELECT min(first_seen) FROM observed WHERE noun=?', (noun,)).fetchone()[0]


def join(kind, ids, *, said_by, basis):
    """같은 것이라고 기록한다. 이미 열려 있는 기록은 다시 쓰지 않는다. 새로 적은 수."""
    ids = list(dict.fromkeys(str(i) for i in ids))
    if len(ids) < 2 or not basis:
        raise ValueError('같음에는 서로 다른 식별자 둘 이상과 근거가 필요합니다.')
    first, added = ids[0], 0
    with closing(_open(write=True)) as conn, conn:
        for other in ids[1:]:
            a, b = sorted((first, other))
            if conn.execute('SELECT 1 FROM same WHERE kind=? AND a=? AND b=? AND revoked_at IS NULL', (kind, a, b)).fetchone():
                continue
            conn.execute('INSERT INTO same(kind,a,b,said_by,basis,created_at) VALUES (?,?,?,?,?,?)',
                         (kind, a, b, said_by, basis, _now()))
            added += 1
    return added


def split(kind, ids):
    """이 식별자들 사이의 같음을 되돌린다. 하나만 주면 그것에 걸린 같음 전부. 되돌린 수."""
    ids = [str(i) for i in ids]
    marks = ','.join('?' * len(ids))
    word = 'OR' if len(ids) == 1 else 'AND'
    with closing(_open(write=True)) as conn, conn:
        return conn.execute(f'UPDATE same SET revoked_at=? WHERE kind=? AND revoked_at IS NULL AND (a IN ({marks}) {word} b IN ({marks}))',
                            (_now(), kind, *ids, *ids)).rowcount


def links(kind=None):
    conn = _open()
    if conn is None:
        return []
    with closing(conn):
        found = conn.execute('SELECT kind,a,b,said_by,basis,created_at FROM same WHERE revoked_at IS NULL'
                             + (' AND kind=?' if kind else '') + ' ORDER BY seq', (kind,) if kind else ()).fetchall()
    return [dict(zip(('kind', 'a', 'b', 'said_by', 'basis', 'created_at'), row)) for row in found]


def groups():
    """{(종류, 식별자): (대표, [무리 전원])} — 되돌리지 않은 기록만. `외부:값` 은 잇는 매개일 뿐 대상이 아니다."""
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = x = parent[parent[x]]
        return x
    for link in links():
        a, b = find((link['kind'], link['a'])), find((link['kind'], link['b']))
        if a != b:
            parent[max(a, b)] = min(a, b)
    members = {}
    for x in list(parent):
        if not x[1].startswith(EXTERNAL):
            members.setdefault(find(x), []).append(x[1])
    return {(root[0], one): (min(all_), sorted(all_)) for root, all_ in members.items() if len(all_) > 1 for one in all_}


EXTERNAL = '외부:'


def retire(noun):
    """은퇴한 명사의 관측을 지운다 — 주인이 명사를 은퇴시키고 정리를 고른 때만 부른다. 지운 수."""
    conn = _open()
    if conn is None:
        return 0
    conn.close()
    with closing(_open(write=True)) as conn, conn:
        return conn.execute('DELETE FROM observed WHERE noun=?', (noun,)).rowcount
