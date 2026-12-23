"""단일 현역의 접수와 실제 실행 수명. 소켓/취소 요청은 완료가 아니다.

워크 등록과 drain은 같은 잠금을 쓴다. 부모 자격은 서버가 발행한 난수 capability이며
agent/task/episode ID로 재구성하지 않는다. install() 이전(폰/독립 도구)은 기존 동작.
"""
import asyncio
import contextvars
import inspect
import secrets
import threading
import time
from contextlib import contextmanager
from functools import wraps

_current = contextvars.ContextVar("runtime_parent", default=None)
_service_processes = contextvars.ContextVar("runtime_service_processes", default=False)
_registry = None
NOTICE = "재기동을 위해 새 작업 접수를 잠시 중단했습니다. 이 작업은 실행되지 않았습니다. 잠시 후 다시 요청해 주세요."


class AdmissionClosed(RuntimeError):
    pass


class WorkRegistry:
    def __init__(self, generation):
        self.generation = generation
        self.lock = threading.RLock()
        self.accepting = False
        self.phase = "STARTING"
        self.groups = {}
        self.entries = {}
        self.errors = []

    def reserve(self, label, parent=None, kind=None, bootstrap=False):
        with self.lock:
            if parent is not None and parent not in self.groups:
                raise AdmissionClosed("종료되었거나 다른 세대의 부모 실행입니다")
            if parent is None:
                if not self.accepting and not (bootstrap and self.phase == "STARTING"):
                    raise AdmissionClosed(NOTICE)
                parent = secrets.token_hex(32)
                self.groups[parent] = set()
                kind = kind or "root"
            else:
                kind = kind or "child"
            key = secrets.token_hex(16)
            self.groups[parent].add(key)
            self.entries[key] = {"id": key, "kind": kind, "label": label,
                                 "started_at": time.time(), "thread": None}
            return Lease(self, key, parent)

    def release(self, lease):
        with self.lock:
            self.entries.pop(lease.key, None)
            members = self.groups.get(lease.parent)
            if members is not None:
                members.discard(lease.key)
                if not members:
                    del self.groups[lease.parent]

    def gate(self, phase):
        with self.lock:
            self.phase = phase
            self.accepting = phase == "ACTIVE"
            return self.snapshot()

    def snapshot(self):
        with self.lock:
            owners = [dict(e) for e in self.entries.values()]
            return {"generation": self.generation, "phase": self.phase,
                    "accepting": self.accepting, "ownership": "unknown" if self.errors else "known",
                    "errors": list(self.errors),
                    "active_roots": sum(e["kind"] == "root" for e in owners),
                    "active_children": sum(e["kind"] == "child" for e in owners),
                    "pending_finalizers": sum(e["kind"] == "finalizer" for e in owners),
                    "owners": owners, "observed_at": time.time()}


class Lease:
    def __init__(self, registry, key, parent):
        self.registry, self.key, self.parent = registry, key, parent

    @contextmanager
    def activate(self):
        token = _current.set(self.parent)
        with self.registry.lock:
            entry = self.registry.entries.get(self.key)
            if entry is not None:
                entry["thread"] = threading.get_ident()
        try:
            yield self
        finally:
            _current.reset(token)

    def close(self):
        self.registry.release(self)


class NullLease:
    parent = None

    @contextmanager
    def activate(self):
        yield self

    def close(self):
        pass


def install(generation):
    global _registry
    _registry = WorkRegistry(generation)
    return _registry


def registry():
    return _registry


def parent_token():
    return _current.get() if _registry else None


def reserve(label, *, parent=None, kind=None):
    if _registry is None:
        return NullLease()
    return _registry.reserve(label, parent if parent is not None else _current.get(), kind)


@contextmanager
def scope(label, *, parent=None, kind=None):
    lease = reserve(label, parent=parent, kind=kind)
    try:
        with lease.activate():
            yield lease
    finally:
        lease.close()


@contextmanager
def service_scope(*, own_processes=False):
    """상주 수명을 요청과 분리한다. 몸에 속한 프로세스는 종료 영수증을 유지한다.

    own_processes는 브라우저 드라이버처럼 워커와 함께 회수할 서비스에만 사용한다.
    재기동 수행자처럼 워커 사망 뒤에도 살아야 하는 서비스에는 지정하지 않는다.
    """
    token = _current.set(None)
    process_token = _service_processes.set(own_processes or _service_processes.get())
    try:
        yield
    finally:
        _service_processes.reset(process_token)
        _current.reset(token)


