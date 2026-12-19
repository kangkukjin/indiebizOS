"""실행 중인 함수 호출·병렬 가지·반복 행의 결과 전달과 다음 호출을 제어한다.

정본 설계 = docs/IBL_TASK_INTERVENTION_DESIGN_2026_12_17.md (구현 순서 1~5).
열린 묶음은 실행기 안에만 있다. 개입 이력과 재개에 필요한 자료만 원장에 쓴다.
- 새 낱말·문법은 없다. `[self:task]` 의 status(view)와 steer(message 의 protocol:"ibl-part/1")가 통로다.
"""
import contextvars
import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from common.expression_eval import Binding
from common.expression_ir import ResultValue
from ibl_v2_ir import Fault, digest, pack, unpack, projection

PROTOCOL, PENDING = 'ibl-part/1', 'PART_PENDING'
SAFE = {'pure', 'read_external', 'model'}
UNDECIDED = {'accepted', 'held', 'watching'}
PREVIEW = 60000
ROW_LIMIT_MAX = 200
_LIVE, _GUARD = {}, threading.Lock()
_INHERIT = contextvars.ContextVar('ibl_part_inherit', default=None)
_SCHEMA = ('CREATE TABLE IF NOT EXISTS part_events(seq INTEGER PRIMARY KEY AUTOINCREMENT,part_id TEXT NOT NULL,'
           'join_id TEXT NOT NULL,idx INTEGER NOT NULL,kind TEXT NOT NULL,request_id TEXT UNIQUE,request_hash TEXT,'
           'meta TEXT,body TEXT,response TEXT,at REAL,actor TEXT)')


class Owner:
    """한 실행기가 지금 열어 둔 묶음. 프로세스 안에서만 유효하다."""
    def __init__(self, runtime):
        self.runtime, self.lock = runtime, threading.RLock()
        self.index, self.index_left = {}, 100000
        self.sources, self.source_count = {}, 0
        self.visited, self.failed = set(), set()
        self.joins, self.settled, self.overflow = {}, {}, False
        self.replay_all = bool(runtime.journal.part_history)
        db = runtime.journal.db
        with runtime.journal.lock:
            self.dirty = _exists(db) and bool(db.execute('SELECT 1 FROM part_events LIMIT 1').fetchone())
            # 앞 구간에서 이미 목록으로 넘어간 묶음은 재개 때 다시 열려도 내놓지 않는다 — 뒤 계산이 그 값을 이미 썼다.
            self.consumed = set()
            if self.dirty:
                for (meta,) in db.execute("SELECT meta FROM part_events WHERE kind='consumed'"):
                    data = json.loads(meta)
                    self.consumed.update(data.get('joins', []))
                    self.replay_all = self.replay_all or bool(data.get('all'))

    def verify(self):
        if self.dirty:
            with self.runtime.journal.lock:
                for part in _parts(self.runtime.journal.db).values():
                    if part['join_id'] in self.failed and not part['original_hash']:
                        continue
                    if part['state'] != 'released' and part['part_id'] not in self.visited:
                        raise Fault('PART_CHANGED', '저장된 부분 결정의 적용 지점에 도달하지 못했습니다.', kind='protocol')


class Join:
    def __init__(self, owner, node, route, items, results, states, collect, kind, specs):
        self.owner, self.node, self.items = owner, node, items
        self.results, self.states, self.collect = results, states, collect
        self.id = digest(['ibl-part-join', route])[:32]
        self.count, self.open = len(items), True
        self.kind, self.specs = kind, specs
        self.parents = [f'{j.id}.{i}' for j, i in getattr(owner.runtime.local, 'part_chain', ())]
        self.cursors = {}
        self.reads, self.guards = {}, {}

    def label(self, index):
        if self.kind == 'function':
            return self.node.data['action']
        return _label(self.items[index])

    def pending(self, part):
        index = part['index']
        return {'part_id': part['part_id'], 'index': index, 'row': index + 1,
                'label': self.label(index), 'state': part['state'], 'kind': self.kind,
                **({'reason': part['reason']} if part.get('reason') else {})}

    def defer(self):
        """하위 부분에서 양보한 동안 이미 끝난 형제의 원안도 결정할 수 있게 남긴다."""
        owner, journal = self.owner, self.owner.runtime.journal
        pending = []
        with owner.lock, journal.lock, journal.db as db:
            self.open = False
            owner.settled[self.id] = 'held'
            db.execute('BEGIN IMMEDIATE')
            for part in _parts(db, self.id).values():
                if part['state'] == 'watching':
                    from ibl_signal_control import invalidate
                    invalidate(db, self, part['index'], 'source_unavailable')
                    part.update(state='accepted', reason='source_unavailable')
                if part['state'] == 'held' and not part.get('target'):
                    pending.append(self.pending(part))
                if part['state'] != 'accepted':
                    continue
                index = part['index']
                binding = self.value(index)
                if binding is None and part['paused']:
                    # A sequential predecessor is still waiting. Don't schedule a busy resume loop.
                    _event(db, part, 'deferred', {}, actor='runtime')
                if binding is not None:
                    snapshot(db, part, self, index, binding)
                    pending.append(self.pending(part))
        return pending

    def value(self, index):
        result = self.results.get(index)
        if result is None or self.states[index] != 'ok':
            return None
        if self.collect:
            return result.select('value') if result.value.ok else None
        return result

    def execution(self, index):
        state = self.states[index]
        if state == 'ok' and self.collect and not self.results[index].value.ok:
            return 'failed'
        return {'ok': 'done', 'failed': 'failed'}.get(state, 'in_progress')

    def settle(self):
        """합류 직전. 새 보류 접수와 이 마감을 같은 잠금으로 직렬화한다."""
        owner, runtime = self.owner, self.owner.runtime
        if owner.dirty:
            runtime.check_cancelled(force=True)
        with owner.lock:
            self.open = False
            owner.joins.pop(self.id, None)
            if len(owner.settled) < 4096:
                owner.settled[self.id] = 'joined'
            else:
                owner.overflow = True
            from ibl_v2_part_impact import remember
            if not owner.dirty:
                remember(self)
                return
            journal = runtime.journal
            with journal.lock:
                db = journal.db
                db.execute('BEGIN IMMEDIATE')
                try:
                    pending = self._apply(db)
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise
            if pending:
                owner.settled[self.id] = 'held'
            else:
                remember(self)
        if pending:
            raise Fault(PENDING, f'결과 전달을 보류한 부분이 {len(pending)}개 있습니다. '
                        '[self:task]{op:"status",ref:task_ref,view:{part_id}}로 원안을 보고 '
                        'steer(protocol:"ibl-part/1")의 propose·resolve로 결정하면 같은 실행이 이어집니다.',
                        self.node, kind='suspended', details={'parts': pending, 'join_id': self.id, 'rows': self.count})

    def _apply(self, db):
        runtime, pending, decisions = self.owner.runtime, [], []
        for part in sorted(_parts(db, self.id).values(), key=lambda p: p['index']):
            index, state = part['index'], part['state']
            if state == 'released':
                continue
            if state == 'watching':
                from ibl_signal_control import check_before_join
                check_before_join(self, db, part)
                state = part['state']
            if part.get('target'):
                if part['part_id'] not in self.owner.visited:
                    raise Fault('PART_CHANGED', '보류한 호출 경계에 도달하지 못했습니다.', self.node, kind='protocol')
                decisions.append((part, None, part['original_hash']))
                continue
            self.owner.visited.add(part['part_id'])
            binding = self.value(index) if index < self.count else None
            if (part.get('input_hash') and (index >= self.count or
                    part['input_hash'] != digest(_wire(self.items[index])))):
                raise Fault('PART_CHANGED', '선택한 부분의 입력이 바뀌었습니다.', self.node, kind='protocol')
            if binding is None:
                if part['original_hash'] is not None:
                    raise Fault('PART_CHANGED', '저장한 원안의 결과가 사라졌습니다.', self.node, kind='protocol')
                # 실패한 원안을 사람이 성공으로 바꾸는 길은 열지 않는다 — 실패는 기존 보고·복구를 따른다.
                if state != 'joined':
                    _event(db, part, 'released', {'reason': 'original_failed'}, actor='runtime')
                continue
            wire = _wire(binding.value)
            if wire is None:
                if part.get('signal'):
                    raise Fault('PART_CHANGED', '선택한 자료의 결과를 검증할 수 없습니다.', self.node, kind='protocol')
                if part['original_hash'] is not None:
                    raise Fault('PART_CHANGED', '저장한 원안을 검증할 수 없습니다.', self.node, kind='protocol')
                _event(db, part, 'released', {'reason': 'value_not_transportable'}, actor='runtime')
                continue
            fingerprint = digest(wire)
            if part['original_hash'] is None:
                if state == 'accepted' or (state == 'selected' and part['choice'] in ('original', 'filtered')):
                    snapshot(db, part, self, index, binding, wire)
            elif part['original_hash'] != fingerprint:
                raise Fault('PART_CHANGED', f'보류한 {index + 1}번째 행의 원안이 다시 계산했을 때 달라졌습니다. '
                            '결정을 적용하지 않습니다.', self.node, kind='protocol',
                            details={'part_id': part['part_id'], 'index': index})
            if state in UNDECIDED:
                pending.append(self.pending(part))
                continue
            decisions.append((part, binding, fingerprint))
        if pending:
            return pending
        # No value has reached the caller until the entire group can be assembled.
        for part, binding, fingerprint in decisions:
            index = part['index']
            if binding is not None and part['choice'] == 'filtered':
                from ibl_signal_control import selected_binding
                inner = selected_binding(self, binding, part)
                self.results[index] = (Binding(ResultValue(True, inner.value), inner.evidence, {'value': inner})
                                       if self.collect else inner)
            if binding is not None and part['choice'] == 'candidate':
                chosen = _body(db, part['candidates'][part['candidate_ref']]['seq'])
                from ibl_v2_part_sources import rebuild
                if digest(chosen['value']) != part['candidates'][part['candidate_ref']]['value_hash']:
                    raise Fault('PART_CHANGED', '후보의 값이 달라졌습니다.', self.node, kind='protocol')
                # 감사 부모와 새 원천을 분리한다. 원안 근거는 실제로 유지하거나 계산에 쓴 칸만 잇는다.
                eid = runtime.event(self.node, 'part_resolved', binding.evidence, part_id=part['part_id'],
                                    selected_parents=[], index=index, choice='candidate', candidate_ref=part['candidate_ref'],
                                    original_hash=fingerprint, value_hash=digest(chosen['value']),
                                    decided_by=part.get('decided_by'))
                inner = rebuild(runtime, self.node, binding, unpack(chosen['value']), chosen, eid)
                self.results[index] = (Binding(ResultValue(True, inner.value), inner.evidence, {'value': inner})
                                       if self.collect else inner)
            if part['state'] != 'joined':
                _event(db, part, 'joined', {'choice': part['choice'], 'original_hash': fingerprint,
                                            **({'selection': part['selection']} if 'selection' in part else {})}, actor='runtime')
        return pending


