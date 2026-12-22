"""명사의 범위 — 프로그램 안의 정의, 프로젝트, 개인 순(docs/IBL_NOUN_LANGUAGE_DESIGN_2026_12_22.md §8).

프로젝트 명사는 원장에 `noun:이름@프로젝트` 로 산다. 이름은 **그 글이 쓰인 자리**에서 찾는다: 개인 정의의 본문은
어느 프로젝트에서 불려도 개인 명사를 읽는다. 그렇지 않으면 프로젝트마다 저장된 함수의 뜻이 달라진다.
"""
from pathlib import Path


def current(project_path=None):
    """지금 일하는 프로젝트의 이름. 프로젝트 밖이면 None."""
    from thread_context import get_current_project_id
    if project_path:
        path = Path(project_path)
        if path.parent.name == 'projects':
            return path.name
    return get_current_project_id() or None


def base(key):
    """원장 열쇠 → 정의 머리의 열쇠."""
    return key.partition('@')[0] if key.startswith('noun:') else key


def project_of(key):
    return (key.partition('@')[2] or None) if key.startswith('noun:') else None


def ledger_key(key, project):
    return f'{key}@{project}' if project else key


def find(library, key, project):
    """`project` 에서 쓴 글이 부르는 `key` 의 원장 열쇠. 없으면 받은 그대로."""
    if not key.startswith('noun:') or '@' in key:
        return key
    aliases = getattr(library, 'aliases', {})
    for name in ((f'{key}@{project}',) if project else ()) + (key,):
        name = aliases.get(name, name)
        if name in library or name in getattr(library, 'conflicts', {}):
            return name
    return key


def writer(compiler, node):
    """이 노드를 쓴 글의 프로젝트 — 컴파일러가 붙여 읽은 저장 정의면 그 정의의 것."""
    for piece in compiler.source_map:
        if piece.get('start') is not None and piece['start'] <= node.start < piece['end'] and piece.get('name', '') not in ('', '<program>'):
            return project_of(piece['name'])
    return getattr(compiler.definitions, 'project', None)


def visible(library, project=None):
    """{보이는 열쇠 noun:이름: 원장 열쇠} — 이 프로젝트에서 부를 수 있는 명사들. 다른 프로젝트의 것은 없다."""
    out = {}
    for key in library:
        if isinstance(key, str) and key.startswith('noun:') and project_of(key) in (None, project):
            if project_of(key) or base(key) not in out:
                out[base(key)] = key
    return out


def scoped(library, project_path=None):
    """이 자리에서 쓴 프로그램이 볼 사전으로 만든다."""
    if hasattr(library, 'conflicts'):
        library.project = current(project_path)
    return library