# 상주 루프를 시작한 요청이 끝나도 루프 자체는 요청 임대를 붙잡지 않는다.
resident = service_scope
_tasks = set()


def outlive(label):
    """나중에 돌릴 문맥에는 지금부터 실행이 끝날 때까지 임대를 둔다."""
    if _registry and _registry.phase == 'STARTING' and not parent_token():
        return _registry.reserve(label, kind='finalizer', bootstrap=True)
    return reserve(label)


def _owned_task(create, coro, lease):
    try:
        with lease.activate():
            task = create(coro)
    except BaseException:
        coro.close()
        lease.close()
        raise
    task.add_done_callback(lambda _: lease.close())
    return task


def spawn_task(coro, label, *, tasks=None):
    try:
        lease = outlive(label)
    except BaseException:
        coro.close()
        raise
    task = _owned_task(asyncio.get_running_loop().create_task, coro, lease)
    held = _tasks if tasks is None else tasks
    held.add(task)
    def done(finished):
        held.discard(finished)
        if not finished.cancelled() and finished.exception():
            import logging
            logging.getLogger(__name__).error("%s: %s", label, finished.exception())
    task.add_done_callback(done)
    return task


def install_task_factory(loop):
    previous = loop.get_task_factory()
    if getattr(previous, '_runtime_tracking', False):
        return
    def factory(loop, coro, **kwargs):
        ctx = kwargs.get('context')
        parent = ctx.get(_current) if ctx is not None else parent_token()
        def create(value):
            if previous:
                return previous(loop, value, **kwargs)
            return asyncio.Task(value, loop=loop, **kwargs)
        if not _registry or not parent:
            return create(coro)
        try:
            lease = reserve('async-task', parent=parent)
        except AdmissionClosed:
            coro.close()
            raise
        return _owned_task(create, coro, lease)
    factory._runtime_tracking = True
    loop.set_task_factory(factory)


def tracked(label, *, defer=False, kind=None, bypass=None):
    """실제 본체와 finally를 감싼다. 폴러는 접수 전 보류해 다음 틱에 다시 읽는다."""
    def decorate(fn):
        if inspect.isasyncgenfunction(fn):
            raise TypeError("async generator는 transport에서 수명을 등록하세요")
        if inspect.isgeneratorfunction(fn):
            @wraps(fn)
            def gen(*a, **kw):
                with scope(label, kind=kind):
                    yield from fn(*a, **kw)
            return gen
        if inspect.iscoroutinefunction(fn):
            @wraps(fn)
            async def async_call(*a, **kw):
                with scope(label, kind=kind):
                    return await fn(*a, **kw)
            return async_call
        @wraps(fn)
        def call(*a, **kw):
            if bypass is not None and bypass(*a, **kw):
                return fn(*a, **kw)
            try:
                lease = reserve(label, kind=kind)
            except AdmissionClosed:
                if defer:
                    return None
                raise
            try:
                with lease.activate():
                    return fn(*a, **kw)
            finally:
                lease.close()
        return call
    return decorate


def bind_lease(fn, label="worker", kind=None):
    """제출 시 예약한다. 실행 전 취소/제출 실패는 bound.release()로 반환한다."""
    lease = reserve(label, kind=kind)
    @wraps(fn)
    def bound(*a, **kw):
        try:
            with lease.activate():
                return fn(*a, **kw)
        finally:
            lease.close()
    bound.release = lease.close
    return bound


def submit_coroutine_threadsafe(coro, loop):
    """다른 루프가 접수하기 전부터 소유한다. 타임아웃은 예약을 지우지 않는다."""
    if not parent_token() or not asyncio.iscoroutine(coro):
        return asyncio.run_coroutine_threadsafe(coro, loop)
    lease = reserve("tool-coroutine")
    lock = threading.Lock()
    state = "pending"

    def cancel_pending():
        nonlocal state
        with lock:
            if state == "pending":
                state = "cancelled"
                coro.close()
                lease.close()

    async def invoke():
        nonlocal state
        with lock:
            if state != "pending":
                return None
            state = "running"
        try:
            with lease.activate():
                return await coro
        finally:
            with lock:
                state = "done"
                lease.close()

    wrapped = invoke()
    try:
        # 위 예약이 제출·실행 수명을 소유한다. 루프의 create_task가 중복 예약하거나
        # 이미 끝난 호출자의 부모 자격을 뒤늦게 찾지 않게 한다.
        with service_scope():
            future = asyncio.run_coroutine_threadsafe(wrapped, loop)
    except BaseException:
        wrapped.close()
        cancel_pending()
        raise
    future.add_done_callback(lambda f: cancel_pending() if f.cancelled() else None)
    return future


