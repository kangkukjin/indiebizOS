"""세션 대상 해소·실행 수명. HTTP와 기존 WebSocket이 같은 저장/실행 계약을 쓴다."""
from pathlib import Path
import threading
import time
import conversation_sessions as sessions

project_manager = None
_running = {}


def store_for(target="system_ai", project_id="", agent_id=""):
    if target in ("system_ai", "appmaker"):
        import system_ai_memory as memory
        memory.init_memory_db()
        return sessions.SessionStore(memory.MEMORY_DB_PATH, "conversations", target), {}
    if target != "agent" or not project_manager:
        raise ValueError("대화 대상을 찾을 수 없습니다")
    import yaml
    from conversation_db import ConversationDB
    path = project_manager.get_project_path(project_id)
    if not path or not (path / "agents.yaml").is_file():
        raise ValueError("프로젝트를 찾을 수 없습니다")
    agents = yaml.safe_load((path / "agents.yaml").read_text(encoding="utf-8")) or {}
    config = next((a for a in agents.get("agents", []) if str(a.get("id")) == str(agent_id)
                   or a.get("name") == agent_id), None)
    if not config:
        raise ValueError("에이전트를 찾을 수 없습니다")
    db = ConversationDB(str(path / "conversations.db"))
    user = db.get_or_create_agent("user", "human")
    agent = db.get_or_create_agent(config["name"], "ai_agent")
    return sessions.SessionStore(db.db_path, "messages", sessions.pair_owner(user, agent)), config


def from_data(data):
    target = "agent" if data.get("project_id") else ("appmaker" if data.get("role") == "appmaker" else "system_ai")
    return store_for(target, data.get("project_id", ""), data.get("agent_name", ""))[0]


def key(binding):
    return str(Path(binding.db_path).resolve()), binding.session_id


def attach(run, binding):
    run.session_binding = binding
    _running[key(binding)] = run
    import threading
    def watch_rewind():
        while _running.get(key(binding)) is run and not run.cancelled.wait(.25):
            try:
                with sessions.connection(binding.db_path) as conn:
                    pending = conn.execute("SELECT 1 FROM conversation_rewinds WHERE session_id=? AND json_extract(body,'$.state')='quiescing'", (binding.session_id,)).fetchone()
                if pending:
                    run.cancelled.set()
                    return
            except Exception:
                return
    threading.Thread(target=watch_rewind, daemon=True).start()


def detach(run):
    binding = getattr(run, "session_binding", None)
    if binding and _running.get(key(binding)) is run:
        _running.pop(key(binding), None)


def cancel(store, sid, turn_id=None):
    with sessions.connection(store.path) as conn:
        store.require(conn, sid)
    run = _running.get((str(Path(store.path).resolve()), sid))
    if not run or (turn_id and run.session_binding.turn_id != turn_id):
        return False
    run.cancelled.set()
    return True


# 음성 정정 — 허브·폰의 주인 대화가 회원 대화창과 같은 계약을 쓴다(2026-12-16).
# 세션에는 실행 중인 턴이 하나뿐이라 세션마다 하나씩 둔다. 재기동은 실행 중인 턴을 끊으므로 메모리로 충분하다.
REPLACE_WAIT = 300   # 앞 턴이 협조적으로 멈추길 기다리는 상한(초)
_voice_requests = {}  # (db, sid) → (실행 중인 턴, 음성으로 맡긴 원문)
_replacing = {}       # (db, sid) → 앞 턴이 멈추면 시작할 정정 요청
_voice_lock = threading.Lock()


def _session_key(store, sid):
    return str(Path(store.path).resolve()), sid


def _turn_state(store, sid, turn_id):
    with sessions.connection(store.path) as conn:
        row = conn.execute("SELECT state FROM conversation_turns WHERE id=? AND session_id=?",
                           (turn_id, sid)).fetchone()
    return row["state"] if row else ""


