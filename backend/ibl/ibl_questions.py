"""Human input as a durable task. Only authenticated surfaces call answer()."""
from contextlib import contextmanager, closing
from dataclasses import asdict
from datetime import date, datetime, time as clock
import hashlib
import json
import logging
from pathlib import Path
import re
import sqlite3
import time
import uuid

import member_runtime
import principal
import task_receipts as tasks
from ibl_run_journal import journal_root, runs_root

KIND = 'question'
FIELD_TYPES = {'text', 'select', 'toggle', 'textarea', 'images', 'date', 'time',
               'datetime', 'recurrence', 'folder', 'files'}
RECURRENCE = {'none', 'daily', 'weekly', 'monthly', 'yearly'}
DB = 'questions.db'


def _identity():
    actor = principal.current()
    if actor.is_owner:
        return actor.key(), ''
    state = member_runtime.current()
    if (actor.kind == principal.KIND_MEMBER and actor.id and actor.device_id and state
            and actor.device_id == state['device_id']):
        return actor.key(), state.get('local_task_id', '')
    raise PermissionError('인증된 주인 또는 회원의 질문만 지원합니다.')


def _serialize(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':'))


def _check(title, fields, context):
    if not isinstance(title, str) or not title.strip() or len(title) > 512:
        raise ValueError('질문 제목은 1~512자입니다.')
    if not isinstance(fields, list) or not 1 <= len(fields) <= 64:
        raise ValueError('fields에는 입력 항목 1~64개가 필요합니다.')
    if context is not None and not (isinstance(context, str) or
            isinstance(context, list) and all(isinstance(row, dict) for row in context)):
        raise ValueError('context는 글 또는 행 목록입니다.')
    seen = set()
    for field in fields:
        if not isinstance(field, dict) or set(field) - {
                'key', 'type', 'label', 'placeholder', 'required', 'options', 'multiple'}:
            raise ValueError('fields의 항목 선언을 확인하세요.')
        key, kind = field.get('key'), field.get('type', 'text')
        if (not isinstance(key, str) or not key.strip() or len(key) > 128 or key in seen
                or key in {'__proto__', 'constructor', 'prototype', 'answered_by', 'answered_at'}):
            raise ValueError('입력 항목의 key는 중복이나 예약어 없이 지정하세요.')
        seen.add(key)
        if (not isinstance(kind, str) or kind not in FIELD_TYPES
                or any(not isinstance(field.get(k, ''), str) for k in ('label', 'placeholder'))
                or any(type(field.get(k, False)) is not bool for k in ('required', 'multiple'))):
            raise ValueError(f'{key} 필드의 형식이 잘못되었습니다.')
        if kind != 'select':
            if 'options' in field or field.get('multiple'):
                raise ValueError('options·multiple은 select 전용입니다.')
            continue
        choices = field.get('options')
        if not isinstance(choices, list) or not choices:
            raise ValueError(f'{key} 선택지가 필요합니다.')
        values = set()
        for item in choices:
            if (not isinstance(item, dict) or not isinstance(item.get('label'), str)
                    or type(item.get('value')) not in (str, int, float, bool)
                    or item['value'] == '' or _serialize(item['value']) in values):
                raise ValueError(f'{key} 선택지는 고유한 value와 label이 필요합니다.')
            values.add(_serialize(item['value']))


def _values(fields, values):
    if not isinstance(values, dict) or set(values) - {f['key'] for f in fields}:
        raise ValueError('선언된 항목으로만 답하세요.')
    if len(_serialize(values).encode()) > 262144:
        raise ValueError('답변이 너무 깁니다.')
    result = {}
    for field in fields:
        key, kind = field['key'], field.get('type', 'text')
        value = values.get(key)
        if value is None or value == [] or isinstance(value, str) and not value.strip():
            if field.get('required'):
                raise ValueError(f'{key} 항목에 답하세요.')
            result[key] = None
            continue
        ok = isinstance(value, str)
        if kind == 'select':
            allowed = {_serialize(item['value']) for item in field['options']}
            items = value if field.get('multiple') else [value]
            ok = (isinstance(items, list) and len(set(map(_serialize, items))) == len(items)
                  and all(_serialize(v) in allowed for v in items))
        elif kind == 'toggle':
            ok = type(value) is bool
        elif kind in ('images', 'files'):
            ok = isinstance(value, list) and all(isinstance(v, str) and v.strip() for v in value)
        elif kind == 'recurrence':
            ok = ok and value in RECURRENCE
        elif ok and kind in ('date', 'time', 'datetime'):
            fmt = {'date': date, 'time': clock, 'datetime': datetime}[kind]
            try:
                fmt.fromisoformat(value)
                ok = kind != 'datetime' or 'T' in value
            except ValueError:
                ok = False
        if not ok:
            raise ValueError(f'{key} 항목의 형식 또는 선택지를 확인하세요.')
        result[key] = value
    return result


