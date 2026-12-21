"""회원 대화창(/m/talk)의 턴 접수와 상태 조회.

음성·글 화면은 서명한 상태 요청을 열어 두고 재생·위치·진행·종료 변화를 받는다.
회원 턴 자체는 MemberSessionManager 가 돌린다 — 권한·한도·작업 기록은 기존 회원 경로 그대로다.
회원별 접수 원장과 원래 답을 연결하고, 실행 중인 기기와의 통신만 메모리에 둔다.
턴의 기록은 회원 턴이 남기는 에피소드와 허브 로그('[회원턴]'·'[회원대화]')에 있다.
실행 사건(도구 호출·결과·상황 기록)은 같은 회원 저장소의 턴 원장에 같은 턴 번호로 남는다(member_session._open_turn).
"""
import contextvars
import threading
import time
import uuid
import base64
import hashlib

import member_home
import member_player
import member_receipts as receipts

LOCK = threading.RLock()
TURN_CHANGED = threading.Condition(LOCK)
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


def submit(rec, member_id, level, conversation, request_id, digest, after, prepare, replace=""):
    with LOCK:
        _sweep()
        try:
            with receipts.journal(member_id) as db:
                result, payload = receipts.admit(db, rec["device_id"], conversation, request_id,
                                                 digest, after, prepare, replace)
                if payload and len(TURNS) >= MAX_TURNS:
                    raise Refused("지금은 요청이 많습니다. 잠시 뒤에 다시 시도해 주세요.")
        except ValueError as exc:
            raise Refused(str(exc)) from exc
        if payload:
            previous = TURNS.get(replace)
            if previous and previous["state"] == "running":
                _stop(previous)
                result["replaced_turn_id"] = replace
            _launch(rec, member_id, level, conversation, result["turn_id"], request_id, payload)
        return result


def _launch(rec, member_id, level, chat, turn, request_id, payload):
    row = {"id": turn, "device": rec["device_id"], "member": str(member_id), "request": request_id,
           "conversation": chat, "state": "running", "progress": "", "response": "", "error": "",
           "folder_id": payload.get("folder_id", ""),
           "message": payload["message"], "started": time.monotonic(), "finished": None}
    # 접수 번호는 바로 돌려주고, 실행만 앞 작업이 회원 세션을 놓을 때까지 기다린다.
    previous = next((r for r in reversed(TURNS.values()) if r["device"] == row["device"]
                     and r["finished"] is None), None)
    if previous:
        row["progress"] = "이전 작업을 중단하고 있습니다."
    TURNS[turn] = row
    context = contextvars.copy_context()
    try:
        args = (_run, row, rec, member_id, level, payload, previous)
        threading.Thread(target=context.run, args=args, daemon=True).start()
    except RuntimeError:
        row.update(state="failed", response="실행을 시작하지 못했습니다.", finished=time.monotonic())
        receipts.finish(row, {}, False)


def _registered(rec, member_id):
    import limb_keys
    verified = limb_keys.validate(rec.get("key"))
    if (verified and verified.get("member_id") == member_id and verified.get("approved")
            and verified["device_id"] == rec["device_id"] and verified.get("web")):
        return verified


def _run(row, rec, member_id, level, payload, previous):
    from member_session import MemberSessionManager

    draft = ""

    def event(value):
        nonlocal draft
        if value.get("type") == "pc_folder":
            return _request_folder(row, value["command"], value["deadline"])
        if value.get("type") == "text":
            draft = (draft + str(value.get("content") or ""))[-64000:]
            return
        if value.get("type") == "task_started" and row["state"] == "cancelled":
            # 접수와 실제 세션 생성 사이에 취소된 경우에도 첫 도구 호출 전에 멈춘다.
            MemberSessionManager.instance().close(member_id, row["device"])
        if value.get("type") in ("task_started", "image_read"):
            with receipts.journal(member_id) as db:
                if value["type"] == "task_started":
                    db.execute("UPDATE talk_receipts SET task=? WHERE turn=?", (value["task_id"], row["id"]))
                else:
                    db.execute("UPDATE talk_receipts SET image_read=1 WHERE turn=?", (row["id"],))
        if value.get("type") == "request_location":
            return _request_location(row, value["deadline"])
        if value.get("type") in ("tool_start", "tool_call") and row["state"] == "running":
            # 도구 앞의 공개 발화만 한 번 기록한다. 도구 입력·결과·사고 과정은 내보내지 않는다.
            if draft.strip():
                import conversation_sessions as sessions
                sessions.record_event({"type": "interim_text", "content": draft.strip()})
            draft = ""
            row["progress"] = str(value.get("name") or "")[:80]
            member_player.notify(row["device"], row["id"])
    event.pc_folder = bool(row["folder_id"])
    event.track_receipt = True
    event.turn_id = row["id"]
    with TURN_CHANGED:
        if previous:
            TURN_CHANGED.wait_for(lambda: previous["finished"] is not None)
            row["progress"] = ""
        if row["state"] == "cancelled":
            row["finished"] = time.monotonic()
            TURN_CHANGED.notify_all()
            return
    try:
        if previous and not _registered(rec, member_id):
            raise Refused("회원 등록이 바뀌었습니다.")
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
            local_task_id=row["conversation"], on_event=event,
            **({"program_answer": payload["program_answer"]} if payload.get("program_answer") else {}), **({"voice_memory": voice_memory} if voice_memory else {}), **({"images": images} if images else {}))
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
        row["finished"] = time.monotonic()
        TURN_CHANGED.notify_all()
        member_player.notify(row["device"], row["id"])
        print(f"[회원대화] {rec.get('alias') or rec['device_id']}({rec['device_id']}) 턴 끝 turn={row['id']} "
              f"상태={row['state']} {row['finished'] - row['started']:.1f}초 task={result.get('task_id') or '-'}"
              + (f" 오류={row['error']}" if row["error"] else ""))

        verified = _registered(rec, member_id)
        next_item = receipts.finish(row, result, bool(verified))
        if next_item:
            _launch(verified, member_id, level, row["conversation"], *next_item)