def note_voice_request(store, sid, turn_id, request_id, message, attachments=0):
    """음성으로 맡긴 요청이면 원문을 남긴다. 첨부가 함께 온 질문은 정정 대조 대상이 아니다(회원 대화창과 같다)."""
    with _voice_lock:
        if str(request_id or "").startswith("voice-") and not attachments:
            _voice_requests[_session_key(store, sid)] = (turn_id, message)
        else:
            _voice_requests.pop(_session_key(store, sid), None)


def voice_request(store, sid, turn_id):
    """turn_id 가 지금 이 세션에서 실행 중(또는 교체 대기 중)인 음성 요청이면 그 원문, 아니면 ''."""
    k = _session_key(store, sid)
    with _voice_lock:
        pending = _replacing.get(k)
        if pending and pending["turn_id"] == turn_id and not pending["error"]:
            return pending["message"]
        noted = _voice_requests.get(k)
    if not noted or noted[0] != turn_id or _turn_state(store, sid, turn_id) != "running":
        return ""
    return noted[1]


def pending_replacement(store, sid, turn_id=""):
    """아직 턴 원장에 없는 정정 요청의 상태. 실패는 그 턴을 지목해 물을 때만 답한다."""
    with _voice_lock:
        pending = dict(_replacing.get(_session_key(store, sid)) or {})
    if not pending or (turn_id and pending["turn_id"] != turn_id) or (pending["error"] and not turn_id):
        return None
    if pending["error"]:
        return {"turn_id": pending["turn_id"], "state": "failed", "detail": pending["error"]}
    return {"turn_id": pending["turn_id"], "state": "running", "detail": "이전 작업을 중단하고 있습니다.",
            "voice_request": True}


def plan_replacement(store, sid, old, request_id, message, cancel_old):
    """음성 정정: 앞 턴이 실행 중이면 중단을 요청하고 새 턴 번호를 잡는다.
    None 이면 앞 턴이 이미 끝났으니 보통 요청으로 접수한다. 같은 요청 키의 재전송은 같은 접수증이다."""
    import uuid
    k = _session_key(store, sid)
    with _voice_lock:
        pending = _replacing.get(k)
        if pending and not pending["error"]:
            if pending["request_id"] == request_id:
                return {"turn_id": pending["turn_id"], "session_id": sid, "replaced_turn_id": pending["old"]}
            if pending["turn_id"] != old:
                raise ValueError("앞 정정을 처리하고 있습니다. 잠시 뒤 다시 말씀해 주세요.")
            # 시작 전인 정정을 다시 고쳤다 — 새 번호로 바꿔 화면이 새 접수를 따라가게 한다.
            pending.update(turn_id=uuid.uuid4().hex, request_id=request_id, message=message)
            return {"turn_id": pending["turn_id"], "session_id": sid, "replaced_turn_id": old}
    with sessions.connection(store.path) as conn:
        store.require(conn, sid)
    if _turn_state(store, sid, old) != "running":
        return None
    if not cancel_old():
        raise ValueError("앞 작업을 멈추지 못했습니다. 상태를 확인한 뒤 다시 말씀해 주세요.")
    with _voice_lock:
        _replacing[k] = {"turn_id": uuid.uuid4().hex, "old": old, "request_id": request_id,
                         "message": message, "error": "", "deadline": time.monotonic() + REPLACE_WAIT}
        return {"turn_id": _replacing[k]["turn_id"], "session_id": sid, "replaced_turn_id": old}


def replacement_ready(store, sid, old):
    """앞 턴이 멈췄으면 시작할 정정 요청을, 아직이면 None 을 돌려준다. 기다림이 상한을 넘으면 실패로 남기고 {}."""
    k = _session_key(store, sid)
    stopped = _turn_state(store, sid, old) != "running"
    with _voice_lock:
        pending = _replacing.get(k)
        if not pending or pending["old"] != old or pending["error"]:
            return {}
        if stopped:
            return dict(pending)
        if time.monotonic() > pending["deadline"]:
            pending["error"] = "앞 작업이 멈추지 않아 정정한 요청을 시작하지 못했습니다."
            return {}
    return None


