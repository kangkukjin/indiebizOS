"""대화창 회원의 재생기 (2026-12-10): 턴이 보낸 재생 명령을 대화창이 가져가 틀고 결과를 돌려준다."""
import importlib.util
import threading
import time
from pathlib import Path

import boot_paths  # noqa: F401
import pytest
import principal as P
import member_bridge
import member_player as MP
import member_runtime as MR

TALK = {"device_id": "talk-dev", "approved": True, "env": {"client": "talk"}, "member_pc": {"enabled": True}}


@pytest.fixture(autouse=True)
def clean():
    MP._jobs.clear()
    MP._grants.clear()
    yield
    MP._jobs.clear()
    MP._grants.clear()


def _page(device, answer, delay=0.05):
    """대화창 흉내 — 상태를 묻다가 명령을 가져가 결과를 알린다."""
    seen = []

    def run():
        end = time.time() + 3
        while time.time() < end:
            media = MP.take(device)
            if media:
                seen.append(media)
                MP.report(device, media["id"], answer(media))
                return
            time.sleep(delay)
    threading.Thread(target=run, daemon=True).start()
    return seen


def test_turn_waits_for_the_page_result():
    seen = _page("dev", lambda media: {"success": True, "playing": True})
    result = MP.request("dev", {"op": "media", "action": "play", "url": "/m/talk/play/x", "name": "곡"})
    assert result == {"success": True, "playing": True}
    assert seen[0]["action"] == "play" and seen[0]["url"] == "/m/talk/play/x"
    assert MP.take("dev") is None                    # 한 명령은 한 번만 나간다


def test_page_failure_is_reported_not_invented():
    _page("dev", lambda media: {"success": False, "error": "재생 실패: 스트림 응답 시간 초과"})
    result = MP.request("dev", {"op": "media", "action": "play", "url": "https://radio/x"})
    assert result["success"] is False and "시간 초과" in result["error"]


def test_closed_page_is_no_body(monkeypatch):
    monkeypatch.setattr(MP, "TAKE_SECONDS", 0.2)
    result = MP.request("dev", {"op": "media", "action": "stop"})
    assert result["success"] is False and result["error_type"] == "no_body"
    assert "dev" not in MP._jobs


def test_grant_opens_only_that_song():
    token = MP.grant("dev", "abcdefghijk")
    assert MP.granted(token) == "abcdefghijk"
    assert MP.granted("guess") is None
    MP._grants[token]["until"] = time.time() - 1
    assert MP.granted(token) is None


def test_talk_members_media_goes_to_the_page(tmp_path, monkeypatch):
    import limb_keys
    monkeypatch.setattr(limb_keys, "get_by_device", lambda device: dict(TALK) if device == "talk-dev" else None)
    monkeypatch.setattr(member_bridge, "connected", lambda device: False)
    sent = []
    monkeypatch.setattr(MP, "request", lambda device, command: sent.append((device, command)) or {"success": True})
    with P.narrow(P.member("mem-1", 4, "talk-dev"), "t"), MR.turn_scope(tmp_path / "turn", "talk-dev", "task", threading.Event(), {}) as state:
        state["audit_base"] = tmp_path
        result = member_bridge.request({"op": "media", "action": "play", "url": "https://radio/x"})
        # 재생기가 재생 상태를 말하지 않은 회신은 확인이 아니다 — 효과 보고는 '알 수 없음'으로 붙는다.
        assert result.pop("observation")["status"] == "unknown" and result == {"success": True}
        assert member_bridge.request({"op": "shell", "command": "id"})["error_type"] == "no_body"
    assert sent == [("talk-dev", {"op": "media", "action": "play", "url": "https://radio/x"})]


def _youtube_member():
    path = Path(__file__).resolve().parent.parent / "data/packages/installed/tools/youtube/youtube_member.py"
    spec = importlib.util.spec_from_file_location("_test_youtube_member", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_youtube_play_sends_a_relay_key_to_the_talk_page(monkeypatch):
    module = _youtube_member()
    import limb_keys
    monkeypatch.setattr(limb_keys, "get_by_device", lambda device: dict(TALK) if device == "talk-dev" else None)
    sent = []
    exchange = lambda command: sent.append(command) or {"success": True, "playing": True}
    with P.narrow(P.member("mem-1", 4, "talk-dev"), "t"):
        result = module.control({"op": "play", "query": "https://youtu.be/V2Mzp7ewg9M"}, {}, exchange, None)
        assert module.control({"op": "stop"}, {}, exchange, None)["success"] is True
        assert module.control({"op": "play"}, {}, exchange, None)["error_type"] == "input"
    assert result["success"] is True and result["video_id"] == "V2Mzp7ewg9M"
    token = sent[0]["url"].rsplit("/", 1)[1]
    assert sent[0]["url"].startswith("/m/talk/play/") and MP.granted(token) == "V2Mzp7ewg9M"
    assert sent[1] == {"op": "media", "action": "stop"}


def test_youtube_play_is_only_for_talk_members(monkeypatch):
    module = _youtube_member()
    import limb_keys
    monkeypatch.setattr(limb_keys, "get_by_device", lambda device: {**TALK, "env": {"client": "web"}})
    with P.narrow(P.member("mem-1", 4, "web-dev"), "t"):
        result = module.control({"op": "play", "video_id": "V2Mzp7ewg9M"}, {}, lambda c: {"success": True}, None)
    assert result["success"] is False and result["error_type"] == "capability"
    assert not MP._grants


@pytest.mark.parametrize("taken", [False, True])
def test_cancel_wakes_only_matching_playback(tmp_path, taken):
    from types import SimpleNamespace
    result = {}

    def run():
        with MR.turn_scope(tmp_path, 'dev', 'task', threading.Event(), {}) as state:
            state['on_event'] = SimpleNamespace(turn_id='old')
            result.update(MP.request('dev', {'action': 'play'}))

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    with MP._cond:
        assert MP._cond.wait_for(lambda: 'dev' in MP._jobs, 2)
    MP.cancel('dev', 'other')
    assert MP.take('dev', 'other') is None
    if taken:
        media = MP.take('dev', 'old')
        assert media['turn_id'] == 'old'
    MP.cancel('dev', 'old')
    worker.join(1)
    assert result['error_type'] == 'cancelled' and not worker.is_alive()
    assert MP.take('dev') is None
    if taken:
        assert not MP.report('dev', media['id'], {'success': True})
