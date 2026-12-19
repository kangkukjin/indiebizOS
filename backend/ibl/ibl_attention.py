"""실행 중인 주인 턴에서 실제 읽은 로컬 자료에만 주의를 기울인다."""
import os
import stat
import threading
import time

from execution_situation import current, fingerprint
from ibl_signal_control import file_sources, MAX_BYTES
from ibl_v2_completion import selected_events
from ibl_v2_ir import Fault


def validate(names, registry):
    if names is None:
        return None
    if (not isinstance(names, list) or len(names) > 8
            or any(not isinstance(k, str) or k not in registry for k in names)
            or len(set(names)) != len(names)):
        raise Fault('ATTENTION', 'attention은 현재 사전의 중복 없는 node:action 이름 0~8개입니다.', kind='compile')
    return sorted(names)


def _stamp(path):
    try:
        info = os.stat(path, follow_symlinks=False)
        if stat.S_ISREG(info.st_mode) and info.st_size <= MAX_BYTES:
            return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns
    except FileNotFoundError:
        return 'missing'
    except OSError:
        pass
    return None


class Watch:
    """내용은 변경 통지·저장 판본 변경 때만 다시 읽는다. 콜백은 구독 교체 후 기록할 수 없다."""
    def __init__(self, action, source, file_state=None):
        self.action, self.source = action, source
        self.key = source.key
        self.path = source.path or self.key[1]
        self.signal = self.key if source.path else self.key[:2]
        self.stamp = None
        # 실행기가 이미 읽기 전후에 내용을 검증했다. 같은 파일을 등록할 때 세 번째로 읽지 않는다.
        if file_state:
            stamp = _stamp(self.path)
            if isinstance(stamp, tuple) and (stamp[3], stamp[2]) == file_state:
                self.stamp = stamp
        self.lock = threading.Lock()
        self.latest = source.revision
        if source.path:
            from source_observation import device_identity
            self.subject = {'kind': 'file', 'device': device_identity(), 'address': source.path}
            self.producer = 'file_io'
        else:
            self.subject = {'kind': self.key[0], 'scope': source.label, 'id': fingerprint(self.key)[:20]}
            self.producer = 'local_read'

    def refresh(self, turn, *, notified=False):
        with self.lock:
            before = _stamp(self.path)
            if not notified and before is not None and before == self.stamp:
                return self.latest
            try:
                revision = self.source.read() if before is not None else None
            except Exception:
                revision = None
            self.stamp = before if before == _stamp(self.path) else None
            if self.stamp is None:
                revision = None
            with turn.lock:
                if revision != self.latest:
                    self.latest = revision
                    if not turn.closed and turn.attention.items.get(self.key) is self:
                        self.report(turn)
            return revision

    def report(self, turn):
        turn.observe(self.subject, 'version', {'stable': self.latest is not None, 'scope': 'managed_change',
                                              'action': self.action, 'changed': self.latest != self.source.revision},
                     source=self.producer, subject_revision=self.latest, observed_at=time.time())


class Attention:
    """계획은 기존 실행 턴이 소유한다. 읽기를 만들거나 권한을 부여하지 않는다."""
    def __init__(self):
        self.plan = None
        self.items = {}

    def choose(self, turn, plan):
        if plan is not None:
            self.plan = plan
            for key, watch in list(self.items.items()):
                if watch.action not in plan:
                    turn.unwatch(key)
                    del self.items[key]

    def accepts(self, action):
        return self.plan is None or action in self.plan

    def install(self, turn, watch):
        with turn.lock:
            if turn.closed or not self.accepts(watch.action):
                return False
            if not turn.watch(watch.key, lambda: watch.refresh(turn, notified=True),
                              signal=watch.signal, push_only=True):
                return False
            self.items[watch.key] = watch
            if not watch.source.path:
                # 재조회로 기준을 바꿀 때만 앞서 보고한 변경 상태를 갱신한다.
                key = fingerprint([watch.subject, 'version', watch.producer])
                old = turn.records.get(key)
                if old and (old['latest']['value'].get('changed') or old['latest']['subject_revision'] != watch.latest):
                    watch.report(turn)
        # 조회와 등록 사이에 확정된 저장도 놓치지 않는다.
        watch.refresh(turn)
        return True