def replacement_finished(store, sid, old, error=""):
    """정정 요청을 턴으로 열었으면 대기 기록을 지우고, 열지 못했으면 그 사유를 상태 조회에 남긴다."""
    k = _session_key(store, sid)
    with _voice_lock:
        pending = _replacing.get(k)
        if pending and pending["old"] == old:
            if error:
                pending["error"] = error
            else:
                _replacing.pop(k, None)


def steering_history(store, sid):
    """작업의 원문은 접수 사건에서만 읽고, 각 ID의 가장 최근 증거를 함께 표시한다."""
    import json
    with sessions.connection(store.path) as conn:
        store.require(conn, sid)
        rows = conn.execute("SELECT turn_id,created_at,payload FROM conversation_events "
                            "WHERE session_id=? AND json_extract(payload,'$.type') LIKE 'handoff.steer.%' "
                            "AND coalesce(json_extract(payload,'$.source'),'user')='user' ORDER BY id",
                            (sid,)).fetchall()
    receipts = {}
    labels = {"accepted": "접수됨", "reserved": "전송 중", "released": "전송 대기",
              "provider_accepted": "공급자 수락", "input_observed": "입력 확인",
              "uncertain": "전달 미확인", "held": "미처리", "delivered": "실행 턴에 전달됨",
              "completed": "후속 응답 완료"}
    for row in rows:
        event = json.loads(row["payload"])
        state = event["type"].rsplit(".", 1)[-1]
        if state == "accepted":
            receipts[event["id"]] = dict(event, turn_id=row["turn_id"], timestamp=row["created_at"],
                                         status=labels[state])
        elif state in labels:
            for ident in event.get("ids", []):
                receipt = receipts.get(ident)
                if receipt and receipt["turn_id"] == row["turn_id"]:
                    if state == "held" and receipt["status"] == labels["uncertain"]:
                        continue
                    receipt["status"] = labels[state]
    return list(receipts.values())


def steer(store, sid, turn_id, request_id, message):
    """세션·턴을 고정해 접수한다. 응답 유실 재전송은 영속 접수증으로 돌려준다."""
    from steer_inbox import post
    message = message.strip()
    receipt = {"session_id": sid, "turn_id": turn_id, "request_id": request_id}

    def prior_receipt():
        prior = next((row for row in steering_history(store, sid)
                      if row.get("request_id") == request_id), None)
        if prior is None:
            return None
        if prior["turn_id"] != turn_id or prior["instruction"] != message:
            return {**receipt, "accepted": False, "reason": "같은 요청 신원으로 다른 지시를 보낼 수 없습니다"}
        return {**receipt, "accepted": True}

    prior = prior_receipt()
    if prior:
        return prior
    run = _running.get((str(Path(store.path).resolve()), sid))
    if (not run or run.finished or run.cancelled.is_set()
            or run.session_binding.turn_id != turn_id):
        return {**receipt, "accepted": False,
                "reason": "대상 실행이 종료됐거나 중단 중입니다. 입력을 보존했으니 상태를 확인하고 다시 보내주세요."}
    agent, _, task = run.target
    if not agent or not task:
        return {**receipt, "accepted": False, "reason": "작업을 준비 중입니다. 잠시 후 다시 보내주세요."}
    try:
        count = post(agent, message, task, require_active=True, request_id=request_id)
        if not count:
            return {**receipt, "accepted": False, "reason": "추가 지시를 입력해주세요."}
    except ValueError as exc:
        # 다른 재전송이 먼저 접수되고 종료 경계가 닫힌 경우에도 원 접수증을 보존한다.
        return prior_receipt() or {**receipt, "accepted": False, "reason": str(exc)}
    return {**receipt, "accepted": True}


