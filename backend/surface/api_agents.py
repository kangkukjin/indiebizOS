"""
api_agents.py - 에이전트 관련 API
IndieBiz OS Core
"""

import uuid
import threading
from datetime import datetime
from typing import Dict, Any
from pathlib import Path

from fastapi import APIRouter, HTTPException, BackgroundTasks, Request, Body
from pydantic import BaseModel
import copy
import yaml


# ai 설정 안에서 절대 클라이언트로 내보내면 안 되는 비밀 키들
_AI_SECRET_FIELDS = ("api_key", "apiKey", "token", "access_token", "secret", "api_secret")


def _redact_agent_secrets(agent):
    """단일 에이전트 dict에서 API 키 등 비밀을 비파괴적으로 제거.

    응답 직렬화 직전에만 호출 — 원본(agents.yaml 로드본)을 건드리지 않도록 deepcopy.
    키 존재 여부는 `has_api_key` 불리언으로만 노출(UI가 '키 설정됨' 표시에 사용).
    """
    safe = copy.deepcopy(agent)
    ai = safe.get("ai")
    if isinstance(ai, dict):
        safe["has_api_key"] = bool(ai.get("api_key"))
        for field in _AI_SECRET_FIELDS:
            if field in ai:
                ai[field] = ""
    return safe


def _redact_agents_secrets(agents):
    """에이전트 목록 응답에서 민감 정보(API 키 등) 일괄 제거"""
    return [_redact_agent_secrets(a) for a in agents]

router = APIRouter()

# 매니저 인스턴스
project_manager = None

# 에이전트 런너 등기부는 agent_registry(데이터층)가 정본 — 여기서는 같은 dict 를
# 공유해 조작만 한다 (2026-08-05 감사 ⑦. 재바인딩 금지 — 항목 조작만).
from agent_registry import agent_runners, get_agent_runners  # noqa: F401


class AgentImage(BaseModel):
    base64: str
    media_type: str = "image/png"


class AgentCommand(BaseModel):
    command: str
    images: list[AgentImage] | None = None
    origin: str | None = None
    # 리허설 전용: 이 턴에서 끌 연상 회상 공급원(예: ["hippocampus"]). 같은 요청을 넣은 판과 뺀 판으로 견줄 때 쓴다.
    recall_exclude: list[str] | None = None
    # 리허설 전용: 평소 꺼 둔 공급원을 이 턴에서 켠다(예: ["hippocampus"] — 해마 자동 주입은 2026-11-29부터 꺼져 있다).
    recall_include: list[str] | None = None
    # 리허설 전용: 어느 예행 대화에서 도는가(/system-ai/chat 의 session 과 같은 계약). 생략 = 기존 예행 대화,
    # "new" = 새 예행 대화(앞선 예행 문답도 CLI 세션도 물려받지 않는다), 그 밖 = 응답의 session_id 로 받은 대화를 잇는다.
    session: str | None = None
    # True면 즉시 반환(fire-and-forget) — 영상 생성 등 수 분짜리 작업이 터널 타임아웃(524)에
    # 걸리지 않도록. 응답은 평소처럼 conversations.db에 저장되니 호출 측이 메시지를 폴링해서 받는다.
    background: bool = False


class AgentNote(BaseModel):
    note: str


class AgentRole(BaseModel):
    role: str


class AgentUpdate(BaseModel):
    name: str
    type: str = "external"
    provider: str = "anthropic"
    model: str = "claude-sonnet-4-20250514"
    api_key: str = None
    role: str = None
    allowed_tools: list = None  # deprecated (하위 호환)
    allowed_nodes: list = None  # Phase 16: IBL 노드 기반
    channel: str = None
    email: str = None
    channels: list = None


def init_manager(pm):
    """매니저 인스턴스 초기화"""
    global project_manager
    project_manager = pm


# ============ 에이전트 조회 ============

