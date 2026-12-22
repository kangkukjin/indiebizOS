"""상시 소개할 함수의 선정 — 정의(function_store)와 따로 두는 이름의 정책.

시스템 프롬프트의 `<ibl_idioms>`에 서는 이름은 매 턴 세금을 물므로 사람이 고른다
(scripts/register_idiom.py 의 --promote/--demote). 선정은 이름에 붙는다: 본문을 개정해도
선정은 남고, 선정을 바꿔도 정의 판본·실적은 바뀌지 않는다.

자리 = 함수 원장 폴더의 `introduced.json` — `{"schema": 1, "names": {"이름": {"topic": "가지", "when": "언제 부르는가"}}}`.
`topic`은 소개 블록에서 이름을 묶는 가지 이름, `when`은 정의에 설명이 없을 때 소개에 쓰는 문구다.
둘 다 정의의 일부가 아니다.

이 몸이 아직 한 번도 고르지 않았으면(그 파일이 없으면) 배포 기본 선정 `data/idioms/introduced.json`을 읽는다.
처음 고르는 순간 기본 선정에서 출발한 자기 파일이 생기고, 그 뒤로는 자기 파일만 읽는다(전부 내려도 빈 파일이 남는다).

명사도 같은 규칙이다(2026-12-22 사용자 판정): 어느 일에서나 쓰는 명사만 `nouns` 목록에 올라 `<ibl_nouns>`에 서고,
특정 업무의 명사는 그 업무의 가이드가 이름을 댄다. 자기 파일에 `nouns`가 아직 없으면 배포 기본 선정의 것을 읽는다.
"""
import json
from pathlib import Path

import function_store as store

FILE_NAME = 'introduced.json'


def path(root=None):
    """root = 함수 원장 폴더(시험이 지정). 생략하면 이 몸의 원장 폴더."""
    return (Path(root) if root is not None else store.storage_root()) / FILE_NAME


def default_path():
    """배포 기본 선정 — 저장소가 싣는 읽기 전용 파일."""
    from runtime_utils import get_base_path
    return Path(get_base_path()) / 'data' / 'idioms' / FILE_NAME


def _source(root=None):
    """지금 읽을 파일 — 이 몸이 고른 선정, 없으면 배포 기본 선정(root 를 지정한 시험은 그 폴더만 본다)."""
    own = path(root)
    if root is None and not own.exists():
        return default_path()
    return own


def stamp(root=None):
    """캐시 열쇠 — 읽는 파일이 바뀌면 달라지는 값(없으면 None)."""
    try:
        file = _source(root)
        info = file.stat()
        return (str(file), info.st_mtime_ns, info.st_size)
    except (OSError, ValueError):
        return None


def load(root=None):
    """선정된 이름 → {"topic": 가지, "when": 문구}. 파일이 없거나 형식이 다르면 선정 없음."""
    try:
        return _read(_source(root))
    except (OSError, ValueError):
        return {}


def _read(file):
    try:
        data = json.loads(Path(file).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    names = data.get('names') if isinstance(data, dict) else None
    if not isinstance(names, dict):
        return {}
    return {str(name): {'topic': str((entry or {}).get('topic') or ''),
                        'when': str((entry or {}).get('when') or '')}
            for name, entry in names.items() if isinstance(entry, dict) or entry is None}


def names(root=None):
    return frozenset(load(root))


def _read_nouns(file):
    """파일에 적힌 명사 선정. 적힌 적이 없으면 None(빈 목록은 '하나도 고르지 않음')."""
    try:
        listed = json.loads(Path(file).read_text(encoding='utf-8')).get('nouns')
    except (OSError, ValueError, AttributeError):
        return None
    return frozenset(str(n) for n in listed) if isinstance(listed, list) else None


def noun_names(root=None):
    """상시 사전에 서는 명사의 이름(`noun:` 없이)."""
    try:
        own = _read_nouns(path(root))
        if own is None and root is None:
            own = _read_nouns(default_path())
    except (OSError, ValueError):
        own = None
    return own or frozenset()


def introduce(name, *, topic=None, when=None, root=None):
    """이름을 상시 소개에 올린다. topic·when을 주지 않으면 이미 적힌 값을 지킨다."""
    return _change(name, True, {'topic': topic, 'when': when}, root)


def withdraw(name, *, root=None):
    """이름을 상시 소개에서 내린다(정의는 그대로다)."""
    return _change(name, False, None, root)


def _change(name, on, fields, root):
    name = str(name or '').strip()
    if not name:
        raise ValueError('소개 선정에는 함수 이름이 필요합니다.')
    target = (Path(root) if root is not None else store.storage_root(for_write=True)) / FILE_NAME
    with store.transaction(target.parent):
        nouns = _read_nouns(target)
        kept = {} if nouns is None else {'nouns': sorted(nouns)}
        if name.startswith('noun:'):
            chosen = set(noun_names(root) if nouns is None else nouns)
            (chosen.add if on else chosen.discard)(name[5:])
            current = _read(target) if target.exists() or root is not None else load()
            store._atomic(target, json.dumps({'schema': 1, 'names': current, 'nouns': sorted(chosen)},
                                             ensure_ascii=False, sort_keys=True, indent=2) + '\n')
            return current
        # 처음 고르는 몸은 배포 기본 선정에서 출발한다.
        current = _read(target) if target.exists() or root is not None else load()
        before = dict(current)
        if on:
            entry = dict(current.get(name) or {'topic': '', 'when': ''})
            if fields.get('topic') is not None:
                entry['topic'] = str(fields['topic']).strip().strip('/')
            if fields.get('when') is not None:
                entry['when'] = str(fields['when']).strip()
            current[name] = entry
        else:
            current.pop(name, None)
        if current != before or not target.exists():
            store._atomic(target, json.dumps({'schema': 1, 'names': current, **kept},
                                             ensure_ascii=False, sort_keys=True, indent=2) + '\n')
    return current
