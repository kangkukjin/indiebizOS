"""
api_system_ai.py - 시스템 AI 대화 API
IndieBiz OS Core

시스템 AI는 IndieBiz의 관리자이자 안내자입니다:
- 첫 실행 시 사용법 안내
- 도구 패키지 분석, 설치, 제거
- 에이전트 생성, 수정, 삭제 도움
- 오류 진단 및 해결

모듈화:
- system_ai_core.py: AI 에이전트 생성, 메시지 처리, 의식 통합, 설정
- system_ai_tools.py: 도구 정의, 프로젝트 에이전트/이벤트/스위치 실행
- system_ai_plans.py: 플랜 레지스트리, 플랜/스케줄 실행
"""

import asyncio
import json
import os
import re
import base64
import threading
from pathlib import Path
from typing import Dict, Any, Optional, List
from datetime import datetime

from fastapi import APIRouter, HTTPException, Body
from pydantic import BaseModel

# 메모리 관련
from system_ai_memory import (
    load_user_profile,
    save_conversation,
    get_recent_conversations,
    get_conversation_image_paths,
    get_history_for_ai,
    get_memory_context,
    save_memory,
    get_memories
)
# 시스템 문서 관련
from system_docs import (
    read_doc,
    init_all_docs
)

# === 하위 모듈 re-export (기존 import 호환성 유지) ===
from system_ai_core import (
    load_system_ai_config,
    save_system_ai_config,
    create_system_ai_agent,
    get_system_ai_runner,
    process_system_ai_message,
    execute_system_tool,
    get_system_prompt,
    get_anthropic_tools,
    get_all_system_ai_tools,
    SYSTEM_AI_CONFIG_PATH,
    DATA_PATH,
    BACKEND_PATH,
)

from system_ai_tools import (
    _execute_list_project_agents,
    _execute_call_project_agent,
    _execute_manage_events,
    _execute_list_switches,
)

from system_ai_plans import (
    register_plan_step,
    on_agent_plan_step_complete,
    _execute_schedule,
    _execute_create_plan,
    _update_plan_status,
    _parse_plan_steps,
    _execute_plan,
)

router = APIRouter()


@router.post("/system-ai/presence")
def system_ai_presence(body: dict = Body(default={})):
    """System AI 대화창 존재 하트비트. 조종실 '액티브 프로젝트'가 "창 열림=활성"을
    판단하는 신호 — SystemAIView 가 열려 있는 동안 주기적으로 부른다. open=false 는
    닫힘 즉시 부재 처리(창 닫기 beacon)."""
    from thread_context import mark_sysai_window
    mark_sysai_window(bool(body.get("open", True)))
    return {"ok": True}


# 시스템 AI 역할 파일 경로
SYSTEM_AI_ROLE_PATH = DATA_PATH / "system_ai_role.txt"
# 포식 브라우저 역할 프롬프트 — 실행 에이전트에 "가볼 만한 링크를 나열하라"를 덧대는 표면별 역할.
# 매 요청마다 읽어 편집이 바로 반영된다(계기판 설정에서 이 파일을 고치는 미래를 위한 이음매).
FORAGE_ROLE_PATH = DATA_PATH / "forage_role.txt"
# 포식 가이드 — 포식 브라우저 *전용*의 **자기완결** 단일 가이드: 검색법(키워드·소스·언어·지어내지마라)
# + 포식 문법(깊이 상한·후보=가설·사냥판) + 웹 랜드마크 지도를 모두 담는다. 포식=정의상 항상 웹검색이라
# forage_chat 이 *항상 주입*. 일반 에이전트의 "끝까지 답하라"와 상충하므로 guide_db 엔 등록하지 않는다.
# (일반 에이전트의 검색 기본기는 별도 web_search.md 를 read_guide 로 읽는 경로가 담당 — 무영향.) 매 요청 read=라이브.
FORAGE_SEARCH_GUIDE_PATH = DATA_PATH / "guides" / "forage_search.md"
# 웹 랜드마크 지도(비액션 출처) — web_search.md·forage_search.md 가 공유하는 단일 소스. 포식은 이 파일을
# 포식 가이드 뒤에 항상 이어 붙이고(약한 모델은 read_guide 로 못 당김), 일반 에이전트는 read_guide("웹 랜드마크")로 읽는다.
WEB_LANDMARKS_GUIDE_PATH = DATA_PATH / "guides" / "web_landmarks.md"


# ============ Pydantic 모델 ============

class ImageData(BaseModel):
    base64: str
    media_type: str


class ChatMessage(BaseModel):
    message: str
    context: Optional[Dict[str, Any]] = None
    images: Optional[List[ImageData]] = None
    # True면 즉시 반환(fire-and-forget) — 수 분짜리 작업이 터널 타임아웃(524)에 걸리지 않도록.
    # 응답/위임결과는 평소처럼 대화 로그에 저장되니 호출 측이 메시지를 폴링해서 받는다.
    background: bool = False
    # "training" = 리허설(상상행동·긴문장 훈련의 시스템 AI 실행). 에피소드·건강 원장에서 실사용과 갈리고,
    # 대화는 rehearsal 스레드·별도 CLI 세션에 남으며 증류와 RED 수리 그랜트는 없다. 생략 = 주인의 직접 명령.
    origin: Optional[str] = None


class ChatResponse(BaseModel):
    response: str
    timestamp: str
    provider: str
    model: str
    # 접수증(2026-10-05): background 접수도 동기 응답도 같은 task 를 가리킨다. 조회는 status_url.
    task_id: Optional[str] = None
    state: Optional[str] = None
    status_url: Optional[str] = None


class SteerMessage(BaseModel):
    """턴 중 조향 — 돌고 있는 작업에 멈추지 않고 지시를 밀어 넣는다 (steer_inbox 참조)."""
    message: str
    agent_id: str = "system_ai"
    task_id: Optional[str] = None


@router.post("/system-ai/steer")
async def steer(req: SteerMessage):
    """조향 접수. 다음 도구 결과에 부록으로 배달된다 — 도구를 더 부르지 않는 턴이면
    공통 종료 경계가 추가 실행으로 이어받는다. 접수 즉시 반환한다."""
    from steer_inbox import post, resolve_task
    try:
        task_id = await asyncio.to_thread(resolve_task, req.agent_id or "system_ai", req.task_id)
        pending = await asyncio.to_thread(post, req.agent_id or "system_ai", req.message, task_id, require_active=True)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if pending == 0:
        raise HTTPException(status_code=400, detail="빈 조향 메시지")
    return {"accepted": True, "pending": pending, "task_id": task_id,
            "note": "다음 도구 결과 또는 응답 종료 뒤 이어지는 실행에 전달됩니다. 실패·취소 시 미처리 상태로 보존됩니다."}


class PromptConfigUpdate(BaseModel):
    selected_template: Optional[str] = None


class RolePromptUpdate(BaseModel):
    content: str


# ============ 시스템 문서 초기화 플래그 ============
_docs_initialized = False

# 응답 본문 속 이미지 파일 경로 (claude_code 경로의 tool_images 폴백 수확용)
_IMG_PATH_RE = re.compile(r"/[^\s`'\"()\[\]]+\.(?:png|jpe?g)", re.IGNORECASE)


def _images_from_response_paths(text: str, since_ts: float, cap: int = 2) -> list:
    """응답 텍스트에서 이 턴에 만들어진 이미지 파일을 수확 → [{base64, media_type}].

    claude_code(아웃오브프로세스) 실행 경로는 도구 결과가 CLI 로 텍스트만 오가서
    image_data 봉투 수확(get_last_tool_images)이 항상 빈다 — 대신 AI 가 응답에 적는
    결과 경로(예: data/outputs/gemini_image_x.png)를 읽어 채팅에 그림으로 싣는다.
    이 턴 시작 이후 mtime 인 실존 파일만(과거 산출물 재수확 방지), 5MB 상한."""
    out = []
    if not text:
        return out
    for p in dict.fromkeys(_IMG_PATH_RE.findall(text)):
        if len(out) >= cap:
            break
        try:
            f = Path(p)
            if not f.is_file() or f.stat().st_mtime < since_ts - 5:
                continue
            raw = f.read_bytes()
            if len(raw) > 5_000_000:
                continue
            media_type = "image/jpeg" if f.suffix.lower() in (".jpg", ".jpeg") else "image/png"
            out.append({"base64": base64.b64encode(raw).decode(), "media_type": media_type})
        except Exception:
            continue
    return out


# ============ 채팅 API ============