@contextmanager
def inheriting(path):
    """이 안에서 시작하는 실행은 path 실행의 보류·후보·결정을 물려받는다.

    보류해 둔 실행이 언어 구현의 변경으로 이어 돌지 못해(RESUME_CHANGED) 같은 요청을 다시 돌리는 자리에서만 쓴다.
    다시 계산한 원안이 그때와 다르면 합류에서 PART_CHANGED 로 멈춘다 — 다른 값에 옛 결정을 넣지 않는다.
    """
    token = _INHERIT.set(str(path))
    try:
        yield
    finally:
        _INHERIT.reset(token)


def _inherit(runtime, source):
    with sqlite3.connect(Path(source).absolute().as_uri() + '?mode=ro', uri=True, timeout=5) as old:
        rows = old.execute('SELECT seq,part_id,join_id,idx,kind,request_id,request_hash,meta,body,response,at,actor '
                           'FROM part_events ORDER BY seq').fetchall() if _exists(old) else []
    if not rows:
        return
    journal = runtime.journal
    with journal.lock:
        db = journal.db
        db.execute('BEGIN IMMEDIATE')
        try:
            db.execute(_SCHEMA)
            if not db.execute('SELECT 1 FROM part_events LIMIT 1').fetchone():
                db.executemany('INSERT INTO part_events(seq,part_id,join_id,idx,kind,request_id,request_hash,meta,body,response,at,actor) '
                               'VALUES(?,?,?,?,?,?,?,?,?,?,?,?)', rows)
            db.commit()
        except BaseException:
            db.rollback()
            raise


def attach(runtime):
    """주인의 실행만. 회원·저널 없는 실행에는 붙이지 않는다."""
    import principal
    if runtime.journal is None or principal.current() != principal.OWNER:
        return
    if _INHERIT.get():
        _inherit(runtime, _INHERIT.get())
    runtime.parts = Owner(runtime)
    with _GUARD:
        _LIVE[runtime.journal.run_id] = runtime.parts


def detach(runtime, result):
    owner = getattr(runtime, 'parts', None)
    if owner is None:
        return
    with _GUARD:
        _LIVE.pop(runtime.journal.run_id, None)
    result = result or {}
    journal = runtime.journal
    journal.part_index = owner.index
    suspended = bool(result.get('suspended'))
    done = sorted(j for j, state in owner.settled.items() if state == 'joined')
    if not owner.dirty and not (suspended and (done or owner.overflow)):
        return
    waiting_here = (result.get('diagnostic') or {}).get('code') == PENDING
    with owner.lock, journal.lock:
        db = journal.db
        db.execute('BEGIN IMMEDIATE')
        try:
            db.execute(_SCHEMA)
            for part in _parts(db).values():
                if (part['join_id'] in owner.failed and part['state'] in UNDECIDED | {'selected'}
                        and result.get('success') and not part.get('applied_at')):
                    _event(db, part, 'released', {'reason': 'original_failed'}, actor='runtime')
                    continue
                if part['state'] not in UNDECIDED:
                    continue
                reached = owner.settled.get(part['join_id']) == 'held'
                if not suspended:
                    _event(db, part, 'released', {'reason': 'run_ended'}, actor='runtime')
                elif waiting_here and not reached:
                    _event(db, part, 'released', {'reason': 'boundary_not_reached'}, actor='runtime')
            if suspended:
                # 멈추기 전에 목록으로 넘어간 묶음 — 다시 돌 때 열린 것처럼 보여도 새 보류를 받지 않는다.
                if done or owner.overflow:
                    db.execute("INSERT INTO part_events(part_id,join_id,idx,kind,meta,at,actor) VALUES('','',-1,'consumed',?,?,'runtime')",
                               (json.dumps({'joins': done, 'all': owner.overflow or owner.replay_all}), time.time()))
            db.commit()
        except BaseException:
            db.rollback()
            raise


