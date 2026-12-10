"""회원 턴의 임시 상태(취소·한도·임시 경로). contextvars는 공통 워커와 함께 이동한다.

회원 턴의 출력은 허브 로그와 에피소드에 주인 턴과 같이 남는다(2026-12-10 — 분석 자료). 회원 턴의 도구가
주인 자료를 읽지 못하게 하는 경계(임시 경로·읽기 차단)는 그대로다."""
import contextvars
import threading
import time
from contextlib import contextmanager
from pathlib import Path

_turn = contextvars.ContextVar("member_turn", default=None)


def is_member():
    import principal
    return principal.current().kind == principal.KIND_MEMBER


def current():
    return _turn.get()


def adopt(state):
    """공통 thread_context 스냅샷을 거치는 워커에 취소·한도·임시 경로를 함께 옮긴다."""
    _turn.set(state)
    from common.spill import _spill_root
    _spill_root.set(str(Path(state["path"]) / "spill") if state else None)


def private_path(name):
    state = current()
    if state is None:
        raise PermissionError("회원 턴 문맥이 없습니다")
    root = Path(state["path"]).resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise PermissionError("회원 턴 경로 이탈")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def turn_scope(path, device_id, task_id, cancel, policy):
    state = {"path": str(path), "device_id": device_id, "task_id": task_id,
             "cancel": cancel, "policy": policy, "step": 0, "lock": threading.Lock(),
             "jobs": set(), "deadline": time.monotonic() + float(policy["deadline_s"]) if policy.get("deadline_s") is not None else float("inf")}
    from common.spill import _spill_root
    spill_token = _spill_root.set(str(Path(path) / "spill"))
    token = _turn.set(state)
    try:
        yield state
    finally:
        _turn.reset(token)
        _spill_root.reset(spill_token)