_receipts_swept = False


def _receipt_done(path):
    """끝난 도구의 출생 영수증을 지운다. 입양된 상주 프로세스가 살아 있으면 그 기록은 남긴다.

    영수증은 워커가 죽은 뒤 제어자가 고아 도구를 찾으려고 읽는다(restart_controller.begin_stop).
    구성원이 모두 끝났으면 읽을 것이 없다. 지우는 곳이 없어 2026-09~12 에 36만 개가 쌓였다.
    """
    from restart_process import alive
    from restart_protocol import read_json
    try:
        record = read_json(path) or {}
        if any(alive(ident) for ident in record.get("members", []) + record.get("adopted", [])):
            return False
        path.unlink(missing_ok=True)
        return True
    except Exception:   # 관측 실패(권한 등)는 죽음이 아니다 — 남겨 둔다
        return False


def sweep_receipts(base):
    """살아 있는 구성원이 없는 영수증을 걷는다. 워커가 죽어 지우지 못한 것과 옛 세대의 것이다. 반환: 지운 수."""
    from restart_protocol import control_dir
    folder = control_dir(base) / "processes"
    removed = 0
    try:
        import os
        with os.scandir(folder) as entries:
            names = [entry.name for entry in entries if entry.name.endswith(".json")]
    except OSError:
        return 0
    for name in names:
        removed += _receipt_done(folder / name)
    return removed


def _sweep_receipts_once(base):
    """워커마다 한 번. 첫 도구를 지켜본 스레드가 그 일을 마친 뒤에 한다(실행 수명에 세지 않는다)."""
    global _receipts_swept
    if _receipts_swept:
        return
    _receipts_swept = True
    try:
        sweep_receipts(base)
    except Exception:
        pass


def _reap_until_observed(wait, owner, lease, error=None):
    """Transient OS observation failures retain ownership and retry in place."""
    try:
        while True:
            try:
                wait()
            except Exception as exc:
                with owner.lock:
                    if error in owner.errors:
                        owner.errors.remove(error)
                    error = "process observation: " + str(exc)
                    owner.errors.append(error)
                time.sleep(0.2)
                continue
            with owner.lock:
                if error in owner.errors:
                    owner.errors.remove(error)
            return
    finally:
        if lease:
            lease.close()