def offered(runtime, node, mode):
    local = runtime.local
    return (getattr(runtime, 'parts', None) is not None and mode == 'map'
            and not getattr(local, 'pure_required', False) and getattr(local, 'cleanup', None) is None
            and not getattr(local, 'in_final', False)
            and runtime.plan.node_effects.get(node.id, {'unknown'}) <= SAFE)


def branches(runtime, node, nodes):
    if offered(runtime, node, 'map'):
        return [{'label': f'& {i + 1}', 'line': _span(runtime, branch)['line'],
                 'code': runtime.plan.source[branch.start:branch.end][:240]} for i, branch in enumerate(nodes)]


@contextmanager
def active(runtime, join, index, lineage=None):
    """스레드 풀·인라인 실행 모두 같은 부모 경로. 병렬 묶음을 가로질러 다음 호출을 추측하지 않는다."""
    local = runtime.local
    previous = getattr(local, 'part_chain', ())
    serial = getattr(local, 'part_serial', ())
    frame = ((join, index),) if join else ()
    local.part_chain = (previous if lineage is None else lineage) + frame
    local.part_serial = (serial if lineage is None else ()) + frame
    try:
        yield
    finally:
        local.part_chain, local.part_serial = previous, serial


def function_operation(runtime, node, inputs, operation):
    """호출 한 번만 감싼다. 선택한 반환값을 바깥 execute가 원래 완료 계약으로 검사한다."""
    if not offered(runtime, node, 'map'):
        return operation
    route = getattr(runtime.local, 'route', ())
    ordinal = runtime.ordinal('part-function:' + node.id)
    address = (*route, ('function', node.id, ordinal))
    definition = runtime.plan.components.get(node.data['symbol']) or {}

    def call():
        specs = runtime.local.obligations[-1][1] if definition.get('completion') else []
        results, states = {}, ['pending']
        with joining(runtime, node, address, [inputs], results, states, False, specs=specs) as join:
            with active(runtime, join, 0):
                results[0] = operation()
            states[0] = 'ok'
            join.settle()
            return results[0]
    return call


@contextmanager
def joining(runtime, node, route, items, results, states, collect, *, specs=None):
    owner = getattr(runtime, 'parts', None)
    if items is None or owner is None:
        yield None
        return
    kind = 'function' if specs is not None else 'branch' if node.kind == 'parallel' else 'row'
    join = Join(owner, node, route, items, results, states, collect, kind, specs)
    if owner.replay_all or join.id in owner.consumed:
        # 앞 구간에서 이미 넘어간 묶음: 새 보류는 받지 않고, 그때 내린 결정만 같은 자리에 다시 적용한다.
        join.open = False
        yield join
        return
    with owner.lock:
        owner.joins[join.id] = join
    try:
        yield join
    except Fault as exc:
        if exc.catchable:
            # The caller can recover via catch or ??. An unsuccessful frame has no return to replace.
            with owner.lock:
                join.open = False
                if owner.dirty:
                    owner.failed.add(join.id)
        raise
    finally:
        with owner.lock:
            join.open = False
            owner.joins.pop(join.id, None)
            for guard in join.guards.values():
                guard.close()
            join.guards.clear()


# ── 기록 ────────────────────────────────────────────────────────────────────

def _exists(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='part_events'").fetchone())


def _parts(db, join_id=None):
    """사건을 순서대로 접어 부분별 현재 상태를 만든다. 큰 본문(원안·후보 값)은 읽지 않는다."""
    if not _exists(db):
        return {}
    out = {}
    rows = db.execute('SELECT seq,part_id,join_id,idx,kind,meta,at,actor FROM part_events'
                      + (' WHERE join_id=?' if join_id else " WHERE kind!='consumed'") + ' ORDER BY seq',
                      (join_id,) if join_id else ())
    for seq, part_id, join, index, kind, meta, at, actor in rows:
        data = json.loads(meta) if meta else {}
        part = out.setdefault(part_id, {'part_id': part_id, 'join_id': join, 'index': index, 'state': None, 'seq': 0, 'rev': 0,
                                        'original_hash': None, 'snapshot_seq': None, 'label': None, 'rows': None,
                                        'candidates': {}, 'choice': None, 'candidate_ref': None})
        part['seq'] = seq
        if kind != 'held':
            part['rev'] = seq   # 판본은 결정이 바뀔 때만 넘어간다 — 원안을 남기는 것은 화면의 판본을 낡게 하지 않는다
        if kind in ('hold', 'watch'):
            if kind == 'watch':
                part['signal'] = data['signal']
            part.update(state='watching' if kind == 'watch' else 'accepted', requested_at=at, requested_by=actor, label=data.get('label'), rows=data.get('rows'),
                        kind=data.get('kind', 'row'), parents=data.get('parents', []), at=data.get('at', 'join'),
                        cursor=data.get('cursor', 0), input_hash=data.get('input_hash'), paused=data.get('paused', False))
        elif kind == 'invalidated':
            part.update(state='held' if part['snapshot_seq'] else 'accepted', reason=data['reason'])
        elif kind == 'deferred':
            part['paused'] = False
        elif kind == 'held':
            part.update(original_hash=data['original_hash'], snapshot_seq=seq, label=data.get('label'),
                        input_hash=part.get('input_hash') or data.get('input_hash'),
                        rows=data.get('rows'), held_at=at, target=data.get('target'))
            if part['state'] == 'accepted':
                part['state'] = 'held'
        elif kind == 'candidate':
            part['candidates'][data['candidate_ref']] = {**data, 'seq': seq, 'proposed_by': actor, 'at': at}
        elif kind == 'resolved':
            part.update(state='selected', choice=data['choice'], candidate_ref=data.get('candidate_ref'),
                        decided_by=actor, decided_at=at)
        elif kind == 'applied':
            part['applied_at'] = at
        elif kind == 'joined':
            part.update(state='joined', joined_at=at, choice=data.get('choice', part.get('choice')))
            if 'selection' in data:
                part['selection'] = data['selection']
        elif kind == 'released':
            part.update(state='released', reason=data.get('reason'))
    return out


def _event(db, part, kind, meta, *, body=None, actor=None, request_id=None, request_hash=None, response=None):
    cursor = db.execute('INSERT INTO part_events(part_id,join_id,idx,kind,request_id,request_hash,meta,body,response,at,actor) '
                        'VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                        (part['part_id'], part['join_id'], part['index'], kind, request_id, request_hash,
                         json.dumps(meta, ensure_ascii=False), json.dumps(body, ensure_ascii=False) if body is not None else None,
                         json.dumps(response, ensure_ascii=False) if response is not None else None, time.time(), actor))
    return cursor.lastrowid


