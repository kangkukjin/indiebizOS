"""회원 재생: 곡 찾기와 중계 열쇠는 허브에서, 재생·정지는 회원의 대화창에서 (2026-12-10).

유튜브 음원 주소는 받아 온 허브의 IP 에 잠기므로 회원 기기는 허브 중계(/yt/relay)로만 듣는다. 회원에게는
그 곡 하나를 들을 시한부 열쇠(member_player.grant)를 담은 대화창 주소(/m/talk/play/<열쇠>)를 보낸다.
지금은 대화창 회원만 — 다른 회원 기기의 재생기는 상대 주소의 중계를 받지 못한다.
"""
import re

from common.pkg_utils import load_singleton

_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_URL = re.compile(r"(?:youtube\.com/.*[?&]v=|youtu\.be/|youtube\.com/(?:embed|shorts|live)/)([A-Za-z0-9_-]{11})")


def _pick(params):
    """(video_id, 제목) 또는 (None, 오류문)."""
    raw = str(params.get("video_id") or "").strip()
    if raw:
        return (raw, "") if _ID.fullmatch(raw) else (None, "video_id 형식이 아닙니다")
    query = str(params.get("query") or params.get("url") or "").strip()
    if not query:
        return None, "query(검색어 또는 유튜브 주소)나 video_id가 필요합니다"
    found = _URL.search(query)
    if found:
        return found.group(1), ""
    youtube = load_singleton(__file__, "tool_youtube", module_key="tool_youtube_singleton")
    result = youtube.search_youtube(query, 1)
    if not result.get("success"):
        return None, "유튜브 검색에 실패했습니다"
    rows = result.get("results") or []
    if not rows:
        return None, f"검색 결과가 없습니다: {query}"
    return rows[0]["video_id"], str(rows[0].get("title") or "")


def control(params, command, exchange, workspace):
    action = params.get("op") or "play"
    if action == "stop":
        return exchange({"op": "media", "action": "stop"})
    if action != "play":
        return {"success": False, "error": "지원하지 않는 재생 동작"}
    import member_bridge
    import member_player
    import principal
    device = principal.current().device_id
    if not member_bridge.home_served(device):
        return {"success": False, "error_type": "capability", "error": "유튜브 재생은 아직 회원 대화창에서만 됩니다"}
    video_id, note = _pick(params)
    if not video_id:
        return {"success": False, "error_type": "input", "error": note}
    token = member_player.grant(device, video_id)
    result = exchange({"op": "media", "action": "play", "url": f"/m/talk/play/{token}", "name": note or video_id})
    if isinstance(result, dict) and result.get("success") is True:
        return {**result, "video_id": video_id, "title": note}
    return result
