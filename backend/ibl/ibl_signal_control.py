"""읽기 결과가 합류하기 전에 사용자가 고른 전제의 변화를 확인한다."""
import hashlib
import logging
import os
from pathlib import Path
import stat
import threading

from execution_signals import Source, Subscription, publish
from ibl_v2_ir import digest

# 추가 대조의 한도. 원래 읽기 작업은 제한하지 않는다.
MAX_BYTES = 8 * 1024 * 1024
_directories = {}
_lock = threading.Lock()


def _directory(path, stop):
    """외부 편집과 원자 교체를 받는다. 통지가 없는 환경도 합류 직전에는 직접 대조한다."""
    try:
        from watchfiles import watch
        for changes in watch(path, stop_event=stop, recursive=False, force_polling=False,
                             watch_filter=None, debounce=80, step=20, rust_timeout=250):
            for name in {os.path.normcase(p) for _, p in changes}:
                publish(('file', name))
    except Exception:
        logging.getLogger(__name__).warning('파일 변경 통지 불가, 합류 직전 대조 유지')


def _listen(path):
    parent = str(Path(path).parent)
    with _lock:
        if parent not in _directories:
            if len(_directories) >= 8:
                return None
            stop = threading.Event()
            thread = threading.Thread(target=_directory, args=(parent, stop), daemon=True,
                                      name='execution-source')
            thread.start()
            _directories[parent] = [stop, 0]
        _directories[parent][1] += 1
    return parent


def _release(parent):
    if parent:
        with _lock:
            _directories[parent][1] -= 1
            if not _directories[parent][1]:
                _directories.pop(parent)[0].set()


def file_revision(path):
    # 경로가 다른 파일로 우회되거나 파이프·장치로 교체되면 읽지 않는다.
    if os.path.normcase(os.path.realpath(path)) != path:
        return None
    before = os.stat(path, follow_symlinks=False)
    if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_BYTES:
        return None
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    with os.fdopen(fd, 'rb') as stream:
        if not os.path.samestat(before, os.fstat(fd)):
            return None
        data = stream.read(MAX_BYTES + 1)
        after = os.stat(path, follow_symlinks=False)
        if (os.path.samestat(before, after) and len(data) == before.st_size == after.st_size
                and before.st_mtime_ns == after.st_mtime_ns and before.st_ctime_ns == after.st_ctime_ns):
            return hashlib.sha256(data).hexdigest()
    return None


def file_sources(files):
    for path, _, size, revision in (files or ()):
        if revision and size is not None and size <= MAX_BYTES:
            yield Source(('file', path), '파일 · ' + Path(path).name,
                         revision, lambda path=path: file_revision(path), path)


def remember(runtime, eid, batch, files):
    """위조 가능한 반환 본문과 분리해 실행기 본인이 실제로 읽은 자원만 기억한다."""
    owner = getattr(runtime, 'parts', None)
    if not owner or not (batch or files):
        return
    with owner.lock:
        if owner.source_count >= 128:
            return
        sources = [*(batch or ()), *file_sources(files)]
        for source in sources[:128 - owner.source_count]:
            token = digest([runtime.journal.run_id, eid, source.key, source.revision])
            owner.sources.setdefault(eid, {})[token] = source
            owner.source_count += 1
            for join, index in getattr(runtime.local, 'part_chain', ()):
                if join.open:
                    join.reads.setdefault(index, set()).add(eid)


def available(join, index):
    from ibl_v2_completion import selected_events
    owner = join.owner
    if not owner.sources or not join.open:
        return {}
    binding = join.value(index)
    if binding is None:
        ids = join.reads.get(index, ())
    else:
        events = selected_events(owner.runtime.trace, binding.evidence)
        ids = (event['id'] for event in events)
    return {k: v for eid in ids for k, v in owner.sources.get(eid, {}).items()}


def can_filter(join, index, source):
    binding = join.value(index)
    if source.read_value is None or binding is None or join.specs:
        return False
    value = binding.value
    return (isinstance(value, list) and 0 < len(value) <= 128 and
            all(isinstance(row, dict) and not row.get('_error') and row.get('success') is not False
                for row in value))