def _body(db, seq):
    return json.loads(db.execute('SELECT body FROM part_events WHERE seq=?', (seq,)).fetchone()[0])


def _wire(value):
    try:
        return pack(value)
    except Exception:  # noqa: BLE001 — 옮길 수 없는 값(호출 가능 값·외부 참조)은 보류 대상이 아니다
        return None


def _label(item):
    if isinstance(item, (str, int, float)) and not isinstance(item, bool):
        return str(item)[:80]
    if isinstance(item, dict):
        for key in ('name', 'title', 'label', 'id', '이름', '제목', '종목', 'url', 'path'):
            if isinstance(item.get(key), (str, int, float)) and not isinstance(item.get(key), bool):
                return str(item[key])[:80]
    try:
        return json.dumps(projection(item), ensure_ascii=False)[:80]
    except Exception:  # noqa: BLE001
        return None


def _trail(runtime, binding):
    """원안이 거친 호출의 좌표만 — 원문은 영수증(run_id·call_id)이 갖고 있다."""
    seen, out = set(), []
    for event in runtime.evidence(binding.evidence)['events']:
        if event.get('kind') not in {'invoke', 'receipt_reused', 'function_result', 'steer_applied', 'part_resolved'}:
            continue
        row = {'kind': event['kind'], **{k: event[k] for k in ('action', 'name', 'call_id', 'source', 'request_hash', 'targets')
                                         if event.get(k)},
               'line': (runtime.source_map.get(event['node_id']) or {}).get('line')}
        key = json.dumps(row, sort_keys=True, ensure_ascii=False)
        if key not in seen:
            seen.add(key)
            out.append(row)
    return out[:60]


def snapshot(db, part, join, index, binding, wire=None, target=None):
    """보류한 부분에만 남기는 원안과 입력. 실행기가 사라진 뒤에도 보고 고칠 수 있게 한다."""
    wire = _wire(binding.value) if wire is None else wire
    item = _wire(join.items[index])
    if wire is None:
        raise ValueError('이 결과는 옮길 수 없는 값이라 보류할 수 없습니다')
    from ibl_v2_part_sources import original_sources
    origins = original_sources(join.owner.runtime, binding) if join.specs and not target else []
    seq = _event(db, part, 'held', {'original_hash': digest(wire), 'input_hash': digest(item),
                                      'label': join.label(index),
                                      'rows': join.count, 'target': target},
                 body={'original': wire, 'item': item, 'evidence': _trail(join.owner.runtime, binding),
                       'specs': join.specs if not target else None, 'origins': origins, 'target': target}, actor='runtime')
    part.update(original_hash=digest(wire), snapshot_seq=seq, state='held' if part['state'] == 'accepted' else part['state'])


# ── 조회 ────────────────────────────────────────────────────────────────────

def _revision(meta, part_id, seq):
    return digest([meta['plan_hash'], meta.get('part_epoch'), part_id, seq])[:24]


def _address(part_id):
    join_id, _, index = str(part_id or '').partition('.')
    if len(join_id) != 32 or not index.isascii() or not index.isdigit() or index != str(int(index)):
        raise ValueError('part_id는 status가 돌려준 값이어야 합니다')
    return join_id, int(index)


def _bounded(value):
    shown = projection(value)
    text = json.dumps(shown, ensure_ascii=False)
    return shown if len(text) <= PREVIEW else {'preview': text[:PREVIEW], 'truncated': True, 'chars': len(text)}


def _execution(join, index, part):
    if part and part.get('target') and part['state'] in UNDECIDED:
        return 'waiting'
    if join:
        return join.execution(index)
    if part and part['snapshot_seq'] and (not part.get('target') or part['state'] == 'joined'):
        return 'done'
    return 'unknown'


def _options(state, live_join, ready, candidates):
    if state is None:
        return ['hold'] if live_join else []
    if state not in UNDECIDED or state == 'watching':
        return []
    return ['resolve:original'] + (['propose'] if ready else []) + (['resolve:candidate'] if candidates else [])


@contextmanager
def observing(ref, *, any_actor=False):
    # Same order as settle: never wait for owner.lock while holding a SQLite read transaction.
    from ibl_run_control import connection
    with _locked(_LIVE.get(ref.get('task_id'))), connection(ref, any_actor=any_actor) as handle:
        yield handle


def summary(ref, db, meta):
    """기본 상태에 싣는 요약 — 열린 묶음의 진행 건수와 보류 목록."""
    owner = _LIVE.get(ref['task_id'])
    parts = _parts(db)
    joins = []
    if owner is not None:
        with owner.lock:
            for join in list(owner.joins.values()):
                states = list(join.states)
                joins.append({'join_id': join.id, 'state': 'open', 'rows': join.count,
                              'kind': join.kind, 'parents': join.parents, 'name': join.node.data.get('action'),
                              'done': states.count('ok'), 'failed': states.count('failed'),
                              'line': (owner.runtime.source_map.get(join.node.id) or _span(owner.runtime, join.node)).get('line')})
    held = {}
    for part in parts.values():
        if part['state'] in UNDECIDED | {'selected'}:
            held.setdefault(part['join_id'], part)
    for join_id, part in held.items():
        if not any(j['join_id'] == join_id for j in joins):
            joins.append({'join_id': join_id, 'state': 'held', 'rows': part['rows'], 'kind': part['kind'], 'parents': part['parents']})
    holds = [{'part_id': p['part_id'], 'join_id': p['join_id'], 'row': p['index'] + 1, 'label': p['label'],
              'state': p['state'], 'kind': p['kind'], 'at': p['at'], 'revision': _revision(meta, p['part_id'], p['rev']),
              **({'choice': p['choice']} if p['choice'] else {}), **({'reason': p['reason']} if p.get('reason') else {}),
              'candidates': len(p['candidates'])} for p in parts.values() if p['state']]
    if not joins and not holds:
        return None
    return {'protocol': PROTOCOL, 'live': owner is not None, 'joins': joins, 'holds': holds,
            'undecided': sum(p['state'] in {'accepted', 'held'} for p in parts.values())}


def _span(runtime, node):
    from ibl_v2_runtime import span
    return span(runtime.plan.source, node)