@router.get("/projects/{project_id}/agents")
async def get_project_agents(project_id: str, request: Request):
    """프로젝트의 에이전트 목록"""
    try:
        project_path = project_manager.get_project_path(project_id)
        agents_file = project_path / "agents.yaml"

        if not agents_file.exists():
            return {"agents": []}

        with open(agents_file, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f)

        agents = data.get("agents", [])

        # API 키 등 비밀은 어떤 클라이언트(데스크탑/원격 터널/폰 컴패니언 프록시)에도
        # 평문으로 내보내지 않는다. 자율주행 JS는 id/name/role만 쓰고, 데스크탑 편집
        # 폼은 비대칭 PUT(빈 키=기존 유지)이라 실제 키 없이도 동작한다.
        # is_external_request는 Host 헤더 기반이라 LAN 프록시를 놓칠 수 있어 항상 마스킹.
        agents = _redact_agents_secrets(agents)

        # 표시용 실효 모델 — per-agent yaml 모델은 폐지됨(기어가 단독 결정). 카드/설정 UI가
        # 옛 ai.provider 대신 *기어가 실제로 해소한* 모델을 보이도록 effective_model 부착.
        # _resolve_execution_config 과 동일 경로: resolve("execution", "{project}:{agent_id}")
        # → 에이전트 핀(overrides) 우선, 없으면 현재 기어의 실행 축 티어.
        try:
            from model_resolver import resolve
            for a in agents:
                aid = a.get("id")
                pin_key = f"{project_id}:{aid}" if aid else None
                d = resolve("execution", agent_id=pin_key)
                a["effective_model"] = {
                    "provider": d.get("provider"), "model": d.get("model"),
                    "tier": d.get("tier"), "source": d.get("source"),
                }
        except Exception as e:
            print(f"[api_agents] effective_model 해소 실패(무시): {e}")

        # 실행 상태 부착 — 등기부(메모리)가 진실. 화면의 runningAgents 가 이걸로 재동기화
        # 해야 백엔드 재기동 후 '실행 중' 거짓 표시 드리프트가 사라진다 (2026-08-10).
        runners = agent_runners.get(project_id, {})
        for a in agents:
            info = runners.get(a.get("id"))
            r = info.get("runner") if info else None
            a["running"] = bool(r and getattr(r, "running", False))
            # 폴링 스레드 실생존 (2026-08-15, 5라운드 감사의 관측 갭) — running 플래그는
            # 스레드가 죽어도 True 로 남을 수 있다(cancel_all 좀비 부류). 죽은 스레드와
            # 산 스레드를 구별하는 유일한 창.
            _th = getattr(r, "thread", None) if r else None
            a["thread_alive"] = bool(_th and _th.is_alive())
            # 폴링 하트비트 — thread_alive 가 "살아 있나"라면 이건 "실제로 돌고 있나".
            # 행이 걸린 스레드(alive 지만 순회 정지)까지 가르는 창.
            a["last_poll_at"] = getattr(r, "last_poll_at", None) if r else None

        return {"agents": agents}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ============ 에이전트 시작/중지 ============