def install_worker_tracking():
    """요청에서 파생된 stdlib 실행 경계. 설치는 워커 조립점에서 한 번만.

    ThreadPool의 상주 스레드가 아닌 각 제출을 센다. 취소된 Future만 미실행 예약을
    해제한다. Popen은 대기 timeout 뒤에도 실제 프로세스가 끝날 때까지 남는다.
    """
    import concurrent.futures
    import subprocess
    if getattr(threading.Thread, "_runtime_tracking", False):
        return
    threading.Thread._runtime_tracking = True
    original_start = threading.Thread.start
    original_submit = concurrent.futures.ThreadPoolExecutor.submit
    original_popen = subprocess.Popen.__init__
    original_task = asyncio.BaseEventLoop.create_task

    def submit(pool, fn, /, *a, **kw):
        if not parent_token():
            return original_submit(pool, fn, *a, **kw)
        bound = bind_lease(fn, "executor")
        try:
            # 신규 pool의 상주 worker 자체를 작업으로 세지 않는다.
            with service_scope():
                future = original_submit(pool, bound, *a, **kw)
        except BaseException:
            bound.release()
            raise
        future.add_done_callback(lambda f: bound.release() if f.cancelled() else None)
        return future

    def start(thread):
        if not parent_token():
            return original_start(thread)
        bound = bind_lease(thread.run, "thread:" + thread.name)
        thread.run = bound
        try:
            return original_start(thread)
        except BaseException:
            bound.release()
            raise

    def popen(proc, *a, **kw):
        parent = parent_token()
        if not parent and not (_registry and _service_processes.get()):
            return original_popen(proc, *a, **kw)
        lease = reserve("process") if parent else None
        owner = lease.registry if lease else _registry
        import os
        mark = None
        if os.environ.get("INDIEBIZ_BASE_PATH"):
            # 자손이 물려받는 표식 — 부모가 먼저 끝나 트리에서 사라진 자식을 추적기가 다시 찾는다.
            from restart_process import marked_env
            mark = secrets.token_hex(16)
            if len(a) > 10:  # Popen(args, …, env) 를 위치 인자로 준 호출
                a = a[:10] + (marked_env(a[10], mark),) + a[11:]
            else:
                kw["env"] = marked_env(kw.get("env"), mark)
        try:
            original_popen(proc, *a, **kw)
        except BaseException:
            if lease:
                lease.close()
            raise
        if lease:
            with owner.lock:
                owner.entries[lease.key]["pid"] = proc.pid
        receipt = None
        receipt_error = None
        if mark:
            try:
                from restart_process import tool_process_receipt
                receipt = tool_process_receipt(proc, os.environ["INDIEBIZ_BASE_PATH"], owner.generation, mark)
            except Exception as exc:
                # 등록 직후 아주 짧게 끝난 자식은 이미 완료. 살아 있는데 신원이 없으면 UNKNOWN.
                if proc.poll() is None:
                    with owner.lock:
                        receipt_error = "process receipt: " + str(exc)
                        owner.errors.append(receipt_error)
        def observe():
            nonlocal receipt
            if mark and receipt is None and proc.poll() is None:
                from restart_process import tool_process_receipt
                receipt = tool_process_receipt(proc, os.environ["INDIEBIZ_BASE_PATH"], owner.generation, mark)
            if receipt:
                from restart_process import wait_tool_process
                wait_tool_process(proc, *receipt)
                _receipt_done(receipt[0])
            else:
                proc.wait()
        def reap():
            _reap_until_observed(observe, owner, lease, receipt_error)
            if mark:
                _sweep_receipts_once(os.environ["INDIEBIZ_BASE_PATH"])
        watcher = threading.Thread(target=reap, daemon=True, name="runtime-process-reap")
        original_start(watcher)

    def create_task(loop, coro, **kwargs):
        if not parent_token() or getattr(loop.get_task_factory(), '_runtime_tracking', False):
            return original_task(loop, coro, **kwargs)
        lease = reserve("async-task")
        async def invoke():
            try:
                with lease.activate():
                    return await coro
            finally:
                lease.close()
        wrapped = invoke()
        try:
            task = original_task(loop, wrapped, **kwargs)
        except BaseException:
            wrapped.close()
            coro.close()
            lease.close()
            raise
        def completed(task):
            if task.cancelled():
                # 실행 전 취소된 coroutine도 닫는다. 실행 중 취소면 finally가 이미 완료.
                coro.close()
                lease.close()
        task.add_done_callback(completed)
        return task

    asyncio.BaseEventLoop.create_task = create_task
    concurrent.futures.ThreadPoolExecutor.submit = submit
    threading.Thread.start = start
    subprocess.Popen.__init__ = popen
    from runtime_worker_adapters import install_library_tracking
    install_library_tracking()


class WorkMessages(list):
    """메모리 위임 큐도 승인 시점부터 drain 대상이다."""
    def append(self, message):
        if isinstance(message, dict) and "_runtime_lease" not in message:
            message = dict(message, _runtime_lease=reserve("delegation-queue"))
        super().append(message)

    def clear(self):
        for message in self:
            if isinstance(message, dict) and message.get("_runtime_lease"):
                message["_runtime_lease"].close()
        super().clear()


def message_stream(pop):
    while True:
        message = pop()
        if message is None:
            return
        if not isinstance(message, dict):
            continue
        lease = message.pop("_runtime_lease", None) or reserve("delegation")
        try:
            with lease.activate():
                yield message
            ack = message.get('_delivery_ack')
            if callable(ack) and not message.get('_delivery_deferred') and not message.get('_delivery_retry'):
                ack()
        finally:
            lease.close()


def bind_boot(fn, label="boot", service_children=False):
    """부팅이 제출한 유한 작업도 등록한다. 상주 서비스 자체는 작업 카운터 밖이다."""
    lease = (_registry.reserve(label, parent=_current.get(), kind="finalizer", bootstrap=True)
             if _registry else NullLease())
    @wraps(fn)
    def bound(*a, **kw):
        try:
            with lease.activate():
                if service_children:
                    with service_scope():
                        return fn(*a, **kw)
                return fn(*a, **kw)
        finally:
            lease.close()
    return bound
