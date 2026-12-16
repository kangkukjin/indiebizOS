"""폰 자체 AI도 공통 세션 저장 계약을 쓴다. 추론은 폰의 기존 실행자를 유지한다."""
import hashlib
import json
import threading
from typing import Any, Literal
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field


class SessionRequest(BaseModel):
    target: str = "system_ai"
    project_id: str = ""
    agent_id: str = ""
    message: str = Field(default="", max_length=200000)
    # Android는 Pydantic 1.x: 목록 길이는 max_items로 제한해야 부팅 가능하다.
    images: list[Any] = Field(default_factory=list, max_items=20)
    turn_id: str = Field(default="", max_length=128)
    request_id: str = Field(default="", max_length=128)
    after_turn_id: str = Field(default="", max_length=128)
    pending_id: str = Field(default="", max_length=128)
    revision: int | None = None
    panel_action: Literal["answer"] | None = None
    question_created_at: str | None = Field(default=None, max_length=80)
    voice: bool = False
    # 음성 정정: 실행 중인 이 턴을 멈추고 고친 요청으로 대신한다(허브·회원 대화창과 같은 계약).
    replace_turn_id: str = Field(default="", max_length=128)
    title: str = Field(default="새 세션", max_length=120)


def create_router(project_manager, system_runner, agent_runner, hub_post=None):
    router = APIRouter(prefix="/chat-sessions")
    running = {}
    waiting = set()   # 앞 턴이 멈추길 기다리는 정정 접수
    lock = threading.RLock()

    def store_for(target="system_ai", project_id="", agent_id=""):
        import chat_session_service as service
        if target not in ("system_ai", "agent"):
            raise HTTPException(404, "대화 대상을 찾을 수 없습니다")
        if target == "agent":
            service.project_manager = project_manager()
        try:
            return service.store_for(target, project_id, agent_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc

    from phone_chat_voice import register
    register(router, store_for, hub_post, project_manager)

    @router.get("")
    def listing(target: str = "system_ai", project_id: str = "", agent_id: str = ""):
        return {"sessions": store_for(target, project_id, agent_id)[0].list()}

    @router.post("")
    def create(req: SessionRequest):
        return store_for(req.target, req.project_id, req.agent_id)[0].create(req.title, reuse_empty=True)

    @router.get("/{sid}")
    def read(sid: str, target: str = "system_ai", project_id: str = "", agent_id: str = "", before: int | None = None):
        from chat_session_service import snapshot
        try:
            return snapshot(store_for(target, project_id, agent_id)[0], sid, before)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc

    def work(store, config, binding, req, cancel):
        from conversation_sessions import scope
        state, error = "completed", None
        try:
            with scope(binding):
                if req.target == "system_ai":
                    options = {"voice": True} if req.voice else {}
                    system_runner(req.message, req.images, cancel_check=cancel.is_set, **options)
                else:
                    from conversation_db import ConversationDB
                    db = ConversationDB(store.path)
                    user = db.get_or_create_agent("user", "human")
                    agent = db.get_or_create_agent(config["name"], "ai_agent")
                    history = db.get_history_for_ai(agent, user, limit=7)
                    db.save_message(user, agent, req.message, images=req.images)
                    reply = None
                    if req.voice and not req.images:
                        from local_playback import phone_control
                        reply = phone_control(req.message, cancel.is_set)
                    result = {"response": reply} if reply else agent_runner(
                        req.project_id, req.agent_id, req.message, history=history,
                        images=req.images, cancel_check=cancel.is_set)
                    if result.get("response"):
                        db.save_message(agent, user, result["response"])
                if cancel.is_set():
                    state = "cancelled"
        except Exception as exc:
            state, error = ("cancelled" if cancel.is_set() else "failed"), str(exc)
        finally:
            try:
                store.finish(binding, state, error)
            finally:
                with lock:
                    key = (store.path, binding.session_id)
                    if running.get(key) == (binding.turn_id, cancel):
                        running.pop(key)
            import turn_followups
            import chat_session_service as service
            payload = turn_followups.next_request(store, binding)
            while payload:
                try:
                    if service.needs_response(service.snapshot(store, binding.session_id)["panels"]):
                        turn_followups.hold(store, binding)
                        break
                    result = start(binding.session_id, SessionRequest(**payload), claim=True)
                    if result.get("state") != "cancelled":
                        break
                    payload = turn_followups.next_request(store, binding)
                except (HTTPException, ValueError):
                    turn_followups.hold(store, binding)
                    break

    @router.post("/{sid}/messages", status_code=202)
    def send(sid: str, req: SessionRequest):
        if req.panel_action and (req.replace_turn_id or req.after_turn_id):
            raise HTTPException(409, "질문 답변은 대기시키거나 앞 요청을 대신할 수 없습니다.")
        if req.replace_turn_id:
            return replace(sid, req)
        return start(sid, req)

    def stop(store, sid, turn_id):
        with lock:
            event = running.get((store.path, sid))
            if event and event[0] == turn_id:
                event[1].set()
                return True
        return False

    def replace(sid, req):
        """음성 정정 — 앞 턴에 중단을 요청하고 새 턴 번호를 바로 돌려준다. 고친 요청은 앞 턴이 멈춘 뒤 그 번호로 연다."""
        import time
        import chat_session_service as service
        if (not req.request_id.startswith("voice-") or req.after_turn_id or req.images
                or not req.message.strip()):
            raise HTTPException(422, "음성 정정 요청이 올바르지 않습니다.")
        store, _ = store_for(req.target, req.project_id, req.agent_id)
        old = req.replace_turn_id
        try:
            receipt = service.plan_replacement(store, sid, old, req.request_id, req.message,
                                               lambda: stop(store, sid, old))
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if receipt is None:   # 앞 작업이 이미 끝났다 — 고친 요청을 보통 요청으로 접수한다
            return start(sid, req.copy(update={"replace_turn_id": ""}))

        def start_when_stopped():
            while True:
                pending = service.replacement_ready(store, sid, old)
                if pending is not None:
                    break
                time.sleep(.25)
            if not pending:
                return
            try:
                start(sid, req.copy(update={"replace_turn_id": "", "request_id": pending["request_id"],
                                            "message": pending["message"]}), turn_id=pending["turn_id"])
            except HTTPException as exc:
                service.replacement_finished(store, sid, old, str(exc.detail))
            except Exception as exc:
                service.replacement_finished(store, sid, old, str(exc) or "정정한 요청을 시작하지 못했습니다.")
            else:
                service.replacement_finished(store, sid, old)

        with lock:
            if old not in waiting:
                waiting.add(old)
                def run():
                    try:
                        start_when_stopped()
                    finally:
                        with lock:
                            waiting.discard(old)
                threading.Thread(target=run, daemon=True).start()
        return receipt

    def start(sid, req, *, claim=False, turn_id=None):
        if not req.message.strip():
            raise HTTPException(422, "메시지를 입력하세요")
        store, config = store_for(req.target, req.project_id, req.agent_id)
        try:
            body = {k: v for k, v in dict(req).items()
                    if k not in ("after_turn_id", "revision", "pending_id", "replace_turn_id")}
            if not req.panel_action:
                body.pop("panel_action")
                body.pop("question_created_at")
            digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest() if req.request_id else None
            binding, fresh = store.begin_request(
                sid, req.request_id, digest, after=req.after_turn_id, payload=dict(req),
                claim=claim, expected=req.revision, attachments=len(req.images), turn_id=turn_id)
            if binding is None:
                return fresh
            if not fresh:
                return {"session_id": sid, "turn_id": binding.turn_id, "replayed": True}
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        import chat_session_service as service
        service.note_voice_request(store, sid, binding.turn_id, req.request_id, req.message, len(req.images))
        cancel = threading.Event()
        with lock:
            running[(store.path, sid)] = (binding.turn_id, cancel)
        try:
            if req.panel_action:
                service.respond_panel(binding, req.panel_action, req.message, req.question_created_at)
            threading.Thread(target=work, args=(store, config, binding, req, cancel), daemon=True).start()
        except Exception as exc:
            with lock:
                running.pop((store.path, sid), None)
            store.finish(binding, "failed", str(exc))
            if isinstance(exc, service.QuestionChanged):
                raise HTTPException(409, str(exc)) from exc
            raise HTTPException(503, str(exc)) from exc
        return {"session_id": sid, "turn_id": binding.turn_id}

    @router.post("/{sid}/cancel")
    def cancel(sid: str, req: SessionRequest):
        store = store_for(req.target, req.project_id, req.agent_id)[0]
        try:
            if req.pending_id:
                if req.turn_id:
                    raise ValueError("취소 대상을 하나만 지정해 주세요.")
                import turn_followups
                return turn_followups.cancel(store, sid, req.pending_id)
            store.history(sid, limit=1)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        with lock:
            event = running.get((store.path, sid))
            matched = bool(event and (not req.turn_id or req.turn_id == event[0]))
            if matched:
                event[1].set()
        return {"cancelled": matched}

    from phone_chat_voice import settings_router
    outer = APIRouter()
    outer.include_router(router)
    outer.include_router(settings_router())  # 조종실 '음성 대화 모델'(/voice-settings)
    return outer


def chat_event(event):
    """폰 자체 실행도 도구 앞까지 전송한 글을 대화 원장에 남긴다."""
    from conversation_sessions import record_event
    kind = event.get("type")
    if kind == "text":
        record_event({"type": "stream_chunk", "content": event.get("content", "")})
    elif kind in ("tool_start", "tool_result"):
        record_event({"type": kind, "id": event.get("id"), "name": event.get("name")})


def agent_response(events):
    response = ""
    for event in events:
        chat_event(event)
        if event.get("type") == "error":
            raise RuntimeError(event.get("content", "AI 응답 실패"))
        if event.get("type") == "final":
            response = event.get("content", "")
    return {"response": response}
