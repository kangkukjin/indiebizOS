"""대화창 회원의 재생기 (2026-12-10).

대화창(/m/talk) 회원에게는 명령을 받는 기기 프로그램이 없다 — 재생기는 대화창 페이지 자신이다.
회원 턴이 보낸 재생·정지 봉투(op: media)를 여기 맡기면, 같은 기기·턴의 대기 요청을 깨운다. 대화창이 한 번만 가져가
페이지 안에서 틀고 결과를 돌려준다. 턴은 그 결과를 기다린다(틀었다고 지어 말하지 않는다).

유튜브 음원은 허브 중계(/yt/relay)로만 들을 수 있다(유튜브 주소가 허브 IP 에 잠긴다). 중계는 주인 세션 뒤에
있으므로, 회원에게는 곡 하나·기기 하나에 묶인 일회성이 아닌 시한부 열쇠를 준다(grant → /m/talk/play/<열쇠>).
상태는 RAM 에만 둔다 — 허브가 다시 뜨면 맡긴 명령과 열쇠는 사라진다(재생 중이던 곡은 다시 틀면 된다).
"""
import asyncio
import secrets
import threading
import time
import uuid
from contextlib import contextmanager

WAIT_SECONDS = 30          # 대화창이 명령을 가져가 재생을 시작하기까지 기다리는 한도
TAKE_SECONDS = 8           # 이 안에 아무도 가져가지 않으면 대화창이 닫혀 있는 것이다
GRANT_SECONDS = 6 * 3600   # 재생 열쇠의 수명(한 곡이 길어도 다 듣는다)
MAX_GRANTS = 512

_cond = threading.Condition()
_jobs = {}     # device_id -> {"id", "command", "taken", "result", "at"}
_grants = {}   # token -> {"device", "video_id", "until"}


_listeners = {}  # (기기, 턴) → 기다리는 HTTP 요청. 명령 자체는 take에서 한 번만 꺼낸다.


@contextmanager
def listen(device, turn):
    key = (device, turn)
    event = asyncio.Event()
    listener = (asyncio.get_running_loop(), event)
    with _cond:
        _listeners.setdefault(key, set()).add(listener)
    try:
        yield event
    finally:
        with _cond:
            _listeners[key].discard(listener)
            if not _listeners[key]:
                del _listeners[key]


def notify(device, turn):
    with _cond:
        for loop, event in _listeners.get((device, turn), ()):
            if not loop.is_closed():
                loop.call_soon_threadsafe(event.set)


def request(device_id: str, command: dict, wait: float = WAIT_SECONDS) -> dict:
    """재생 명령 하나를 그 기기의 대화창에 맡기고 결과를 기다린다. 앞서 맡긴 명령은 새 것으로 바뀐다."""
    job = {"id": uuid.uuid4().hex, "command": dict(command), "taken": None, "result": None, "at": time.monotonic()}
    import member_runtime
    state = member_runtime.current() or {}
    job["turn"] = getattr(state.get("on_event"), "turn_id", "")
    with _cond:
        if state.get("cancel") and state["cancel"].is_set():
            return {"success": False, "error_type": "cancelled", "error": "중단된 재생 요청"}
        _jobs[device_id] = job
        notify(device_id, job["turn"])
        _cond.notify_all()
        _cond.wait_for(lambda: job["taken"] is not None or _jobs.get(device_id) is not job, TAKE_SECONDS)
        if job.get("cancelled"):
            return {"success": False, "error_type": "cancelled", "error": "중단된 재생 요청"}
        if job["taken"] is None:
            if _jobs.get(device_id) is job:
                del _jobs[device_id]
            return {"success": False, "error_type": "no_body",
                    "error": "대화창이 재생 명령을 가져가지 않았습니다 — 회원의 대화창이 열려 있어야 그 기기에서 소리가 납니다"}
        _cond.wait_for(lambda: job["result"] is not None or _jobs.get(device_id) is not job, max(0.0, wait - TAKE_SECONDS))
        if _jobs.get(device_id) is job:
            del _jobs[device_id]
        if job.get("cancelled"):
            return {"success": False, "error_type": "cancelled", "error": "중단된 재생 요청"}
        if job["result"] is None:
            return {"success": False, "error_type": "result_unknown",
                    "error": "대화창이 재생 결과를 아직 알리지 않았습니다. 같은 명령을 되풀이하지 말고 회원에게 소리가 나는지 물어보세요."}
        result = job["result"]
        if result["success"] and job["turn"]:
            # 실행 중인 한 도구에 대한 브라우저의 실제 회신만 사용한다.
            state.setdefault("media_reports", []).append(
                (command.get("action"), result["playing"], str(command.get("name") or "")[:120]))
        return result


def cancel(device_id, turn):
    with _cond:
        job = _jobs.get(device_id)
        if job and turn and job["turn"] == turn:
            job["cancelled"] = True
            del _jobs[device_id]
            _cond.notify_all()


def take(device_id: str, turn_id=None):
    """대화창이 가져갈 명령 — 없으면 None. 한 명령은 한 번만 나간다."""
    with _cond:
        job = _jobs.get(device_id)
        if not job or job["taken"] is not None or (turn_id is not None and job["turn"] and job["turn"] != turn_id):
            return None
        job["taken"] = time.monotonic()
        _cond.notify_all()
        return {**job["command"], "id": job["id"], "turn_id": job["turn"]}


def report(device_id: str, job_id: str, result: dict) -> bool:
    """대화창이 재생 결과를 돌려준다. 이미 바뀐 명령의 결과는 버린다."""
    with _cond:
        job = _jobs.get(device_id)
        if not job or job["id"] != job_id or job["result"] is not None:
            return False
        ok = result.get("success") is True and isinstance(result.get("playing"), bool)
        job["result"] = {"success": ok, **({"playing": bool(result.get("playing"))} if ok else
                                           {"error": str(result.get("error") or "재생하지 못했습니다")[:300]})}
        _cond.notify_all()
        return True


def grant(device_id: str, video_id: str) -> str:
    """이 기기가 이 곡 하나를 허브 중계로 들을 열쇠."""
    now = time.time()
    with _cond:
        for token, row in list(_grants.items()):
            if row["until"] < now:
                del _grants[token]
        if len(_grants) >= MAX_GRANTS:
            del _grants[min(_grants, key=lambda t: _grants[t]["until"])]
        token = secrets.token_urlsafe(24)
        _grants[token] = {"device": device_id, "video_id": video_id, "until": now + GRANT_SECONDS}
        return token


def granted(token: str):
    """열쇠 → video_id. 모르는 열쇠·지난 열쇠는 None."""
    with _cond:
        row = _grants.get(token)
        if not row or row["until"] < time.time():
            return None
        return row["video_id"]
