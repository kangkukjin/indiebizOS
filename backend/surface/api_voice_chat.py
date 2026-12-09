"""로그인한 대화의 GPT-Live 연결. 음성 연결의 종료와 에이전트 작업 수명은 독립이다."""
import asyncio
import json
from typing import Literal

import launcher_chat_voice
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from api_chat_sessions import Target, get_store
from chat_session_service import visible_turn
from conversation_sessions import connection

router = APIRouter(prefix="/chat-sessions")


class Offer(Target):
    sdp: str = Field(min_length=10, max_length=65536)


class VoiceRequest(Target):
    utterance: str = Field(min_length=1, max_length=2400)
    context: str = Field(default="", max_length=2400)
    turn_id: str = Field(default="", max_length=128)


def check_owner(sid, req):
    store, _ = get_store(req.target, req.project_id, req.agent_id)
    try:
        with connection(store.path) as conn:
            store.require(conn, sid)
    except ValueError as exc:
        raise HTTPException(404, "대화 세션을 찾을 수 없습니다.") from exc
    return store


@router.post("/{sid}/voice")
async def create_voice(sid: str, req: Offer):
    store = await asyncio.to_thread(check_owner, sid, req)
    recent = await launcher_chat_voice.recent_messages(store, sid)
    return await launcher_chat_voice.negotiate(req.sdp, recent)


class SpokenMessage(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(max_length=600)


class PhoneOffer(BaseModel):
    sdp: str = Field(min_length=10, max_length=65536)
    recent: list[SpokenMessage] = Field(max_length=4)


@router.post("/phone-voice")
async def connect_phone(req: PhoneOffer, request: Request):
    """인증된 폰의 SDP만 협상한다. 허브 대화·실행을 열지 않는다."""
    from api_launcher_web import verify_session
    if not verify_session(request):
        raise HTTPException(401, "등록된 런처로 로그인해 주세요.")
    return await launcher_chat_voice.negotiate(
        req.sdp, [message.model_dump() for message in req.recent], launcher_chat_voice.PHONE_INSTRUCTIONS)


@router.post("/{sid}/voice-intent")
async def voice_intent(sid: str, req: VoiceRequest):
    """위임된 발화만 분류한다. 이 경로는 작업을 실행하지 않는다."""
    await asyncio.to_thread(check_owner, sid, req)
    return await launcher_chat_voice.classify(req.utterance, req.context, req.turn_id)


@router.get("/{sid}/voice-state")
def voice_state(sid: str, target: str = "system_ai", project_id: str = "",
                agent_id: str = "", turn_id: str = ""):
    """음성으로 돌려줄 상태와 최종 응답만 읽는다. 이전 턴의 답을 대신 읽지 않는다."""
    store, _ = get_store(target, project_id, agent_id)
    try:
        with connection(store.path) as conn:
            store.require(conn, sid)
            query = "SELECT id,state,progress,error,started_at FROM conversation_turns WHERE session_id=?"
            params = [sid]
            if turn_id:
                query += " AND id=?"
                params.append(turn_id)
            row = conn.execute(query + " ORDER BY started_at DESC,id DESC LIMIT 1", params).fetchone()
            row = visible_turn(conn, sid, row)
            if row is None:
                return {"turn_id": "", "state": "idle", "detail": ""}
            import outbound_calls
            call = outbound_calls.for_turn(conn, sid, row["id"])
            if call and call["state"] != "choosing":
                ready = conn.execute("SELECT state FROM outbound_call_effects WHERE call_id=? AND sequence=0",
                                     (call["call_id"],)).fetchone()
                if not ready or ready[0] != 'done':
                    return {"turn_id": row["id"], "state":"running", "detail":call["progress"] or "전화를 준비하고 있어요"}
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
    return {"turn_id": row["id"], "state": row["state"], "detail": text}