@router.post("/projects/{project_id}/agents/{agent_id}/start")
async def start_agent(project_id: str, agent_id: str, background_tasks: BackgroundTasks):
    """에이전트 시작 — 구현은 agent_lifecycle.start_agent([others:agents]{op:start} 와 같은 함수)."""
    import agent_lifecycle
    try:
        return agent_lifecycle.start_agent(project_id, agent_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/projects/{project_id}/agents/{agent_id}/stop")
async def stop_agent(project_id: str, agent_id: str):
    """에이전트 중지 — 구현은 agent_lifecycle.stop_agent."""
    import agent_lifecycle
    try:
        return agent_lifecycle.stop_agent(project_id, agent_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/projects/{project_id}/agents/{agent_id}/reset-session")
async def reset_agent_session(project_id: str, agent_id: str):
    """CLI 프로바이더 세션 매핑 클리어 — 다음 호출이 fresh 세션으로 시작.

    누적된 도구 결과·resume 컨텍스트를 끊고 싶을 때 사용.
    CLI 프로바이더(claude_code·codex)가 아니면 no-op이지만 200 OK 반환 (안전).
    """
    try:
        from chat_session_service import reset_cli_session
        import asyncio
        return await asyncio.to_thread(reset_cli_session, "agent", project_id, agent_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/projects/{project_id}/cancel_all")
async def cancel_all_agents(project_id: str):
    """프로젝트의 모든 에이전트 작업 중단 (에이전트는 유지, 현재 작업만 취소)"""
    try:
        cancelled = []
        from repair_continuation import cancel_pending
        cancel_pending(project_id)

        if project_id in agent_runners:
            for agent_id, runner_info in list(agent_runners[project_id].items()):
                runner = runner_info.get("runner")
                if runner:
                    runner.cancel()
                    cancelled.append(agent_id)
            # 주의: 레지스트리를 비우지 않음 - 에이전트는 유지되고 다음 메시지를 받을 수 있어야 함

        return {"status": "cancelled", "cancelled_agents": cancelled}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/projects/{project_id}/presence")
def project_window_presence(project_id: str, body: dict = Body(default={})):
    """프로젝트 창 존재 하트비트 — 조종실 '액티브 프로젝트'가 '창 열림=활성'을 self-healing
    으로 판단하게 한다(System AI presence 와 동형). open=false 는 닫힘 beacon(즉시 부재)."""
    from thread_context import mark_project_window
    mark_project_window(project_id, bool(body.get("open", True)))
    return {"status": "ok"}


@router.post("/projects/{project_id}/stop_all")
async def stop_all_agents(project_id: str):
    """프로젝트의 모든 에이전트 완전 중지 (프로젝트 전환 시 사용)"""
    try:
        stopped = []

        if project_id in agent_runners:
            for agent_id, runner_info in list(agent_runners[project_id].items()):
                runner = runner_info.get("runner")
                if runner:
                    agent_name = runner.config.get('name', agent_id)
                    runner.stop()  # cancel()이 아닌 stop()으로 완전 중지
                    stopped.append({"agent_id": agent_id, "name": agent_name})
                    print(f"[에이전트 중지] {agent_name}")

            del agent_runners[project_id]

        return {"status": "stopped", "stopped_agents": stopped}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ============ 에이전트 명령 ============

def _command_origin(origin):
    from thread_context import REHEARSAL_ORIGINS
    if origin is not None and origin not in REHEARSAL_ORIGINS:
        raise HTTPException(status_code=400, detail="origin은 'training'만 지정할 수 있습니다.")
    return origin or "user"


def _command_owner(db, runner, agent_id, origin):
    import conversation_sessions as sessions
    owner = sessions.pair_owner(db.get_or_create_agent("user", "human"),
                                db.get_or_create_agent(runner.config.get("name", agent_id), "ai_agent"))
    return "rehearsal:" + owner if _command_origin(origin) == "training" else owner


def _open_command_turn(project_id: str, agent_id: str, runner, origin, session=None):
    """명령 턴을 작업 접수·모델 호출 전에 연다. 못 열면 409/503(없는 예행 대화는 404)이며 대화에 아무것도 남기지 않는다."""
    from conversation_db import ConversationDB
    from conversation_entry import open_turn
    if session is not None and _command_origin(origin) != "training":
        raise HTTPException(status_code=400, detail="session은 리허설(origin:'training') 명령에서만 지정합니다. "
                                                    "실제 대화의 세션은 /chat-sessions 로 엽니다.")
    db = ConversationDB(str(project_manager.get_project_path(project_id) / "conversations.db"))
    if _command_origin(origin) == "training":
        _settle_rehearsal(db.db_path)   # 앞선 예행이 남긴 글을 먼저 걷는다 — 이 턴이 대화 DB 를 직접 읽어도 보이지 않게
    return open_turn(db.db_path, "messages", _command_owner(db, runner, agent_id, origin), "agents/command",
                     session=session or None)


def _settle_rehearsal(db_path, everywhere=False):
    """끝난 예행 대화의 글을 예행 보관소로 옮긴다(rehearsal_store). 실패해도 턴을 막지 않는다 — 다음 예행 때 다시 옮긴다."""
    try:
        import rehearsal_store
        if everywhere and rehearsal_store.store_path(db_path) is not None:
            rehearsal_store.settle_all(Path(db_path).resolve().parents[2])
        else:
            rehearsal_store.settle(db_path)
    except Exception as exc:
        print(f"[예행 보관소] 옮기지 못함: {exc}")


def _run_agent_command(project_id: str, agent_id: str, runner, command: str, origin=None, *, continuation=None, images=None,
                       task_id=None, opened=None, recall_exclude=None, recall_include=None):
    """에이전트 명령 처리 코어 — 동기/백그라운드 양쪽이 공유.

    응답 텍스트를 반환하고, 사용자/AI 메시지를 conversations.db에 저장한다.
    백그라운드 경로에서는 자체 스레드에서 돌므로 스레드 컨텍스트를 여기서 설정/정리한다.
    task_id 를 주면(백그라운드 접수의 선발급) 그 작업을 쓴다 — 이미 행이 있으면 다시 만들지 않는다.
    opened 는 HTTP 입구가 미리 연 대화 턴이다. 없으면 여기서 열며, 못 열면 실행하지 않고 올린다(무소유 실행 없음).
    """
    from conversation_db import ConversationDB
    from thread_context import (set_current_agent_id, set_current_agent_name,
                                set_current_project_id, set_task_origin, set_user_input,
                                set_current_task_id, clear_called_agent, clear_all_context)
    from uuid import uuid4

    task_origin = _command_origin(origin)
    rehearsal = task_origin == "training"
    contact_type = "rehearsal" if rehearsal else "gui"
    task_id = continuation["resume_task_id"] if continuation else (task_id or f"task_{uuid4().hex}")
    db = None
    user_id = target_agent_id = None
    response_saved = False
    try:
        project_path = project_manager.get_project_path(project_id)
        agent_name = runner.config.get("name", agent_id)

        # 스레드 컨텍스트 설정 (call_agent 등에서 발신자 정보로 사용)
        set_current_agent_id(agent_id)
        set_current_agent_name(agent_name)
        set_current_project_id(project_id)
        if rehearsal:
            set_task_origin(task_origin)
        else:
            set_task_origin("user")
        from thread_context import set_recall_exclude, set_recall_include
        set_recall_exclude(recall_exclude if rehearsal else ())
        set_recall_include(recall_include if rehearsal else ())
        set_user_input(command)  # 쓰기 관문 원장·episode 조인이 읽는 행위자 칸 (WS 경로와 대칭)
        set_current_task_id(task_id)
        clear_called_agent()

        # 에피소드 로깅 — 이 엔드포인트는 원격 런처 자율주행 탭이 프로젝트 에이전트에게
        # 보내는 HTTP 경로인데, start/end 가 WebSocket 핸들러(api_websocket)에만 배선돼
        # 있어 주행기록 사각지대였다(/system-ai/chat 의 _process() 봉합과 같은 한 쌍).
        # 동기·백그라운드 모두 이 함수 한 덩어리를 한 스레드에서 지나므로 여기 한 곳이면
        # 두 경우를 다 덮는다.
        try:
            from episode_logger import EpisodeLogger
            EpisodeLogger.start_episode(agent_name, command, project_id=project_id, task_id=task_id)
        except Exception:
            pass

        # 대화 DB
        db = ConversationDB(str(project_path / "conversations.db"))
        if not db.get_task(task_id):
            db.create_task(task_id, "user@gui", contact_type, command, agent_name,
                           parent_task_id=continuation["task_id"] if continuation else None)

        # 사용자 및 에이전트 ID
        user_id = db.get_or_create_agent("user", "human")
        target_agent_id = db.get_or_create_agent(agent_name, "ai_agent")

        # 대화 턴 확보 — 사용자 메시지 저장·모델 호출보다 먼저다(2026-11-11). 과제 실행자·수리 재개는 부모 턴을 잇는다.
        import conversation_sessions as sessions
        from component_continuation import is_task
        from task_repair import scope
        own_turn = not ((is_task(continuation) or scope(continuation)) and sessions.current())
        owner = _command_owner(db, runner, agent_id, origin)
        if own_turn and opened is None:
            opened = sessions.open_turn(db.db_path, "messages", owner)

        # 히스토리 로드
        # 새로 연 예행 대화면 그 대화의 문답만 읽고 그 대화에 저장한다(아직 턴 범위 밖이라 연 턴을 건넨다).
        fresh = sessions.rehearsal_session(db.db_path, opened[1] if opened else None) if rehearsal else None
        history = db.get_history_for_ai(target_agent_id, user_id, rehearsal=rehearsal, rehearsal_session=fresh)

        # 사용자 메시지 저장
        if not continuation:
            db.save_message(user_id, target_agent_id, command, images=images, contact_type=contact_type,
                            rehearsal_session=fresh)

        # AI 응답 생성 — 인지 파이프라인 제너레이터를 drain 하는 블로킹 어댑터.
        #
        # ★2026-08-25 합류: 여기는 폰 원격런처 자율주행 탭이 프로젝트 에이전트에게 말을 거는
        # **사람의 채팅 표면**인데, 사람 표면 중 혼자만 cognitive_stream 을 우회해
        # process_message_with_history 를 직접 불렀다. 그래서 이 표면의 턴은 태그가 읽히는
        # 자리(cognitive_consciousness._tag_override)를 아예 지나지 않아 REPAIR 분류·의식
        # 각성·모델 승격·RED 그랜트가 통째로 없었다 — 실측 ep1915: '…고쳐줘. #repair' 인데
        # 런타임 로그에 [무의식] 분류 0줄, 그랜트 미발급으로 [self:edit] 이 RED 에 거절됐다.
        # 사용자는 태그를 붙였는데 그 표면에는 태그를 읽는 코드가 없었던 것.
        #
        # 헌법(2026-08-05, 커밋 6caa2ea)이 origin='user' 진입점 넷 중 하나로 이미 지목한
        # 표면이다("에이전트 명령 HTTP"). WS×2·/system-ai/chat 과 같은 드라이버로 합류시킨다.
        # 기어 동기화도 파이프라인 0단계라 여기서 따로 부르지 않는다.
        from agent_pipeline import drain_stream
        from repair_continuation import resume_context, cancelled as repair_cancelled
        # HTTP도 같은 대화의 후속 턴과 과제 실행자 소유권을 연결한다.
        from contextlib import nullcontext
        turn_scope = (sessions.owned_turn(db.db_path, "messages", owner, task_id, opened) if own_turn
                      else nullcontext(sessions.current()))
        with turn_scope:
            result = drain_stream(runner.cognitive_stream(
                command, history, images=images, agent_name=agent_name,
                extra_role=resume_context(continuation) if continuation and not is_task(continuation) else "",
                cancel_check=(lambda: repair_cancelled(continuation)) if continuation else None,
                utterance_author="owner"))
        response = result.get("final") or result.get("error") or ""

        # AI 응답 저장
        db.save_message(target_agent_id, user_id, response, contact_type=contact_type, rehearsal_session=fresh)
        response_saved = True
        task = db.get_task(task_id) or {}
        if result.get("error") or result.get("cancelled"):
            with db.get_connection() as conn:
                conn.execute("UPDATE tasks SET status=?, result=?, completed_at=CURRENT_TIMESTAMP WHERE task_id=?",
                             ("failed" if result.get("error") else "cancelled", response, task_id))
                conn.commit()
        elif not task.get("pending_delegations"):
            db.complete_task(task_id, response)
        else:
            # 모델 응답과 소유한 자식의 완료는 별개다. 마지막 자식이 부모를
            # 마감할 수 있도록 응답을 봉인한다(상주 위임만 있으면 기존 경로).
            from task_worker_store import defer_completion
            defer_completion(db.db_path, task_id, response)
        if continuation:
            from thread_context import get_goal_eval_outcome
            return {"response": response, "evaluation": get_goal_eval_outcome(),
                    "cancelled": result.get("cancelled"), "error": result.get("error")}
        return response
    except Exception as exc:
        if opened is not None:
            import conversation_sessions as _sessions
            _sessions.abandon_turn(opened, exc)  # 턴 범위에 들어가기 전의 실패도 실행 중 표시를 남기지 않는다
        if db is not None:
            from logging_utils import mask_secrets
            import conversation_sessions as _sessions
            error = mask_secrets(str(exc))
            # 턴을 열지 못한 요청은 실행되지 않았다 — 진행 중인 다른 턴의 대화에 실패 글을 끼워 넣지 않는다.
            refused = isinstance(exc, _sessions.TurnUnavailable)
            with db.get_connection() as conn:
                conn.execute("UPDATE tasks SET status='failed', result=?, completed_at=CURRENT_TIMESTAMP WHERE task_id=?",
                             (error, task_id))
                # 백그라운드 명령의 호출자는 대화 폴링으로 응답을 받는다.
                # 실패 상태와 사용자에게 보일 응답을 같은 트랜잭션에 남긴다.
                if user_id is not None and target_agent_id is not None and not response_saved and not refused:
                    conn.execute("INSERT INTO messages (from_agent_id, to_agent_id, content, contact_type) "
                                 "VALUES (?, ?, ?, ?)",
                                 (target_agent_id, user_id,
                                  "요청 처리 중 오류가 발생해 작업이 중단되었습니다.\n" + error, contact_type))
                conn.commit()
        raise
    finally:
        try:
            from episode_logger import EpisodeLogger
            EpisodeLogger.end_episode()
        except Exception:
            pass
        finally:
            clear_all_context()
            if rehearsal and db is not None:
                # 이 예행의 문답과, 예행 중 다른 프로젝트 에이전트와 주고받은 문답까지 보관소로 옮긴다.
                _settle_rehearsal(db.db_path, everywhere=True)


@router.post("/projects/{project_id}/agents/{agent_id}/command")
def send_agent_command(project_id: str, agent_id: str, cmd: AgentCommand):
    # ★ 동기(def) 엔드포인트로 둔다 (async 아님). _run_agent_command 는 LLM 파이프라인 전체를
    # 동기로 블로킹한다. async 로 두면 수 분짜리 작업이 이벤트 루프를 통째로 막아, 같은 백엔드의
    # 다른 요청(NAS 파일 탐색 등)이 그동안 처리되지 못한다. def 로 두면 FastAPI 가 스레드풀에서
    # 실행해 루프가 자유로워진다(시스템 AI /system-ai/chat 과 같은 설계).
    """에이전트에게 명령 전송.

    cmd.background=True 면 즉시 반환하고 별도 스레드에서 처리한다(폰 원격런처용 — 영상 생성 등
    수 분짜리 작업이 Cloudflare 터널 100초 타임아웃에 걸려 524가 뜨던 문제 해결). 응답은
    평소처럼 conversations.db에 저장되므로 호출 측이 메시지를 폴링해서 받아간다.
    """
    _command_origin(cmd.origin)  # 백그라운드 접수 전에 거절한다.
    if (cmd.recall_exclude or cmd.recall_include) and cmd.origin != "training":
        raise HTTPException(status_code=400,
                            detail="recall_exclude·recall_include는 리허설(origin:'training') 명령에서만 지정합니다.")
    probe_args = {**({"recall_exclude": list(cmd.recall_exclude)} if cmd.recall_exclude else {}),
                  **({"recall_include": list(cmd.recall_include)} if cmd.recall_include else {})}
    # 에이전트 실행 중인지 확인 — 두 경로 모두 즉시 검증해서 빠른 피드백을 준다
    if project_id not in agent_runners or agent_id not in agent_runners[project_id]:
        raise HTTPException(status_code=400, detail="에이전트가 실행 중이 아닙니다.")

    runner_info = agent_runners[project_id][agent_id]
    runner = runner_info.get("runner")

    if not runner or not runner.ai:
        raise HTTPException(status_code=400, detail="에이전트 AI가 준비되지 않았습니다.")

    image_args = {"images": [image.model_dump() for image in cmd.images]} if cmd.images else {}
    # 대화 턴을 먼저 연다(2026-11-11): 실행 중인 턴이 있으면 409, 저장소 장애면 503 — 작업 접수·모델 호출 전이다.
    opened = _open_command_turn(project_id, agent_id, runner, cmd.origin, cmd.session)
    # 리허설 턴이 돈 예행 대화. 같은 대화를 이으려면 다음 명령의 session 에 싣는다(실제 대화의 응답 꼴은 그대로다).
    rehearsal_ref = {"session_id": opened[1].session_id} if cmd.origin == "training" else {}
    from conversation_entry import abandon
    if cmd.background:
        # 작업 선발급(2026-10-05): 접수증에 task_id·status_url 을 싣는다. 실행 전에 행을 남겨
        # 즉시 조회가 되고, 워커의 예외는 _run_agent_command 가 failed 로 기록한다.
        task_id = f"task_{uuid.uuid4().hex}"
        try:
            from conversation_db import ConversationDB
            project_path = project_manager.get_project_path(project_id)
            db = ConversationDB(str(project_path / "conversations.db"))
            db.create_task(task_id, "user@gui", "rehearsal" if cmd.origin == "training" else "gui",
                           cmd.command, runner.config.get("name", agent_id))
        except Exception as exc:
            abandon(opened, exc)
            raise HTTPException(status_code=500, detail=f"작업 접수 실패: {exc}")

        def _worker():
            try:
                _run_agent_command(project_id, agent_id, runner, cmd.command, cmd.origin, task_id=task_id,
                                   opened=opened, **image_args, **probe_args)
            except Exception:
                import traceback
                traceback.print_exc()
        try:
            threading.Thread(target=_worker, daemon=True).start()
        except Exception as exc:
            abandon(opened, exc)
            raise HTTPException(status_code=503, detail="작업 실행기를 시작하지 못했습니다.") from exc
        from delegation_tasks import status_url
        return {"status": "started", "accepted": True, "task_id": task_id, "state": "queued",
                "task_ref": {"owner": project_id, "task_id": task_id},
                "status_url": status_url(project_id, task_id, agent_id), **rehearsal_ref}

    try:
        response = _run_agent_command(project_id, agent_id, runner, cmd.command, cmd.origin, opened=opened,
                                      **image_args, **probe_args)
        return {"response": response, **rehearsal_ref}
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/projects/{project_id}/agents/{agent_id}/tasks/{task_id}")
def get_agent_task(project_id: str, agent_id: str, task_id: str, wait: int = 0):
    """접수한 작업의 상태·결과 조회 (2026-10-05). 실행을 만들지 않는 GET.

    경로의 agent 를 믿지 않고 저장된 delegated_to 와 대조한다(id 또는 이름). wait 는 서버 상한
    (delegation_tasks.HTTP_WAIT_MAX)으로 제한된 대기. 결과 전문은 종료 상태에서만."""
    from delegation_tasks import HTTP_WAIT_MAX, get_task_row, missing_explanation, task_view, wait_for_task
    try:
        project_path = project_manager.get_project_path(project_id)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=f"프로젝트를 찾을 수 없습니다: {exc}")
    names = {agent_id}
    try:
        agents_file = project_path / "agents.yaml"
        if agents_file.exists():
            with open(agents_file, 'r', encoding='utf-8') as f:
                for agent in (yaml.safe_load(f) or {}).get("agents", []) or []:
                    if agent.get("id") == agent_id or agent.get("name") == agent_id:
                        names |= {agent.get("id"), agent.get("name")}
    except Exception:
        pass
    runner_info = (agent_runners.get(project_id) or {}).get(agent_id) or {}
    runner = runner_info.get("runner")
    if runner is not None:
        names |= {runner.config.get("id"), runner.config.get("name")}
    if agent_id == "-":
        # scope:task receipts use a worker session, not a configured agent.
        # The placeholder is valid only for a persisted worker, never a wildcard
        # granting access to another configured agent's task.
        row = get_task_row(project_id, task_id)
        if row and row.get("worker_session") and row["worker_session"] == row.get("delegated_to"):
            names.add(row["worker_session"])
    bounded = max(0, min(int(wait or 0), HTTP_WAIT_MAX))
    view = wait_for_task(project_id, task_id, bounded, agent_id) if bounded else task_view(project_id, task_id, agent_id)
    if view is None:
        # 404 '기록 없음' 과 410 '종료 후 소실'(보존 기간 지나 묘비만 남음)을 가른다 — L84-2.
        missing, text = missing_explanation(project_id, task_id, names)
        raise HTTPException(status_code=410 if missing == "lost" else 404, detail=text)
    if view.get("delegated_to") not in names:
        raise HTTPException(status_code=404, detail=f"작업을 찾을 수 없습니다: {task_id}")
    return view


# ============ 에이전트 노트/역할 ============

def _agent_text(project_id, agent_id, kind, *, text=None, missing_ok=False):
    import agent_lifecycle
    try:
        return agent_lifecycle.text_record(
            project_id, agent_id, kind, text=text,
            project_path=project_manager.get_project_path(project_id))
    except (KeyError, agent_lifecycle.AgentConfigMissingError) as exc:
        if missing_ok:
            return {kind: ""}
        raise HTTPException(status_code=404, detail=str(exc))
    except agent_lifecycle.AgentConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/projects/{project_id}/agents/{agent_id}/note")
async def get_agent_note(project_id: str, agent_id: str):
    record = _agent_text(project_id, agent_id, "note", missing_ok=True)
    return {"note": record["note"]}


@router.put("/projects/{project_id}/agents/{agent_id}/note")
async def save_agent_note(project_id: str, agent_id: str, note_data: AgentNote):
    _agent_text(project_id, agent_id, "note", text=note_data.note)
    return {"status": "saved"}


@router.get("/projects/{project_id}/agents/{agent_id}/role")
async def get_agent_role(project_id: str, agent_id: str):
    return _agent_text(project_id, agent_id, "role")


@router.put("/projects/{project_id}/agents/{agent_id}/role")
async def update_agent_role(project_id: str, agent_id: str, role_data: AgentRole):
    record = _agent_text(project_id, agent_id, "role", text=role_data.role)
    return {"status": "saved", "agent_name": record["agent_name"]}


# ============ 에이전트 CRUD ============

@router.post("/projects/{project_id}/agents")
async def create_agent(project_id: str, agent_data: AgentUpdate):
    """새 에이전트 생성 — 구현은 agent_lifecycle.create_agent([others:agents]{op:create} 와 같은 함수)."""
    import agent_lifecycle
    try:
        new_agent = agent_lifecycle.create_agent(project_id, agent_data.name, type=agent_data.type, role=agent_data.role,
                                                 allowed_nodes=agent_data.allowed_nodes, allowed_tools=agent_data.allowed_tools,
                                                 channel=agent_data.channel, email=agent_data.email)
        return {"status": "created", "agent": _redact_agent_secrets(new_agent)}
    except agent_lifecycle.AgentConflictError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class RoleDescriptions(BaseModel):
    descriptions: dict


@router.put("/projects/{project_id}/agents/role-descriptions")
async def update_role_descriptions(project_id: str, data: RoleDescriptions):
    """에이전트 역할 설명 일괄 업데이트"""
    try:
        project_path = project_manager.get_project_path(project_id)
        agents_file = project_path / "agents.yaml"

        if not agents_file.exists():
            raise HTTPException(status_code=404, detail="에이전트 설정을 찾을 수 없습니다.")

        with open(agents_file, 'r', encoding='utf-8') as f:
            yaml_data = yaml.safe_load(f)

        updated_agents = []
        for agent in yaml_data.get("agents", []):
            agent_name = agent.get("name")
            if agent_name in data.descriptions:
                agent["role_description"] = data.descriptions[agent_name]
                updated_agents.append(agent_name)

        with open(agents_file, 'w', encoding='utf-8') as f:
            yaml.dump(yaml_data, f, allow_unicode=True, default_flow_style=False)

        return {"status": "updated", "updated_agents": updated_agents}

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/projects/{project_id}/agents/{agent_id}")
async def update_agent(project_id: str, agent_id: str, agent_data: AgentUpdate):
    """에이전트 업데이트(이름 바꾸기 포함) — 구현은 agent_lifecycle.update_agent."""
    import agent_lifecycle
    try:
        agent_lifecycle.update_agent(project_id, agent_id, name=agent_data.name, type=agent_data.type, role=agent_data.role,
                                     allowed_nodes=agent_data.allowed_nodes, allowed_tools=agent_data.allowed_tools,
                                     channel=agent_data.channel, email=agent_data.email)
        return {"status": "updated", "agent_id": agent_id}
    except agent_lifecycle.AgentConflictError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/projects/{project_id}/agents/{agent_id}")
async def delete_agent(project_id: str, agent_id: str):
    """에이전트 삭제 — 구현은 agent_lifecycle.delete_agent(러너가 돌고 있으면 먼저 중지)."""
    import agent_lifecycle
    try:
        agent_lifecycle.stop_agent(project_id, agent_id)
        name = agent_lifecycle.delete_agent(project_id, agent_id)
        return {"status": "deleted", "agent_id": agent_id, "name": name}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except agent_lifecycle.AgentConflictError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
