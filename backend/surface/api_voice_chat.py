"""로그인한 대화의 실시간 음성모델 연결(GPT-Live·Gemini Live)과 그 설정.
음성 연결의 종료와 에이전트 작업 수명은 독립이다."""
import asyncio
import json
from typing import Literal

import launcher_chat_voice
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from pydantic import BaseModel, Field

from api_chat_sessions import Target, get_store
from chat_session_service import visible_turn
from conversation_sessions import connection

router = APIRouter(prefix="/chat-sessions", lifespan=launcher_chat_voice.model_listing_lifespan)
# 설정은 대화 경로(/chat-sessions/{sid})와 겹치지 않게 따로 둔다. 원격에선 런처 로그인 뒤에만 열린다.
settings_router = APIRouter(prefix="/voice-settings")


class VoiceSettings(BaseModel):
    provider: Literal["openai", "gemini"]
    model: str = Field(default="", max_length=100)
    voice: str = Field(default="", max_length=100)
    api_key: str = Field(default="", max_length=400)


@settings_router.get("")
def read_settings():
    import voice_settings
    return voice_settings.public()


@settings_router.put("")
def write_settings(req: VoiceSettings):
    import voice_settings
    return voice_settings.save(req.provider, req.model, req.voice, req.api_key)


@settings_router.get("/options")
async def settings_options(provider: str):
    import voice_settings
    return await voice_settings.options(provider)


class Source(Target):
    source_turn: str = Field(default="", max_length=128)
    revision: int | None = None
    fresh: bool = False


class Offer(Source):
    sdp: str = Field(min_length=10, max_length=65536)


class VoiceRequest(Target):
    utterance: str = Field(min_length=1, max_length=2400)
    context: str = Field(default="", max_length=2400)
    turn_id: str = Field(default="", max_length=128)
    voice_correction: bool = False


def check_owner(sid, req):
    store, _ = get_store(req.target, req.project_id, req.agent_id)
    try:
        with connection(store.path) as conn:
            store.require(conn, sid)
    except ValueError as exc:
        raise HTTPException(404, "대화 세션을 찾을 수 없습니다.") from exc
    return store


@router.get("/{sid}/voice-config")
def voice_config(sid: str, background_tasks: BackgroundTasks, target: str = "system_ai", project_id: str = "", agent_id: str = ""):
    """클라이언트가 어느 전송(WebRTC·WebSocket)을 열지 먼저 묻는다. 키·모델은 내주지 않는다."""
    check_owner(sid, Target(target=target, project_id=project_id, agent_id=agent_id))
    return launcher_chat_voice.connection_config(background_tasks)


@router.post("/{sid}/voice")
async def create_voice(sid: str, req: Offer):
    store = await asyncio.to_thread(check_owner, sid, req)
    recent = await _voice_history(store, sid, req)
    return await launcher_chat_voice.open_session(recent, sdp=req.sdp)


@router.post("/{sid}/voice-token")
async def create_voice_token(sid: str, req: Source):
    store = await asyncio.to_thread(check_owner, sid, req)
    recent = await _voice_history(store, sid, req)
    return await launcher_chat_voice.open_session(recent)


async def _voice_history(store, sid, req):
    from chat_session_service import task_note
    recent = await launcher_chat_voice.recent_messages(store, sid, carry=False) if req.fresh or req.source_turn else (
        await launcher_chat_voice.recent_messages(store, sid))
    if req.source_turn:
        status = await asyncio.to_thread(voice_state, sid, req.target, req.project_id, req.agent_id,
                                         req.source_turn, True, req.revision)
        if status["state"] == "idle":
            raise HTTPException(409, "원래 작업을 확인할 수 없습니다.")
        recent = recent[-3:] + [{"role": "assistant", "text": task_note(status)}]
    return recent