def _owned_turn(owner: str, task_id: str, opened=None):
    """HTTP 채팅 턴의 대화 소유권(79회차 L79-1) — 같은 소유자('system_ai'/'rehearsal') 세션의 턴 안에서만 실행해
    영수증과 작업 연결의 소유권을 보존한다. 턴을 못 열면 무소유로 실행하지 않는다(conversation_entry.open_turn 이 409/503)."""
    import conversation_sessions as sessions
    from system_ai_memory import MEMORY_DB_PATH
    return sessions.owned_turn(MEMORY_DB_PATH, "conversations", owner, task_id, opened)


@router.post("/system-ai/chat", response_model=ChatResponse)
def chat_with_system_ai(chat: ChatMessage):
    # ★ 동기(def) 엔드포인트로 둔다 (async 아님). process_system_ai_message 는 LLM
    # 파이프라인 전체를 동기로 블로킹한다. async 로 두면 이벤트 루프를 통째로 막아,
    # claude_code(아웃오브프로세스) 프로바이더가 MCP→HTTP 로 같은 백엔드 /ibl/execute
    # 로 재진입할 때 루프가 막혀 처리되지 못한다(자기 데드락) → mcp urllib 120초
    # 타임아웃 후에야 풀려 에이전트가 "타임아웃 실패"로 오판한다(예: [limbs:phone]
    # 포워드가 폰에 닿질 못함). def 로 두면 FastAPI 가 스레드풀에서 실행해 루프가
    # 자유로워지고 재진입 /ibl/execute 가 동시 처리된다. set_current_task_id 등은
    # threading.local 이라 엔드포인트 전체가 한 워커 스레드에서 돌아야 일관된다.
    """
    시스템 AI와 대화

    **통합 아키텍처**: AIAgent 클래스를 사용하여 프로젝트 에이전트와
    동일한 프로바이더 코드를 공유합니다. 모든 프로바이더(Anthropic, OpenAI,
    Google, Ollama)가 자동으로 지원됩니다.

    **태스크 기반 처리**: 시스템 AI도 태스크를 생성하고 위임 체인을 지원합니다.
    - 위임이 없으면 → 즉시 응답
    - 위임이 있으면 → "위임 중" 응답, 결과는 WebSocket으로 전송
    """
    import uuid
    from thread_context import set_current_task_id, clear_current_task_id, did_call_agent, clear_called_agent
    from system_ai_memory import create_task as create_system_ai_task
    from episode_logger import EpisodeLogger

    global _docs_initialized

    from thread_context import REHEARSAL_ORIGINS
    if chat.origin is not None and chat.origin not in REHEARSAL_ORIGINS:
        raise HTTPException(status_code=400, detail="origin은 'training'만 지정할 수 있습니다(생략 = 주인의 직접 명령).")
    rehearsal = chat.origin is not None
    conv_thread = "rehearsal" if rehearsal else "system_ai"
    conv_source = "rehearsal" if rehearsal else None

    config = load_system_ai_config()

    if not config.get("enabled", True):
        raise HTTPException(status_code=400, detail="시스템 AI가 비활성화되어 있습니다.")

    api_key = config.get("apiKey", "")
    provider = config.get("provider", "anthropic")
    model = config.get("model", "claude-sonnet-4-20250514")

    # ★provider 를 보고 판정 — claude_code(중앙 OAuth)·ollama 는 키가 원래 없다(model_resolver).
    from model_resolver import provider_needs_api_key
    if not api_key and provider_needs_api_key(provider):
        raise HTTPException(status_code=400,
                            detail=f"API 키가 설정되지 않았습니다({provider}). 설정에서 API 키를 입력해주세요.")

    # 시스템 문서 초기화 (서버 시작 후 최초 1회만)
    if not _docs_initialized:
        init_all_docs()
        _docs_initialized = True

    # 작업 선발급(2026-10-05): 실행을 시작하기 **전에** task 를 영속 저장한다 — background 접수증이
    # 돌려주는 task_id 로 즉시 조회할 수 있고, 워커가 시작 전에 죽어도 실패 상태를 남길 자리가 있다.
    # 대화 턴을 먼저 연다(2026-11-11): 못 열면 작업도 만들지 않고 409/503 으로 끝낸다 — 모델 호출·원격 제출 전이다.
    from conversation_entry import open_turn, abandon
    import system_ai_memory as _memory
    _memory.init_memory_db()
    opened = open_turn(_memory.MEMORY_DB_PATH, "conversations", conv_thread, "system-ai/chat")
    task_id = f"task_sysai_{uuid.uuid4().hex[:8]}"
    ws_client_id = chat.context.get("ws_client_id") if chat.context else None
    try:
        create_system_ai_task(task_id=task_id, requester="user@gui", requester_channel="gui",
                              original_request=chat.message, delegated_to="system_ai", ws_client_id=ws_client_id)
    except Exception as exc:
        abandon(opened, exc)
        raise
    from delegation_tasks import SYSTEM_OWNER, status_url as _status_url
    _url = _status_url(SYSTEM_OWNER, task_id)

    def _process() -> str:
        # 턴과 그 뒤의 마감(작업 닫기)을 한 수명으로 쥔다 — 이 작업으로 오는 자식 보고는 그동안 러너가 붙들어 둔다(29회차 L29-1).
        # 대화 소유권(79회차 L79-1): 이 HTTP 턴도 같은 소유자 세션의 턴으로 열어 영수증·작업 연결이 닿게 한다.
        from steer_inbox import turn_hold
        with turn_hold(task_id):
            with _owned_turn(conv_thread, task_id, opened):
                response, completed = _process_turn()
            # 완료 조회 직후의 후속 턴이 저장된 답변과 해제된 소유권을 함께 보게 한다.
            # 위임 중인 작업의 완료는 기존 자식 결과 처리자가 소유한다.
            if completed:
                from system_ai_memory import complete_task
                complete_task(task_id, response)
            return response

    def _process_turn() -> tuple[str, bool]:
        """LLM 처리 + 대화 저장. 스레드 컨텍스트(threading.local)가 필요하므로
        동기/백그라운드 모두 이 함수 한 덩어리를 한 스레드에서 실행한다. 응답 텍스트를 반환하고
        (위임 없을 때) assistant 메시지를 대화 로그에 저장한다. 위임이면 최종 결과는
        system_ai_runner._finalize_task() 가 따로 저장한다."""
        set_current_task_id(task_id)
        clear_called_agent()
        # 원격 런처 자율주행 탭 채팅 = 사람의 직접 명령 (RED 수리 그랜트 전제조건)
        from thread_context import set_task_origin, clear_task_origin
        set_task_origin(chat.origin if rehearsal else "user")
        # 진행 수신자(2026-10-28, 긴문장 100회차 L100-5): IBL 진행 신고(ibl_progress report_step/beat)는 WS 채팅만 받았다 —
        # 이 HTTP 턴(원격 런처 자율주행 탭·조종실·훈련 표식 경로)도 _owned_turn 으로 열린 자기 턴의 progress 칸에 받는다.
        _sink = _binding = None
        try:
            import conversation_sessions as _sessions
            from supervision_bus import register_progress_sink
            _binding = _sessions.current()
            _sink = _sessions.progress_sink(_binding) if _binding and _binding.turn_id else None
            if _sink:
                register_progress_sink(task_id, _sink)
        except Exception:
            _sink = None   # 수신자 설치 실패가 턴을 깨지 않는다(진행 표시는 best-effort)
        # 에피소드 로깅 — /system-ai/chat 는 원격 런처 자율주행 탭이 타는 HTTP 경로인데,
        # 그동안 start/end 가 WebSocket 핸들러(api_websocket)에만 배선돼 있어 주행기록
        # 사각지대였다(forage_chat 선례와 같은 한 쌍). 동기·백그라운드 모두 _process()
        # 한 덩어리를 한 스레드에서 지나므로 여기 한 곳이면 두 경우를 다 덮는다.
        try:
            EpisodeLogger.start_episode("system_ai", chat.message)
        except Exception:
            pass
        try:
            # 최근 대화 히스토리 로드 (조회 + 역할 매핑 + Observation Masking 통합)
            history = get_history_for_ai(limit=7, thread=conv_thread)

            # 이미지 데이터 변환
            images_data = None
            if chat.images:
                images_data = [{"base64": img.base64, "media_type": img.media_type} for img in chat.images]

            # 사용자 메시지 저장 (이미지 포함)
            user_conv_id = save_conversation("user", chat.message, source=conv_source, images=images_data)

            # 첨부 사진의 파일 경로를 메시지에 동봉 — 비전(blob)으로는 '보이지만',
            # 편집·변형 핸들러([engines:image_gemini] input_image 등)에 넘기려면 경로가
            # 필요하다. save_conversation 이 방금 떨군 파일 경로를 진실 소스에서 읽는다
            # (강의 창 materials/ 영속 저장 → user_image_path 선례).
            ai_message = chat.message
            if images_data:
                try:
                    saved_paths = get_conversation_image_paths(user_conv_id)
                except Exception:
                    saved_paths = []
                if saved_paths:
                    ai_message += (
                        "\n\n[첨부 사진 파일: " + ", ".join(saved_paths)
                        + " — 사진 편집·변형 요청이면 이 경로를 input_image 로 쓰세요]"
                    )

            # AIAgent를 사용한 통합 처리 (모든 프로바이더 자동 지원)
            import time as _time
            _turn_start = _time.time()
            response_text, tool_images = process_system_ai_message(
                message=ai_message,
                history=history,
                images=images_data,
                utterance_author="owner",
            )
            if not tool_images:
                # claude_code 경로 폴백 — 응답에 적힌 이 턴 산출 이미지 경로를 수확
                tool_images = _images_from_response_paths(response_text, _turn_start)

            delegated = did_call_agent()
            if not delegated:
                # claude_code(아웃오브프로세스) 경로: cross 위임이 MCP→HTTP 재진입 스레드에서
                # 실행돼 set_called_agent 가 이 스레드의 threading.local 에 안 찍힌다 →
                # DB pending_delegations 로 최종 확인 (WS 핸들러의 3단 감지와 같은 폴백).
                try:
                    from system_ai_memory import get_task as _get_task
                    _t = _get_task(task_id)
                    delegated = bool(_t and (_t.get('pending_delegations') or 0) > 0)
                except Exception:
                    pass
            try:
                # 원장이 있으면 원장이 정한다(29회차 L29-1): 기다릴 보고가 남았으면 위임 중, 이 턴이 자식 결과를 모두
                # 읽어 갔으면(같은 턴의 [self:task] wait) 뒤따르는 통지는 할 일이 없으니 지금 닫는다.
                from system_ai_memory import awaited_child_reports
                _awaited = awaited_child_reports(task_id)
                if _awaited:
                    delegated = bool(_awaited["pending"] or _awaited["uncollected"])
            except Exception as _ledger_err:
                print(f"[시스템 AI] 위임 원장 확인 실패(계속): {_ledger_err}")
            if delegated:
                # 위임이 발생함 → 결과는 나중에 _finalize_task 가 저장(폴링/WebSocket이 회수)
                return (f"[위임 중] 프로젝트 에이전트에게 작업을 위임했습니다. 결과는 잠시 후 도착합니다.\n\n{response_text}", False)

            # 원문 저장 실패를 succeeded로 굳히지 않는다. 완료 공개는 턴 마감 뒤 _process에서 한다.
            save_conversation("assistant", response_text, source=conv_source, images=tool_images)
            return response_text, True
        finally:
            if _sink:
                try:
                    from supervision_bus import unregister_progress_sink
                    unregister_progress_sink(task_id, _sink)
                    _sessions.clear_progress(_binding)
                except Exception:
                    pass
            clear_current_task_id()
            clear_called_agent()
            try:
                EpisodeLogger.end_episode()
            except Exception:
                pass
            if rehearsal:
                # 파이프라인은 리허설 출처를 턴 끝까지 남긴다(에피소드 마감·증류 판정이 읽는다) — 여기서 걷는다.
                clear_task_origin()

    def _record_failure(exc: BaseException):
        """백그라운드·동기 공통: 예외를 작업 조회에서 보이게 남긴다(서버 traceback 만 남던 경로 폐지).
        옛 클라이언트(메시지 폴링)도 실패를 보도록 assistant 메시지로도 남긴다."""
        from logging_utils import mask_secrets
        from system_ai_memory import fail_task
        error = mask_secrets(str(exc)) or exc.__class__.__name__
        abandon(opened, error)  # 턴 범위에 들어가기 전의 실패도 실행 중 표시를 남기지 않는다
        try:
            fail_task(task_id, error)
        except Exception as store_err:
            print(f"[시스템 AI] 실패 상태 기록 실패: {store_err}")
        try:
            save_conversation("assistant", f"[실패] {error}", source=conv_source)
        except Exception:
            pass
        return error

    if chat.background:
        def _worker():
            try:
                _process()
            except Exception as exc:
                import traceback
                traceback.print_exc()
                _record_failure(exc)
        try:
            threading.Thread(target=_worker, daemon=True).start()
        except Exception as exc:
            _record_failure(exc)
            raise HTTPException(status_code=503, detail="작업 실행기를 시작하지 못했습니다.") from exc
        return ChatResponse(
            response="작업을 시작했습니다.",
            timestamp=datetime.now().isoformat(),
            provider=provider,
            model=model,
            task_id=task_id, state="queued", status_url=_url,
        )

    try:
        response_text = _process()
    except Exception as e:
        error = _record_failure(e)
        raise HTTPException(status_code=500, detail=f"AI 응답 생성 실패: {error}")

    return ChatResponse(
        response=response_text,
        timestamp=datetime.now().isoformat(),
        provider=provider,
        model=model,
        task_id=task_id, state=None, status_url=_url,
    )