def view(ref, db, meta, request):
    """요청한 묶음의 행 목록 한 쪽, 또는 한 부분의 상세. 관측만으로 실행을 멈추거나 도구를 다시 부르지 않는다."""
    from ibl_v2_part_impact import current, groups, impact
    owner = _LIVE.get(ref['task_id'])
    if isinstance(request, dict) and request.get('impact') is True and 'part_id' not in request:
        return {'joined': groups(current(db, owner))}
    if not isinstance(request, dict) or not ({'part_id', 'join_id'} & set(request)):
        raise ValueError('view에는 part_id 또는 join_id를 지정하세요')
    parts = _parts(db)
    if 'part_id' not in request:
        join_id = request['join_id']
        offset = max(0, int(request.get('offset', 0)))
        requested = int(request.get('limit', 50))
        limit = max(1, min(ROW_LIMIT_MAX, requested))
        page = {'join_id': join_id, 'offset': offset}
        if requested != limit:
            page.update(clamped=True, requested=requested, limit=limit)
        join = owner.joins.get(join_id) if owner is not None else None
        known = {p['index']: p for p in parts.values() if p['join_id'] == join_id}
        if join is None:
            entry = current(db, owner).get('_part_index', {}).get(join_id)
            if entry:
                total = entry['rows']
                rows = [{'part_id': f'{join_id}.{i}', 'row': i + 1, 'label': known.get(i, {}).get('label'),
                         'state': 'joined', 'execution': 'done' if entry['roots'][i] else 'unknown'}
                        for i in range(offset, min(total, offset + limit))]
                return {'rows': {**page, 'state': 'joined', 'total': total, 'items': rows}}
            if not known:
                raise ValueError('열려 있지 않은 묶음입니다 — 이미 합류했거나 이 실행의 묶음이 아닙니다')
            # 멈춘 묶음: 원장에 남은 것은 보류한 행뿐이다. 나머지 행도 주소는 정해져 있으므로 자리만 내놓는다
            # (보류하면 다시 돌며 그 행의 원안을 남긴다).
            total = next(iter(known.values()))['rows'] or 0
            waiting = any(p['state'] in UNDECIDED for p in known.values())
            rows = []
            for index in range(offset, min(total, offset + limit)):
                part, part_id = known.get(index), f'{join_id}.{index}'
                if part is None and not waiting:
                    continue
                rows.append({'part_id': part_id, 'row': index + 1, 'label': part['label'] if part else None,
                             'state': part['state'] if part else None, 'execution': _execution(None, index, part),
                             'revision': _revision(meta, part_id, part['rev'] if part else 0)})
            return {'rows': {**page, 'state': 'held' if waiting else 'closed', 'total': total, 'items': rows,
                             **({'note': '보류한 부분의 결정을 기다립니다. 기록이 없는 항목은 번호만 보입니다.'} if waiting else {})}}
        rows = []
        for index in range(offset, min(join.count, offset + limit)):
            part_id = f'{join_id}.{index}'
            part = known.get(index)
            rows.append({'part_id': part_id, 'row': index + 1, 'label': join.label(index),
                         'state': part['state'] if part else None, 'execution': _execution(join, index, part),
                         'revision': _revision(meta, part_id, part['rev'] if part else 0)})
        return {'rows': {**page, 'state': 'open', 'total': join.count, 'items': rows}}
    part_id = request['part_id']
    join_id, index = _address(part_id)
    part = parts.get(part_id)
    join = owner.joins.get(join_id) if owner is not None else None
    # 멈춘 묶음의 아직 보류하지 않은 행: 내용은 없지만 보류할 수 있다.
    paused = join is None and any(p['join_id'] == join_id and p['state'] in UNDECIDED and index < (p['rows'] or 0)
                                  for p in parts.values())
    history = current(db, owner) if not join and not paused else {}
    entry = history.get('_part_index', {}).get(join_id)
    if entry and index >= entry['rows']:
        raise ValueError('묶음의 행 범위를 벗어났습니다')
    if part is None and not entry and not paused and (join is None or index >= join.count):
        raise ValueError('열려 있지 않은 부분입니다 — 이미 합류했거나 이 실행의 부분이 아닙니다')
    out = {'part_id': part_id, 'join_id': join_id, 'row': index + 1, 'state': part['state'] if part else None,
           'revision': _revision(meta, part_id, part['rev'] if part else 0),
           'execution': _execution(join, index, part)}
    if entry:
        out.update(kind=entry['kind'], parents=entry['parents'], state='joined',
                   execution='done' if entry['roots'][index] else 'unknown')
    if join:
        out.update(kind=join.kind, parents=join.parents, label=join.label(index))
    if part:
        out.update(kind=part['kind'], parents=part['parents'], at=part['at'])
        if part.get('target'):
            out['target'] = part['target']
    include = set(request.get('include') or ('inputs', 'original', 'evidence', 'candidates'))
    if out['state'] == 'joined' and ('impact' in include or request.get('impact')):
        from ibl_v2_part_sources import path
        out['impact'] = impact(db, history, entry, index, path(request.get('field', [])))
    stored = _body(db, part['snapshot_seq']) if part and part['snapshot_seq'] else None
    binding = join.value(index) if join else None
    ready = stored is not None or binding is not None
    if 'inputs' in include:
        if stored:
            out['item'] = _bounded(unpack(stored['item'])) if stored['item'] is not None else None
        elif join:
            out['item'] = _bounded(join.items[index])
    if (stored and not stored.get('target') and part['state'] in UNDECIDED and owner is None
            and db.execute('SELECT status FROM lifecycle').fetchone()[0] == 'suspended'):
        from ibl_v2_part_sources import context
        out['part_context'] = context(ref, part, out['revision'])
    if stored and stored.get('specs'):
        out['completion'] = stored['specs']
    if 'original' in include:
        if stored:
            out['original'] = _bounded(unpack(stored['original']))
        elif binding is not None:
            out['original'] = _bounded(binding.value)
        out['original_ready'] = ready
    if include & {'evidence', 'sources'}:
        trail = stored['evidence'] if stored else _trail(owner.runtime, binding) if binding is not None else []
        out['evidence'] = [dict(row) for row in trail]
        if 'sources' in include:
            # 그 행이 실제로 받은 원문 — 이미 남은 호출 영수증에서 읽는다. 같은 도구를 다시 부르지 않는다.
            for row in out['evidence']:
                if row.get('call_id') and row['kind'] == 'invoke':
                    found = db.execute('SELECT receipt FROM calls WHERE id=? AND receipt IS NOT NULL',
                                       (row['call_id'],)).fetchone()
                elif row.get('request_hash'):
                    found = db.execute('SELECT receipt FROM calls WHERE request=? AND receipt IS NOT NULL LIMIT 1',
                                       (row['request_hash'],)).fetchone()
                else:
                    continue
                receipt = json.loads(found[0]) if found else {}
                if 'value' in receipt:
                    row['returned'] = _bounded(unpack(receipt['value']))
    if part:
        out.update({k: part[k] for k in ('label', 'choice', 'candidate_ref', 'reason', 'applied_at', 'decided_by', 'decided_at', 'joined_at') if part.get(k)})
        if 'candidates' in include:
            out['candidates'] = [{'candidate_ref': c['candidate_ref'], 'value': _bounded(unpack(_body(db, c['seq'])['value'])),
                                  'checks': c['checks'], 'proposed_by': c['proposed_by'], 'proposed_at': c['at'],
                                  'source_ref': c.get('source_ref')} for c in part['candidates'].values()]
    out['options'] = _options(out['state'], paused or (join is not None and join.open), ready, part and part['candidates'])
    if part and part.get('signal'):
        out['signal'] = part['signal']
        if 'selection' in part:
            out['selection'] = part['selection']
        elif join and part['state'] == 'watching' and index in join.guards:
            selector = join.guards[index].selection
            if selector:
                out['selection'] = selector.latest
        out['options'] = [o for o in out['options'] if o != 'resolve:original']
    if 'hold' in out['options'] and join and out['execution'] == 'in_progress':
        out['options'].append('hold:next_boundary')
    return {'part': out}


# ── 변경 ────────────────────────────────────────────────────────────────────

