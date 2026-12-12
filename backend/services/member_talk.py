"""회원 대화창(/m/talk)의 턴 접수와 상태 조회.

음성 화면은 요청을 맡긴 뒤 상태를 물어 결과를 읽는다(주인 대화의 /messages·/voice-state 와 같은 모양).
회원 턴 자체는 MemberSessionManager 가 돌린다 — 권한·한도·작업 기록은 기존 회원 경로 그대로다.
화면이 읽어 갈 요청·답은 RAM 에 둔다(허브가 다시 뜨면 진행 중이던 요청의 결과는 화면이 알 수 없다).
턴의 기록은 회원 턴이 남기는 에피소드와 허브 로그('[회원턴]'·'[회원대화]')에 있다.
"""
import contextvars
import threading
import time
import uuid

LOCK = threading.RLock()
LOCATION_READY = threading.Condition(LOCK)
TURNS = {}
KEEP_SECONDS = 1800
MAX_TURNS = 256


class Refused(Exception):
    """접수하지 못한 까닭을 회원에게 그대로 돌려준다."""


def _sweep():
    now = time.monotonic()
    for turn_id, row in list(TURNS.items()):
        if row["finished"] is not None and now - row["finished"] > KEEP_SECONDS:
            del TURNS[turn_id]


def submit(rec, member_id, level, conversation, message, request_id, images=None, voice_memory=False):
    """한 요청을 맡긴다. 같은 request_id 의 재전송은 같은 턴으로 돌아간다."""
    device = rec["device_id"]
    with LOCK:
        _sweep()
        for row in TURNS.values():
            if row["device"] == device and row["request"] == request_id:
                return {"turn_id": row["id"], "state": row["state"]}
        if any(row["device"] == device and row["state"] == "running" for row in TURNS.values()):
            raise Refused("앞 요청이 아직 진행 중입니다.")
        if len(TURNS) >= MAX_TURNS:
            raise Refused("지금은 요청이 많습니다. 잠시 뒤에 다시 시도해 주세요.")
        row = {"id": uuid.uuid4().hex, "device": device, "member": str(member_id), "request": request_id,
               "conversation": conversation, "state": "running", "progress": "", "response": "", "error": "",
               "started": time.monotonic(), "finished": None}
        TURNS[row["id"]] = row
    context = contextvars.copy_context()   # 회원 주체가 턴 스레드까지 이어진다
    threading.Thread(target=lambda: context.run(_run, row, rec, member_id, level, message, images, voice_memory), daemon=True).start()
    return {"turn_id": row["id"], "state": "running"}


def _run(row, rec, member_id, level, message, images=None, voice_memory=False):
    from member_session import MemberSessionManager

    def event(value):
        if value.get("type") == "request_location":
            return _request_location(row, value["deadline"])
        if value.get("type") == "tool_start" and row["state"] == "running":
            row["progress"] = str(value.get("name") or "")[:80]
    try:
        result = MemberSessionManager.instance().turn(
            member_id, rec["device_id"], level, rec.get("alias", ""), message,
            local_task_id=row["conversation"], on_event=event, **({"voice_memory": voice_memory} if voice_memory else {}), **({"images": images} if images else {}))
    except Exception as exc:
        import traceback
        print(f"[회원대화] 턴 실행 예외 turn={row['id']} {type(exc).__name__}: {exc}\n{traceback.format_exc()}")
        # 예외 문자열은 경로·요청 원문을 담을 수 있으므로 회원에게 보내지 않는다(허브 로그에는 남는다).
        result = {"success": False, "error": "요청을 처리하지 못했습니다."}
    with LOCK:
        if row["state"] == "running":
            row["state"] = ("completed" if result.get("success")
                            else "cancelled" if result.get("error_type") == "cancelled" else "failed")
        row["response"] = str(result.get("response") or "")
        row["error"] = str(result.get("error") or "")
        row.pop("location", None)
        LOCATION_READY.notify_all()
        row["finished"] = time.monotonic()
        print(f"[회원대화] {rec.get('alias') or rec['device_id']}({rec['device_id']}) 턴 끝 turn={row['id']} "
              f"상태={row['state']} {row['finished'] - row['started']:.1f}초 task={result.get('task_id') or '-'}"
              + (f" 오류={row['error']}" if row["error"] else ""))


def _request_location(row, deadline):
    """같은 턴에서는 한 번 측정한다. 다음 턴은 새 권한 상태와 현재 좌표를 받는다."""
    with LOCATION_READY:
        if row["state"] != "running":
            return {"success": False, "error": "위치 요청이 종료됐습니다."}
        job = row.setdefault("location", {"id": uuid.uuid4().hex, "result": None})
        LOCATION_READY.wait_for(lambda: job["result"] is not None or row["state"] != "running",
                                timeout=max(0, min(60, deadline - time.monotonic())))
        if job["result"] is None:
            job["result"] = {"success": False, "error": "회원 기기의 현재 위치를 확인하지 못했습니다. 기준 장소를 물어보세요."}
        return job["result"]


def report_location(device, turn_id, request_id, result):
    with LOCATION_READY:
        row = TURNS.get(turn_id)
        if not row or row["device"] != device or row["state"] != "running":
            return False
        job = row.get("location")
        if not job or job["id"] != request_id or job["result"] is not None:
            return False
        job["result"] = result
        LOCATION_READY.notify_all()
        return True


def state(rec, turn_id="", conversation=""):
    """지정한 턴, 없으면 이 기기(의 그 대화)에서 가장 최근 턴."""
    with LOCK:
        _sweep()
        mine = [row for row in TURNS.values() if row["device"] == rec["device_id"]]
        if turn_id:
            row = next((r for r in mine if r["id"] == turn_id), None)
        else:
            if conversation:
                mine = [r for r in mine if r["conversation"] == conversation]
            row = max(mine, key=lambda r: r["started"], default=None)
        if row is None:
            return {"turn_id": "", "state": "idle", "detail": "", "response": ""}
        if row["state"] == "running":
            status = {"turn_id": row["id"], "state": "running", "detail": row["progress"], "response": ""}
            job = row.get("location")
            if turn_id and job and job["result"] is None:
                status["location_request"] = job["id"]
            return status
        full = row["response"] or row["error"]
        # 화면에는 전문을, 음성에는 앞의 주장과 끝의 단서가 함께 가도록 줄인 것을 준다.
        spoken = full if len(full) <= 850 else full[:480] + " …(중간 생략)… " + full[-330:]
        return {"turn_id": row["id"], "state": row["state"], "detail": spoken, "response": full}


def cancel(rec, turn_id):
    with LOCK:
        row = TURNS.get(turn_id)
        if not row or row["device"] != rec["device_id"] or row["state"] != "running":
            return {"cancelled": False}
        row["state"] = "cancelled"
        LOCATION_READY.notify_all()
    from member_session import MemberSessionManager
    manager = MemberSessionManager._instance
    if manager:
        manager.close(row["member"], rec["device_id"])
    return {"cancelled": True}