@router.get("/system-ai/tasks/{task_id}")
def get_system_ai_task(task_id: str, wait: int = 0):
    """접수한 작업의 상태·결과 조회 (2026-10-05). 실행을 만들지 않는 GET.

    wait(초, 서버 상한 delegation_tasks.HTTP_WAIT_MAX)를 주면 종료 상태가 되거나 시간이 끝날 때까지
    기다린 뒤 현재 상태를 돌려준다 — 클라이언트가 무한 대기를 지정하지 못한다. 결과 전문은 종료
    상태에서만 `result`(실패면 `error`). 완료 상태와 업무 달성 판정은 별개다."""
    from delegation_tasks import HTTP_WAIT_MAX, SYSTEM_OWNER, missing_explanation, task_view, wait_for_task
    bounded = max(0, min(int(wait or 0), HTTP_WAIT_MAX))
    view = wait_for_task(SYSTEM_OWNER, task_id, bounded) if bounded else task_view(SYSTEM_OWNER, task_id)
    if view is None:
        # 404 '기록 없음' 과 410 '종료 후 소실'(보존 기간 지나 묘비만 남음)을 가른다 — L84-2.
        missing, text = missing_explanation(SYSTEM_OWNER, task_id)
        raise HTTPException(status_code=410 if missing == "lost" else 404, detail=text)
    return view


class RecallPreviewRequest(BaseModel):
    message: str


# 연상 묶음의 채널 태그 → 조종실 표시 라벨. associative_recall.SOURCES 의 순서(주입 순서)와 같다.
_RECALL_CHANNELS = [
    ("execution_memory", "실행기억 — 해마 (과거 IBL 용례 연상)"),
    ("memory_map", "심층 기억 지도 — 주제 가지 목차 (크면 최상위만)"),
    ("recalled_memory", "선택된 심층 기억 — 가지 먼저 고른 3건 (공통 회상)"),
    ("episodic_memory", "일화 기억 — 과거 요청과 실행 번호"),
    ("guide_map", "가이드 목차 — 실행기억 가지별 가이드 파일명 (지도 전체는 recall store:실행)"),
    ("forage_memory", "포식 기억 — 자동 주입 없음(어휘가 입구: [self:forage]{op:\"recall\"})"),
    ("connected_limbs", "장치 소개 — 식별·환경·배치·용도·드라이버 참조"),
    ("repair_outcome", "자기수리 결말 — 미보고 판정 (있을 때만)"),
    ("decision_ledger", "결정 원장 — 활성 판정 다이제스트 + 질의 일치 상세"),
]