def _shape_problem(original, candidate, path='결과'):
    """원래 반환 형식을 지키는가. 원안이 비어 있던 자리(null)는 채울 수 있다."""
    if original is None:
        return None
    kind = lambda v: ('bool' if isinstance(v, bool) else 'number' if isinstance(v, (int, float)) else
                      'text' if isinstance(v, str) else 'list' if isinstance(v, list) else
                      'record' if isinstance(v, dict) else 'null' if v is None else type(v).__name__)
    if kind(original) != kind(candidate):
        return f'{path}: 원안은 {kind(original)}, 후보는 {kind(candidate)}입니다'
    if isinstance(original, dict):
        if set(original) != set(candidate):
            missing, extra = sorted(set(original) - set(candidate)), sorted(set(candidate) - set(original))
            return f'{path}: 칸이 다릅니다' + (f' — 빠짐 {missing}' if missing else '') + (f' — 더해짐 {extra}' if extra else '')
        for key in original:
            problem = _shape_problem(original[key], candidate[key], f'{path}.{key}')
            if problem:
                return problem
    elif isinstance(original, list) and original:
        for position, element in enumerate(candidate):
            problem = _shape_problem(original[0], element, f'{path}[{position}]')
            if problem:
                return problem
    return None


def _identity_problem(item, original, candidate):
    """입력 항목에서 그대로 온 칸(이름·코드 등)은 이 행이 무엇의 결과인지를 정한다 — 바꾸면 다른 행의 결과다."""
    if not isinstance(original, dict) or not isinstance(candidate, dict):
        return None
    # 글자만 본다 — 수는 우연히 같기 쉽다(입력의 수량 20 과 결과의 매출 20).
    scalar = lambda v: isinstance(v, str) and bool(v.strip())
    carried = [item] if scalar(item) else [v for v in item.values() if scalar(v)] if isinstance(item, dict) else []
    for key, value in original.items():
        if scalar(value) and value in carried and candidate.get(key) != value:
            return f'결과.{key}: 입력 항목에서 온 값({value!r})을 바꿨습니다 — 이 행의 대상이 달라집니다'
    return None


def _candidate(body, stored, index, *, direct=None, given=False, source=None):
    """실제 실행과 격리된 값 평가·완료 검사. 후보는 영수증·인증을 만들지 않는다."""
    from ibl_function_control import replacement_plan
    from ibl_v2_runtime import Runtime
    from ibl_v2_completion import evaluate
    from ibl_v2_part_sources import preview_original, rebuild, dependencies
    original, item = unpack(stored['original']), unpack(stored['item']) if stored['item'] is not None else None
    provenance = {'source_ref': source} if source else {}
    plan = replacement_plan('return $original' if given else body,
                            {'params': {'original': 'Unknown', 'item': 'Unknown', 'index': 'Number'}})
    runtime = Runtime(plan)
    runtime.local.pure_required = True
    try:
        before, markers = preview_original(runtime, stored)
        if given:
            value = direct
        else:
            result = runtime.frame(plan.root, {'original': before, 'item': Binding(item), 'index': Binding(index)})
            value = result.value
            provenance['dependencies'] = dependencies(runtime, result, markers)
        specs = [spec for spec in stored.get('specs') or () if spec.get('required', True)]
        if specs:
            candidate = rebuild(runtime, plan.root, before, value, provenance, runtime.event(plan.root, 'part_resolved'))
            checked = evaluate(runtime, candidate, True, specs=specs)
            for check in checked['obligations']:
                if check['status'] != 'satisfied':
                    raise ValueError('함수의 필수 완료 조건이나 원천 근거를 확인할 수 없습니다: ' + check['id'])
    except Fault as exc:
        raise ValueError('후보 본문 실행 실패: ' + str(exc)) from exc
    finally:
        runtime.resources.close()
    wire = _wire(value)
    if wire is None:
        raise ValueError('후보가 옮길 수 없는 값입니다')
    problem = _shape_problem(original, value) or _identity_problem(item, original, value)
    if problem:
        raise ValueError('후보가 원래 반환 형식을 지키지 않습니다 — ' + problem)
    changed = (sorted(k for k in original if digest(pack(original[k])) != digest(pack(value[k]))) if isinstance(original, dict)
               else [] if digest(pack(original)) == digest(wire) else ['결과'])
    checks = [{'check': 'shape', 'status': 'passed'},
              {'check': 'identity', 'status': 'passed' if isinstance(original, dict) else 'unverified',
               'note': '입력 항목에서 온 칸이 그대로인지 확인했습니다. 대상·기준일의 동일성 자체는 확인한 만큼만 보증됩니다.'},
              {'check': 'source', 'status': 'verified' if source and source.get('call_id') else 'unverified',
               'note': ('읽기 영수증에서 선택했습니다.' if source and source.get('call_id') else
                        '응답 출처를 확인했습니다. 원문 근거는 없습니다.' if source else
                        '직접 입력한 값입니다.' if given else '원안과 입력에서 계산한 값입니다.')},
              {'check': 'changed', 'fields': changed}]
    return wire, checks, provenance


