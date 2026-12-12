"""회원 요청은 중앙 모델과 기어를 처음 읽은 시점부터 요청이 끝날 때까지 유지한다."""
import copy
import threading
from contextlib import contextmanager
from contextvars import ContextVar

_scope = ContextVar('member_model_settings', default=None)
_lock = threading.RLock()


def selected():
    forced = _scope.get()
    if forced is not None:
        return forced is not False
    from member_runtime import is_member
    return is_member()


@contextmanager
def scope(enabled=True):
    """관리 화면 조회·음성 분류처럼 회원 턴 바깥인 경우에도 요청 안에서 한 판본만 쓴다."""
    token = _scope.set({} if enabled else False)
    try:
        yield
    finally:
        _scope.reset(token)


def load():
    from member_runtime import current
    state = _scope.get()
    if state is None and selected():
        state = current()
    if state is None or state is False:
        return _central_snapshot()
    with _lock:
        if 'model_settings' not in state:
            state['model_settings'] = _central_snapshot()
        return copy.deepcopy(state['model_settings'])


def _central_snapshot():
    import model_resolver as M
    with scope(False):
        gear = copy.deepcopy(M._load_gear())
        # 주인 프로젝트의 핀·역할 프롬프트·키는 회원 턴에 담지 않는다.
        gear['overrides'] = {}
        models = {}
        for tier in M.TIERS:
            _, config = M._read_tier_file(tier, gear)
            models[tier] = {k: v for k, v in config.items()
                            if k in ('provider', 'model', 'enabled', 'input_modalities')}
        return {'gear': gear, 'models': models}
