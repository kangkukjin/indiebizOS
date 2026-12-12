"""회원 대화창(/m/talk)의 턴 접수와 상태 조회.

음성 화면은 요청을 맡긴 뒤 상태를 물어 결과를 읽는다(주인 대화의 /messages·/voice-state 와 같은 모양).
회원 턴 자체는 MemberSessionManager 가 돌린다 — 권한·한도·작업 기록은 기존 회원 경로 그대로다.
회원별 접수 원장과 원래 답을 연결하고, 실행 중인 기기와의 통신만 메모리에 둔다.
턴의 기록은 회원 턴이 남기는 에피소드와 허브 로그('[회원턴]'·'[회원대화]')에 있다.
"""
import contextvars
import threading
import time
import uuid
import base64
import hashlib

import member_home
import member_receipts as receipts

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


def submit(rec, member_id, level, conversation, request_id, digest, after, prepare):
    with LOCK:
        _sweep()
        if any(r["device"] == rec["device_id"] and r["state"] == "cancelled"
               and r["finished"] is None for r in TURNS.values()):
            raise Refused("이전 작업을 중단하고 있습니다.")
        try:
            with receipts.journal(member_id) as db:
                result, payload = receipts.admit(db, rec["device_id"], conversation, request_id,
                                                 digest, after, prepare)
                if payload and len(TURNS) >= MAX_TURNS:
                    raise Refused("지금은 요청이 많습니다. 잠시 뒤에 다시 시도해 주세요.")
        except ValueError as exc:
            raise Refused(str(exc)) from exc
        if payload:
            _launch(rec, member_id, level, conversation, result["turn_id"], request_id, payload)
        return result


def _launch(rec, member_id, level, chat, turn, request_id, payload):
    row = {"id": turn, "device": rec["device_id"], "member": str(member_id), "request": request_id,
           "conversation": chat, "state": "running", "progress": "", "response": "", "error": "",
           "message": payload["message"], "started": time.monotonic(), "finished": None}
    TURNS[turn] = row
    context = contextvars.copy_context()
    try:
        threading.Thread(target=context.run, args=(_run, row, rec, member_id, level, payload), daemon=True).start()
    except RuntimeError:
        row.update(state="failed", response="실행을 시작하지 못했습니다.", finished=time.monotonic())
        receipts.finish(row, {}, False)


def _run(row, rec, member_id, level, payload):
    from member_session import MemberSessionManager

    def event(value):
        if value.get("type") in ("task_started", "image_read"):
            with receipts.journal(member_id) as db:
                if value["type"] == "task_started":
                    db.execute("UPDATE talk_receipts SET task=? WHERE turn=?", (value["task_id"], row["id"]))
                else:
                    db.execute("UPDATE talk_receipts SET image_read=1 WHERE turn=?", (row["id"],))
        if value.get("type") == "request_location":
            return _request_location(row, value["deadline"])
        if value.get("type") == "tool_start" and row["state"] == "running":
            row["progress"] = str(value.get("name") or "")[:80]
    event.track_receipt = True
    try:
        message, voice_memory = payload["message"], payload.get("memory")
        images = []
        for file in payload["files"]:
            data = member_home.file_path(member_id, file["path"]).read_bytes()
            if hashlib.sha256(data).hexdigest() != file["sha256"]:
                raise ValueError("첨부 판본이 바뀌었습니다.")
            if file.get("media_type"):
                images.append({"base64": base64.b64encode(data).decode(), "media_type": file["media_type"]})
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
        if row["state"] == "completed" and result.get("memory_saved") is False:
            row.update(state="failed", response="답변을 저장하지 못했습니다. 실행 결과를 확인해 주세요.")
        elif row["state"] == "failed":
            row["response"] = (row["error"] if not result.get("response") and result.get("error_type") is None
                               and len(row["error"]) < 120 and "API Error" not in row["error"]
                               else "요청 처리에 실패했습니다. 잠시 후 다시 시도해 주세요.")
        if row["state"] == "cancelled":
            row["response"] = "작업을 중단했습니다."
        if result.get("input_required") and row["state"] == "completed":
            row["state"] = "waiting_input"
        row.pop("location", None)
        LOCATION_READY.notify_all()
        row["finished"] = time.monotonic()
        print(f"[회원대화] {rec.get('alias') or rec['device_id']}({rec['device_id']}) 턴 끝 turn={row['id']} "
              f"상태={row['state']} {row['finished'] - row['started']:.1f}초 task={result.get('task_id') or '-'}"
              + (f" 오류={row['error']}" if row["error"] else ""))

        import limb_keys
        verified = limb_keys.validate(rec.get("key"))
        allowed = (verified and verified.get("member_id") == member_id and verified.get("approved")
                   and verified["device_id"] == row["device"] and verified.get("web"))
        next_item = receipts.finish(row, result, allowed)
        if next_item:
            _launch(verified, member_id, level, row["conversation"], *next_item)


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


def state(rec, turn_id="", conversation="", restore=False):
    with LOCK:
        _sweep()
        found = (receipts.status(rec, turn_id, conversation, restore) if rec.get("member_id") else None)
        if not found:
            return {"turn_id": "", "state": "idle", "detail": "", "response": "",
                    "lookup": "unavailable" if turn_id else "empty", "continuity": 1}
        row = TURNS.get(found['turn_id'])
        found["lookup"] = "found"
        if row and row["state"] == "running":
            found["detail"] = row["progress"]
            job = row.get("location")
            if turn_id and job and job["result"] is None:
                found["location_request"] = job["id"]
            return found
        if row and row["response"]:
            found.update(state=row['state'], response=row['response'])
        full = found["response"]
        found["detail"] = full if len(full) <= 850 else full[:480] + " …(중간 생략)… " + full[-330:]
        return found


def cancel(rec, turn_id):
    with LOCK:
        row = TURNS.get(turn_id)
        if not row or row["device"] != rec["device_id"] or row["state"] != "running":
            return {"cancelled": False}
        row["state"] = "cancelled"
        with receipts.journal(row["member"]) as db:
            db.execute("UPDATE talk_receipts SET state='cancelled' WHERE turn=?", (turn_id,))
        LOCATION_READY.notify_all()
    from member_session import MemberSessionManager
    manager = MemberSessionManager._instance
    if manager:
        manager.close(row["member"], rec["device_id"])
    return {"cancelled": True}