def steer(ref, payload, request_id, *, actor=None, human=False):
    """hold · propose · resolve. 요청마다 새 request_id, 같은 요청의 재전송만 같은 id."""
    from ibl_run_control import connection
    op = payload.get('op')
    fields = {'hold': {'part_id', 'revision', 'at'}, 'propose': {'part_id', 'revision', 'body', 'value', 'changes', 'definition',
                                                   'source_ref', 'source_path', 'field'},
              'resolve': {'part_id', 'revision', 'choice', 'candidate_ref'}}.get(op)
    if human and op == 'watch':
        fields = {'part_id', 'revision', 'source_id', 'predicate'}
    if fields is None or set(payload) - fields - {'protocol', 'op'} or not {'part_id', 'revision'} <= set(payload):
        raise ValueError('ibl-part/1 의 op는 hold(part_id,revision) · propose(part_id,revision,body·value·changes·definition·source_ref 중 하나) · '
                         'resolve(part_id,revision,choice[,candidate_ref]) 입니다')
    if op == 'hold' and payload.get('at', 'join') not in ('join', 'next_boundary'):
        raise ValueError('보류 지점은 join 또는 next_boundary입니다')
    if op == 'resolve' and (payload.get('choice') not in ('original', 'candidate')
                            or (payload['choice'] == 'candidate') != ('candidate_ref' in payload)):
        raise ValueError('resolve의 choice는 original 또는 candidate(candidate_ref 필요)입니다')
    part_id = payload['part_id']
    join_id, index = _address(part_id)
    request_hash = digest(payload)
    actor = actor or _actor()
    owner = _LIVE.get(ref['task_id'])
    stored = None
    if op == 'propose' and (len({'body', 'value', 'changes', 'definition', 'source_ref'} & payload.keys()) != 1
                            or ('source_ref' not in payload and {'field', 'source_path'} & payload.keys())):
        raise ValueError('propose에는 body·value·changes·definition·source_ref 중 하나가 필요합니다')
    if op == 'propose':
        # 후보 계산은 잠금 밖에서 한다 — 원안을 읽고(필요하면 지금 남기고), 계산하고, 판본을 다시 확인해 적는다.
        with _locked(owner), connection(ref, True, any_actor=human) as (db, meta, path):
            db.execute(_SCHEMA)
            if (again := _replayed(db, request_id, request_hash, ref)):
                return again
            part = _checked(db, meta, part_id, payload['revision'], path)
            if part['snapshot_seq'] is None:
                join = owner.joins.get(join_id) if owner is not None else None
                binding = join.value(index) if join else None
                if binding is None:
                    raise ValueError('원안이 아직 준비되지 않았습니다 — 선택한 부분이 끝난 뒤 다시 제안하세요')
                snapshot(db, part, join, index, binding)
            stored = _body(db, part['snapshot_seq'])
            if 'source_ref' in payload and (owner or stored.get('target') or
                    db.execute('SELECT status FROM lifecycle').fetchone()[0] != 'suspended' or
                    db.execute('SELECT 1 FROM calls WHERE receipt IS NULL').fetchone()):
                raise ValueError('외부 결과는 병렬 실행을 마치고 반환 보류로 멈춘 뒤에만 연결할 수 있습니다')
        if 'source_ref' in payload:
            from ibl_v2_part_sources import supplement
            value, source = supplement(payload, meta, part, stored, human)
            wire, checks, provenance = _candidate(None, stored, index, direct=value, given=True, source=source)
        elif stored.get('target'):
            from ibl_v2_part_boundary import proposal
            wire, checks = proposal(payload, stored, meta)
            provenance = {}
        elif 'body' in payload or 'value' in payload:
            wire, checks, provenance = _candidate(payload.get('body'), stored, index, direct=payload.get('value'),
                                                    given='value' in payload)
        else:
            raise ValueError('반환 후보는 body 또는 value로 제안하세요')
    with _locked(owner), connection(ref, True, any_actor=human) as (db, meta, path):
        db.execute(_SCHEMA)
        if (again := _replayed(db, request_id, request_hash, ref)):
            return again
        if op in ('hold', 'watch'):
            _running(db, path, allow_waiting=owner is None)
            parts = _parts(db)
            part = parts.get(part_id)
            if part is not None and part['state'] is not None:
                raise ValueError(f"이미 {part['state']} 상태인 부분입니다")
            if payload['revision'] != _revision(meta, part_id, part['rev'] if part else 0):
                raise ValueError('판본이 다릅니다 — status로 다시 조회하세요')
            if owner is not None:
                join = owner.joins.get(join_id)
                if join is None or not join.open:
                    consumed = owner.settled.get(join_id) == 'joined' or join_id in owner.consumed
                    return {'success': False, 'accepted': False, 'delivery': 'already_consumed' if consumed else 'unknown_part',
                            'error': ('이 결과는 이미 다음 계산으로 넘어갔습니다. 전달된 값은 자동으로 바꾸지 않습니다.'
                                      if consumed else '지금 열려 있는 묶음의 부분이 아닙니다.'), 'task_ref': ref}
                if index >= join.count:
                    raise ValueError('묶음의 행 범위를 벗어났습니다')
                if payload.get('at') == 'next_boundary' and join.execution(index) != 'in_progress':
                    raise ValueError('이미 끝난 부분은 결과만 보류할 수 있습니다')
                rows, label = join.count, join.label(index)
                info = {'kind': join.kind, 'parents': join.parents, 'cursor': join.cursors.get(index, 0),
                        'input_hash': digest(_wire(join.items[index]))}
                owner.dirty = True
            else:
                # 멈춘 실행: 이미 보류로 멈춘 묶음의 다른 행은 더 잡을 수 있다. 다시 돌며 그 행의 원안을 남긴다.
                waiting = [p for p in parts.values() if p['join_id'] == join_id and p['state'] in UNDECIDED | {'selected'}]
                if not waiting or index >= (waiting[0]['rows'] or 0):
                    raise ValueError('실행 중인 소유 실행기에 닿지 못해 실시간 보류를 접수하지 않았습니다. '
                                     '멈춘 실행에서는 이미 보류로 멈춘 묶음의 행만 더 잡을 수 있습니다.')
                if payload.get('at') == 'next_boundary':
                    raise ValueError('다음 호출은 열린 부분에서만 보류할 수 있습니다')
                rows, label = waiting[0]['rows'], None
                info = {'kind': waiting[0]['kind'], 'parents': waiting[0]['parents'], 'paused': True}
            from ibl_v2_part_boundary import check_hold
            check_hold(db, parts, part_id, info['parents'])
            part = {'part_id': part_id, 'join_id': join_id, 'index': index}
            response = {'success': True, 'accepted': True, 'delivery': 'accepted', 'task_ref': ref}
            if op == 'watch':
                from ibl_signal_control import available
                if owner is None or not isinstance(payload.get('source_id'), str):
                    raise ValueError('현재 열린 부분의 자료를 선택하세요')
                if sum(len(opened.guards) for opened in owner.joins.values()) >= 128:
                    raise ValueError('이번 실행에서 확인할 수 있는 동시 대상은 최대 128개입니다')
                source = available(join, index).get(payload['source_id'])
                if source is None:
                    raise ValueError('선택한 자료가 이 부분의 읽기 근거와 다릅니다')
                info['signal'] = {'id': payload['source_id'], 'label': source.label}
                selection = None
                if 'predicate' in payload:
                    from ibl_signal_control import Selection
                    selection = Selection(join, index, source, payload['predicate'])
                    info['signal'].update(predicate=payload['predicate'], predicate_hash=digest(payload['predicate']))
            seq = _event(db, part, op, {**info, 'at': payload.get('at', 'join'), 'rows': rows, 'label': label}, actor=actor,
                         request_id=request_id, request_hash=request_hash)
        else:
            part = _checked(db, meta, part_id, payload['revision'], path)
            if op == 'propose':
                if 'source_ref' in payload and db.execute('SELECT status FROM lifecycle').fetchone()[0] != 'suspended':
                    raise ValueError('이 실행은 이미 재개되었습니다. 판본을 확인하세요')
                if part.get('signal') and not provenance.get('source_ref') and digest(wire) == part['original_hash']:
                    raise ValueError('변경 전 원안과 같은 값은 새 조회 근거가 필요합니다')
                candidate_ref = digest([part_id, part['original_hash'], request_hash, wire, provenance])[:32]
                seq = _event(db, part, 'candidate', {'candidate_ref': candidate_ref, 'checks': checks, 'value_hash': digest(wire),
                                                     'source_ref': provenance.get('source_ref'),
                                                     'by': next(k for k in ('definition', 'changes', 'value', 'body', 'source_ref') if k in payload)},
                             body={'value': wire, 'source': payload.get('body'), **provenance}, actor=actor,
                             request_id=request_id, request_hash=request_hash)
                response = {'success': True, 'accepted': True, 'delivery': 'candidate', 'candidate_ref': candidate_ref,
                            'value': _bounded(unpack(wire)), 'checks': checks, 'task_ref': ref}
            else:
                if part.get('signal') and payload['choice'] == 'original':
                    raise ValueError('변경된 자료의 원안은 선택할 수 없습니다. 새 근거로 보완하세요')
                if payload['choice'] == 'candidate' and payload['candidate_ref'] not in part['candidates']:
                    raise ValueError('이 부분의 후보가 아닙니다')
                seq = _event(db, part, 'resolved', {'choice': payload['choice'],
                                                    **({'candidate_ref': payload['candidate_ref']} if payload['choice'] == 'candidate' else {})},
                             actor=actor, request_id=request_id, request_hash=request_hash)
                response = {'success': True, 'accepted': True, 'delivery': 'selected', 'choice': payload['choice'], 'task_ref': ref}
        response['part'] = {'part_id': part_id, 'revision': _revision(meta, part_id, seq),
                            'state': _parts(db, join_id)[part_id]['state']}
        db.execute('UPDATE part_events SET response=? WHERE seq=?', (json.dumps(response, ensure_ascii=False), seq))
        if owner is None:
            path.with_suffix('.wake').touch(mode=0o600)   # 힌트 — 준비 여부는 깨우는 쪽이 원장에서 다시 본다
    if op == 'watch':
        from ibl_signal_control import Guard
        with owner.lock:
            if join.open:
                guard = Guard(join, index, source, selection)
                join.guards[index] = guard
                guard.subscription.notify()
    if owner is None and op == 'resolve':
        from execution_signals import task_changed
        task_changed(ref)
    return response


