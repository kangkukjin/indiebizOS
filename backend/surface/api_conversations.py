"""
api_conversations.py - 대화 관련 API
IndieBiz OS Core
"""


import json
from typing import Optional

from fastapi import APIRouter, HTTPException

from conversation_db import ConversationDB

router = APIRouter()
from api_chat_sessions import router as sessions_router
from api_voice_chat import router as voice_router, settings_router as voice_settings_router
from api_outbound_calls import router as outbound_calls_router
router.include_router(sessions_router)
router.include_router(voice_router)
router.include_router(voice_settings_router)
router.include_router(outbound_calls_router)

# 매니저 인스턴스
project_manager = None


def init_manager(pm):
    """매니저 인스턴스 초기화"""
    global project_manager
    project_manager = pm
    import chat_session_service
    chat_session_service.project_manager = pm


# ============ 대화 API ============

@router.get("/conversations/{project_id}/image")
async def get_conversation_image(project_id: str, path: str, dl: int = 0):
    """로그인한 런처에서 현재 프로젝트의 첨부 이미지와 생성한 그림을 표시한다."""
    from fastapi.responses import FileResponse

    if project_id in (".", "..") or any(c in project_id for c in "/\\:"):
        raise HTTPException(status_code=403, detail="프로젝트 이름을 확인하세요.")
    project_path = project_manager.get_project_path(project_id)
    if project_path.is_symlink():
        raise HTTPException(status_code=403, detail="프로젝트 폴더를 확인하세요.")
    project_path = project_path.resolve()
    target = (project_path / path).resolve()
    # 출력 폴더 자체가 바깥으로 연결된 경우에도 실제 도착지가 프로젝트 안이어야 한다.
    relative = target.relative_to(project_path).parts if target.is_relative_to(project_path) else ()
    if len(relative) < 2 or relative[0] not in ("images", "outputs"):
        raise HTTPException(status_code=403, detail="대화 첨부와 산출물 폴더만 허용됩니다.")
    if target.suffix.lower() not in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
        raise HTTPException(status_code=403, detail="이미지 파일만 허용됩니다.")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="이미지가 없습니다.")
    return FileResponse(
        target, filename=target.name if dl else None,
        headers={"Cache-Control": "private, max-age=86400" if relative[0] == "images" else "private, no-cache"},
    )


@router.get("/conversations/{project_id}")
async def get_conversations(project_id: str):
    """프로젝트의 대화 목록 (에이전트 목록)"""
    try:
        project_path = project_manager.get_project_path(project_id)
        db_path = project_path / "conversations.db"

        if not db_path.exists():
            return {"conversations": []}

        db = ConversationDB(str(db_path))
        agents = []
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id, name, type FROM agents")
            agents = [{"id": row[0], "name": row[1], "type": row[2]} for row in cursor.fetchall()]

        return {"conversations": agents}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _resolve_conv_agent_id(project_id: str, agent_id: str, db) -> Optional[int]:
    """대화 DB의 숫자 agent id 해소.
    - 숫자 문자열("2") → 그대로 int (데스크탑은 대화 숫자 id 를 직접 넘김)
    - yaml id("agent_001") → agents.yaml 에서 이름을 찾아 → conversations.db agents 테이블의 숫자 id
      (원격 런처는 /projects/{pid}/agents 가 주는 yaml id 만 알고 숫자 id 를 모름 → 여기서 다리 놓음)
    못 찾으면 None."""
    s = str(agent_id).strip()
    if s.isdigit():
        return int(s)
    try:
        import yaml
        agents_file = project_manager.get_project_path(project_id) / "agents.yaml"
        if agents_file.exists():
            data = yaml.safe_load(agents_file.read_text(encoding="utf-8")) or {}
            for a in (data.get("agents") or []):
                if str(a.get("id")) == s:
                    row = db.get_agent_by_name(a.get("name"))
                    if row:
                        return row.get("id")
    except Exception:
        pass
    return None


