"""현재 실행의 신원과 MCP 재진입 문맥. 종료되면 폐기하며 작업 내용은 저장하지 않는다."""
import contextvars
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field

_current = contextvars.ContextVar("execution_turn", default=None)
_sessions = {}
_lock = threading.RLock()


@dataclass
class Binding:
    runner: object
    agent: str
    task: str
    aliases: set = field(default_factory=set)
    context: dict = field(default_factory=lambda: __import__("thread_context").snapshot())
    conversation: object = field(default_factory=lambda: __import__("conversation_sessions").current())
    followup_reason: str = ""
    component_repair_allowed: bool = False
    component_session: str = ""
    component_resume_key: str = ""
    component_attempt: int = 0
    component_paths: set = field(default_factory=set)
    cancel_check: object = None
    request: str = ''
    component_restore_checked: bool = False
    continuation_key: str = ''
    history: list = field(default_factory=list)
    images: list = field(default_factory=list)
    allowed_set: object = None
    repair_limits: dict = field(default_factory=dict)
    on_change: object = None
    chart: object = None
    chart_lock: object = field(default_factory=threading.RLock)
    chart_replies: set = field(default_factory=set)
    chart_closed: bool = False
    situation: object = None
    recovery_checkpoint: object = None
    principal: object = field(default_factory=lambda: __import__("principal").current())


def current():
    return _current.get()


def claim_followup(reason):
    """능력 교정이 한 턴의 추가 실행 한도를 지킨다."""
    binding = current()
    if binding is None:
        return True  # 독립 호출자는 자신의 한도를 소유한다.
    with _lock:
        if binding.followup_reason:
            return False
        binding.followup_reason = reason
        if binding.on_change:
            binding.on_change()
        return True


def enter(runner, enabled=True, component_repair=False, cancel_check=None, request=''):
    from thread_context import get_current_agent_id, get_current_task_id
    config = getattr(runner, "config", {}) or {}
    agent = get_current_agent_id() or config.get("id") or getattr(runner, "agent_id", None)
    task = get_current_task_id()
    b = Binding(runner, str(agent), str(task)) if enabled and agent and task else None
    if b:
        b.component_repair_allowed = bool(component_repair)
        b.cancel_check = cancel_check
        b.request = request
        provider = getattr(getattr(runner, "ai", None), "_provider", None)
        b.aliases = {b.agent, str(getattr(getattr(runner, "ai", None), "agent_id", "") or ""),
                     str(getattr(provider, "agent_id", "") or "")} - {""}
        with _lock:
            if b.task in _sessions:
                raise ValueError("이미 실행 중인 task_id입니다")
            _sessions[b.task] = b
    return _current.set(b)


def leave(token):
    b = current()
    if b:
        with b.chart_lock:
            b.chart_closed = True
        try:
            if b.situation:
                b.situation.close()
        finally:
            with _lock:
                if _sessions.get(b.task) is b:
                    del _sessions[b.task]
            _current.reset(token)
    else:
        _current.reset(token)


def resolve_session(agent, task=None):
    with _lock:
        hits = [b for b in _sessions.values() if agent in b.aliases and task == b.task]
    if len(hits) != 1:
        raise ValueError("활성 실행 신원이 없거나 모호합니다. agent_id/task_id를 확인하세요")
    return hits[0]


@contextmanager
def adopt_session(agent, task):
    """HTTP 재진입의 정확한 활성 실행만 연결하고, 호출 종료 시 이전 문맥을 복원한다.

    직접 표면·종료된 실행은 현재 턴 없이 실행한다. 요청에 실린 신원만으로 새 턴이나
    권한을 만들지 않으며, 복사된 ContextVar도 활성 등록과 호출 주체가 맞아야 채택한다.
    """
    import principal
    binding = None
    if agent and task:
        try:
            candidate = resolve_session(agent, task)
        except ValueError:
            pass
        else:
            if candidate.principal == principal.current():
                binding = candidate
    token = _current.set(binding)
    try:
        yield binding
    finally:
        _current.reset(token)
