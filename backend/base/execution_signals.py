"""작업 중인 소비자만 깨우는 로컬 통지. 값과 권한은 항상 기존 소유자가 다시 확인한다."""
from collections import defaultdict, deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import logging
import threading

_lock = threading.Lock()
_listeners = defaultdict(set)
_queue = deque()
_workers = 0


def task_key(ref):
    import principal
    return ('task', principal.current().key(), str(ref['kind']), str(ref.get('owner') or ''), str(ref['task_id']))


def task_changed(ref):
    publish(task_key(ref))


def publish(key):
    """저장 확정 뒤 호출. 잠금 밖에서 대기 표시만 바꾸며 생산자에게 오류를 전파하지 않는다."""
    with _lock:
        listeners = tuple(_listeners.get(key, ()))
    for sub in listeners:
        try:
            sub.notify()
        except Exception:
            logging.getLogger(__name__).exception('실행 변화 통지 실패')


class Subscription:
    """notify는 Event.set 등 짧은 깨우기 전용. 무거운 대조는 deferred로 병합한다."""
    def __init__(self, key, notify, *, deferred=False):
        self.key, self.callback = key, notify
        self.deferred = deferred
        self.closed = self.pending = self.again = False
        with _lock:
            _listeners[key].add(self)

    def close(self):
        with _lock:
            if self.closed:
                return
            self.closed = True
            group = _listeners[self.key]
            group.discard(self)
            if not group:
                del _listeners[self.key]

    def notify(self):
        global _workers
        if not self.deferred:
            if not self.closed:
                self.callback()
            return
        with _lock:
            if self.closed:
                return
            if self.pending:
                self.again = True
                return
            self.pending = True
            _queue.append(self)
            if _workers < 2:
                worker = threading.Thread(target=_drain, name='execution-signals', daemon=True)
                try:
                    worker.start()
                    _workers += 1
                except RuntimeError:
                    if not _workers:
                        _queue.pop()
                        self.pending = False
                    logging.getLogger(__name__).warning('즉시 대조 작업자를 시작할 수 없습니다')


def _drain():
    global _workers
    while True:
        with _lock:
            if not _queue:
                _workers -= 1
                return
            sub = _queue.popleft()
            sub.again = False
        try:
            if not sub.closed:
                sub.callback()
        except Exception:
            logging.getLogger(__name__).exception('실행 변화 대조 실패')
        finally:
            with _lock:
                if sub.again and not sub.closed:
                    _queue.append(sub)
                else:
                    sub.pending = False


@contextmanager
def waiting(ref):
    """조회 전에 등록한다. 조회 중 도착한 통지도 다음 sleep을 건너뛴다."""
    changed = threading.Event()
    sub = Subscription(task_key(ref), changed.set)

    def pause(seconds):
        changed.wait(seconds)
        changed.clear()

    try:
        yield pause
    finally:
        sub.close()


# 읽은 대상은 제공자가 정한다. 호출 인자·도구의 반환문·표시 화면에서 경로나 함수를 받지 않는다.
_capture = ContextVar('execution_signal_capture', default=None)


@dataclass(frozen=True)
class Source:
    key: tuple
    label: str
    revision: str
    read: object
    path: str = ''
    read_value: object = None
    signal: tuple = ()
    probe: object = None
    initial: object = None
    progress: object = None


class ReadBatch(list):
    def __init__(self, ranges):
        super().__init__()
        self.ranges = [] if ranges else None


@contextmanager
def capture(enabled, *, ranges=False):
    batch = ReadBatch(ranges) if enabled else None
    token = _capture.set(batch)
    try:
        yield batch
    finally:
        _capture.reset(token)


def offer(key, label, value, read, *, group=False, signal=None, probe=None, progress=None):
    """작은 로컬 상태의 필요한 속성만 비교한다. read는 무부작용 로컬 대조 전용이다."""
    batch = _capture.get()
    if group and batch is not None:
        batch = batch.ranges
    if batch is None or len(batch) >= 128:
        return
    from execution_situation import fingerprint

    def revision():
        current = read()
        return fingerprint(current) if current is not None else None

    batch.append(Source(key, label, fingerprint(value), revision, read_value=read,
                        signal=signal or key[:2], probe=probe,
                        initial=value if group else None, progress=progress))


def job_progress(previous, current):
    """접수한 작업의 수명만 추적한다. 상태 자체를 조회한 결과에는 적용하지 않는다."""
    from task_receipts import QUEUED, RUNNING, WAITING_CHILDREN, SUCCEEDED
    live = {RUNNING, WAITING_CHILDREN, 'pending'}
    done = {SUCCEEDED, 'completed'}
    if previous == QUEUED:
        return current == QUEUED or current in live or current in done
    if previous in live:
        return current in live or current in done
    return previous in done and current == previous


def offer_state(key, label, value, read, *, signal=None, probe=None, progress=None):
    """파일 이름과 무관한 로컬 상태. probe 미지정 시 소비 직전에 read로 직접 대조한다."""
    offer(key, label, value, read, group=True, signal=signal or key,
          probe=probe or (lambda: None), progress=progress)


def ledger_state(key, label, value, path, query, params, *, signal=None, progress=None):
    """기존 권한 검사를 거친 단건 상태만 읽는다. 조회 중인 원장의 연결·저장 경로를 고정한다."""
    if not capturing(group=True):
        return
    import sqlite3
    from contextlib import closing
    from pathlib import Path
    path = Path(path).resolve()

    def probe():
        def state(file):
            try:
                info = file.stat()
                # phone_jobs는 연결마다 chmod한다. 권한 시각은 데이터 변경 증거가 아니다.
                return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
            except FileNotFoundError:
                return None
        # SQLite는 읽기 연결로도 빈 WAL을 만든다. 내용 없는 WAL은 미생성과 같은 판본이다.
        main = state(path)
        wal = state(Path(str(path) + '-wal'))
        return main, wal if wal and wal[2] else None

    def read():
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0.15)) as db:
            row = db.execute(query, params).fetchone()
        return row[0] if row else None

    offer_state(key, label, value, read, signal=signal, probe=probe, progress=progress)


def capturing(*, group=False):
    batch = _capture.get()
    if group and batch is not None:
        batch = batch.ranges
    return batch is not None and len(batch) < 128
