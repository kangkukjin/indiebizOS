"""실시간 음성모델은 선택한 폰 대화의 기록과 실행 결과만 본다."""
import asyncio
import os
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field


class Target(BaseModel):
    target: str = "system_ai"
    project_id: str = ""
    agent_id: str = ""


class Offer(Target):
    sdp: str = Field(min_length=10, max_length=65536)


class Intent(Target):
    utterance: str = Field(min_length=1, max_length=2400)
    context: str = Field(default="", max_length=2400)
    turn_id: str = Field(default="", max_length=128)


class Transcript(Target):
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=16000)
    segment: str = Field(min_length=1, max_length=128)


def register(router, store_for, hub_post):
    def checked(sid, req):
        from conversation_sessions import connection
        store, config = store_for(req.target, req.project_id, req.agent_id)
        try:
            with connection(store.path) as conn:
                store.require(conn, sid)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        return store, config

    @router.post("/{sid}/voice")
    async def connect(sid: str, req: Offer):
        import launcher_chat_voice
        store, _ = await asyncio.to_thread(checked, sid, req)
        recent = await launcher_chat_voice.recent_messages(store, sid)
        if os.environ.get("OPENAI_API_KEY") or hub_post is None:
            return await launcher_chat_voice.negotiate(req.sdp, recent, launcher_chat_voice.PHONE_INSTRUCTIONS)
        if not os.environ.get("INDIEBIZ_MAC_URL", "").startswith("https://") or not os.environ.get("INDIEBIZ_MAC_PASSWORD"):
            raise HTTPException(503, "폰의 OpenAI 키 또는 인증된 HTTPS 런처 연결을 설정해 주세요.")
        reply = await hub_post("/chat-sessions/phone-voice", {"sdp": req.sdp, "recent": recent}, timeout=30)
        if reply is None:
            raise HTTPException(503, "등록된 런처에 연결할 수 없습니다.")
        if reply.status_code == 404:
            raise HTTPException(503, "등록된 런처의 폰 음성 연결 업데이트가 필요합니다.")
        try:
            result = reply.json()
        except ValueError:
            result = {}
        if not isinstance(result, dict):
            result = {}
        if not reply.is_success or not isinstance(result.get("sdp"), str):
            raise HTTPException(502, result.get("detail") or "런처가 음성 연결을 열지 못했습니다.")
        return {"sdp": result["sdp"]}

    @router.post("/{sid}/voice-intent")
    async def intent(sid: str, req: Intent):
        import launcher_chat_voice
        await asyncio.to_thread(checked, sid, req)
        return await launcher_chat_voice.classify(req.utterance, req.context, req.turn_id)

    @router.get("/{sid}/voice-state")
    def state(sid: str, target: str = "system_ai", project_id: str = "", agent_id: str = "", turn_id: str = ""):
        from conversation_sessions import connection
        from chat_session_service import visible_turn
        store, _ = checked(sid, Target(target=target, project_id=project_id, agent_id=agent_id))
        with connection(store.path) as conn:
            row = conn.execute("""SELECT * FROM conversation_turns WHERE session_id=?
                AND (?='' OR id=?) ORDER BY started_at DESC,id DESC LIMIT 1""", (sid, turn_id, turn_id)).fetchone()
            row = visible_turn(conn, sid, row)
            if not row:
                return {"turn_id": "", "state": "idle", "detail": ""}
            detail = row["error"] or ""
            if row["state"] == "completed":
                assistant = ("role='assistant'" if store.table == "conversations" else
                             "to_agent_id=(SELECT id FROM agents WHERE name='user')")
                msg = conn.execute(f"SELECT content FROM {store.table} WHERE session_id=? AND request_turn_id=? "
                                   f"AND {assistant} ORDER BY id DESC LIMIT 1", (sid, row["id"])).fetchone()
                detail = msg[0] if msg else "저장된 실행 응답이 없습니다."
            if len(detail) > 850:
                detail = detail[:480] + " …(중간 생략)… " + detail[-330:]
            return {"turn_id": row["id"], "state": row["state"], "detail": detail}

    @router.post("/{sid}/voice-transcript")
    def transcript(sid: str, req: Transcript):
        from conversation_sessions import connection, now, touch
        store, config = checked(sid, req)
        with connection(store.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            import turn_checkpoints
            turn_checkpoints.assert_unlocked(conn, sid)
            conn.execute("""CREATE TABLE IF NOT EXISTS phone_voice_segments (
                sid TEXT, segment TEXT, role TEXT, message_id INTEGER, PRIMARY KEY(sid,segment))""")
            old = conn.execute("SELECT role,message_id FROM phone_voice_segments WHERE sid=? AND segment=?",
                               (sid, req.segment)).fetchone()
            if old:
                if old["role"] != req.role:
                    raise HTTPException(409, "이미 저장된 음성 발화입니다.")
                return {"id": old["message_id"]}
            if store.table == "conversations":
                row = conn.execute("""INSERT INTO conversations(timestamp,role,content,source,session_id)
                    VALUES (?,?,?,'phone-voice',?)""", (now(), req.role, req.text, sid))
            else:
                user, agent = (conn.execute("SELECT id FROM agents WHERE name=?", (name,)).fetchone()[0]
                               for name in ("user", config["name"]))
                sender, receiver = (user, agent) if req.role == "user" else (agent, user)
                row = conn.execute("""INSERT INTO messages(from_agent_id,to_agent_id,content,contact_type,session_id)
                    VALUES (?,?,?,'gui',?)""", (sender, receiver, req.text, sid))
            conn.execute("INSERT INTO phone_voice_segments VALUES (?,?,?,?)",
                         (sid, req.segment, req.role, row.lastrowid))
            touch(conn, sid, req.text if req.role == "user" else None)
            return {"id": row.lastrowid}
