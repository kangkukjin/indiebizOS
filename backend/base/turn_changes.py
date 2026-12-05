"""턴이 정본에 남긴 변경의 기록과 되돌리기.

설계 정본: docs/SELF_REPAIR_ONE_PATH_DESIGN_2026_12_03.md §4.3·§4.4.

수리 사본을 대신한다. 에이전트는 정본을 직접 고치고, 몸은 그 턴이 쓴 경로의 앞·뒤 내용을 그림자 객체
폴더에 남긴다. 되돌리기는 그 기록만 본다 — 지금 내용이 턴의 마지막 기록과 같으면 처음 내용으로 돌리고,
다르면(남이 그 뒤에 고쳤으면) 건드리지 않고 알린다. 내용만 비교하고 권한 비트는 그 자리의 것을 둔다.

경로는 두 부류다.
  exact  몸이 경로를 아는 쓰기(파일 도구·네이티브 편집 훅·주인 연산). 자동 되돌리기는 이것에만 한다.
  other  턴이 열린 뒤 바뀐 나머지. 셸이 썼을 수도 남이 썼을 수도 있어 주인을 모른다. 목록으로만 보이고
         명시적으로 고를 때만 되돌린다.

정본 .git 은 건드리지 않는다. 그림자 색인(GIT_INDEX_FILE)과 그림자 객체 폴더(GIT_OBJECT_DIRECTORY)에만
쓰고 정본 객체는 alternates 로 읽는다. stdlib·git·restart_protocol(잠금)만 쓴다 — 워커가 죽은 뒤 제어자 쪽에서도 돈다.
git 이 없거나 저장소가 아니면 모든 연산이 기록 없이 지나간다(쓰기를 막지 않는다).
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

HOME = 'data/system_ai_state/turn_changes'
KEEP_DAYS = 30


def _home(repo):
    return Path(repo) / HOME


def _key(turn):
    text = str(turn or '')
    safe = re.sub(r'[^A-Za-z0-9_.-]', '_', text)[:80]
    return safe if safe == text and safe else (safe + '-' + hashlib.sha256(text.encode()).hexdigest()[:12])


def _record_path(repo, turn, closed=False):
    """열린 턴은 turns/, 닫힌 턴은 closed/ — 감시자는 2초마다 열린 것만 읽는다."""
    return _home(repo) / ('closed' if closed else 'turns') / (_key(turn) + '.json')


@contextmanager
def _locked(repo):
    """그림자 색인과 턴 기록의 읽고-고쳐-쓰기를 한 줄로 세운다(프로세스 사이). 잠금은 재기동 제어와 같은 커널 잠금."""
    from restart_protocol import OwnerLock
    lock = OwnerLock(_home(repo) / 'lock')
    while not lock.acquire():
        time.sleep(0.02)
    try:
        yield
    finally:
        lock.close()


def _run(repo, args, env=None, data=None):
    done = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, env=env, input=data)
    if done.returncode:
        raise RuntimeError(done.stderr.decode('utf-8', 'replace').strip() or 'git 실패: ' + ' '.join(args))
    return done.stdout


def _shadow(repo):
    """그림자 환경. 저장소가 아니거나 git 이 없으면 None."""
    repo = Path(repo)
    home = _home(repo) / 'shadow'
    marker = home / 'ready'
    try:
        if not marker.exists():
            common = Path(_run(repo, ['rev-parse', '--path-format=absolute', '--git-common-dir']).decode().strip())
            index = Path(_run(repo, ['rev-parse', '--path-format=absolute', '--git-path', 'index']).decode().strip())
            (home / 'objects').mkdir(parents=True, exist_ok=True)
            if index.is_file() and not (home / 'index').exists():
                shutil.copyfile(index, home / 'index')
            marker.write_text(str(common / 'objects'), encoding='utf-8')
        alternates = marker.read_text(encoding='utf-8').strip()
    except (OSError, RuntimeError, FileNotFoundError):
        return None
    return {**os.environ, 'GIT_INDEX_FILE': str(home / 'index'), 'GIT_OBJECT_DIRECTORY': str(home / 'objects'),
            'GIT_ALTERNATE_OBJECT_DIRECTORIES': alternates, 'GIT_OPTIONAL_LOCKS': '0'}


def _relative(repo, path):
    """저장소 안의, git 이 보는 경로면 저장소 기준 상대 경로. 아니면 None."""
    repo = Path(repo).resolve()
    target = Path(os.path.abspath(path if os.path.isabs(str(path)) else repo / path))
    try:
        relative = target.relative_to(repo).as_posix()
    except ValueError:
        try:
            relative = Path(os.path.realpath(target)).relative_to(repo).as_posix()
        except ValueError:
            return None
    if not relative or relative == '.' or relative.split('/', 1)[0] == '.git':
        return None
    return relative


def _visible(repo, relative, env):
    done = subprocess.run(['git', '-C', str(repo), 'check-ignore', '-q', '--', relative], capture_output=True, env=env)
    return done.returncode == 1


def visible(repo, path):
    """git 이 보는(무시하지 않는) 저장소 안 경로면 상대 경로, 아니면 None. 저장소가 아니면 None."""
    relative = repo and _relative(repo, path)
    env = relative and _shadow(repo)
    return relative if env and _visible(repo, relative, env) else None


def _blob(repo, relative, env):
    """지금 내용의 객체 id(그림자 폴더에 저장). 파일이 없으면 None. 링크·폴더는 다루지 않는다."""
    target = Path(repo) / relative
    if target.is_symlink() or not target.is_file():
        return None
    return _run(repo, ['hash-object', '-w', '--no-filters', '--', relative], env).decode().strip()


def _tree(repo, env):
    """git 이 보는 작업 트리 전체의 나무 id. 업무 산출물(projects·outputs)·상태·세대는 git 이 무시하므로 들지 않는다."""
    _run(repo, ['add', '-A', '--', '.'], env)
    return _run(repo, ['write-tree'], env).decode().strip()


def _tree_delta(repo, env, before, after):
    """{경로: (앞 객체 또는 None, 뒤 객체 또는 None)}. 권한 비트만 다른 것은 뺀다."""
    out = _run(repo, ['diff-tree', '-r', '-z', '--no-renames', before, after], env).decode('utf-8', 'surrogateescape')
    parts, rows = out.split('\0'), {}
    for meta, path in zip(parts[0::2], parts[1::2]):
        _, _, old, new, _ = meta.lstrip(':').split(' ')
        if old != new:
            rows[path] = (None if set(old) == {'0'} else old, None if set(new) == {'0'} else new)
    return rows


def _load(repo, turn):
    for closed in (False, True):
        try:
            return json.loads(_record_path(repo, turn, closed).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
    return None


def _kept_worthy(record):
    return bool(record.get('undone') or record.get('applied') or record.get('commits') or record.get('swap')
                or any(_changed(entry) for entry in record.get('exact', {}).values()))


def _save(repo, record):
    """열린 기록은 turns/ 에. 닫힌 기록은 남길 것이 있을 때만 closed/ 로 옮기고, 없으면 지운다."""
    closed = bool(record.get('closed'))
    path = _record_path(repo, record['turn'], closed)
    if closed:
        try:
            _record_path(repo, record['turn']).unlink()
        except OSError:
            pass
        if not _kept_worthy(record):
            try:
                path.unlink()
            except OSError:
                pass
            return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix='.write-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(record, handle, ensure_ascii=False, sort_keys=True)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def read(repo, turn):
    """턴 기록(없으면 None). 읽기만 한다."""
    return _load(repo, turn) if turn else None


def open_turn(repo, turn, *, agent='', user_origin=False, conversation=None, request=''):
    """턴을 연다. 이미 열려 있으면 그 기록을 돌려준다. 저장소가 아니면 None."""
    if not repo or not turn:
        return None
    env = _shadow(repo)
    if env is None:
        return None
    with _locked(repo):
        record = _load(repo, turn)
        if record and not record.get('closed'):
            return record
        try:
            base = _tree(repo, env)
        except RuntimeError:
            base = None
        record = {'turn': str(turn), 'agent': agent or '', 'user_origin': bool(user_origin),
                  'conversation': conversation, 'request': (request or '')[:400],
                  'worker': {'pid': os.getpid()}, 'opened_at': time.time(), 'base_tree': base,
                  'exact': {}, 'mixed': [], 'applied': {}, 'commits': [], 'undone': {}, 'closed': None}
        _save(repo, record)
        return record


def before_write(repo, turn, path):
    """몸이 경로를 아는 쓰기 직전. 그 턴의 첫 손댐이면 앞 내용을 남긴다."""
    relative = repo and turn and _relative(repo, path)
    if not relative:
        return None
    env = _shadow(repo)
    if env is None or not _visible(repo, relative, env):
        return None
    with _locked(repo):
        record = _load(repo, turn)
        if not record or record.get('closed'):
            return None
        try:
            now = _blob(repo, relative, env)
        except RuntimeError:
            return None
        entry = record['exact'].get(relative)
        if entry is None:
            target = Path(repo) / relative
            mode = (target.stat().st_mode & 0o777) if target.is_file() else None
            record['exact'][relative] = {'pre': now, 'post': now, 'mode': mode}
        elif entry['post'] != now and relative not in record['mixed']:
            record['mixed'].append(relative)       # 우리 쓰기 사이에 남이 고쳤다
        _save(repo, record)
    return relative


def after_write(repo, turn, path):
    """몸이 경로를 아는 쓰기 직후. 뒤 내용을 남긴다."""
    relative = repo and turn and _relative(repo, path)
    if not relative:
        return None
    env = _shadow(repo)
    if env is None:
        return None
    with _locked(repo):
        record = _load(repo, turn)
        if not record or record.get('closed') or relative not in record['exact']:
            return None
        try:
            record['exact'][relative]['post'] = _blob(repo, relative, env)
        except RuntimeError:
            return None
        _save(repo, record)
    return relative


@contextmanager
def writing(repo, turn, *paths):
    """`with writing(repo, turn, path): 쓰기` — 앞뒤 기록을 한 번에."""
    for path in paths:
        before_write(repo, turn, path)
    try:
        yield
    finally:
        for path in paths:
            after_write(repo, turn, path)


def _changed(entry):
    return entry['pre'] != entry['post']


def delta(repo, turn):
    """이 턴이 남긴 변경. exact = 정확히 아는 경로, other = 턴이 열린 뒤 바뀐 나머지(주인 불확실)."""
    record = read(repo, turn)
    if not record:
        return {'exact': {}, 'other': {}, 'mixed': [], 'applied': {}, 'undone': {}}
    exact = {rel: entry for rel, entry in record['exact'].items() if _changed(entry)}
    other = {}
    env = _shadow(repo)
    if env is not None and record.get('base_tree') and not record.get('closed'):
        with _locked(repo):
            try:
                now = _tree(repo, env)
                if now:
                    other = {rel: pair for rel, pair in _tree_delta(repo, env, record['base_tree'], now).items()
                             if rel not in record['exact']}
            except RuntimeError:
                other = {}
    return {'exact': exact, 'other': other, 'mixed': list(record['mixed']),
            'applied': dict(record['applied']), 'undone': dict(record['undone'])}


def _mark(entry):
    """확정 표식 — 그때의 뒤 내용. 지운 파일은 내용이 없으므로 따로 적는다."""
    return entry['post'] or 'deleted'


def is_applied(record, relative):
    entry = record['exact'].get(relative)
    return bool(entry) and record['applied'].get(relative) == _mark(entry)


def unapplied(record, select=None):
    """아직 확정(apply)하지 않은 정확한 경로들."""
    return sorted(rel for rel, entry in record['exact'].items()
                  if _changed(entry) and not is_applied(record, rel) and (select is None or select(rel)))


def _restore(repo, env, relative, blob, mode, filters=False):
    target = Path(repo) / relative
    if blob is None:
        if target.is_file() or target.is_symlink():
            target.unlink()
        return
    args = ['cat-file', '--filters', '--path=' + relative, blob] if filters else ['cat-file', 'blob', blob]
    data = _run(repo, args, env)
    keep = (target.stat().st_mode & 0o777) if target.is_file() else mode
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    if keep is not None:
        os.chmod(target, keep)


def undo(repo, turn, *, select=None, other=(), only_unapplied=False):
    """턴의 변경을 되돌린다.

    select: 정확한 경로 가운데 되돌릴 것을 고르는 술어(없으면 전부). other: 명시적으로 고른 그 밖의 경로들.
    지금 내용이 턴의 마지막 기록과 다르거나 섞인 경로는 건드리지 않고 skipped 에 이유와 함께 싣는다.
    되돌린 시도본(post)은 기록의 undone 에 남아 다시 꺼낼 수 있다.
    """
    result = {'restored': [], 'skipped': {}}
    env = repo and turn and _shadow(repo)
    if not env:
        return result
    with _locked(repo):
        record = _load(repo, turn)
        if not record:
            return result
        for relative in sorted(record['exact']):
            entry = record['exact'][relative]
            if not _changed(entry) or (select is not None and not select(relative)):
                continue
            if only_unapplied and is_applied(record, relative):
                continue
            if relative in record['mixed']:
                result['skipped'][relative] = '이 턴의 쓰기 사이에 다른 변경이 섞였다'
                continue
            try:
                if _blob(repo, relative, env) != entry['post']:
                    result['skipped'][relative] = '이 턴의 마지막 쓰기 뒤에 다른 변경이 있다'
                    continue
                _restore(repo, env, relative, entry['pre'], entry.get('mode'), filters=bool(entry.get('tree')))
            except (RuntimeError, OSError) as exc:
                result['skipped'][relative] = f'되돌리지 못했다: {exc}'
                continue
            record['undone'][relative] = {'pre': entry['pre'], 'post': entry['post'], 'mode': entry.get('mode')}
            record['applied'].pop(relative, None)
            del record['exact'][relative]
            result['restored'].append(relative)
        if other and record.get('base_tree'):
            try:
                now = _tree(repo, env)
                changed = _tree_delta(repo, env, record['base_tree'], now) if now else {}
            except RuntimeError:
                changed = {}
            for relative in sorted(set(other)):
                if relative in record['exact'] or relative not in changed:
                    result['skipped'].setdefault(relative, '이 턴이 열린 뒤 바뀐 경로가 아니다')
                    continue
                try:
                    _restore(repo, env, relative, changed[relative][0], None, filters=True)
                except (RuntimeError, OSError) as exc:
                    result['skipped'][relative] = f'되돌리지 못했다: {exc}'
                    continue
                result['restored'].append(relative)
        _save(repo, record)
    return result


def adopt(repo, turn, paths):
    """턴이 열린 뒤 바뀐 경로를 이 턴의 변경으로 들인다 — 셸로 만든 파일을 확정에 넣거나, 몸이 돌린 빌더의 산출물.

    명시적으로 고른 경로만 받는다. 앞 내용은 턴을 열 때의 나무에서 온다. 들인 경로 목록을 돌려준다.
    """
    env = repo and turn and _shadow(repo)
    if not env:
        return []
    taken = []
    with _locked(repo):
        record = _load(repo, turn)
        if not record or record.get('closed') or not record.get('base_tree'):
            return []
        try:
            now = _tree(repo, env)
            changed = _tree_delta(repo, env, record['base_tree'], now) if now else {}
        except RuntimeError:
            return []
        for path in paths:
            relative = _relative(repo, path)
            if not relative or relative in record['exact'] or relative not in changed:
                continue
            target = Path(repo) / relative
            try:
                post = _blob(repo, relative, env)
            except RuntimeError:
                continue
            record['exact'][relative] = {'pre': changed[relative][0], 'post': post, 'tree': True,
                                         'mode': (target.stat().st_mode & 0o777) if target.is_file() else None}
            taken.append(relative)
        _save(repo, record)
    return taken


def clean_at_open(repo, turn, relative):
    """이 경로가 턴을 열 때 커밋된 내용 그대로였는가. 아니면 남의 미커밋 변경이 깔려 있어 각인에 싣지 않는다."""
    record = read(repo, turn)
    entry = (record or {}).get('exact', {}).get(relative)
    env = _shadow(repo) if entry else None
    if not env:
        return False
    done = subprocess.run(['git', '-C', str(repo), 'rev-parse', '-q', '--verify', 'HEAD:' + relative],
                          capture_output=True, env=env)
    head = done.stdout.decode().strip() if done.returncode == 0 else None
    pre = entry['pre']
    if pre is None or head is None:
        return pre is None and head is None
    if pre == head:
        return True
    try:
        data = _run(repo, ['cat-file', 'blob', pre], env)
        return _run(repo, ['hash-object', '--stdin', '--path=' + relative], env, data).decode().strip() == head
    except RuntimeError:
        return False


def commit_split(repo, turn, paths):
    """확정할 경로를 각인에 실을 것과 뺄 것({경로: 사유})으로 가른다. 남의 변경이 깔렸거나 섞인 경로는 싣지 않는다
    (정본에는 그대로 남는다). 확정의 각인과, 그 직전 빌더가 세는 후보 색인이 같은 집합을 쓰도록 여기 하나만 둔다."""
    mixed = (read(repo, turn) or {}).get('mixed', [])
    left = {}
    for relative in paths:
        if relative in mixed:
            left[relative] = '이 턴의 쓰기 사이에 다른 변경이 섞여 각인에서 뺐다'
        elif not clean_at_open(repo, turn, relative):
            left[relative] = '턴 전부터 미커밋 변경이 있던 파일이라 각인에서 뺐다(남의 변경을 싣지 않는다)'
    return [relative for relative in paths if relative not in left], left


def reapply(repo, source, turn):
    """되돌려 둔 시도본을 지금 턴으로 다시 꺼낸다. 그 사이 내용이 바뀐 경로는 건드리지 않는다."""
    result = {'restored': [], 'skipped': {}}
    env = repo and source and turn and _shadow(repo)
    if not env:
        return result
    with _locked(repo):
        old, record = _load(repo, source), _load(repo, turn)
        if not old or not record or record.get('closed'):
            return result
        for relative in sorted(old['undone']):
            entry = old['undone'][relative]
            try:
                if _blob(repo, relative, env) != entry['pre']:
                    result['skipped'][relative] = '되돌린 뒤에 다른 변경이 있다'
                    continue
                if relative not in record['exact']:
                    target = Path(repo) / relative
                    record['exact'][relative] = {'pre': entry['pre'], 'post': entry['pre'],
                                                 'mode': (target.stat().st_mode & 0o777) if target.is_file() else entry.get('mode')}
                _restore(repo, env, relative, entry['post'], entry.get('mode'))
                record['exact'][relative]['post'] = entry['post']
            except (RuntimeError, OSError) as exc:
                result['skipped'][relative] = f'다시 꺼내지 못했다: {exc}'
                continue
            result['restored'].append(relative)
        for relative in result['restored']:
            old['undone'].pop(relative, None)
        _save(repo, old)
        _save(repo, record)
    return result


def mark_applied(repo, turn, paths, *, commit=None, swap=None):
    """확정한 경로를 적는다. swap = 세대 교체를 기다리는 변경의 {경로: sha256} 과 통지에 쓸 정보."""
    if not repo or not turn:
        return None
    with _locked(repo):
        record = _load(repo, turn)
        if not record:
            return None
        for relative in paths:
            entry = record['exact'].get(relative)
            if entry is not None:
                record['applied'][relative] = _mark(entry)
        if commit:
            record['commits'].append(commit)
        if swap is not None:
            record['swap'] = {**(record.get('swap') or {}), **swap, 'state': 'waiting', 'at': time.time()}
        _save(repo, record)
        return record


def content_sha256(repo, relative):
    target = Path(repo) / relative
    return hashlib.sha256(target.read_bytes()).hexdigest() if target.is_file() else None


def close_turn(repo, turn, *, sealed=None, outcome='ended'):
    """턴을 닫는다. sealed 술어에 드는, 확정하지 않은 정확한 경로는 되돌린다(운영에 반쪽 턴을 올리지 않는다)."""
    record = read(repo, turn)
    if not record or record.get('closed'):
        return {'restored': [], 'skipped': {}}
    result = {'restored': [], 'skipped': {}}
    if sealed is not None and unapplied(record, sealed):
        result = undo(repo, turn, select=sealed, only_unapplied=True)
    with _locked(repo):
        record = _load(repo, turn)
        if record:
            record['closed'] = {'at': time.time(), 'outcome': outcome, 'restored': result['restored'],
                                'skipped': result['skipped']}
            _save(repo, record)
    return result


def _records(repo, *folders):
    for name in folders or ('turns', 'closed'):
        folder = _home(repo) / name
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob('*.json')):
            try:
                yield json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue


def holding(repo, sealed):
    """열려 있고, 확정하지 않은 봉인 나무 변경을 쥔 턴들 — 이 동안 세대 후보를 준비하지 않는다."""
    rows = []
    for record in _records(repo, 'turns'):
        if record.get('closed'):
            continue
        paths = unapplied(record, sealed)
        if paths:
            rows.append({'turn': record['turn'], 'pid': (record.get('worker') or {}).get('pid'), 'paths': paths})
    return rows


def sweep_dead(repo, sealed, alive):
    """주인이 죽은 턴의 닫히지 않은 봉인 나무 변경을 되돌린다. alive(pid) -> bool."""
    swept = []
    for row in holding(repo, sealed):
        if row['pid'] and alive(row['pid']):
            continue
        swept.append({**row, **close_turn(repo, row['turn'], sealed=sealed, outcome='worker_died')})
    return swept


def awaiting_swap(repo):
    """세대 교체의 결말이 아직 적히지 않은 턴 기록들(기다리는 중이거나, 되돌리다 끊긴 것)."""
    return [record for record in _records(repo) if (record.get('swap') or {}).get('state') in ('waiting', 'reverting')]


def settle_swap(repo, turn, state, **more):
    with _locked(repo):
        record = _load(repo, turn)
        if record and record.get('swap'):
            record['swap'].update(state=state, settled_at=time.time(), **more)
            _save(repo, record)
        return record


def undo_applied(repo, turn):
    """교체가 실패한 턴의 확정 변경을 되돌린다(내용이 그대로인 경로만)."""
    record = read(repo, turn)
    if not record:
        return {'restored': [], 'skipped': {}}
    applied = set(record['applied'])
    return undo(repo, turn, select=lambda rel: rel in applied)


def kept(repo, *, agent=None, limit=10):
    """되돌려 보관한 시도본이 있는 닫힌 턴들(최근 것부터)."""
    rows = [record for record in _records(repo)
            if record.get('undone') and (agent is None or record.get('agent') == agent)]
    rows.sort(key=lambda r: -(r.get('opened_at') or 0))
    return [{'key': r['turn'], 'opened_at': r.get('opened_at'), 'request': r.get('request', ''),
             'paths': sorted(r['undone'])} for r in rows[:limit]]


def forget(repo, turn):
    """보관한 시도본을 버린다(정본은 이미 되돌려져 있다). 버린 경로 수."""
    with _locked(repo):
        record = _load(repo, turn)
        if not record:
            return 0
        count = len(record.get('undone') or {})
        record['undone'] = {}
        _save(repo, record)
        return count


def prune(repo, now=None, keep_days=KEEP_DAYS):
    """닫힌 지 오래된 기록과, 그만큼 오래 쓰이지 않은 그림자 객체를 지운다."""
    now = now or time.time()
    limit = now - keep_days * 86400
    removed = 0
    folder = _home(repo) / 'closed'
    if folder.is_dir():
        for path in folder.glob('*.json'):
            try:
                record = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            closed = record.get('closed') or {}
            if closed and closed.get('at', now) < limit and (record.get('swap') or {}).get('state') != 'waiting':
                path.unlink()
                removed += 1
    objects = _home(repo) / 'shadow' / 'objects'
    if objects.is_dir():
        for path in objects.glob('??/*'):
            try:
                if path.stat().st_mtime < limit:
                    path.unlink()
            except OSError:
                continue
    return removed