def _duration(within):
    if within is None:
        return None
    match = re.fullmatch(r'([1-9][0-9]{0,7})([smhd])', str(within))
    if not match:
        raise ValueError('within은 양의 정수와 단위(s, m, h, d)로 지정하세요. 예: 2h')
    return int(match[1]) * {'s': 1, 'm': 60, 'h': 3600, 'd': 86400}[match[2]]


@contextmanager
def _transaction(root, *, create=False):
    path = root / DB
    if root.is_symlink() or path.is_symlink() or not create and not path.is_file():
        raise LookupError('물음을 찾지 못했습니다.')
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.touch(mode=0o600, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN IMMEDIATE')
        if create:
            db.execute("""CREATE TABLE IF NOT EXISTS questions(
                id TEXT PRIMARY KEY, subject TEXT, chat TEXT, fingerprint TEXT, document TEXT,
                created REAL, deadline REAL, state TEXT, ended REAL, answer TEXT, channel TEXT)""")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS opened ON questions(subject,chat,fingerprint) WHERE state='running'")
            # 이 물음을 받은 실행들 — reuse 로 이어 달린 실행이 같은 답을 다시 찾는 근거.
            db.execute("CREATE TABLE IF NOT EXISTS uses(id TEXT, run TEXT, PRIMARY KEY(id,run))")
        db.execute("UPDATE questions SET state='failed', ended=deadline WHERE state='running' AND deadline<=?", (time.time(),))
        yield db


def _ref(root, row):
    return tasks.ref(KIND, row['id'], root.name)


def _public(root, row):
    doc = json.loads(row['document'])
    return {k: doc[k] for k in ('title', 'fields', 'context', 'run_id', 'agent', 'session_id')} | {
        'task_ref': _ref(root, row), 'created_at': tasks.stamp(row['created']),
        'elapsed_s': int(max(0, time.time() - row['created'])),
        'deadline': tasks.stamp(row['deadline']) if row['deadline'] else None}


def _notify(title):
    from notify_dispatch import notify_user
    try:
        notify_user('답변을 기다립니다', title, source='question', command='open_question_inbox')
    except Exception:
        logging.exception('질문 알림 전달 실패')


def ask(params, project_path, agent_id=None):
    from conversation_sessions import effect_current
    from thread_context import get_invocation
    try:
        subject, chat = _identity()
        title, fields, context = (params.get(k) for k in ('title', 'fields', 'context'))
        _check(title, fields, context)
        duration = _duration(params.get('within'))
        content = dict(title=title, fields=fields, context=context)
        encoded = _serialize(content).encode()
        if len(encoded) > 262144:
            raise ValueError('질문과 근거를 256KB 이내로 줄이세요.')
    except (ValueError, TypeError, PermissionError) as exc:
        return {'success': False, 'error': str(exc)}
    fingerprint = hashlib.sha256(encoded).hexdigest()
    root = journal_root(project_path)
    binding = effect_current()
    invocation = get_invocation() or {}
    run_id, reuse_run = invocation.get('run_id'), invocation.get('reuse_run')
    doc = dict(content, project=str(Path(project_path).resolve()), agent=agent_id,
               session_id=binding.session_id if binding else None,
               conversation=asdict(binding) if binding else None,
               run_id=run_id)
    with _transaction(root, create=True) as db:
        # 앞 실행(reuse)이 받은 답은 그 실행을 이어 달리는 동안 같은 내용의 물음에 그대로 쓴다.
        # 영수증 열쇠는 언어 구현이 바뀌면 달라지지만, 사람이 무엇을 두고 골랐는지는 물음의 내용이 정한다.
        # 거절·만료한 물음은 이어받지 않는다 — 다시 돌린 사람은 다시 물을 기회를 원한다.
        row = db.execute("""SELECT q.* FROM questions q JOIN uses u ON u.id=q.id
                            WHERE q.subject=? AND q.chat=? AND q.fingerprint=? AND u.run=? AND q.state=?
                            ORDER BY q.ended DESC LIMIT 1""",
                         (subject, chat, fingerprint, reuse_run, tasks.SUCCEEDED)).fetchone() if reuse_run else None
        if row is None:
            row = db.execute("SELECT * FROM questions WHERE subject=? AND chat=? AND fingerprint=? AND state='running'",
                             (subject, chat, fingerprint)).fetchone()
        created = row is None
        if created:
            now, key = time.time(), uuid.uuid4().hex
            db.execute("""INSERT INTO questions(id,subject,chat,fingerprint,document,created,deadline,state)
                          VALUES(?,?,?,?,?,?,?,'running')""",
                       (key, subject, chat, fingerprint, _serialize(doc), now, now + duration if duration else None))
            row = db.execute('SELECT * FROM questions WHERE id=?', (key,)).fetchone()
        if run_id:
            db.execute('INSERT OR IGNORE INTO uses(id,run) VALUES(?,?)', (row['id'], run_id))
    if created and principal.is_owner():
        _notify(title)
    # 접수증은 접수 사실만 말한다(이어받은 물음이 이미 답해졌어도) — 답은 기다리는 쪽이 상태에서 읽는다.
    return tasks.receipt(KIND, row['id'], owner=root.name, state=tasks.RUNNING,
                         accepted_at=tasks.stamp(row['created']))


def opened():
    subject, chat = _identity()
    roots = (journal_root('.'),) if member_runtime.is_member() else (p.parent for p in runs_root().glob('*/' + DB))
    items = []
    for root in roots:
        if not (root / DB).is_file() or root.is_symlink():
            continue
        with _transaction(root) as db:
            rows = db.execute("SELECT * FROM questions WHERE subject=? AND chat=? AND state='running'", (subject, chat))
            items.extend(_public(root, row) for row in rows)
    return sorted(items, key=lambda item: item['elapsed_s'], reverse=True)


def _root(ref):
    _identity()
    owner = ref.get('owner')
    if ref.get('kind') == KIND and isinstance(owner, str):
        if member_runtime.is_member():
            root = journal_root('.')
            if owner == root.name:
                return root
        elif re.fullmatch('[a-f0-9]{64}', owner):
            return runs_root() / owner
    raise LookupError('물음을 찾지 못했습니다.')


def _row(db, ref):
    row = db.execute("SELECT * FROM questions WHERE id=? AND subject=? AND chat=?",
                     (str(ref.get('task_id')), *_identity())).fetchone()
    if row is None:
        raise LookupError('물음을 찾지 못했습니다.')
    return row


def answer(ref, values, *, decline=False, channel):
    with _transaction(_root(ref)) as db:
        row = _row(db, ref)
        if row['state'] != tasks.RUNNING:
            raise FileExistsError('이미 닫힌 물음입니다.')
        doc = json.loads(row['document'])
        if decline and values is not None:
            raise ValueError('거절할 때는 답을 함께 보낼 수 없습니다.')
        result = None if decline else _values(doc['fields'], values)
        state = tasks.CANCELLED if decline else tasks.SUCCEEDED
        db.execute('UPDATE questions SET state=?,ended=?,answer=?,channel=? WHERE id=?',
                   (state, time.time(), _serialize(result), channel, row['id']))
    from execution_signals import task_changed
    task_changed(ref)
    return {'success': True, 'state': state}


def status(ref):
    try:
        with _transaction(_root(ref)) as db:
            row = _row(db, ref)
    except (LookupError, PermissionError):
        return tasks.view(ref, tasks.UNKNOWN)
    result = json.loads(row['answer']) if row['answer'] else None
    if result is not None:
        result.update(answered_by=row['subject'], answered_at=tasks.stamp(row['ended']))
    return tasks.view(ref, row['state'], result=result, accepted_at=row['created'], ended_at=row['ended'],
                      error={tasks.FAILED: 'expired', tasks.CANCELLED: 'cancelled'}.get(row['state']))


def cancel(ref):
    try:
        answer(ref, None, decline=True, channel='task')
    except FileExistsError:
        pass
    return status(ref)


def allowed_task(params, project_path):
    ref = tasks.normalize_ref(params.get('ref'), kind=params.get('kind'),
                              task_id=params.get('task_id'), owner=params.get('owner'))
    if member_runtime.is_member() and (not ref or ref['kind'] != KIND or
                                      params.get('op', 'status') not in ('status', 'wait', 'cancel')):
        return False
    if not ref or ref['kind'] != KIND:
        return True
    return (principal.is_owner() or member_runtime.is_member()) and ref.get('owner') == journal_root(project_path).name


def register():
    tasks.register(KIND, status, cancel)


def member_project(chat, base=None):
    """Signed talk clients own a stable project outside the disposable runner directory."""
    import member_home
    actor = principal.current()
    if not chat or actor.kind != principal.KIND_MEMBER or not actor.device_id:
        raise PermissionError('회원 대화 신원이 없습니다.')
    scope = hashlib.sha256(_serialize([actor.device_id, chat]).encode()).hexdigest()
    return member_home.root(actor.id, base) / 'programs' / scope


def member_waiting(chat, *, submitted=None):
    """Bind an authenticated answer to the server's suspended request, never client code."""
    from ibl_continuations import _read
    from ibl_v2_ir import unpack
    project = member_project(chat)
    root = project / 'ibl_runs'
    for wake in sorted(root.glob('*.wake'), key=lambda p: p.stat().st_mtime, reverse=True):
        if not re.fullmatch('[a-f0-9]{32}', wake.stem):
            continue
        record = _read(wake.with_suffix('.sqlite').absolute())
        if not record:
            continue
        saved, result = record
        ref = (result.get('waiting') or {}).get('task_ref') or {}
        if (saved.get('automatic') or saved.get('project_path') != str(project.resolve())
                or saved.get('agent_id') != principal.current().key()
                or not result.get('suspended') or ref.get('kind') != KIND):
            continue
        if submitted is not None and (submitted.get('task_ref') != ref or submitted.get('run_id') != wake.stem):
            continue
        with _transaction(root) as db:
            row = db.execute('SELECT * FROM questions WHERE id=? AND subject=? AND chat=?',
                             (ref['task_id'], principal.current().key(), chat)).fetchone()
            if not row:
                continue
            if submitted is None:
                return {**_public(root, row), 'run_id': wake.stem, 'state': row['state']}
            if row['state'] == tasks.RUNNING:
                if submitted.get('decline') is not True:
                    _values(json.loads(row['document'])['fields'], submitted.get('values'))
            elif not submitted.get('resume_only'):
                raise ValueError('질문이 닫혔습니다. 대화를 다시 여세요.')
        return ref, unpack(saved['request']), saved.get('input_evidence')
    if submitted is not None:
        raise ValueError('이 대화에서 기다리는 질문이 아닙니다.')


def resume_member(submitted, sources):
    from ibl_member_library import library
    from ibl_v2_entry import handle_request
    from member_profile import scrub
    state = member_runtime.current()
    chat = state['local_task_id']
    ref, request, evidence = member_waiting(chat, submitted=submitted)
    if not submitted.get('resume_only'):
        answer(ref, submitted.get('values'), decline=submitted.get('decline', False), channel='member')
    with library(sources):
        result = handle_request({**{k: v for k, v in request.items() if k != 'reuse'},
                                 'resume': {'run_id': submitted['run_id']}},
                                str(member_project(chat)), principal.current().key(), state['cancel'].is_set,
                                input_evidence=evidence)
    if state.get('input_required'):
        return {'final': state['input_required']}
    if not result.get('success'):
        return {'error': '질문 뒤 실행을 마치지 못했습니다.', 'final': scrub(str(result.get('error', '')))}
    value = scrub(result.get('value'))
    return {'final': value if isinstance(value, str) and value else _serialize(value)}
