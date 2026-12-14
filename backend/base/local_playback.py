"""주인 음성 대화의 현재 기기 재생기만 제어한다. 추적하지 않은 프로세스는 건드리지 않는다."""
import json
import threading
import time
from weakref import WeakKeyDictionary

import principal
from voice_message import CONTROL_REPLIES, playback_control

_players = WeakKeyDictionary()
_lock = threading.Lock()
_UNKNOWN = "기기에서 재생 상태를 확인하지 못했어요."


def track(process, lock, current, stopped):
    """패키지의 재생 잠금 안에서 동일한 재생인지 다시 확인하고 대기열까지 정리한다."""
    if not principal.current().is_owner:
        return
    with _lock:
        _players[process] = (lock, current, stopped)


def control(message, cancelled):
    command = playback_control(message)
    if not command or not principal.current().is_owner or cancelled():
        return
    action = command['action']
    if action == 'volume':
        return  # ffplay는 실행 중 음량 변경을 확인할 수 없다.
    with _lock:
        active = [(p, owner) for p, owner in _players.items() if p.poll() is None]
    if len(active) != 1:
        return
    proc, (lock, current, stopped) = active[0]
    with lock:
        if cancelled() or current() is not proc or proc.poll() is not None:
            return _UNKNOWN
        try:
            if action == 'stop':
                proc.kill()
                proc.wait(timeout=2)
                stopped()
            else:
                import psutil
                player = psutil.Process(proc.pid)
                if proc.poll() is not None:
                    return _UNKNOWN
                if action == 'resume':
                    if not getattr(proc, '_voice_paused', False):
                        return
                    player.resume()
                else:
                    player.suspend()
                paused = action == 'pause'
                proc._voice_paused = paused
                # 프로세스가 중지 신호를 처리한 뒤에만 성공을 돌려준다.
                for _ in range(20):
                    if (player.status() == psutil.STATUS_STOPPED) == paused and proc.poll() is None:
                        break
                    time.sleep(0.01)
                else:
                    return _UNKNOWN
        except Exception:
            return _UNKNOWN
        return CONTROL_REPLIES[action]


def phone_control(message, cancelled):
    command = playback_control(message)
    if not command or not principal.current().is_owner or cancelled():
        return
    try:
        from java import jclass
        player = jclass("com.indiebiz.phoneagent.PhoneActions")
        state = json.loads(str(player.streamStatus()))
    except Exception:
        return
    action = command['action']
    key = state.get('playback_id')
    if not key or state.get('error') or not (state.get('playing') or state.get('paused')) or cancelled():
        return
    try:
        if action == 'stop':
            ok = json.loads(str(player.stopStreamIf(key))).get('stopped') is True
        elif action == 'volume':
            if not state.get('playing'):
                return
            result = json.loads(str(player.setStreamVolumeIf(key, command['volume'])))
            ok = result.get('playing') is True and result.get('requested_volume') == command['volume']
        else:
            if action == 'resume' and not state.get('paused'):
                return
            result = json.loads(str(player.pauseStreamIf(key, action == 'pause')))
            ok = (result.get('playback_id') == key and result.get('paused') is (action == 'pause')
                  and result.get('playing') is (action == 'resume'))
    except Exception:
        return _UNKNOWN
    return CONTROL_REPLIES[action] if ok else _UNKNOWN