class Program:
    """기본은 실제 결과 근거만 턴에 남기고, 계획에 지정한 조회는 성공 즉시 연결한다."""
    def __init__(self, turn, plan):
        self.turn = turn
        self.reads = {}
        self.count = 0
        self.skipped = 0
        if turn.attention is None:
            turn.attention = Attention()
        self.state = turn.attention
        self.state.choose(turn, plan)

    def remember(self, eid, action, batch, files):
        sources = {}
        for source in (getattr(batch, 'ranges', None) or ()):
            sources.setdefault(source.key, source)
        for source in file_sources(files):
            sources[source.key] = source
        stamps = {path: (mtime, size) for path, mtime, size, _ in (files or ())}
        for source in sources.values():
            with self.turn.lock:
                if self.turn.closed or not self.state.accepts(action):
                    return
                if self.count >= 128:
                    self.skipped += 1
                    return
                self.count += 1
                watch = Watch(action, source, stamps.get(source.path))
                self.reads.setdefault(eid, []).append(watch)
                focused = self.state.plan is not None
            if focused and not self.state.install(self.turn, watch):
                with self.turn.lock:
                    self.skipped += 1

    def used(self, events):
        return [w for event in events for w in self.reads.get(event['id'], ())]

    def result(self, events):
        dependencies = []
        for watch in self.used(events):
            if self.state.plan is None and not self.state.install(self.turn, watch):
                self.skipped += 1
            if not watch.source.path:
                dependencies.append({'subject': watch.subject, 'revision': watch.source.revision})
        return dependencies

    def before_write(self, runtime, node, roots):
        # 1. 한 문장 안에서 실제 인자·분기가 참조한 판본. 2. AI가 턴 전체의 전제로 선택한 조회.
        with self.turn.lock:
            if self.turn.closed:
                raise Fault('ATTENTION_CLOSED', '작업이 끝나 새 쓰기를 시작하지 않습니다.', node, kind='protocol')
            watches = list(self.state.items.values()) if self.state.plan is not None else []
            has_reads = bool(self.reads and roots)
            missing = set(self.state.plan or ()) - {w.action for w in watches}
            if missing or (self.skipped and self.state.plan):
                raise Fault('ATTENTION_UNAVAILABLE', '선택한 전제를 확인할 수 없어 쓰기를 시작하지 않았습니다. '
                            '지원되는 자료를 새로 읽고 남은 작업에 필요한 대상만 선택하세요.',
                            node, kind='protocol', details={'missing': sorted(missing), 'skipped': self.skipped})
        if has_reads:
            with runtime.lock:
                events = selected_events(runtime.trace, roots)
            watches.extend(self.used(events))
        if watches:
            runtime.check_cancelled(force=True)
        for watch in dict.fromkeys(watches):
            revision = watch.refresh(self.turn)
            if revision != watch.source.revision:
                raise Fault('ATTENTION_CHANGED', '작업 전제가 바뀌었거나 확인할 수 없어 이 호출을 시작하지 않았습니다. '
                            '앞선 효과를 확인하고 해당 자료를 새로 조회해 다시 판단하세요. 이전 영수증을 재사용하지 마세요.',
                            node, kind='protocol', details={'action': watch.action, 'source': watch.source.label,
                                'reason': 'changed' if revision is not None else 'unavailable'})

    def summary(self, out, requested):
        with self.turn.lock:
            if requested is not None or self.skipped:
                out['attention'] = {'active': len(self.state.items), 'skipped': self.skipped,
                                    'actions': sorted({w.action for w in self.state.items.values()})}


def start(runtime):
    import principal
    if runtime.replay or not principal.is_owner():
        return None
    turn = current()
    if turn is not None:
        with turn.lock:
            if not turn.closed:
                return Program(turn, getattr(runtime, 'attention_plan', None))
    return None
