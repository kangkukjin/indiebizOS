"""Conditional registration at the existing script owner, shared by every writer."""
import hashlib
import json
import threading
from contextlib import contextmanager
from pathlib import Path
from filelock import FileLock

_LOCK = threading.RLock()
FIELDS = ('file', 'interpreter', 'description', 'timeout', 'callable_contract', 'yields')


def registry_entries(path):
    from yaml_content import load_yaml
    if not path.exists():
        return {}
    entries = load_yaml(path.read_text(encoding='utf-8'))
    if not isinstance(entries, dict) or any(not isinstance(v, dict) for v in entries.values()):
        raise ValueError('스크립트 등록부가 손상되었습니다.')
    return entries


def registry_view(path):
    shared = registry_entries(path)
    local = registry_entries(path.with_suffix('.local.yaml'))
    if shared.keys() & local.keys():
        raise ValueError('공용·개인 스크립트에 같은 등록 이름이 있습니다.')
    return {**shared, **local}


def registry_owner(path, sid, entry):
    local = path.with_suffix('.local.yaml')
    if sid in registry_entries(local):
        return local
    if sid not in registry_entries(path) and entry:
        directory = path.parent
        for parent in (directory / entry['file']).parents:
            if parent == directory or directory not in parent.parents:
                break
            marker = parent / '.origin'
            if marker.is_file() and marker.read_text().strip() == 'user':
                return local
        # A top-level private file can also be excluded by this checkout alone.
        import subprocess
        if (directory.parent.parent / '.git').exists():
            ignored = subprocess.run(
                ['git', 'check-ignore', '-q', '--', entry['file']], cwd=directory)
            if ignored.returncode == 0:
                return local
            if ignored.returncode != 1:
                raise ValueError('스크립트의 Git 제외 여부를 확인할 수 없습니다.')
    return path


def revision(entry, directory):
    if entry is None:
        return ''
    path = Path(directory) / entry.get('file', '')
    data = {k: entry.get(k) for k in FIELDS if k != 'yields' or entry.get(k)}     # 선언이 없는 옛 등록의 판은 그대로다.
    data['source'] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@contextmanager
def transaction(path):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK, FileLock(str(path) + '.lock', timeout=30):
        yield


def check_expected(params, entry, directory):
    current = revision(entry, directory)
    if 'expected_revision' in params and params['expected_revision'] != current:
        raise ValueError('스크립트 판본 충돌: 목록을 다시 읽고 변경하세요.')
    return current


def publish(root, path, directory, write, before, after, sid):
    from capability_consumers import validate_script_change
    import function_store
    impact = validate_script_change(root, path, before, after, sid, function_store.storage_root())
    write(after)
    return {'revision': revision(after.get(sid), directory),
            'callers': [r['location'] for r in impact['callers']], 'unknown': impact['unknown']}


def validate_task_scope(session, before, after):
    """A shared registry receipt cannot change scripts outside a task's paths."""
    limit = session.get('task_scope')
    if not limit:
        return
    import yaml
    from program_boundary import canonical
    before, after = yaml.safe_load(before or '{}') or {}, yaml.safe_load(after or '{}') or {}
    if not isinstance(before, dict) or not isinstance(after, dict):
        raise ValueError('스크립트 등록부 형식이 유효하지 않습니다')
    allowed = set(limit.get('paths') or [])
    for sid in before.keys() | after.keys():
        if before.get(sid) == after.get(sid):
            continue
        for registry in (before, after):
            if sid not in registry:
                continue
            entry = registry[sid]
            name = entry.get('file') if isinstance(entry, dict) else None
            if not canonical(name) or 'data/scripts/' + name not in allowed:
                raise PermissionError('업무 수리 범위 밖 스크립트 등록 변경: ' + str(sid))


@contextmanager
def activation_scope(repo, session):
    """Serialize candidate registry publication with the live definition owner."""
    relative = 'data/scripts/registry.yaml'
    if relative not in session.get('sealed', {}):
        yield
        return
    import function_store
    with function_store.transaction(), transaction(Path(repo) / relative):
        validate_candidate(repo, session)
        yield


def validate_candidate(repo, session):
    """Recheck consumers at publication, including ones created since staging."""
    import base64
    import yaml
    import function_store
    from capability_consumers import validate_script_change
    relative = 'data/scripts/registry.yaml'
    item = session.get('sealed', {}).get(relative)
    if not item:
        return
    validate_task_scope(session, base64.b64decode(item.get('before_data') or ''),
                        base64.b64decode(item.get('data') or ''))
    before = yaml.safe_load(base64.b64decode(item['before_data'])) if item.get('before_data') else {}
    after = yaml.safe_load(base64.b64decode(item['data'])) if item.get('data') else {}
    before, after = before or {}, after or {}
    if not isinstance(before, dict) or not isinstance(after, dict):
        raise ValueError('스크립트 등록부 형식이 유효하지 않습니다')
    for sid in sorted(set(before) | set(after)):
        if before.get(sid) != after.get(sid):
            validate_script_change(repo, Path(repo) / relative, before, after, sid,
                                   function_store.storage_root())