def visible_turn(conn, sid, turn):
    """대화 되감기 이전의 요청은 텍스트·음성 화면에 다시 표시하지 않는다."""
    if turn:
        cut = conn.execute(
            "SELECT MAX(json_extract(body,'$.completed_at')) FROM conversation_rewinds "
            "WHERE session_id=? AND json_extract(body,'$.mode')!='files' "
            "AND json_extract(body,'$.state')='completed'", (sid,)).fetchone()[0]
        from datetime import datetime
        if cut and datetime.fromisoformat(turn['started_at']).timestamp() < cut:
            return None
    return turn


def snapshot(store, sid, before=None):
    result = store.history(sid, before)
    with sessions.connection(store.path) as conn:
        turn = conn.execute("SELECT * FROM conversation_turns WHERE session_id=? ORDER BY started_at DESC,id DESC LIMIT 1", (sid,)).fetchone()
        from turn_checkpoints import revision
        result['revision'] = revision(conn, sid)
        import turn_followups
        result["continuity"] = 1
        result["pending"] = turn_followups.pending(conn, sid, result['revision'])
        if result['revision']:
            turn = visible_turn(conn, sid, turn)
        result["turn"] = dict(turn) if turn else None
        if result["turn"] is not None:
            result["turn"]["progress"] = _progress_view(result["turn"].get("progress"))
        answers = {m["turn_id"]: m for m in result["messages"]
                   if m["role"] == "assistant" and m.get("turn_id")}
        finals = {tid: m["content"] for tid, m in answers.items()}
        for tid, texts in sessions.interim_texts(conn, finals, sid).items():
            answers[tid]["interim"] = texts
        result["events"] = []
        if turn:
            import json
            result["events"] = [json.loads(r[0]) for r in conn.execute(
                "SELECT payload FROM conversation_events WHERE session_id=? AND turn_id=? ORDER BY id", (sid, turn["id"]))]
    from conversation_sessions import Binding, state_directory
    import json
    state_dir = state_directory(Binding(store.path, sid, store.owner))
    result["context"] = context_size(store, sid, result["revision"]) if before is None else None
    result["steering"] = steering_history(store, sid) if not result.get("revision") else []
    result["panels"] = {}
    for name in ("todo", "question", "plan_mode"):
        try:
            panel = json.loads((state_dir / (name + "_state.json")).read_text(encoding="utf-8"))
            # 완료 여부와 무관하게 이번 턴이 작성한 목록만 현재 진행에 노출한다.
            # 소유권 없는 옛 파일도 시각으로 추측하여 새 요청에 붙이지 않는다.
            if name == "todo" and (not turn or not isinstance(panel, dict)
                    or panel.get("session_id") != sid
                    or panel.get("turn_id") != turn["id"]
                    or panel.get("revision") != result["revision"]):
                continue
            result["panels"][name] = panel
        except (OSError, ValueError):
            pass
    return result


def context_size(store, sid, revision=0):
    """이 대화 세션의 실행자 CLI 세션 크기 — 마지막 라운드의 문맥 토큰. 대화창 머리에 숫자로 보인다.

    CLI 세션을 이어 쓰는 공급자(Claude Code·Codex)만 해당한다. 그런 세션이 없으면(API 공급자, 아직 턴이 없는
    새 세션, 세션 초기화·되감기 직후) None 이고 화면에 아무것도 보이지 않는다. 문턱도 자동 판단도 없다 —
    크기를 사실로 보여 줄 뿐이고, 새로 여는 것은 사용자가 "새 세션"으로 한다
    (docs/REMAINING_REPAIRS_DESIGN_2026_11_17.md 3절, 2026-11-17 사용자 결정).
    """
    try:
        from conversation_sessions import cli_session_note
        from providers import session_context_size
        suffix = "@session:" + sid + ("@revision:" + str(revision) if revision else "")
        return session_context_size(suffix, cli_session_note(store.path, sid))
    except Exception:
        return None  # 크기를 못 읽어도 대화창은 열린다