class RowSelection:
    """신호에 따라 원안의 행 번호만 다시 고른다. 실행기·순수성 검사와 대조 한도를 공유한다."""
    def __init__(self, rows, plan):
        self.rows, self.plan = rows, plan
        self.lock = threading.RLock()
        self.count = 0
        self.latest = None

    def evaluate(self, current):
        from common.expression_eval import Binding
        from execution_situation import fingerprint
        from ibl_v2_runtime import Budget, Runtime
        with self.lock:
            try:
                if current is None:
                    raise ValueError('현재 기준을 확인할 수 없습니다')
                revision = fingerprint(current)
                if self.latest and self.latest['revision'] == revision:
                    return self.latest
                if self.count >= 32:
                    raise ValueError('선별 변경 한도에 도달했습니다')
                self.count += 1
                trial = Runtime(self.plan, budget=Budget(steps=10000, rows=128, seconds=0.25))
                trial.local.pure_required = True
                positions = []
                with trial.resources:
                    for i, row in enumerate(self.rows):
                        ok = trial.frame(self.plan.root, {'row': Binding(row), 'current': Binding(current)}).value
                        if type(ok) is not bool:
                            raise ValueError('선별 결과는 참 또는 거짓이어야 합니다')
                        if ok:
                            positions.append(i)
                self.latest = {'revision': revision, 'indices': positions, 'total': len(self.rows)}
                return self.latest
            except Exception as error:
                raise ValueError('선별 조건과 현재 자료를 대조할 수 없습니다') from error


class Selection(RowSelection):
    """사용자가 지정한 순수 조건으로 기존 목록의 부분집합만 만든다. 새 행이나 호출은 만들 수 없다."""
    def __init__(self, join, index, source, predicate):
        if not can_filter(join, index, source) or not isinstance(predicate, str) or len(predicate) > 1024:
            raise ValueError('완료 조건이 없는 1~128행의 레코드 목록과 짧은 선별 조건이 필요합니다')
        from ibl_function_control import replacement_plan
        plan = replacement_plan(predicate, {'params': {'row': 'Unknown', 'current': 'Unknown'}})
        super().__init__(join.value(index).value, plan)
        self.source = source
        self.refresh()

    def refresh(self):
        try:
            with self.lock:
                return self.evaluate(self.source.read_value())
        except Exception as error:
            raise ValueError('선별 조건과 현재 자료를 대조할 수 없습니다') from error


def selected_binding(join, binding, part):
    from common.expression_eval import Binding
    from ibl_v2_ir import Fault
    selection = part['selection']
    indices = selection['indices']
    if not isinstance(binding.value, list) or len(binding.value) != selection['total'] or not all(
            type(i) is int and 0 <= i < len(binding.value) for i in indices) or indices != sorted(set(indices)):
        raise Fault('PART_CHANGED', '선별한 목록의 원안이 달라졌습니다', join.node, kind='protocol')
    marker = join.owner.runtime.event(join.node, 'part_resolved', binding.evidence, part_id=part['part_id'],
                                      choice='filtered', source_revision=selection['revision'],
                                      indices=indices, predicate_hash=part['signal']['predicate_hash'])
    return Binding.sequence([binding.select(i) for i in indices]).controlled({marker})


class Guard:
    def __init__(self, join, index, source, selection):
        self.join, self.index, self.source = join, index, source
        self.selection = selection
        self.subscription = Subscription(source.key, self.check, deferred=True)
        try:
            self.directory = _listen(source.path) if source.path else None
        except (OSError, RuntimeError):
            self.directory = None

    def close(self):
        self.subscription.close()
        _release(self.directory)
        self.directory = None

    def compare(self):
        if self.selection:
            try:
                self.selection.refresh()
                return None
            except ValueError:
                return 'source_unavailable'
        try:
            revision = self.source.read()
        except Exception:
            revision = None
        if revision == self.source.revision:
            return None
        return 'source_changed' if revision is not None else 'source_unavailable'

    def check(self):
        """어떤 실행 워커도 비기를 기다리지 않는다. 닫힌 묶음에는 기록하지 않는다."""
        owner = self.join.owner
        journal = owner.runtime.journal
        reason = self.compare()
        if reason:
            with owner.lock:
                if self.join.open and self.join.guards.get(self.index) is self:
                    with journal.lock, journal.db as db:
                        invalidate(db, self.join, self.index, reason)
                    self.close()


def invalidate(db, join, index, reason):
    from ibl_run_parts import _event, _parts
    part = _parts(db, join.id).get(f'{join.id}.{index}')
    if part and part['state'] == 'watching':
        _event(db, part, 'invalidated', {'reason': reason}, actor='runtime')


def check_before_join(join, db, part):
    """호출이 멈췄거나 다시 시작됐다면 이전 감시가 유지됐다고 추정하지 않는다."""
    guard = join.guards.get(part['index'])
    reason = guard.compare() if guard is not None else 'source_unavailable'
    if reason:
        invalidate(db, join, part['index'], reason)
        part.update(state='accepted', reason=reason)
    else:
        # 다른 행이 보류되면 합류 전까지 이 결정은 아직 유효하지 않다.
        if guard.selection:
            part.update(state='selected', choice='filtered', selection=guard.selection.latest)
        else:
            part.update(state='selected', choice='original')
