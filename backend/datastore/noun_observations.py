"""관측 원장과 같음 기록 — 동사가 내놓은 명사의 행(docs/IBL_NOUN_LANGUAGE_DESIGN_2026_12_22.md §4.3·4.4).

검색 결과는 실행이 끝나면 사라진다. 정의된 명사의 행만 여기 남고, 본문과 원문은 복사하지 않는다.
이미 우리 디스크에 있는 원천(열람 기록·음악 장서 등)은 옮기지 않는다 — 사본이 둘이면 어긋난다.
같음(same)과 다름(apart)은 행을 고치지 않는 별도 기록이라 언제든 되돌린다. 원장은 주체마다 따로다.
부르는 꼴(spelled)은 원천이 "그 번호는 내 이 사물"이라고 답한 것이다 — 두 사물을 잇는 같음이 아니라 한 사물의 다른 표기다.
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
CREATE TABLE IF NOT EXISTS apart (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, id TEXT NOT NULL, other TEXT NOT NULL,
    in_kind TEXT NOT NULL, in_id TEXT NOT NULL,
    said_by TEXT NOT NULL, basis TEXT NOT NULL, created_at TEXT NOT NULL, revoked_at TEXT);
CREATE TABLE IF NOT EXISTS spelled (
    kind TEXT NOT NULL, asked TEXT NOT NULL, id TEXT NOT NULL, action TEXT NOT NULL, at TEXT NOT NULL,
    PRIMARY KEY (kind, asked));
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


def spell(kind, asked, *, action):
    """원천이 알아들은 다른 표기 {물은 글자: 원천의 식별자}. 남길 자리가 없는 주체면 False."""
    if path() is None:
        return False
    with closing(_open(write=True)) as conn, conn:
        conn.executemany('INSERT OR REPLACE INTO spelled VALUES (?,?,?,?,?)',
                         [(kind, one, ident, action, _now()) for one, ident in asked.items()])
    return True


def _table(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def spellings():
    """[(종류, 물은 글자, 식별자)]. 이 표가 없던 때의 원장이면 빈 목록."""
    conn = _open()
    if conn is None:
        return []
    with closing(conn):
        return conn.execute('SELECT kind, asked, id FROM spelled').fetchall() if _table(conn, 'spelled') else []


def seen(kind, ids, nouns):
    """ids 중 이 명사들의 관측에 나온 적이 있는 것 — 원천이 아는 번호라는 증거다."""
    conn, out, wanted = _open(), set(), set(ids)
    if conn is None or not wanted:
        return out
    with closing(conn):
        for (row,) in conn.execute(f"SELECT row FROM observed WHERE noun IN ({','.join('?' * len(nouns))})", tuple(nouns)):
            out |= {v['id'] for v in json.loads(row).values() if isinstance(v, dict) and v.get('kind') == kind and v.get('id') in wanted}
    return out


def _plain(kind, ids):
    """다른 표기로 말한 것을 원천의 식별자로."""
    known = {asked: ident for k, asked, ident in spellings() if k == kind}
    return list(dict.fromkeys(known.get(str(i), str(i)) for i in ids))


def join(kind, ids, *, said_by, basis):
    """같은 것이라고 기록한다. 이미 열려 있는 기록은 다시 쓰지 않는다. 새로 적은 수."""
    ids = _plain(kind, ids)
    if len(ids) < 2 or not basis:
        raise ValueError('같음에는 서로 다른 식별자 둘 이상과 근거가 필요합니다.')
    first, added = ids[0], 0
    with closing(_open(write=True)) as conn, conn:
        for other in ids[1:]:
            a, b = sorted((first, other))
            old = conn.execute('SELECT revoked_at IS NULL FROM same WHERE kind=? AND a=? AND b=?', (kind, a, b)).fetchall()
            if (1,) in old or old and said_by == SOURCE:     # 사람이 되돌린 이음을 원천이 다시 잇지 못한다.
                continue
            conn.execute('INSERT INTO same(kind,a,b,said_by,basis,created_at) VALUES (?,?,?,?,?,?)',
                         (kind, a, b, said_by, basis, _now()))
            added += 1
    return added


def split(kind, ids):
    """이 식별자들 사이의 같음을 되돌린다. 하나만 주면 그것에 걸린 같음 전부. 되돌린 수."""
    ids = _plain(kind, ids)
    marks = ','.join('?' * len(ids))
    word = 'OR' if len(ids) == 1 else 'AND'
    with closing(_open(write=True)) as conn, conn:
        done = conn.execute(f'UPDATE same SET revoked_at=? WHERE kind=? AND revoked_at IS NULL AND (a IN ({marks}) {word} b IN ({marks}))',
                            (_now(), kind, *ids, *ids)).rowcount
        for other in ids[1:]:       # 외부 식별자를 거쳐 이어진 것은 뒤에 적은 쪽의 이음을 끊는다.
            outer = lambda one: {x for r in conn.execute('SELECT a,b FROM same WHERE kind=? AND revoked_at IS NULL AND ? IN (a,b)', (kind, one))
                                 for x in r if x.startswith(EXTERNAL)}
            for link in outer(ids[0]) & outer(other):       # 두 칸은 글자 차례로 놓인다 — 어느 칸이 외부인지 가정하지 않는다.
                done += conn.execute('UPDATE same SET revoked_at=? WHERE kind=? AND revoked_at IS NULL AND a=? AND b=?',
                                     (_now(), kind, *sorted((other, link)))).rowcount
        return done


def _alike(kind, one, known):
    """이 식별자와 같은 것으로 확인된 전원 — 답에 보이는 대표로 말해도 같은 기록을 가리킨다."""
    return known.get((kind, one), (one, [one]))[1]


def part(kind, one, where, *, said_by, basis):
    """번호 one 이 where 의 사물들과 함께 나온 행에서는 다른 것이라고 적는다. (갈라낸 쪽의 식별자, 새로 적은 수)."""
    known, (one,) = groups(), _plain(kind, [one])
    ids = _alike(kind, one, known)
    marks = ','.join('?' * len(ids))
    with closing(_open(write=True)) as conn, conn:
        told = {(k, same): other for k, i, other in conn.execute(
            f'SELECT in_kind,in_id,other FROM apart WHERE kind=? AND id IN ({marks}) AND revoked_at IS NULL', (kind, *ids))
            for same in _alike(k, i, known)}
        new = [w for w in dict.fromkeys(where) if w not in told]
        if not new:
            return told[where[0]], 0
        count = conn.execute('SELECT count(DISTINCT other) FROM apart WHERE kind=? AND id=?', (kind, one)).fetchone()[0]
        other = f'{one}~{count + 1}'        # 되돌려도 다시 쓰지 않는다.
        conn.executemany('INSERT INTO apart(kind,id,other,in_kind,in_id,said_by,basis,created_at) VALUES (?,?,?,?,?,?,?,?)',
                         [(kind, one, other, *w, said_by, basis, _now()) for w in new])
        return other, len(new)


def unpart(kind, one, where):
    """그 자리들에서 가른 것을 되돌린다. 되돌린 수."""
    known = groups()
    with closing(_open(write=True)) as conn, conn:
        return sum(conn.execute('UPDATE apart SET revoked_at=? WHERE kind=? AND id=? AND in_kind=? AND in_id=? AND revoked_at IS NULL',
                                (_now(), kind, each, in_kind, place)).rowcount
                   for each in _alike(kind, one, known) for in_kind, in_id in where for place in _alike(in_kind, in_id, known))


def parts():
    """되돌리지 않은 다름. 이 표가 없던 때의 원장이면 빈 목록."""
    conn = _open()
    if conn is None:
        return []
    with closing(conn):
        if not _table(conn, 'apart'):
            return []
        found = conn.execute('SELECT seq,kind,id,other,in_kind,in_id,said_by,basis,created_at FROM apart WHERE revoked_at IS NULL ORDER BY seq').fetchall()
    return [dict(zip(('seq', 'kind', 'id', 'other', 'in_kind', 'in_id', 'said_by', 'basis', 'created_at'), r)) for r in found]


def label(kind, one):
    """관측에 남은 표시 이름. 없으면 식별자."""
    conn = _open()
    if conn is None:
        return one
    with closing(conn):
        for (row,) in conn.execute('SELECT row FROM observed WHERE instr(row, ?)', ('"id": ' + json.dumps(one, ensure_ascii=False),)):
            for v in json.loads(row).values():
                if isinstance(v, dict) and (v.get('kind'), v.get('id')) == (kind, one) and v.get('label'):
                    return v['label']
    return one


def beside(kind, one, in_kinds):
    """관측에서 이 사물과 한 행에 나온 in_kinds 종류의 사물들 [(종류, 식별자, 표시)] — 원천이 준 번호 그대로."""
    conn, out = _open(), {}
    if conn is None:
        return []
    with closing(conn):
        for each in _alike(kind, one, groups()):
            mark = '"id": ' + json.dumps(each, ensure_ascii=False)
            for (row,) in conn.execute('SELECT row FROM observed WHERE instr(row, ?) ORDER BY rowid', (mark,)):
                cells = [v for v in json.loads(row).values() if isinstance(v, dict) and {'kind', 'id'} <= v.keys()]
                if any(v['kind'] == kind and v['id'] == each for v in cells):
                    out.update({(v['kind'], v['id']): v.get('label') for v in cells if v['kind'] in in_kinds})
    return [(*key, label) for key, label in out.items()]


def links(kind=None):
    conn = _open()
    if conn is None:
        return []
    with closing(conn):
        found = conn.execute('SELECT seq,kind,a,b,said_by,basis,created_at FROM same WHERE revoked_at IS NULL'
                             + (' AND kind=?' if kind else '') + ' ORDER BY seq', (kind,) if kind else ()).fetchall()
    return [dict(zip(('seq', 'kind', 'a', 'b', 'said_by', 'basis', 'created_at'), row)) for row in found]


def groups(spelled=()):
    """{(종류, 식별자): (대표, [무리 전원])} — 되돌리지 않은 기록만. `외부:값` 은 잇는 매개일 뿐 대상이 아니다.

    다른 표기도 열쇠가 되지만 무리의 일원은 아니다 — 대표가 되거나 원천에 다시 묻는 데 쓰이지 않는다.
    spelled: 원장에 남길 수 없는 주체가 이 실행에서 배운 표기.
    """
    parent, others = {}, {(kind, asked): (kind, ident) for kind, asked, ident in (*spellings(), *spelled)}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = x = parent[parent[x]]
        return x
    for link in links():
        a, b = find((link['kind'], link['a'])), find((link['kind'], link['b']))
        if a != b:
            parent[max(a, b)] = min(a, b)
    for asked, thing in others.items():
        a, b = find(asked), find(thing)
        if a != b:
            parent[max(a, b)] = min(a, b)
    members = {}
    for x in list(parent):
        if not x[1].startswith(EXTERNAL):
            members.setdefault(find(x), []).append(x[1])
    out = {}
    for root, names in members.items():
        real = sorted(n for n in names if (root[0], n) not in others)
        if len(names) > 1 and real:
            out.update({(root[0], one): (real[0], real) for one in names})
    return out


EXTERNAL, SOURCE = '외부:', '원천'


def retire(noun):
    """은퇴한 명사의 관측을 지운다 — 주인이 명사를 은퇴시키고 정리를 고른 때만 부른다. 지운 수."""
    conn = _open()
    if conn is None:
        return 0
    conn.close()
    with closing(_open(write=True)) as conn, conn:
        return conn.execute('DELETE FROM observed WHERE noun=?', (noun,)).rowcount