@router.get("/conversations/{project_id}/{agent_id}/messages")
async def get_messages(project_id: str, agent_id: str, limit: int = 50, offset: int = 0,
                       rehearsal: bool = False):
    """에이전트와의 대화 메시지 조회.
    agent_id 는 숫자 대화 id(데스크탑) 또는 yaml id 'agent_001'(원격 런처) 둘 다 허용."""
    try:
        project_path = project_manager.get_project_path(project_id)
        db_path = project_path / "conversations.db"

        if not db_path.exists():
            return {"messages": []}

        db = ConversationDB(str(db_path))
        num_id = _resolve_conv_agent_id(project_id, agent_id, db)
        if num_id is None:
            return {"messages": [], "agent_id": None}

        # 끝난 예행 문답은 예행 보관소에 있다 — 예행 목록은 보관소와 본체를 합쳐 읽는다.
        import rehearsal_store
        with (rehearsal_store.reader(str(db_path)) if rehearsal else db.get_connection()) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, from_agent_id, to_agent_id, content, message_time, images
                FROM messages
                WHERE (from_agent_id = ? OR to_agent_id = ?)
                  AND (COALESCE(contact_type, 'gui') = 'rehearsal') = ?
                  AND COALESCE(contact_type, 'gui') != 'research'
                ORDER BY message_time DESC
                LIMIT ? OFFSET ?
            """, (num_id, num_id, int(rehearsal), limit, offset))

            messages = []
            for row in cursor.fetchall():
                messages.append({
                    "id": row[0],
                    "from_agent_id": row[1],
                    "to_agent_id": row[2],
                    # 이 메시지가 해당 에이전트 발신인지 — 원격 런처가 숫자 id 를 몰라도 라벨/필터 가능하게.
                    "is_agent": (row[1] == num_id),
                    "content": row[3],
                    "timestamp": db.message_timestamp(row[4]),
                    "images": json.loads(row[5]) if row[5] else None
                })

        return {"messages": messages, "agent_id": num_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/conversations/{project_id}/{agent_id}/partners")
async def get_conversation_partners(project_id: str, agent_id: int):
    """특정 에이전트와 대화한 상대 목록"""
    try:
        project_path = project_manager.get_project_path(project_id)
        db_path = project_path / "conversations.db"

        if not db_path.exists():
            return {"partners": []}

        db = ConversationDB(str(db_path))

        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT
                    a.id,
                    a.name,
                    a.type,
                    MAX(m.message_time) as last_message_time,
                    COUNT(*) as message_count
                FROM agents a
                INNER JOIN (
                    SELECT CASE
                        WHEN from_agent_id = ? THEN to_agent_id
                        ELSE from_agent_id
                    END as partner_id,
                    message_time
                    FROM messages
                    WHERE (from_agent_id = ? OR to_agent_id = ?)
                      AND COALESCE(contact_type, 'gui') NOT IN ('rehearsal', 'research')
                ) m ON a.id = m.partner_id
                GROUP BY a.id, a.name, a.type
                ORDER BY last_message_time DESC
            """, (agent_id, agent_id, agent_id))

            partners = []
            for row in cursor.fetchall():
                partners.append({
                    "id": row[0],
                    "name": row[1],
                    "type": row[2],
                    "last_message_time": db.message_timestamp(row[3]),
                    "message_count": row[4]
                })

        return {"partners": partners}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/conversations/{project_id}/{agent_name}/undelivered")
async def get_undelivered_messages(project_id: str, agent_name: str):
    """미전달 메시지 조회 및 전달 완료 처리

    WS 타임아웃 이후 워커 스레드가 저장한 메시지를 프론트엔드에 전달
    """
    try:
        project_path = project_manager.get_project_path(project_id)
        db_path = project_path / "conversations.db"

        if not db_path.exists():
            return {"messages": []}

        db = ConversationDB(str(db_path))

        agent = db.get_agent_by_name(agent_name)
        user = db.get_agent_by_name("user")

        if not agent or not user:
            return {"messages": []}

        agent_id = agent["id"]
        user_id = user["id"]

        undelivered = db.get_undelivered_messages(agent_id, user_id)

        if undelivered:
            message_ids = [m["id"] for m in undelivered]
            db.mark_messages_delivered(message_ids)

        return {"messages": undelivered}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/conversations/{project_id}/between/{agent1_id}/{agent2_id}")
async def get_messages_between(project_id: str, agent1_id: int, agent2_id: int, limit: int = 100, offset: int = 0):
    """두 에이전트 간의 대화 메시지"""
    try:
        project_path = project_manager.get_project_path(project_id)
        db_path = project_path / "conversations.db"

        if not db_path.exists():
            return {"messages": []}

        db = ConversationDB(str(db_path))

        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, from_agent_id, to_agent_id, content, message_time, images
                FROM messages
                WHERE ((from_agent_id = ? AND to_agent_id = ?)
                   OR (from_agent_id = ? AND to_agent_id = ?))
                  AND COALESCE(contact_type, 'gui') NOT IN ('rehearsal', 'research')
                ORDER BY message_time DESC
                LIMIT ? OFFSET ?
            """, (agent1_id, agent2_id, agent2_id, agent1_id, limit, offset))

            messages = []
            for row in cursor.fetchall():
                messages.append({
                    "id": row[0],
                    "from_agent_id": row[1],
                    "to_agent_id": row[2],
                    "content": row[3],
                    "timestamp": db.message_timestamp(row[4]),
                    "images": json.loads(row[5]) if row[5] else None
                })

        return {"messages": messages}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
