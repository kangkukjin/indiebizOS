"""확정된 턴의 근거만 잠시 들고 선별한다. 실행 세션이나 도구 권한을 워커로 옮기지 않는다."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
import logging
import threading
import tempfile

import episode_logger
import member_runtime
import principal
import task_tree_budget
from clue_experience import member_authorized
from providers.base import _turn_token_ledger, turn_limit_reason

log = logging.getLogger(__name__)
# 자료는 디스크에 대기시키지 않는다. 긴 원문이 겹쳐도 동시 보유량을 제한한다.
_slots = threading.BoundedSemaphore(6)
_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="clue-learning")


@dataclass(frozen=True)
class Worker:
    principal: object
    task: str
    cancel_check: object
    member: object
    member_provider: object
    trace: object
    ledger: object
    tree: object

    @classmethod
    def capture(cls, binding):
        member = provider = None
        if not binding.principal.is_owner:
            state = member_runtime.current()
            member = {k: state[k] for k in ("task_id", "device_id", "cancel", "deadline")}
            provider = binding.runner._role_provider("background")
        return cls(binding.principal, binding.task, binding.cancel_check, member, provider,
                   episode_logger.capture_trace(), _turn_token_ledger.get(), task_tree_budget.current())

    def allowed(self):
        if (principal.current() != self.principal or turn_limit_reason()
                or (self.cancel_check and self.cancel_check())):
            return False
        return self.principal.is_owner or member_authorized(self.principal, self.member, self.task)

    @contextmanager
    def member_scope(self):
        # CLI의 회원 격리를 유지하되 끝난 대화의 폴더·콜백·도구를 다시 열지 않는다.
        if not self.member:
            yield
            return
        with tempfile.TemporaryDirectory(prefix="clue-member-") as path, member_runtime.turn_scope(
                path, self.member["device_id"], self.task, self.member["cancel"], {}) as state:
            state["deadline"] = self.member["deadline"]
            yield

    def run(self, process, job):
        from consciousness_agent import mark_oneshot_background
        with principal.narrow(self.principal), episode_logger.captured_trajectory(self.trace), \
                task_tree_budget.scope(self.tree), self.member_scope():
            token = _turn_token_ledger.set(self.ledger)
            mark_oneshot_background()
            try:
                return process(self, job, self.allowed)
            except Exception as exc:
                episode_logger.record_trajectory_event("clue.reading.skipped", {"reason": "worker_error"})
                log.warning("단서 학습 생략 (%s)", type(exc).__name__)
            finally:
                mark_oneshot_background(False)
                _turn_token_ledger.reset(token)


def submit(binding, process, job):
    if not _slots.acquire(blocking=False):
        episode_logger.record_trajectory_event("clue.reading.skipped", {"reason": "busy"})
        return
    try:
        worker = Worker.capture(binding)
        future = _pool.submit(worker.run, process, job)
    except BaseException:
        _slots.release()
        raise
    future.add_done_callback(lambda _: _slots.release())
    return future
