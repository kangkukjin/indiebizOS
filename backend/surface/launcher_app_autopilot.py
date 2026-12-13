"""선택된 화면 판본을 명시적으로 조립한다. 동적 이름은 외부 import 호환용이다."""
from surface_assets import read_asset


def load_chat_js():
    voice = read_asset('shared/chat-voice.js').split('/* --- ESM export', 1)[0]
    try:
        media = read_asset('shared/chat-media.js')
    except KeyError:
        # 이전 불변 화면으로 복구한 경우 옛 대화창은 음성만 공유한다.
        return voice
    return media + '\n' + voice


def load_autopilot_js():
    return load_chat_js() + read_asset('remote/launcher_autopilot_js.js') + read_asset('remote/launcher_sessions_js.js')


def __getattr__(name):
    if name == 'LAUNCHER_AUTOPILOT_JS':
        return load_autopilot_js()
    raise AttributeError(name)
