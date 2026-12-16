"""실시간 음성모델은 선택한 폰 대화의 기록과 실행 결과만 본다.

어느 음성모델(GPT-Live·Gemini Live)·모델·목소리를 쓸지는 폰 자신의 설정이다(조종실 '음성 대화 모델',
userdata/voice_settings.json — 앱 갱신에 지워지지 않는다). 연결은 폰이 자기 키로 직접 연다:
OpenAI 는 SDP 협상, Gemini 는 한 번만 쓰는 임시 토큰. 폰에 그 공급자의 키가 없을 때만 인증된
런처(허브)에 같은 공급자·모델·목소리로 연결을 빌린다 — 허브의 키는 폰으로 오지 않는다.
"""
import asyncio
import json
import os
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel, Field

KEY_ENV = {"openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}


class Target(BaseModel):
    source_turn: str = Field(default="", max_length=128)
    fresh: bool = False
    target: str = "system_ai"
    project_id: str = ""
    agent_id: str = ""


class Offer(Target):
    sdp: str = Field(min_length=10, max_length=65536)


class Intent(Target):
    utterance: str = Field(min_length=1, max_length=2400)
    context: str = Field(default="", max_length=2400)
    turn_id: str = Field(default="", max_length=128)
    voice_correction: bool = False


class Transcript(Target):
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=16000)
    segment: str = Field(min_length=1, max_length=128)


def _phone_settings():
    import voice_settings
    settings = voice_settings.load()
    return settings, voice_settings.voice_for(settings)


