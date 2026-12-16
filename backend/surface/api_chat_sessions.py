"""시스템AI·프로젝트 에이전트의 영속 대화 세션 API."""
import uuid
from typing import Literal
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
import chat_session_service as service
from conversation_sessions import scope

router = APIRouter(prefix="/chat-sessions")


class Target(BaseModel):
    target: str = "system_ai"
    project_id: str = ""
    agent_id: str = ""


class Steering(Target):
    message: str = Field(min_length=1, max_length=2000)
    turn_id: str = Field(min_length=1, max_length=128)
    request_id: str = Field(min_length=1, max_length=128)


class Cancel(Target):
    pending_id: str = Field(default="", max_length=128)
    turn_id: str | None = Field(default=None, max_length=128)


class Change(Target):
    title: str | None = Field(default=None, max_length=120)


class Message(Target):
    desktop_voice: bool = False
    after_turn_id: str = Field(default="", max_length=128)
    revision: int | None = None
    memory: Literal["read", "write"] | None = None
    message: str = Field(min_length=1, max_length=200000)
    images: list = Field(default_factory=list, max_length=20)
    documents: list = Field(default_factory=list, max_length=20)
    action_hint: str | None = None
    question_created_at: str | None = Field(default=None, max_length=80)
    panel_action: Literal["answer", "approve", "reject"] | None = None
    # 응답을 잃은 클라이언트의 재전송이 새 턴(과 그 턴의 외부 효과)을 만들지 않게 하는 요청 키.
    request_id: str | None = Field(default=None, min_length=1, max_length=128)
    # 음성 정정: 실행 중인 이 턴을 멈추고 고친 요청으로 대신한다(회원 대화창과 같은 계약).
    replace_turn_id: str = Field(default="", max_length=128)