def _progress_view(raw):
    """턴의 progress 칸(JSON 문자열) → dict + age_s(서버 시계 기준 마지막 움직임 경과) — 표면은 시계 차를 안 탄다."""
    if not raw:
        return None
    import json
    import time
    try:
        prog = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(prog, dict):
        return None
    try:
        prog["age_s"] = max(0.0, time.time() - float(prog.get("at") or 0))
    except (TypeError, ValueError):
        pass
    return prog


def needs_response(panels):
    return (panels.get("question", {}).get("status") == "pending"
            or panels.get("plan_mode", {}).get("phase") == "pending")


class QuestionChanged(ValueError):
    pass


def respond_panel(binding, action, message, created_at=None):
    import json
    directory = sessions.state_directory(binding)
    name = "question" if action == "answer" else "plan_mode"
    path = directory / (name + "_state.json")
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        if action == "answer":
            raise QuestionChanged("대기 중인 질문이 없습니다.") from exc
        raise
    if action == "answer":
        if (state.get("status") != "pending"
                or (created_at and created_at != state.get("created_at"))):
            raise QuestionChanged("질문이 바뀌었거나 이미 답변했습니다. 최신 대화를 확인해 주세요.")
        state.update(status="answered", answer=message)
    else:
        state.update(active=action != "approve", phase="approved" if action == "approve" else "designing")
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def reset_cli_session(target="system_ai", project_id="", agent_id=""):
    """기존 UI의 현재 대화 소유권을 자연어 초기화와 같은 CLI 키로 해소한다."""
    from providers import clear_cli_sessions_for_agent
    store, config = store_for(target, project_id, agent_id)
    with sessions.connection(store.path) as conn:
        sid = sessions.resolve(conn, store.path, store.owner, store.table)
    registry = f"{project_id}:{config.get('id', agent_id)}" if target == "agent" else "system:system_ai"
    return clear_cli_sessions_for_agent(registry + "@session:" + sid)


def task_state(conn, sid, row, status, expected=None):
    """현재 소유자가 볼 수 있는 정확한 턴. 읽기만 하며 기기 명령을 소비하지 않는다."""
    import turn_checkpoints
    import turn_followups
    revision = turn_checkpoints.revision(conn, sid)
    if expected is not None and expected != revision:
        return {"turn_id": "", "state": "idle", "detail": "", "lookup": "unavailable"}
    attachments = conn.execute("""SELECT json_extract(payload,'$.count') FROM conversation_events
        WHERE session_id=? AND turn_id=? AND json_extract(payload,'$.type')='attachments_received'
        ORDER BY id LIMIT 1""", (sid, row['id'])).fetchone() if row else None
    return {**status, "continuity": 1, "lookup": "found" if row else "empty",
            "revision": revision, "session_id": sid,
            "pending": turn_followups.pending(conn, sid, revision),
            "attachments": attachments[0] if attachments else 0}


def task_note(status):
    """음성 시작에 실을 관측 사실만 만든다. 자유 입력이나 도구 응답은 지시문에 넣지 않는다."""
    states = {"running": "실행 중", "completed": "답변 완료", "waiting_input": "입력 대기",
              "cancelled": "취소됨", "interrupted": "중단됨", "failed": "실패"}
    state = states.get(status.get("state"))
    if not state:
        return ""
    files = int(status.get("attachments") or 0)
    reading = "사진 읽기 확인" if status.get("image_read") else "판독 여부 미확인"
    return (f" 연결 시점 작업 상태는 {state}입니다. 첨부 {files}건 접수, {reading}. "
            "현재 상태와 완료 결과는 위임해 확인합니다. 이미 접수된 첨부는 다시 요청하지 않습니다.")