@contextmanager
def _locked(owner):
    if owner is None:
        yield
    else:
        with owner.lock:
            yield


def _actor():
    from thread_context import get_current_agent_id
    return 'agent:' + str(get_current_agent_id() or '')


def _replayed(db, request_id, request_hash, ref):
    """같은 요청의 재전송은 앞 응답을, 같은 id 의 다른 내용은 충돌을 돌려준다. 기존 호출 조향의 id 와도 겹치지 않게 한다."""
    if db.execute('SELECT 1 FROM control_requests WHERE request_id=?', (request_id,)).fetchone():
        raise ValueError('같은 request_id로 다른 변경을 보낼 수 없습니다')
    row = db.execute('SELECT request_hash,response FROM part_events WHERE request_id=?', (request_id,)).fetchone()
    if row is None:
        return None
    if row[0] != request_hash:
        raise ValueError('같은 request_id로 다른 변경을 보낼 수 없습니다')
    return json.loads(row[1]) if row[1] else {'success': True, 'accepted': True, 'task_ref': ref}


def _running(db, path, allow_waiting=False):
    status = db.execute('SELECT status FROM lifecycle').fetchone()[0]
    if path.with_suffix('.cancel').exists() or status not in (('running', 'suspended') if allow_waiting else ('running',)):
        raise ValueError('종료·취소 중인 실행은 변경할 수 없습니다')


def _checked(db, meta, part_id, revision, path):
    _running(db, path, allow_waiting=True)
    part = _parts(db).get(part_id)
    if part is None or part['state'] not in UNDECIDED or part['state'] == 'watching':
        raise ValueError('보류 중인 부분이 아닙니다' if part is None or part['state'] is None
                         else f"이미 {part['state']} 상태인 부분입니다")
    if revision != _revision(meta, part_id, part['rev']):
        raise ValueError('판본이 다릅니다 — status로 다시 조회하세요')
    return part


def ready(path):
    """보류로 멈춘 실행을 다시 돌릴 때인가: 결정이 다 났거나, 원안을 남길 새 보류가 있다."""
    import sqlite3
    try:
        with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=1) as db:
            parts = list(_parts(db).values())
    except sqlite3.Error:
        return False
    return not any(p['state'] == 'held' for p in parts) or any(p['paused'] and p['state'] == 'accepted' for p in parts)


def human(ref, request, *, channel='local'):
    """사람 통로(주인 인증을 거친 화면). 실행한 에이전트가 아니어도 주인은 자기 실행을 보고 결정한다."""
    from ibl_continuations import task_status
    op = request.get('op')
    if op == 'overview':
        with observing(ref, any_actor=True) as (db, meta, path):
            row = db.execute('SELECT request FROM continuation').fetchone()
            saved = json.loads(row[0]) if row else {}
            life = db.execute('SELECT created,status FROM lifecycle').fetchone()
            parts = summary(ref, db, meta)
            from ibl_v2_part_impact import current, groups, effects
            joined = groups(current(db, _LIVE.get(ref['task_id'])))
            uncertain = list(effects(db, uncertain_only=True))
        code = (unpack(saved['request']).get('code') or '') if saved.get('request') else ''
        return {'task_ref': ref, 'agent': saved.get('actor') or saved.get('agent_id'), 'started': life[0] if life else None,
                'state': 'running' if ref['task_id'] in _LIVE else 'waiting' if life[1] == 'suspended' else life[1],
                'joined': joined, 'uncertain': uncertain, 'code': code[:400],
                'parts': parts or {'protocol': PROTOCOL, 'live': False, 'joins': [], 'holds': [], 'undecided': 0}}
    if op == 'view':
        observe = {k: request[k] for k in ('part_id', 'join_id', 'offset', 'limit', 'include', 'impact', 'field') if request.get(k) is not None}
        progress = task_status({**ref, '_view': observe}, any_actor=True).get('progress') or {}
        if progress.get('view_error'):
            raise ValueError(progress['view_error'])
        part = progress.get('part')
        owner = _LIVE.get(ref['task_id'])
        if owner and part and 'hold' in part['options']:
            from ibl_signal_control import available, can_filter
            with owner.lock:
                join = owner.joins.get(part['join_id'])
                if join:
                    index = part['row'] - 1
                    part['sources'] = [{'id': k, 'label': s.label, 'filter': can_filter(join, index, s)}
                                       for k, s in available(join, index).items()]
        return {k: progress[k] for k in ('part', 'rows', 'joined') if k in progress}
    fields = ('op', 'part_id', 'revision', 'source_id', 'predicate', 'body', 'choice', 'candidate_ref', 'at', 'changes', 'definition',
              'source_ref', 'source_path', 'field')
    payload = {'protocol': PROTOCOL, **{k: request[k] for k in fields if request.get(k) is not None}}
    if 'value' in request:
        payload['value'] = request['value']
    # 합류와 경합해도 조건 저장과 구독 등록 사이에 실행기가 닫히지 않게 한다.
    with _locked(_LIVE.get(ref.get('task_id')) if op == 'watch' else None):
        return steer(ref, payload, request.get('request_id'), actor='human:' + channel, human=True)


def waiting_runs():
    """화면용: 지금 열린 묶음이 있는 실행과 보류로 멈춘 실행."""
    from ibl_run_journal import runs_root
    import sqlite3
    out = {}
    with _GUARD:
        live = dict(_LIVE)
    for run_id, owner in live.items():
        with owner.lock:
            if owner.joins or owner.dirty:
                out[run_id] = owner.runtime.journal.control['task_ref']
    for wake in runs_root().glob('*/*.wake'):
        path = wake.with_suffix('.sqlite')
        if path.stem in out or path.is_symlink() or not path.is_file():
            continue
        try:
            with sqlite3.connect(path.absolute().as_uri() + '?mode=ro', uri=True, timeout=1) as db:
                if _exists(db) and any(p['state'] in UNDECIDED for p in _parts(db).values()):
                    out[path.stem] = json.loads(db.execute('SELECT data FROM control_meta').fetchone()[0])['task_ref']
        except (sqlite3.Error, TypeError, ValueError):
            continue
    return list(out.values())