def get_store(target="system_ai", project_id="", agent_id=""):
    try:
        return service.store_for(target, project_id, agent_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("")
def list_sessions(target: str = "system_ai", project_id: str = "", agent_id: str = ""):
    return {"sessions": get_store(target, project_id, agent_id)[0].list()}


@router.post("")
def create_session(req: Change):
    return get_store(req.target, req.project_id, req.agent_id)[0].create(req.title or "새 세션", reuse_empty=True)


@router.patch("/{sid}")
def update_session(sid: str, req: Change):
    try:
        return get_store(req.target, req.project_id, req.agent_id)[0].update(sid, req.title)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/{sid}")
def get_session(sid: str, target: str = "system_ai", project_id: str = "", agent_id: str = "", before: int | None = None):
    try:
        return service.snapshot(get_store(target, project_id, agent_id)[0], sid, before)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/{sid}/messages", status_code=202)
async def send(sid: str, req: Message):
    if req.replace_turn_id:
        return await _replace(sid, req)
    return _start(sid, req)


_replacements = set()   # 앞 턴이 멈추길 기다리는 정정 접수(태스크가 수거되지 않게 쥔다)


async def _replace(sid, req):
    """음성 정정 — 앞 턴에 중단을 요청하고 새 턴 번호를 바로 돌려준다. 한 세션에 실행 중인 턴은 하나뿐이라
    고친 요청은 앞 턴이 실제로 멈춘 뒤 그 번호로 연다. 그사이 상태 조회는 '이전 작업을 중단하고 있습니다'다."""
    import asyncio
    if (not (req.request_id or "").startswith("voice-") or req.after_turn_id or req.images or req.documents
            or req.memory or req.panel_action or not req.message.strip()):
        raise HTTPException(422, "음성 정정 요청이 올바르지 않습니다.")
    store, _ = get_store(req.target, req.project_id, req.agent_id)
    old = req.replace_turn_id
    try:
        receipt = service.plan_replacement(store, sid, old, req.request_id, req.message,
                                           lambda: service.cancel(store, sid, old))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if receipt is None:   # 앞 작업이 이미 끝났다 — 고친 요청을 보통 요청으로 접수한다
        return _start(sid, req.model_copy(update={"replace_turn_id": ""}))

    async def start_when_stopped():
        while (pending := service.replacement_ready(store, sid, old)) is None:
            await asyncio.sleep(.25)
        if not pending:
            return
        try:
            _start(sid, req.model_copy(update={"replace_turn_id": "", "request_id": pending["request_id"],
                                               "message": pending["message"]}), turn_id=pending["turn_id"])
        except HTTPException as exc:
            service.replacement_finished(store, sid, old, str(exc.detail))
        except Exception as exc:
            service.replacement_finished(store, sid, old, str(exc) or "정정한 요청을 시작하지 못했습니다.")
        else:
            service.replacement_finished(store, sid, old)

    if not any(not task.done() and task.get_name() == f"voice-replace:{sid}:{old}" for task in _replacements):
        task = asyncio.get_running_loop().create_task(start_when_stopped(), name=f"voice-replace:{sid}:{old}")
        _replacements.add(task)
        task.add_done_callback(_replacements.discard)
    return receipt


def _start(sid, req, *, claim=False, turn_id=None):
    from chat_runs import registry
    import chat_streams
    from websocket_manager import manager
    store, config = get_store(req.target, req.project_id, req.agent_id)
    try:
        omit = (set() if req.desktop_voice else {"desktop_voice"}) | {"replace_turn_id"}
        if not req.question_created_at:
            omit.add("question_created_at")
        body = req.model_dump(exclude={"after_turn_id", "revision"} | omit)
        digest = None
        if req.request_id:
            import hashlib
            import json
            digest = hashlib.sha256(json.dumps(req.model_dump(exclude={"request_id", "revision", "after_turn_id"} |
                                                (set() if req.memory else {"memory"}) | omit), ensure_ascii=False,
                                               sort_keys=True, default=str).encode()).hexdigest()
        if req.after_turn_id and req.panel_action:
            raise ValueError("확인 응답은 대기시킬 수 없습니다.")
        binding, fresh = store.begin_request(
            sid, req.request_id, digest, after=req.after_turn_id, payload=req.model_dump(),
            claim=claim, expected=req.revision, attachments=len(req.images) + len(req.documents),
            turn_id=turn_id)
        if binding is None:
            return fresh
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if not fresh:
        # 같은 소유자·세션·키·내용 — 최초 턴의 영수증을 돌려주고 다시 실행하지 않는다.
        return {"turn_id": binding.turn_id, "session_id": sid, "replayed": True}
    service.note_voice_request(store, sid, binding.turn_id, req.request_id, req.message,
                               len(req.images) + len(req.documents))
    data = body
    data.pop("request_id")
    data.update(session_id=sid, _session_binding=binding)
    if req.target == "agent":
        data["agent_name"] = config["name"]
    elif req.target == "appmaker":
        data["role"] = "appmaker"
    handler = chat_streams.handle_chat_message_stream if req.target == "agent" else chat_streams.handle_system_ai_chat_stream
    try:
        if req.panel_action:
            service.respond_panel(binding, req.panel_action, req.message, req.question_created_at)
        task = registry.start(handler, "session_" + uuid.uuid4().hex, data, None, manager)
        if task is not None:
            task.add_done_callback(lambda _: _advance(store, binding))
    except Exception as exc:
        store.finish(binding, "failed", str(exc))
        if isinstance(exc, service.QuestionChanged):
            raise HTTPException(409, str(exc)) from exc
        raise HTTPException(503, str(exc)) from exc
    return {"turn_id": binding.turn_id, "session_id": sid}


def _advance(store, binding):
    import turn_followups
    payload = turn_followups.next_request(store, binding)
    while payload:
        try:
            panels = service.snapshot(store, binding.session_id).get("panels", {})
            if service.needs_response(panels):
                turn_followups.hold(store, binding)
                return
            result = _start(binding.session_id, Message(**payload), claim=True)
            if result.get("state") != "cancelled":
                return
            payload = turn_followups.next_request(store, binding)
        except (HTTPException, ValueError):
            turn_followups.hold(store, binding)
            return


@router.post("/{sid}/steer")
async def steer(sid: str, req: Steering):
    import asyncio
    store, _ = get_store(req.target, req.project_id, req.agent_id)
    try:
        return await asyncio.to_thread(service.steer, store, sid, req.turn_id,
                                       req.request_id, req.message)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/{sid}/cancel")
def cancel(sid: str, req: Cancel):
    try:
        if req.pending_id:
            if req.turn_id:
                raise ValueError("취소할 대상을 하나만 지정해 주세요.")
            import turn_followups
            return turn_followups.cancel(get_store(req.target, req.project_id, req.agent_id)[0], sid, req.pending_id)
        return {"cancelled": service.cancel(get_store(req.target, req.project_id, req.agent_id)[0], sid, req.turn_id)}
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