@router.post("/system-ai/recall-preview")
def recall_preview(req: RecallPreviewRequest):
    """조종실 '기억 회상 검증' — 에이전트 0단계(연상)가 주입하는 기억 묶음을 실행 없이 미리 본다.

    시스템 AI 러너의 공통 회상 흐름(associative_recall, LLM 0·부작용 없음)을 파이프라인과 같은 두 상으로
    돌려 *실제 주입물과 동일한* XML 을 채널별로 갈라 돌려준다 — 가공하면 검증창이 거짓말을 하게 되므로
    원문 그대로. 실제 분류 호출 없이 THINK로 제시 기록을 확정한다. sync def라 FastAPI
    스레드풀에서 돈다(임베딩 검색 블로킹).
    """
    import re as _re
    message = (req.message or "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="message 가 비어 있습니다")
    from system_ai_core import get_system_ai_runner
    runner = get_system_ai_runner()
    if runner is None:
        raise HTTPException(status_code=503, detail="시스템 AI 러너가 아직 준비되지 않았습니다")
    recall = runner._associate(message, channel="preview").route("THINK")
    xml, top_score, top_code = recall.text(), recall.reflex.score, recall.reflex.code

    sections = []
    for tag, label in _RECALL_CHANNELS:
        m = _re.search(rf"<{tag}\b.*?</{tag}>", xml or "", _re.DOTALL)
        content = m.group(0) if m else ""
        sections.append({"key": tag, "label": label, "present": bool(content), "content": content})
    return {
        "top_score": round(float(top_score or 0.0), 4),
        "top_code": top_code or "",
        "total_chars": len(xml or ""),
        "sections": sections,
        "presented": recall.presented(),
    }


class ForageMessage(BaseModel):
    message: str
    images: Optional[List[ImageData]] = None
    # 사냥판 상태(합작 포식 보충 라운드) — 프론트가 들고 있는 후보 풀의 스냅샷.
    # {query, round, need, pinned[], kept[], deleted[], excluded[], trail[]} — 백엔드는 stateless 유지,
    # 이 스냅샷을 한국어 블록으로 직렬화해 메시지에 접합할 뿐이다(forager는 AI다, 짓지 않는다).
    hunt: Optional[Dict[str, Any]] = None
    # 판 크기(테이블 위 물건 수) — 첫 검색에서 몇 개쯤 깔지. 사용자가 계기에서 조정(5든 15든).
    count: Optional[int] = None


class ForageTranslateReq(BaseModel):
    texts: List[str]
    target: str = "ko"


def _gtx_translate_blob(text: str, target: str) -> str:
    """무공식 구글 번역 엔드포인트로 한 덩어리 번역 → 세그먼트 이어붙인 번역문 반환(키 불필요).

    translate_a/single 은 문장 단위로 분절한 배열을 주되 원문의 개행(\\n)을 세그먼트에 보존한다
    (실측). 그래서 텍스트들을 \\n 으로 이어 한 요청에 보내고, 반환 세그먼트를 이어붙이면 개행이
    제자리에 남아 다시 \\n 으로 쪼개 줄별 매핑할 수 있다. POST 라 GET 길이한계도 회피.
    """
    import requests
    r = requests.post(
        "https://translate.googleapis.com/translate_a/single",
        params={"client": "gtx", "sl": "auto", "tl": target, "dt": "t"},
        data={"q": text},
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=10,
    )
    r.raise_for_status()
    data = r.json()
    segs = data[0] or []
    return "".join(s[0] for s in segs if s and s[0] is not None)


@router.post("/forage/translate")
def forage_translate(req: ForageTranslateReq):
    """포식 브라우저 인라인 DOM 번역 — 텍스트 노드 문자열 배열을 받아 *같은 길이*로 번역해 반환.

    구글 페이지 번역 프록시(translate.goog)가 일부 지역에서 막혀(지역 차단) webview 로 *이동*하는
    대신, 현재 페이지의 텍스트만 번역해 제자리 치환하는 방식의 백엔드. 무공식 구글 API(키 없음).
    개행(\\n)을 배치 구분자로 쓰므로 노드 내부 공백은 정규화. 배치 줄 수가 어긋나면 그 배치는 개별
    번역으로 폴백(정확성 보장). 실패 항목은 원문 유지(graceful). 엔진은 여기만 바꾸면 교체됨.
    """
    texts = req.texts or []
    target = (req.target or "ko").strip() or "ko"
    out = list(texts)  # 기본 = 원문(빈칸·실패 시 유지)
    # 번역 대상 = 내용 있는 항목만. 내부 공백/개행은 구분자 충돌 방지로 단일 공백 정규화.
    work = [(i, " ".join((texts[i] or "").split())) for i in range(len(texts))
            if texts[i] and texts[i].strip()]
    CHUNK = 1500  # 문자 예산(응답 안정성)

    def _flush(batch):
        if not batch:
            return
        joined = "\n".join(t for _, t in batch)
        parts = None
        try:
            parts = _gtx_translate_blob(joined, target).split("\n")
        except Exception as e:
            print(f"[포식번역] 배치 실패 (개별 폴백): {e}")
        if parts is not None and len(parts) == len(batch):
            for (i, _o), p in zip(batch, parts):
                out[i] = p
        else:  # 줄 수 불일치·실패 → 개별 번역 폴백
            for i, t in batch:
                try:
                    out[i] = _gtx_translate_blob(t, target)
                except Exception:
                    pass  # 원문 유지

    batch, blen = [], 0
    for i, t in work:
        if blen + len(t) + 1 > CHUNK and batch:
            _flush(batch)
            batch, blen = [], 0
        batch.append((i, t))
        blen += len(t) + 1
    _flush(batch)
    return {"translations": out}


# ============ 포식 브라우징 히스토리 (전부 기록 · 수동 삭제) ============
# 사용자 결정: 전부 기록 + 수동 삭제, 저장만 하고 물어볼 때 분석. 프론트가 webview 이동
# (did-navigate)마다 POST 로 적재한다. 새 사냥 검색 시 최근 방문이 약한 맥락으로 동봉된다(사냥 간 전이).

FORAGE_HISTORY_DB = DATA_PATH / "forage_history.db"


def _history_conn():
    import sqlite3
    conn = sqlite3.connect(str(FORAGE_HISTORY_DB), timeout=10)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS history("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, url TEXT NOT NULL, "
        "title TEXT DEFAULT '', hunt_query TEXT DEFAULT '')"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_forage_history_ts ON history(ts)")
    return conn


class ForageHistoryItem(BaseModel):
    url: str
    title: str = ""
    hunt_query: str = ""


@router.post("/forage/history")
def forage_history_add(item: ForageHistoryItem):
    if not item.url or item.url == "about:blank":
        return {"ok": False}
    conn = _history_conn()
    try:
        # 직전 기록과 같은 URL 이면 중복 적재 안 함(리로드·리다이렉트·이벤트 중복 노이즈)
        row = conn.execute("SELECT url FROM history ORDER BY id DESC LIMIT 1").fetchone()
        if row and row[0] == item.url:
            return {"ok": True, "dedup": True}
        conn.execute(
            "INSERT INTO history(ts, url, title, hunt_query) VALUES(?,?,?,?)",
            (datetime.now().isoformat(timespec="seconds"), item.url[:2000], item.title[:200], item.hunt_query[:200]),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.get("/forage/history")
def forage_history_list(limit: int = 200, q: str = ""):
    conn = _history_conn()
    try:
        limit = max(1, min(1000, limit))  # clamp-ok: REST 목록 안전 난간 1000
        if q:
            like = f"%{q}%"
            rows = conn.execute(
                "SELECT id, ts, url, title, hunt_query FROM history WHERE url LIKE ? OR title LIKE ? "
                "ORDER BY id DESC LIMIT ?", (like, like, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, ts, url, title, hunt_query FROM history ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return {"items": [dict(zip(("id", "ts", "url", "title", "hunt_query"), r)) for r in rows]}
    finally:
        conn.close()


@router.delete("/forage/history/{item_id}")
def forage_history_delete(item_id: int):
    conn = _history_conn()
    try:
        conn.execute("DELETE FROM history WHERE id=?", (item_id,))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.delete("/forage/history")
def forage_history_clear():
    conn = _history_conn()
    try:
        conn.execute("DELETE FROM history")
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


# ============ 포식 판 도서관 (수동 보존 · 여러 판) ============
# 사냥판은 본래 순간이다(새 검색 시 사라짐). "판 보존" 토글을 켠 판만 여기 남아, 내가 떠난 그대로
# (후보·담기/치우기·라운드·궤적·판 크기) 다시 펼칠 수 있다. 즐겨찾기(개별 전리품)와 다른 층 —
# 작업판 통째를 이름 붙여 남긴다. 백엔드는 프론트 Hunt 스냅샷(JSON)을 그대로 보관할 뿐이다.

FORAGE_BOARDS_DB = DATA_PATH / "forage_boards.db"


def _boards_conn():
    import sqlite3
    conn = sqlite3.connect(str(FORAGE_BOARDS_DB), timeout=10)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS boards("
        "id TEXT PRIMARY KEY, name TEXT DEFAULT '', ts TEXT NOT NULL, "
        "updated TEXT NOT NULL, state TEXT NOT NULL)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_forage_boards_updated ON boards(updated)")
    return conn


class ForageBoard(BaseModel):
    id: str
    name: str = ""
    state: Dict[str, Any] = {}


@router.post("/forage/boards")
def forage_board_save(board: ForageBoard):
    """판 보존(upsert) — 보존 토글 켤 때 + 이후 편집마다 최신화. 최초 생성시각(ts)은 보존."""
    import json
    conn = _boards_conn()
    try:
        now = datetime.now().isoformat(timespec="seconds")
        row = conn.execute("SELECT ts FROM boards WHERE id=?", (board.id,)).fetchone()
        ts = row[0] if row else now
        conn.execute(
            "INSERT OR REPLACE INTO boards(id, name, ts, updated, state) VALUES(?,?,?,?,?)",
            (board.id, (board.name or "")[:200], ts, now, json.dumps(board.state, ensure_ascii=False)),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.get("/forage/boards")
def forage_boards_list():
    """보존된 판 목록 — 가벼운 미리보기만(제목·후보 수). 펼칠 땐 개별 GET 으로 전체 상태를 당긴다."""
    import json
    conn = _boards_conn()
    try:
        rows = conn.execute(
            "SELECT id, name, ts, updated, state FROM boards ORDER BY updated DESC").fetchall()
        out = []
        for rid, name, ts, updated, state in rows:
            try:
                st = json.loads(state)
            except Exception:
                st = {}
            items = st.get("items") or []
            active = [i for i in items if isinstance(i, dict) and not i.get("removed")]
            out.append({
                "id": rid, "name": name, "ts": ts, "updated": updated,
                "count": len(active),
                "preview": [str(i.get("title") or i.get("url") or "")[:60] for i in active[:4]],
            })
        return {"items": out}
    finally:
        conn.close()


@router.get("/forage/boards/{board_id}")
def forage_board_get(board_id: str):
    """판 하나의 전체 상태 — 펼치기용."""
    import json
    conn = _boards_conn()
    try:
        row = conn.execute(
            "SELECT id, name, ts, updated, state FROM boards WHERE id=?", (board_id,)).fetchone()
        if not row:
            return {"ok": False}
        try:
            st = json.loads(row[4])
        except Exception:
            st = {}
        return {"ok": True, "id": row[0], "name": row[1], "ts": row[2], "updated": row[3], "state": st}
    finally:
        conn.close()


@router.delete("/forage/boards/{board_id}")
def forage_board_delete(board_id: str):
    conn = _boards_conn()
    try:
        conn.execute("DELETE FROM boards WHERE id=?", (board_id,))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


# ============ 포식 썸네일 (og:image 지연·캐시) ============
# 시각 그리드용 — 후보 URL 하나마다 페이지 대표 이미지(og:image/twitter:image)를 뽑아 캐시한다.
# 지연·점진: 후보는 즉시 카드로 깔고, 이미지는 이 엔드포인트가 도착하는 대로 채운다. 캐시는 재fetch 0
# (빈 문자열 = "받아봤지만 없음"도 캐시해 매번 재시도하지 않는다).

FORAGE_THUMBS_DB = DATA_PATH / "forage_thumbs.db"


def _thumbs_conn():
    import sqlite3
    conn = sqlite3.connect(str(FORAGE_THUMBS_DB), timeout=10)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS thumbs("
        "url TEXT PRIMARY KEY, image TEXT DEFAULT '', ts TEXT NOT NULL)"
    )
    return conn


# 사진 없는 og 호스트 — SSR 이 일반 지도카드/빈 og 만 줘서 fetch 가 낭비다. 곧장 ''(파비콘 폴백).
# ★네이버 place 사진은 CSRF 가드된 GraphQL 로만 와서 스크래핑=취약(벤더층 회피·튼튼함 원칙). 데이터로만 관리.
# 카카오(place.map.kakao.com)는 og:image 가 진짜 리뷰 사진이라 여기 없음 — 일반 경로로 fetch 한다.
_PHOTOLESS_OG_HOSTS = ("map.naver.com", "place.naver.com")
# 일반/플레이스홀더 이미지 마커 — og:image 가 있어도 내용 없는 회색 카드면 '' 로 눌러 파비콘 폴백.
_GENERIC_IMAGE_MARKERS = ("og-map-", "/static/maps/", "noimage", "no_image", "no-image", "default_image", "blank.")


def _is_generic_image(img: str) -> bool:
    low = (img or "").lower()
    return any(m in low for m in _GENERIC_IMAGE_MARKERS)


def _host_is_photoless(url: str) -> bool:
    try:
        from urllib.parse import urlparse
        h = (urlparse(url).hostname or "").lower()
        return h == "map.naver.com" or h.endswith("place.naver.com")
    except Exception:
        return False


def _fetch_og_image(url: str) -> str:
    """페이지 HTML 에서 og:image(→twitter:image) 한 장. 실패·부재·일반카드는 빈 문자열(graceful)."""
    import requests
    import re as _re
    from urllib.parse import urljoin
    if _host_is_photoless(url):
        return ""  # 사진 없는 호스트(네이버 지도) — fetch 건너뛰고 파비콘 폴백
    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                                                     "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"},
                         timeout=6, allow_redirects=True)
        html = r.text[:300000]
        for prop in ("og:image:secure_url", "og:image:url", "og:image", "twitter:image", "twitter:image:src"):
            pat_a = rf'<meta[^>]+(?:property|name)=["\']{_re.escape(prop)}["\'][^>]+content=["\']([^"\']+)["\']'
            pat_b = rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']{_re.escape(prop)}["\']'
            m = _re.search(pat_a, html, _re.I) or _re.search(pat_b, html, _re.I)
            if m:
                img = m.group(1).strip()
                if img.startswith("//"):
                    img = "https:" + img
                elif img.startswith("/"):
                    img = urljoin(url, img)
                if img.startswith("http") and not _is_generic_image(img):
                    return img[:1000]  # 일반 카드면 이 prop 은 건너뛰고 다음 prop 시도
        return ""
    except Exception:
        return ""


class ForageEnrichReq(BaseModel):
    urls: List[str]


@router.post("/forage/enrich")
def forage_enrich(req: ForageEnrichReq):
    """URL 목록 → {url: 대표이미지}. 캐시 우선, 없는 것만 동시 fetch 해 캐시에 적재."""
    urls = [u for u in (req.urls or []) if u and u.startswith("http")][:40]
    conn = _thumbs_conn()
    try:
        out: Dict[str, str] = {}
        missing = []
        for u in urls:
            row = conn.execute("SELECT image FROM thumbs WHERE url=?", (u,)).fetchone()
            if row is not None:
                img = row[0] or ""
                out[u] = "" if _is_generic_image(img) else img  # 옛 캐시의 일반 카드도 폴백 처리
            else:
                missing.append(u)
        if missing:
            from execution_workers import create_executor
            now = datetime.now().isoformat(timespec="seconds")
            with create_executor("forage-images", max_workers=8) as ex:
                results = list(ex.map(_fetch_og_image, missing))
            for u, img in zip(missing, results):
                out[u] = img
                conn.execute("INSERT OR REPLACE INTO thumbs(url, image, ts) VALUES(?,?,?)", (u, img, now))
            conn.commit()
        return {"images": out}
    finally:
        conn.close()


def _recent_history_lines(minutes: int = 60, limit: int = 8) -> str:
    """새 사냥 검색에 동봉할 최근 방문(약한 맥락, 최신순). 실패는 조용히 빈 문자열."""
    try:
        from datetime import timedelta
        cutoff = (datetime.now() - timedelta(minutes=minutes)).isoformat(timespec="seconds")
        conn = _history_conn()
        try:
            rows = conn.execute(
                "SELECT title, url FROM history WHERE ts >= ? ORDER BY id DESC LIMIT ?",
                (cutoff, limit)).fetchall()
        finally:
            conn.close()
        return "\n".join(f"- {(t or '')[:60]} <{u}>" for t, u in rows)
    except Exception:
        return ""


def _format_hunt_block(hunt: Dict[str, Any]) -> str:
    """사냥판 스냅샷 → 모델이 읽을 한국어 상태 블록.

    신호 어휘(합작 포식 가이드 §4와 짝): 판의 후보=**사용자가 매긴 순위**(위=더 옳다고 느낌,
    📌=직접 담은 실물 예시=최강 기준점) / 방문 후 삭제(강한 음성) / 안 가보고 제외(음성) /
    체류=관심 깊이. 해석·전략(닮은것 vs 새관점)은 전부 모델 몫 — 여기는 직렬화만 한다.
    """
    def _rows(items, dwell=False):
        lines = []
        for it in (items or [])[:30]:
            if not isinstance(it, dict):
                continue
            title = str(it.get("title") or it.get("url") or "")[:80]
            url = str(it.get("url") or "")
            reason = str(it.get("reason") or "").strip()
            parts = [f"- {title} <{url}>"]
            if reason:
                parts.append(f"({reason})")
            if dwell:
                try:
                    s = int(it.get("dwell_s") or 0)
                    if s > 0:
                        parts.append(f"[체류 {s}초]")
                except (TypeError, ValueError):
                    pass
            lines.append(" ".join(parts))
        return "\n".join(lines) if lines else "(없음)"

    def _ordered_rows(items):
        # 판의 활성 후보 — 사용자가 매긴 순위대로(위=상위). rank 번호·📌·체류를 붙인다.
        lines = []
        for it in (items or [])[:30]:
            if not isinstance(it, dict):
                continue
            rank = it.get("rank")
            title = str(it.get("title") or it.get("url") or "")[:80]
            url = str(it.get("url") or "")
            reason = str(it.get("reason") or "").strip()
            parts = [f"{rank}. {title} <{url}>" if rank else f"- {title} <{url}>"]
            if it.get("pinned"):
                parts.append("📌직접담음")
            if reason:
                parts.append(f"({reason})")
            try:
                s = int(it.get("dwell_s") or 0)
                if s > 0:
                    parts.append(f"[체류 {s}초]")
            except (TypeError, ValueError):
                pass
            lines.append(" ".join(parts))
        return "\n".join(lines) if lines else "(없음)"

    try:
        need = max(1, min(10, int(hunt.get("need") or 3)))
    except (TypeError, ValueError):
        need = 3
    rnd = hunt.get("round") or 1

    # 브라우징 궤적 — 후보 진입 뒤 사용자가 흘러간 길(오래된→최신). 끝이 지금 관심.
    trail_lines = []
    for t in (hunt.get("trail") or [])[-12:]:
        if isinstance(t, dict) and t.get("url"):
            ttl = str(t.get("title") or "")[:60]
            trail_lines.append(f"- {ttl} <{t.get('url')}>")
    trail_txt = "\n".join(trail_lines) if trail_lines else "(없음)"

    return (
        f"[사냥판 상태 — 합작 포식 보충 라운드 {rnd}]\n"
        f"원 질의: {str(hunt.get('query') or '')[:200]}\n\n"
        f"판의 후보 — **사용자가 직접 매긴 순위**(위=1위, 위쪽일수록 더 옳다고 느낀 것. 📌=직접 담은 실물 예시=최강 기준점):\n{_ordered_rows(hunt.get('order'))}\n\n"
        f"방문 후 삭제 (가보고 아니라고 함 — 강한 음성):\n{_rows(hunt.get('deleted'), dwell=True)}\n\n"
        f"안 가보고 제외 (보기에 아님 — 해석·출처 패턴을 읽어라):\n{_rows(hunt.get('excluded'))}\n\n"
        f"최근 브라우징 궤적 (오래된→최신 — 후보에서 어디로 흘러갔는가, 끝이 지금 관심):\n{trail_txt}\n\n"
        f"보충 요청: 위 신호(**순위**·📌·삭제·제외·궤적)를 반영해 **먼저 실제로 검색한 뒤, 그 결과에서 새 후보 {need}개**를 보충하라. "
        f"판에 grounded 후보가 이미 보여도 그걸 기억으로 흉내내지 말 것 — URL은 반드시 이번 검색으로 확보하라(판이 주제를 잡아줄수록 검색을 건너뛰고 싶어지지만 그게 날조의 함정이다). "
        f"위에 나온 URL(제외·삭제 포함)은 절대 다시 내지 말 것. "
        f"출력은 링크 목록만(서두 1줄 이내), 형식: - [제목](URL) — 한 줄 이유."
    )


@router.post("/forage/chat", response_model=ChatResponse)
def forage_chat(chat: ForageMessage):
    """포식 브라우저 검색 — 실행 에이전트와 *동일한* 인지 파이프라인에 '포식 역할'만 덧댄다.

    에이전트가 사용자 의도를 듣고 스스로 IBL 검색(sense:search{source: naver/ddg}·sense:realty 등)을 골라
    '가볼 만한 곳'의 링크 목록을 낸다. 무엇을·어떻게 찾을지는 전부 에이전트(프롬프트+IBL) 몫 —
    여기엔 검색 오케스트레이션 코드가 없다(forager는 AI다, 짓지 않는다).
    상태 없는 검색이라 대화 로그에 저장하지 않는다.
    """
    import uuid
    from thread_context import (
        set_current_task_id, clear_current_task_id, clear_called_agent,
    )
    from system_ai_memory import (
        create_task as create_system_ai_task,
        complete_task as complete_system_ai_task,
    )
    from episode_logger import EpisodeLogger

    config = load_system_ai_config()
    if not config.get("enabled", True):
        raise HTTPException(status_code=400, detail="시스템 AI가 비활성화되어 있습니다.")
    from model_resolver import provider_needs_api_key
    _provider = config.get("provider", "anthropic")
    if not config.get("apiKey", "") and provider_needs_api_key(_provider):
        raise HTTPException(status_code=400, detail=f"API 키가 설정되지 않았습니다. ({_provider})")

    extra_role = FORAGE_ROLE_PATH.read_text(encoding='utf-8') if FORAGE_ROLE_PATH.exists() else ""
    # ★포식 가이드 항상 주입(포식=늘 웹검색) — 검색법(키워드·소스·언어·지어내지마라) + 포식 문법
    #   (임무=판 채우기·깊이 상한·후보=가설·사냥판 신호). web_search.md 의 override 층위 혼란은
    #   제거했고(자기완결), 일반 에이전트는 web_search.md 를 read_guide 로 선택적으로 읽는다(별개 경로).
    # 랜드마크 지도는 web_landmarks.md **단일 소스**를 web_search.md·forage 가 공유 — 여기선 포식 가이드
    #   뒤에 이어 붙여 "어디로 가나"를 항상 함께 준다(약한 모델은 read_guide 로 못 당기므로). 매 요청 read=라이브.
    if FORAGE_SEARCH_GUIDE_PATH.exists():
        forage_guide = FORAGE_SEARCH_GUIDE_PATH.read_text(encoding='utf-8')
        extra_role = f"{extra_role}\n\n---\n\n{forage_guide}" if extra_role else forage_guide
    if WEB_LANDMARKS_GUIDE_PATH.exists():
        landmarks = WEB_LANDMARKS_GUIDE_PATH.read_text(encoding='utf-8')
        extra_role = f"{extra_role}\n\n---\n\n{landmarks}" if extra_role else landmarks

    images_data = None
    if chat.images:
        images_data = [{"base64": img.base64, "media_type": img.media_type} for img in chat.images]

    # 사냥판 상태(보충 라운드)를 메시지에 접합 — 모델·에피소드·포식 증류가 *같은 텍스트*를 본다.
    message_text = chat.message
    if chat.hunt:
        try:
            message_text = f"{chat.message}\n\n{_format_hunt_block(chat.hunt)}"
        except Exception as he:
            print(f"[포식] 사냥판 블록 직렬화 실패 (무시): {he}")
    elif chat.count:
        # 첫 검색의 판 크기 — 역할 프롬프트의 "10개면 충분" 기본값을 사용자 조정값으로 덮는다.
        try:
            n = max(3, min(30, int(chat.count)))  # clamp-ok: 요약 대상 최근 대화 수 난간 30 — 사용자 요청 개수가 아니다
            message_text = f"{chat.message}\n\n(가볼 만한 곳을 약 {n}개 제시하라.)"
        except (TypeError, ValueError):
            pass
    # 사냥 간 전이 — 새 사냥(보충 아님)이면 최근 방문(포식 역사)을 약한 맥락으로 동봉.
    # 직전 브라우징의 연속인 검색("아까 보던 그거")에서 중의성 해소를 돕는다.
    if not chat.hunt:
        recent = _recent_history_lines()
        if recent:
            message_text += (
                "\n\n[최근 방문 — 약한 맥락 신호(최신순). 검색어와 관련될 때만 반영하고 무관하면 완전히 무시하라]\n"
                + recent
            )

    task_id = f"task_forage_{uuid.uuid4().hex[:8]}"
    create_system_ai_task(
        task_id=task_id, requester="user@forage", requester_channel="gui",
        original_request=chat.message, delegated_to="system_ai",
    )
    set_current_task_id(task_id)
    clear_called_agent()
    # 포식 노드 스코프(⑨ 위임 범위, 2026-10-05): 역할·허용 집합·사냥판 맥락을 **위임 봉투와 같은 계약**(delegation_tasks.scoped —
    # role/allowed/context, 좁히기만·상속·같은 집행)으로 세운다. 시스템 AI 큐([others:delegate]{scope:system})를 타지 않는 얇은 통로인
    # 이유: 러너는 한 번에 한 메시지라 검색이 긴 보고서 뒤에 줄을 서게 된다(판정 기록 docs/APP_COMMON_FOUNDATION_GAPS §1-⑨).
    # allowed=["sense"] 는 agents.yaml 과 같은 해석으로 표준 코어(self·others·table)를 포함한다 — engines(생성기)·limbs(브라우저 운전)는 제외.
    # 프롬프트 어휘 스코핑(allowed_set)과 실행 관문(thread_context)이 같은 집합을 읽는다.
    from delegation_tasks import scoped as _delegation_scoped
    _forage_scope = _delegation_scoped(role="forage", allowed=["sense"], context=chat.hunt)
    forage_nodes = set(_forage_scope.__enter__().get("allowed") or []) or None
    # 에피소드 로깅 — agent="forage" 로 주행 기록을 남긴다. 포식은 WebSocket 핸들러를 안 타는
    # 동기 REST 라 그동안 주행기록계에서 빠져 있었음(분석할 데이터 부재). start/end 한 쌍만 걸면,
    # 내부 인지 파이프라인이 찍는 [연상]·[무의식] 마커가 그대로 요약 지표로 자동 추출된다.
    # ★대화 저장·심층/의미 메모리 증류는 WS 핸들러 몫이라 여긴 없음 → 검색 노이즈로 의미기억을
    #   더럽히지 않는다(stateless 검색 성격 보존). 단 *포식 기억 증류*는 붙인다(아래 스레드) —
    #   포식 브라우저가 웹 포식의 주 표면이라 웹 장소의 관습(host/path 단언)이 여기서 쌓여야 하기 때문.
    try:
        EpisodeLogger.start_episode("forage", message_text)
    except Exception:
        pass
    try:
        response_text, _imgs = process_system_ai_message(
            message=message_text, history=[], images=images_data, extra_role=extra_role,
            force_role="forage",       # 모델 = 계기판 에이전트 핀(overrides["forage"], 기본 경량). 의식·분류 건너뛰고 빠르게.
            allowed_set=forage_nodes,  # 어휘를 sense+self+table 로만 — 경량 모델 프롬프트 다이어트 + 라우팅 집중.
            utterance_author="owner",  # 검색어 — force_role 표면이라 심층 증류는 어차피 돌지 않는다
        )
        complete_system_ai_task(task_id, response_text[:500])
        # 포식 관측과 실제 실행 모델은 공통 파이프라인이 forage 전용 영속 작업으로 적재한다.
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"포식 검색 실패: {str(e)}")
    finally:
        _forage_scope.__exit__(None, None, None)
        clear_current_task_id()
        clear_called_agent()
        try:
            EpisodeLogger.end_episode()
        except Exception:
            pass

    return ChatResponse(
        response=response_text,
        timestamp=datetime.now().isoformat(),
        provider=config.get("provider", "anthropic"),
        model=config.get("model", ""),
    )


# ============ 인지 패널 상태 (질문 / TODO / 계획 모드) ============
# 에이전트의 ask_user_question · todo_write · enter/exit_plan_mode 는 그 결과를
# data/system_ai_state/*.json 에 남길 뿐, 이제껏 그걸 읽어 사용자에게 띄우고 답을
# 되돌리는 HTTP 엔드포인트가 없었다(프론트는 폴링했지만 백엔드가 404). 그래서
# 에이전트는 "응답 대기 중"에 멈추고 사용자는 질문을 보지도 답하지도 못하는 교착이
# 났다. 아래가 그 빠진 절반이다: 계기판(ChatView)이 2초 폴링으로 상태를 읽어 패널을
# 띄우고, 답/승인을 여기로 되돌린다. 실제 에이전트 재개는 프론트가 답을 일반 대화
# 메시지(system_ai_stream)로 흘려보내 다음 턴을 여는 방식(히스토리에 질문이 남아
# 맥락 유지) — 핸들러가 논블로킹이라 원래 턴은 이미 끝나 있기 때문이다.

_SYS_STATE_DIR = DATA_PATH / "system_ai_state"


def _read_sys_state(name: str) -> Optional[Any]:
    """data/system_ai_state/<name> 을 읽어 파싱 (없으면 None)."""
    p = _SYS_STATE_DIR / name
    if not p.exists():
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _write_sys_state(name: str, data: dict) -> None:
    _SYS_STATE_DIR.mkdir(parents=True, exist_ok=True)
    with open(_SYS_STATE_DIR / name, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _clear_sys_state(name: str) -> None:
    p = _SYS_STATE_DIR / name
    try:
        if p.exists():
            p.unlink()
    except Exception:
        pass


class QuestionAnswerBody(BaseModel):
    answers: Dict[str, Any]


class PlanRejectBody(BaseModel):
    reason: Optional[str] = None


# ---- 질문 (ask_user_question ↔ QuestionPanel) ----
@router.get("/system-ai/questions")
def get_system_ai_questions():
    """대기 중인 사용자 질문. 프론트가 2초 폴링해 status=='pending'이면 패널을 띄운다."""
    st = _read_sys_state("question_state.json")
    if not st:
        return {"questions": [], "status": "none", "answers": None}
    return {
        "questions": st.get("questions", []),
        "status": st.get("status", "none"),
        "answers": st.get("answers"),
    }


@router.post("/system-ai/questions/answer")
def answer_system_ai_question(body: QuestionAnswerBody):
    """사용자 답을 기록하고 질문을 마감(status=answered → 다음 폴링이 패널을 내린다).
    에이전트 재개는 프론트가 답을 일반 대화 메시지로 흘려보내 처리한다."""
    st = _read_sys_state("question_state.json") or {}
    st["status"] = "answered"
    st["answers"] = body.answers
    st["answered_at"] = datetime.now().isoformat()
    _write_sys_state("question_state.json", st)
    return {"status": "answered", "answers": body.answers}


@router.delete("/system-ai/questions")
def clear_system_ai_questions():
    _clear_sys_state("question_state.json")
    return {"status": "cleared"}


# ---- TODO (todo_write ↔ TodoPanel) ----
@router.get("/system-ai/todos")
def get_system_ai_todos():
    st = _read_sys_state("todo_state.json")
    if not st:
        return {"todos": [], "updated_at": None}
    if isinstance(st, list):  # 옛 형식 방어
        return {"todos": st, "updated_at": None}
    return {"todos": st.get("todos", []), "updated_at": st.get("updated_at")}


@router.delete("/system-ai/todos")
def clear_system_ai_todos():
    _clear_sys_state("todo_state.json")
    return {"status": "cleared"}


# ---- 계획 모드 (enter/exit_plan_mode ↔ PlanModePanel) ----
@router.get("/system-ai/plan-mode")
def get_system_ai_plan_mode():
    st = _read_sys_state("plan_mode_state.json")
    if not st:
        return {"active": False, "phase": None}
    plan_content = st.get("plan_content")
    if not plan_content:  # exit_plan_mode 가 상태에 안 넣었으면 파일에서 읽기
        pf = _SYS_STATE_DIR / "current_plan.md"
        if pf.exists():
            try:
                plan_content = pf.read_text(encoding="utf-8")
            except Exception:
                plan_content = None
    return {
        "active": st.get("active", False),
        "phase": st.get("phase"),
        "plan_content": plan_content,
        "entered_at": st.get("entered_at"),
    }


@router.post("/system-ai/plan-mode/approve")
def approve_system_ai_plan():
    st = _read_sys_state("plan_mode_state.json") or {}
    st["phase"] = "approved"
    st["approved_at"] = datetime.now().isoformat()
    _write_sys_state("plan_mode_state.json", st)
    return {"status": "approved"}


@router.post("/system-ai/plan-mode/reject")
def reject_system_ai_plan(body: PlanRejectBody = None):
    st = _read_sys_state("plan_mode_state.json") or {}
    st["phase"] = "revision_requested"
    if body and body.reason:
        st["reject_reason"] = body.reason
    _write_sys_state("plan_mode_state.json", st)
    return {"status": "revision_requested"}


@router.delete("/system-ai/plan-mode")
def clear_system_ai_plan_mode():
    _clear_sys_state("plan_mode_state.json")
    return {"status": "cleared"}


def _system_ai_readiness(config: dict) -> dict:
    """설정 한 벌의 준비 판정 — ★"키가 있나"로 "쓸 수 있나"를 재지 않는다.

    claude_code(구독 OAuth)·codex(ChatGPT 로그인)·ollama(로컬)는 키가 원래 없다.
    이 자리가 apiKey 만 보면 무키 프로바이더가 잡혀 있어도 "키를 넣으라"고 한다 —
    2026-08-17 사고(채팅 3 진입점)와 같은 부류의 잔존 위반이었다(2026-09-02 수리,
    docs/FIRST_SUCCESS_AND_UPGRADE_GATE_HANDOFF.md ① A). 판정 정본 = model_resolver.
    """
    from model_resolver import provider_needs_api_key
    provider = config.get("provider", "anthropic")
    has_api_key = bool(config.get("apiKey", ""))
    needs_key = provider_needs_api_key(provider)
    enabled = bool(config.get("enabled", True))
    return {
        "enabled": enabled,
        "provider": provider,
        "model": config.get("model", "claude-sonnet-4-20250514"),
        "has_api_key": has_api_key,          # "키 칸이 차 있다" — 준비 여부가 아니다
        "needs_api_key": needs_key and not has_api_key,
        "ready": enabled and (has_api_key or not needs_key),
    }


@router.get("/system-ai/welcome")
async def get_welcome_message():
    """
    첫 실행 시 환영 메시지
    (API 키 없이도 표시 가능한 정적 메시지)

    needs_api_key 는 고정값이 아니라 현재 설정의 준비 판정에서 파생한다 —
    무키 프로바이더가 이미 잡혀 있으면 키 안내가 붙지 않는다.
    """
    st = _system_ai_readiness(load_system_ai_config())
    if st["ready"]:
        setup = "설정이 잡혀 있습니다. 바로 저와 대화하면서 IndieBiz를 배워보세요!"
    else:
        setup = """시작하려면 먼저 사용할 AI를 정해주세요:
1. 시작 화면의 후보 목록에서 이 기계가 이미 가진 AI(로컬 모델·설치된 CLI·환경변수 키)를 고르거나
2. 설정(⚙️) → 모델 탭에서 프로바이더와 모델을 고르고 필요하면 키를 넣습니다
3. "확인" 이 실제 응답을 받아야 첫 대화로 넘어갑니다"""
    return {
        "message": f"""안녕하세요! IndieBiz OS에 오신 걸 환영합니다.

저는 시스템 AI입니다. IndieBiz 사용을 도와드릴게요.

{setup}

무엇이든 물어보세요:
• "뭘 할 수 있어?"
• "새 프로젝트 만들어줘"
• "에이전트가 뭐야?"
• "도구 설치하려면?"
""",
        "needs_api_key": st["needs_api_key"],
        "ready": st["ready"],
    }


@router.get("/system-ai/status")
async def get_system_ai_status():
    """시스템 AI 상태 확인 — ready 판정은 _system_ai_readiness (provider 를 본다)."""
    return _system_ai_readiness(load_system_ai_config())


@router.post("/system-ai/reset-session")
async def reset_system_ai_session(role: str = "system_ai"):
    """CLI 프로바이더 세션 매핑 클리어 — 다음 호출이 fresh 세션으로 시작.

    누적된 도구 결과·resume 컨텍스트를 끊고 싶을 때 사용.
    CLI 프로바이더(claude_code·codex)가 아니면 no-op이지만 200 OK 반환 (안전).
    """
    try:
        from chat_session_service import reset_cli_session
        if role not in {"system_ai", "appmaker"}:
            raise ValueError("대화 대상을 찾을 수 없습니다")
        return await asyncio.to_thread(reset_cli_session, role)
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ============ 메모리 관련 API ============

@router.get("/system-ai/conversations")
async def get_conversations(limit: int = 20, thread: str = "system_ai"):
    """시스템 AI 대화 이력 조회 (thread='appmaker'=앱메이커 전용, 기본=앱메이커 제외)"""
    conversations = get_recent_conversations(limit, thread=thread)
    return {"conversations": conversations}


@router.get("/system-ai/image")
async def get_system_ai_image(path: str, dl: int = 0):
    """대화 첨부/생성 이미지 서빙 — get_recent_conversations 의 images 상대 경로를 렌더.

    system_ai_images/ 하위만 허용(경로 이탈 방어). 원격에서는 런처 세션 게이트 뒤
    (is_public_remote_path 미등록 = 익명 접근 불가). dl=1 이면 Content-Disposition
    attachment — 폰 브라우저의 ⬇ 저장 버튼이 다운로드(=폰 저장)로 이어진다."""
    from fastapi.responses import FileResponse
    rel = (path or "").strip().lstrip("/")
    base = (DATA_PATH / "system_ai_images").resolve()
    target = (DATA_PATH / rel).resolve()
    if not str(target).startswith(str(base) + os.sep):
        raise HTTPException(status_code=403, detail="system_ai_images 하위만 허용됩니다.")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="이미지가 없습니다.")
    media_type = "image/jpeg" if target.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    headers = {"Cache-Control": "private, max-age=86400"}
    if dl:
        headers["Content-Disposition"] = f'attachment; filename="{target.name}"'
    return FileResponse(str(target), media_type=media_type, headers=headers)


@router.get("/system-ai/conversations/recent")
async def get_conversations_recent(limit: int = 20, thread: str = "system_ai"):
    """시스템 AI 최근 대화 조회 (thread='appmaker'=앱메이커 전용, 기본=앱메이커 제외)"""
    conversations = get_recent_conversations(limit, thread=thread)
    return {"conversations": conversations}


@router.get("/system-ai/conversations/dates")
async def get_conversation_dates():
    """대화가 있는 날짜 목록 조회 (날짜별 메시지 수 포함)"""
    import sqlite3
    from system_ai_memory import MEMORY_DB_PATH

    conn = sqlite3.connect(str(MEMORY_DB_PATH), timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    cursor = conn.cursor()

    cursor.execute("""
        SELECT date(timestamp) as date, COUNT(*) as count
        FROM conversations
        GROUP BY date(timestamp)
        ORDER BY date DESC
    """)

    rows = cursor.fetchall()
    conn.close()

    dates = [{"date": row[0], "count": row[1]} for row in rows if row[0]]
    return {"dates": dates}


@router.get("/system-ai/conversations/by-date/{date}")
async def get_conversations_by_date(date: str):
    """특정 날짜의 대화 조회"""
    import sqlite3
    from system_ai_memory import MEMORY_DB_PATH

    conn = sqlite3.connect(str(MEMORY_DB_PATH), timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    cursor = conn.cursor()

    cursor.execute("""
        SELECT id, timestamp, role, content, summary, importance
        FROM conversations
        WHERE date(timestamp) = ?
        ORDER BY id ASC
    """, (date,))

    rows = cursor.fetchall()
    conn.close()

    conversations = []
    for row in rows:
        conversations.append({
            "id": row[0],
            "timestamp": row[1],
            "role": row[2],
            "content": row[3],
            "summary": row[4],
            "importance": row[5]
        })

    return {"conversations": conversations}


@router.delete("/system-ai/conversations")
async def clear_conversations():
    """시스템 AI 대화 이력 삭제 — 원문(conversations)+요약 체크포인트를 함께 지운다.

    삭제 의미는 datastore(`system_ai_memory.clear_conversations`) 한 곳이 소유한다.
    """
    import system_ai_memory
    deleted = system_ai_memory.clear_conversations()
    return {"status": "cleared", "deleted": deleted}


# ============ 프롬프트 설정 API ============

@router.get("/system-ai/prompts/config")
async def get_prompt_config():
    """프롬프트 설정 조회"""
    config = load_system_ai_config()
    return {
        "selected_template": config.get("selected_template", "default")
    }


@router.put("/system-ai/prompts/config")
async def update_prompt_config(data: PromptConfigUpdate):
    """프롬프트 설정 업데이트"""
    config = load_system_ai_config()

    if data.selected_template is not None:
        config["selected_template"] = data.selected_template

    save_system_ai_config(config)
    return {"status": "updated", "config": {
        "selected_template": config.get("selected_template")
    }}


@router.get("/system-ai/prompts/role")
async def get_role_prompt():
    """역할 프롬프트 조회 (별도 파일에서 로드)"""
    if SYSTEM_AI_ROLE_PATH.exists():
        content = SYSTEM_AI_ROLE_PATH.read_text(encoding='utf-8')
    else:
        content = ""
    return {"content": content}


@router.put("/system-ai/prompts/role")
async def update_role_prompt(data: RolePromptUpdate):
    """역할 프롬프트 업데이트 (별도 파일에 저장)"""
    SYSTEM_AI_ROLE_PATH.write_text(data.content, encoding='utf-8')
    return {"status": "updated"}