def _request_location(row, deadline):
    """같은 턴에서는 한 번 측정한다. 다음 턴은 새 권한 상태와 현재 좌표를 받는다."""
    with TURN_CHANGED:
        if row["state"] != "running":
            return {"success": False, "error": "위치 요청이 종료됐습니다."}
        job = row.setdefault("location", {"id": uuid.uuid4().hex, "result": None})
        member_player.notify(row["device"], row["id"])
        TURN_CHANGED.wait_for(lambda: job["result"] is not None or row["state"] != "running",
                                timeout=max(0, min(60, deadline - time.monotonic())))
        if job["result"] is None:
            job["result"] = {"success": False, "error": "회원 기기의 현재 위치를 확인하지 못했습니다. 기준 장소를 물어보세요."}
        return job["result"]


def report_location(device, turn_id, request_id, result):
    with TURN_CHANGED:
        row = TURNS.get(turn_id)
        if not row or row["device"] != device or row["state"] != "running":
            return False
        job = row.get("location")
        if not job or job["id"] != request_id or job["result"] is not None:
            return False
        job["result"] = result
        TURN_CHANGED.notify_all()
        return True


def _request_folder(row, command, deadline):
    # 한 대화창에는 한 번에 하나의 승인만 표시한다. 재조회에는 같은 번호를 돌려준다.
    end = min(deadline, time.monotonic() + 120)
    with TURN_CHANGED:
        TURN_CHANGED.wait_for(lambda: "folder_job" not in row or row["state"] != "running",
                              timeout=max(0, end - time.monotonic()))
        if not row["folder_id"] or row["state"] != "running" or time.monotonic() >= end:
            return {"success": False, "error": "PC 작업을 시작하지 못했습니다."}
        job = {"id": uuid.uuid4().hex, "command": command, "end": end, "result": None}
        row["folder_job"] = job
        try:
            member_player.notify(row["device"], row["id"])
            TURN_CHANGED.wait_for(lambda: job["result"] is not None or row["state"] != "running",
                                  timeout=max(0, end - time.monotonic()))
            return job["result"] or {"success": False, "error_type": "unknown",
                                     "error": "PC 작업 회신 없음. 변경을 반복하지 말고 결과를 확인하세요."}
        finally:
            row.pop("folder_job", None)
            TURN_CHANGED.notify_all()


def disconnect_folder(rec, folder_id):
    """기존 연결에서 승인·회신을 기다리던 호출을 깨운다. 새 폴더에 이어 보내지 않는다."""
    with TURN_CHANGED:
        for row in TURNS.values():
            if (row["device"] == rec["device_id"] and row["member"] == str(rec["member_id"])
                    and row.get("folder_id") == folder_id and row["state"] == "running"):
                row["folder_id"] = ""
                job = row.get("folder_job")
                if job and job["result"] is None:
                    job["result"] = {"success": False, "error": "PC 폴더 연결 해제. 변경 결과를 확인하세요."}
                TURN_CHANGED.notify_all()


def report_folder(rec, turn, folder_id, job_id, result):
    with TURN_CHANGED:
        row = TURNS.get(turn)
        job = row and row.get("folder_job")
        if (not job or row["device"] != rec["device_id"] or row["member"] != str(rec["member_id"])
                or row["state"] != "running" or row["folder_id"] != folder_id or job["id"] != job_id
                or job["result"] is not None or time.monotonic() >= job["end"]):
            return False
        if result is not None:
            job["result"] = result
            TURN_CHANGED.notify_all()
        return True


def state(rec, turn_id="", conversation="", restore=False, folder_id=""):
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
            found["voice_request"] = row["request"].startswith("voice-") and not found["attachments"]
            pending = row.get("folder_job")
            if (turn_id and folder_id and row.get("folder_id") == folder_id and pending
                    and pending["result"] is None and time.monotonic() < pending["end"]):
                found["folder_request"] = {"id": pending["id"], "command": pending["command"],
                                           "remaining_ms": int(1000 * (pending["end"] - time.monotonic()))}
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
        with receipts.journal(row["member"]) as db:
            receipts.stop_receipt(db, row["device"], row["conversation"], turn_id)
        _stop(row)
        return {"cancelled": True}


def _stop(row):
    """LOCK 안에서 세션을 닫는다. 늦은 close가 다음 실행에 닿지 않는다."""
    from member_session import MemberSessionManager
    row.update(state="cancelled", stop_requested=True)
    member_player.notify(row["device"], row["id"])
    TURN_CHANGED.notify_all()
    manager = MemberSessionManager._instance
    if manager:
        manager.close(row["member"], row["device"])
    member_player.cancel(row["device"], row["id"])
