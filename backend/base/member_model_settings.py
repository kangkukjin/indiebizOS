"""회원 공통 모델과 기어는 첫 사용 때만 중앙 설정을 복사하고 요청마다 한 판본을 쓴다."""
import copy
import json
import os
import tempfile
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


@contextmanager
def edit():
    """주인 관리 API만 읽기부터 저장까지 한 잠금 안에서 처리한다."""
    from principal import is_owner
    if not is_owner():
        raise PermissionError('주인만 회원 모델 설정을 변경할 수 있습니다')
    with _lock, scope():
        _scope.get()['editing'] = True
        yield


def save(value):
    state = _scope.get()
    if not state or not state.get('editing'):
        raise PermissionError('회원 모델 설정은 관리창에서만 변경할 수 있습니다')
    _write(value)
    state['model_settings'] = value


def save_gear(gear):
    value = load()
    value['gear'] = gear
    save(value)


def load():
    from member_runtime import current
    state = _scope.get()
    if state is None and selected():
        state = current()
    with _lock:
        if state is None or state is False:
            return _load()
        if 'model_settings' not in state:
            state['model_settings'] = _load()
        return copy.deepcopy(state['model_settings'])


def path():
    import model_resolver as M
    return M._data_path() / 'member_models.json'


def _write(value):
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=target.parent, prefix='member_models.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
        os.replace(temp, target)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _load():
    import model_resolver as M
    target = path()
    if not target.exists():
        value = _central_snapshot()
        _write(value)
        return value
    value = json.loads(target.read_text(encoding='utf-8'))
    if (not isinstance(value, dict) or not isinstance(value.get('gear'), dict)
            or not isinstance(value.get('models'), dict)
            or any(not isinstance(value['models'].get(t), dict) for t in M.TIERS)):
        raise ValueError('회원 모델 설정을 읽지 못했습니다')
    return value


def _central_snapshot():
    import model_resolver as M
    with scope(False):
        gear = copy.deepcopy(M._load_gear())
        # 주인 프로젝트의 핀·역할 프롬프트·키는 회원 턴에 담지 않는다.
        gear['overrides'] = {}
        models = {}
        for tier in M.TIERS:
            _, config = M._read_tier_file(tier, gear, strict=True)
            models[tier] = {k: v for k, v in config.items()
                            if k in ('provider', 'model', 'enabled', 'input_modalities', 'providerModels')}
        return {'gear': gear, 'models': models}