class SpokenMessage(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(max_length=600)


class PhoneChoice(BaseModel):
    provider: Literal["openai", "gemini"] | None = None
    model: str = Field(default="", max_length=100, pattern=r"^$|^[A-Za-z0-9][A-Za-z0-9._-]*$")
    voice: str = Field(default="", max_length=100, pattern=r"^$|^[A-Za-z0-9][A-Za-z0-9._-]*$")


class PhoneOffer(PhoneChoice):
    sdp: str = Field(default="", max_length=65536)
    recent: list[SpokenMessage] = Field(max_length=4)


def _phone_session(request):
    from api_launcher_web import verify_session
    if not verify_session(request):
        raise HTTPException(401, "등록된 런처로 로그인해 주세요.")


@router.post("/phone-voice-config")
def prepare_phone(req: PhoneChoice, request: Request, background_tasks: BackgroundTasks):
    _phone_session(request)
    return launcher_chat_voice.connection_config(background_tasks, req.model_dump() if req.provider else None)


@router.post("/phone-voice")
async def connect_phone(req: PhoneOffer, request: Request):
    """폰에 그 공급자 키가 없을 때 인증된 폰의 음성 연결만 연다(SDP 협상 또는 Gemini 임시 토큰).
    허브 대화·실행을 열지 않고, 허브 키는 폰으로 보내지 않는다."""
    _phone_session(request)
    if req.sdp and len(req.sdp) < 10:
        raise HTTPException(422, "SDP가 올바르지 않습니다.")
    chosen = ({"provider": req.provider, "model": req.model, "voice": req.voice}
              if req.provider else None)
    return await launcher_chat_voice.open_session([message.model_dump() for message in req.recent],
                       launcher_chat_voice.PHONE_INSTRUCTIONS, req.sdp or None,
                       "Gemini 음성모델을 쓰려면 폰의 인디비즈 앱을 업데이트해 주세요.", chosen)


@router.post("/voice-start")
def voice_start():
    """음성대화는 이 몸의 '대화' 프로젝트 새 세션에서 한다 — 음성 연결마다 새 세션(문맥이 쌓이지 않게)."""
    import chat_session_service as service
    import voice_project
    if not service.project_manager:
        raise HTTPException(503, "프로젝트 관리자가 아직 준비되지 않았습니다.")
    try:
        return voice_project.open_session(service.project_manager)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


def _trace(sid, req, text):
    """턴이 되기 전 음성 구간의 흔적 — 허브 로그에서 '[음성대화]'로 찾는다(회원 대화창의 '[회원대화]'와 같은 줄)."""
    print(f"[음성대화] {req.agent_id or req.target}({sid}) {text}")


class Said(Target):
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=700)


@router.post("/{sid}/voice-said")
def voice_said(sid: str, req: Said):
    """음성으로 오간 말의 흔적 — 음성모델이 에이전트에게 맡기지 않고 직접 답한 말도 허브 로그에서 찾게 한다.
    기록만 한다: 대화에 저장하거나 무엇을 실행하지 않는다."""
    check_owner(sid, req)
    _trace(sid, req, f"음성 말 {'사용자' if req.role == 'user' else '음성모델'} — {req.text!r}")
    return {"ok": True}


class Ready(Target):
    took: dict[str, int] = Field(max_length=8)


@router.post("/{sid}/voice-ready")
def voice_ready(sid: str, req: Ready):
    """음성대화 시작을 누른 때부터 연결까지 화면이 잰 구간별 시간 — 기록만 한다."""
    check_owner(sid, req)
    _trace(sid, req, launcher_chat_voice.ready_trace(req.took))
    return {"ok": True}