def _save_phone_key(name, value):
    """폰의 키 보관소(filesDir/secrets/keys.json — APK·엔진 트리 밖, 앱 전용)에 넣고 지금 프로세스에도 싣는다."""
    base = os.environ.get("INDIEBIZ_BASE_PATH") or ""
    if not base:
        raise HTTPException(503, "폰 키 보관소 위치를 알 수 없습니다.")
    path = Path(base).parent / "secrets" / "keys.json"
    try:
        keys = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except ValueError:
        keys = {}
    if not isinstance(keys, dict):
        keys = {}
    keys[name] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(keys, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    os.environ[name] = value


class PhoneVoiceSettings(BaseModel):
    provider: Literal["openai", "gemini"]
    model: str = Field(default="", max_length=100)
    voice: str = Field(default="", max_length=100)
    api_key: str = Field(default="", max_length=400)


def settings_router():
    """조종실 '음성 대화 모델' — 허브(/voice-settings)와 같은 계약, 대상은 이 폰의 설정."""
    router = APIRouter(prefix="/voice-settings")

    @router.get("")
    def read():
        import voice_settings
        return voice_settings.public()

    @router.put("")
    def write(req: PhoneVoiceSettings):
        import voice_settings
        key = req.api_key.strip()
        if key and (any(c.isspace() for c in key) or len(key) > 400):
            raise HTTPException(400, "API 키 형식이 올바르지 않습니다.")
        saved = voice_settings.save(req.provider, req.model, req.voice)  # 이름 검증이 먼저 — 실패면 키도 안 쓴다
        if key:
            _save_phone_key(KEY_ENV[req.provider], key)
            saved = voice_settings.public()
        return saved

    @router.get("/options")
    async def options(provider: str):
        import voice_settings
        return await voice_settings.options(provider)

    return router


def voice_lifespan(app):
    # The extracted engine is on sys.path by the time uvicorn starts serving.
    from launcher_chat_voice import model_listing_lifespan
    return model_listing_lifespan(app)


def register(router, store_for, hub_post, project_manager=None):
    def checked(sid, req):
        from conversation_sessions import connection
        store, config = store_for(req.target, req.project_id, req.agent_id)
        try:
            with connection(store.path) as conn:
                store.require(conn, sid)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        return store, config

    def hub_ready():
        return (hub_post is not None and os.environ.get("INDIEBIZ_MAC_URL", "").startswith("https://")
                and bool(os.environ.get("INDIEBIZ_MAC_PASSWORD")))

    async def borrow(settings, voice, recent, sdp=None):
        """폰에 키가 없을 때: 허브가 자기 키로 폰이 고른 공급자·모델·목소리의 연결을 연다."""
        label = "OpenAI" if settings["provider"] == "openai" else "Gemini"
        if not hub_ready():
            raise HTTPException(503, f"폰에 {label} 키가 없습니다. 조종실 '음성 대화 모델'에서 키를 넣어 주세요.")
        payload = {"recent": recent, "provider": settings["provider"], "model": settings["model"], "voice": voice}
        if sdp is not None:
            payload["sdp"] = sdp
        reply = await hub_post("/chat-sessions/phone-voice", payload, timeout=30)
        if reply is None:
            raise HTTPException(503, f"폰에 {label} 키가 없고 등록된 런처에도 연결할 수 없습니다.")
        if reply.status_code == 404:
            raise HTTPException(503, "등록된 런처의 폰 음성 연결 업데이트가 필요합니다.")
        try:
            result = reply.json()
        except ValueError:
            result = {}
        if not isinstance(result, dict):
            result = {}
        if not reply.is_success:
            raise HTTPException(502, result.get("detail") or "런처가 음성 연결을 열지 못했습니다.")
        return result

    @router.post("/voice-start")
    def voice_start():
        """폰의 음성대화는 폰 자신의 '대화' 프로젝트 새 세션에서 한다(PC 와 같은 계약)."""
        import voice_project
        if project_manager is None:
            raise HTTPException(503, "폰 프로젝트 관리자가 없습니다.")
        try:
            return voice_project.open_session(project_manager())
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    async def prepare_on_hub(provider):
        # Older hubs may return 404. Negotiation still uses the existing authenticated route.
        await hub_post("/chat-sessions/phone-voice-config", {"provider": provider}, timeout=5)

    @router.get("/{sid}/voice-config")
    async def config(sid: str, background_tasks: BackgroundTasks, target: str = "system_ai", project_id: str = "", agent_id: str = ""):
        await asyncio.to_thread(checked, sid, Target(target=target, project_id=project_id, agent_id=agent_id))
        from launcher_chat_voice import connection_config
        return connection_config(background_tasks, borrow_listing=prepare_on_hub if hub_ready() else None)

    async def connect_phone(sid, req, provider, sdp=None):
        import launcher_chat_voice
        store, _ = await asyncio.to_thread(checked, sid, req)
        settings, voice = _phone_settings()
        if settings["provider"] != provider:
            raise HTTPException(409, launcher_chat_voice.CHANGED)
        if req.fresh or req.source_turn:
            recent = await launcher_chat_voice.recent_messages(store, sid, carry=False)
        else:
            recent = await launcher_chat_voice.recent_messages(store, sid)
        if req.source_turn:
            from chat_session_service import task_note
            current = await asyncio.to_thread(state, sid, req.target, req.project_id, req.agent_id, req.source_turn, True)
            if current["state"] == "idle":
                raise HTTPException(409, "원래 작업을 확인할 수 없습니다.")
            recent = recent[-3:] + [{"role":"assistant", "text":task_note(current)}]
        if os.environ.get(KEY_ENV[provider]):
            return await launcher_chat_voice.open_session(recent, launcher_chat_voice.PHONE_INSTRUCTIONS,
                                                          sdp, settings=settings)
        result = await borrow(settings, voice, recent, sdp)
        if provider == "openai":
            if not isinstance(result.get("sdp"), str):
                raise HTTPException(502, "런처가 음성 연결을 열지 못했습니다.")
            return {"sdp": result["sdp"]}
        if not all(isinstance(result.get(k), str) for k in ("token", "url", "model")):
            raise HTTPException(502, "런처가 음성 연결을 열지 못했습니다.")
        return {"provider": "gemini", **{k: result[k] for k in ("token", "url", "model")}}

    @router.post("/{sid}/voice")
    async def connect(sid: str, req: Offer):
        return await connect_phone(sid, req, "openai", req.sdp)

    @router.post("/{sid}/voice-token")
    async def token(sid: str, req: Target):
        return await connect_phone(sid, req, "gemini")

    @router.post("/{sid}/voice-intent")
    async def intent(sid: str, req: Intent):
        import launcher_chat_voice
        store, _ = await asyncio.to_thread(checked, sid, req)
        options = {}
        if req.voice_correction and req.turn_id:
            # 허브·회원과 같다 — 이 세션에서 실행 중인 그 턴의 원문과 이번 발화를 대조한다.
            import chat_session_service as service
            from voice_message import user_evidence
            active = await asyncio.to_thread(service.voice_request, store, sid, req.turn_id)
            if active:
                options["active_request"] = user_evidence(active)[0].strip()
        return await launcher_chat_voice.classify(req.utterance, req.context, req.turn_id, **options)

    @router.get("/{sid}/voice-state")
    def state(sid: str, target: str = "system_ai", project_id: str = "", agent_id: str = "", turn_id: str = "", continuity: bool = False, revision: int | None = None):
        from conversation_sessions import connection
        from chat_session_service import visible_turn
        import chat_session_service as service
        store, _ = checked(sid, Target(target=target, project_id=project_id, agent_id=agent_id))
        pending = service.pending_replacement(store, sid, turn_id)
        if pending:   # 정정한 요청이 앞 턴이 멈추길 기다린다 — 아직 턴 원장에 없다
            return pending
        with connection(store.path) as conn:
            row = conn.execute("""SELECT * FROM conversation_turns WHERE session_id=?
                AND (?='' OR id=?) ORDER BY started_at DESC,id DESC LIMIT 1""", (sid, turn_id, turn_id)).fetchone()
            row = visible_turn(conn, sid, row)
            from chat_session_service import task_state
            extra = task_state(conn, sid, row, {}, revision) if continuity else {}
            if not row or extra.get("lookup") == "unavailable":
                return {**extra, "turn_id": "", "state": "idle", "detail": ""}
            detail = row["error"] or ""
            if row["state"] == "completed":
                assistant = ("role='assistant'" if store.table == "conversations" else
                             "to_agent_id=(SELECT id FROM agents WHERE name='user')")
                msg = conn.execute(f"SELECT content FROM {store.table} WHERE session_id=? AND request_turn_id=? "
                                   f"AND {assistant} ORDER BY id DESC LIMIT 1", (sid, row["id"])).fetchone()
                detail = msg[0] if msg else "저장된 실행 응답이 없습니다."
            if len(detail) > 850:
                detail = detail[:480] + " …(중간 생략)… " + detail[-330:]
            if continuity and row["state"] == "failed":
                detail = "요청을 처리하지 못했습니다."
        voice = row["state"] == "running" and service.voice_request(store, sid, row["id"])
        return {**extra, "turn_id": row["id"], "state": row["state"], "detail": detail,
                **({"voice_request": True} if voice else {})}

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