@router.post("/{sid}/voice-intent")
async def voice_intent(sid: str, req: VoiceRequest):
    """위임된 발화만 분류한다. 이 경로는 작업을 실행하지 않는다."""
    store = await asyncio.to_thread(check_owner, sid, req)
    options = {}
    if req.voice_correction and req.turn_id:
        # 화면 전사에는 다른 주제가 섞이거나 앞 질문이 잘릴 수 있다 — 이 세션에서 실행 중인 그 턴의 원문만 대조한다.
        import chat_session_service as service
        from voice_message import user_evidence
        active = await asyncio.to_thread(service.voice_request, store, sid, req.turn_id)
        if active:
            options["active_request"] = user_evidence(active)[0].strip()
    decision = await launcher_chat_voice.classify(req.utterance, req.context, req.turn_id, **options)
    _trace(sid, req, f"음성 분류 {decision['kind']} (진행 중 턴={req.turn_id or '-'}) — "
                     f"말={req.utterance[:80]!r} 요청={decision['message'][:80]!r}")
    return decision


@router.get("/{sid}/voice-state")
def voice_state(sid: str, target: str = "system_ai", project_id: str = "",
                agent_id: str = "", turn_id: str = "", continuity: bool = False, revision: int | None = None):
    """음성으로 돌려줄 상태와 최종 응답만 읽는다. 이전 턴의 답을 대신 읽지 않는다."""
    store, _ = get_store(target, project_id, agent_id)
    import chat_session_service as service
    try:
        with connection(store.path) as conn:
            store.require(conn, sid)
        pending = service.pending_replacement(store, sid, turn_id)
        if pending:   # 정정한 요청이 앞 턴이 멈추길 기다린다 — 아직 턴 원장에 없다
            return pending
        with connection(store.path) as conn:
            query = "SELECT id,state,progress,error,started_at FROM conversation_turns WHERE session_id=?"
            params = [sid]
            if turn_id:
                query += " AND id=?"
                params.append(turn_id)
            row = conn.execute(query + " ORDER BY started_at DESC,id DESC LIMIT 1", params).fetchone()
            row = visible_turn(conn, sid, row)
            from chat_session_service import task_state
            extra = task_state(conn, sid, row, {}, revision) if continuity else {}
            if row is None or extra.get("lookup") == "unavailable":
                return {**extra, "turn_id": "", "state": "idle", "detail": "",
                        "lookup": "unavailable" if turn_id else "empty"}
            import outbound_calls
            call = outbound_calls.for_turn(conn, sid, row["id"])
            if call and call["state"] != "choosing":
                ready = conn.execute("SELECT state FROM outbound_call_effects WHERE call_id=? AND sequence=0",
                                     (call["call_id"],)).fetchone()
                if not ready or ready[0] != 'done':
                    return {**extra, "turn_id": row["id"], "state":"running", "detail":call["progress"] or "전화를 준비하고 있어요"}
            result_turn = call['turn_id'] if call and call['state'] != 'choosing' else row['id']
            kind = "tool_start" if row["state"] == "running" else "response"
            event = conn.execute(
                "SELECT payload FROM conversation_events WHERE session_id=? AND turn_id=? "
                "AND json_extract(payload,'$.type')=? ORDER BY id DESC LIMIT 1",
                (sid, result_turn, kind)).fetchone()
    except ValueError as exc:
        raise HTTPException(404, "대화 세션을 찾을 수 없습니다.") from exc
    payload = json.loads(event[0]) if event else {}
    if row["state"] == "running":
        progress = json.loads(row["progress"] or "{}")
        detail = progress.get("action") or payload.get("name") or ""
    else:
        detail = payload.get("content") or row["error"] or ""
    # 전문은 채팅에 있다. 앞부분의 주장과 끝의 단서가 함께 전달되도록 한다.
    text = str(detail)
    if len(text) > 850:
        text = text[:480] + " …(중간 생략)… " + text[-330:]
    if continuity and row["state"] == "failed":
        text = "요청을 처리하지 못했습니다."
    voice = row["state"] == "running" and service.voice_request(store, sid, row["id"])
    return {**extra, "turn_id": row["id"], "state": row["state"], "detail": text,
            **({"voice_request": True} if voice else {})}
