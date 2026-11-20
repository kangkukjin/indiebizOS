"""
system_ai_runner.py - 시스템 AI 실행 엔진
IndieBiz OS Core

시스템 AI를 상주 프로세스로 실행하고 메시지 큐를 처리합니다.
프로젝트 에이전트로부터 위임 결과를 수신하고 처리합니다.
"""

import runtime_work
import json
import re
import threading
from contextlib import contextmanager, ExitStack
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, Optional, List

from ai_agent import AIAgent
from system_ai_memory import (
    load_user_profile,
    save_conversation,
    create_task,
    get_task,
    complete_task,
    fail_task,
    decrement_pending_and_update_context
)
from prompt_builder import build_system_ai_prompt


class SystemAIRunner:
    """시스템 AI 실행기 - 메시지 큐 기반 비동기 처리"""

    # 클래스 변수 (AgentRunner와 공유 가능하도록 설계)
    internal_messages: List[dict] = runtime_work.WorkMessages()  # 시스템 AI 전용 메시지 큐
    held_reports: List[dict] = []   # 대상 작업의 턴이 살아 있어 붙들어 둔 메시지 — 턴이 끝나면 큐로 돌아간다
    _instance: Optional['SystemAIRunner'] = None  # 싱글톤
    _lock = threading.RLock()

    def __init__(self, config: dict = None):
        self.config = config or {}
        self.running = False
        self.thread: Optional[threading.Thread] = None
        self.cancel_event = threading.Event()
        self.ai: Optional[AIAgent] = None

        # 경로 설정
        self.backend_path = Path(__file__).parent.parent
        from runtime_utils import get_base_path
        self.data_path = get_base_path() / "data"

        # 싱글톤 등록
        SystemAIRunner._instance = self

    @classmethod
    def get_instance(cls) -> Optional['SystemAIRunner']:
        """싱글톤 인스턴스 반환"""
        return cls._instance

    @classmethod
    def send_message(cls, content: str, from_agent: str, task_id: str = None, project_id: str = None,
                     envelope: dict = None):
        """시스템 AI에게 메시지 전송 (외부에서 호출)

        Args:
            content: 메시지 내용
            from_agent: 발신 에이전트 이름
            task_id: 태스크 ID
            project_id: 프로젝트 ID (에이전트 식별용)
            envelope: 위임 봉투(origin·chain) — 수신 루프가 처리 동안 세운다(2026-10-05).
        """
        msg_dict = {
            'content': content,
            'from_agent': from_agent,
            'task_id': task_id,
            'project_id': project_id,
            'timestamp': datetime.now().isoformat()
        }
        if envelope:
            from delegation_tasks import ENVELOPE_KEYS
            msg_dict.update({k: envelope[k] for k in ENVELOPE_KEYS if k in envelope})
        with cls._lock:
            cls.internal_messages.append(msg_dict)
        print(f"[SystemAIRunner] 메시지 수신 대기열 추가: {from_agent}@{project_id}")

    def start(self):
        """시스템 AI 시작"""
        if self.running:
            return

        self.running = True
        self.cancel_event.clear()

        # AI 에이전트 초기화
        self._init_ai()

        # 백그라운드 스레드 시작
        self.thread = threading.Thread(target=self._run_loop, daemon=True)
        self.thread.start()

        print("[SystemAIRunner] 시스템 AI 시작됨")

    def stop(self):
        """시스템 AI 중지"""
        self.running = False
        self.cancel_event.set()

        if self.thread:
            self.thread.join(timeout=5)

        print("[SystemAIRunner] 시스템 AI 중지됨")

    def _resolve_ai_config(self) -> dict:
        """위임 경로 모델을 모델 기어 리졸버로 해소.

        agent_id 'system_ai_delegation' 핀이 role 'system_ai'보다 우선 —
        기본 배치는 overrides 핀=고급(무거운 위임 작업은 본격 유지, 2026-08-09
        사용자 판정). 핀을 지우면 위임도 기어를 따른다(채팅 경로와 동형).
        리졸버 실패/모델 미설정 시 옛 system_ai_config 폴백(동작 보존)."""
        try:
            from model_resolver import resolve, freeze_descriptor
            d = resolve("system_ai", agent_id="system_ai_delegation")
            if d.get("model"):
                return {
                    "provider": (d.get("provider") or "anthropic").strip(),
                    "model": d["model"],
                    "api_key": d.get("api_key", ""),
                    "_source": d.get("source", ""),
                    "_execution_descriptor": freeze_descriptor(d, role="system_ai", pin_key="system_ai_delegation"),
                }
        except Exception as e:
            print(f"[SystemAIRunner] 기어 해소 실패(옛 config 폴백): {e}")
        from system_ai_core import load_system_ai_config
        config = load_system_ai_config()
        return {
            "provider": config.get("provider", "anthropic"),
            "model": config.get("model", "claude-sonnet-4-20250514"),
            "api_key": config.get("apiKey", ""),
            "_source": "system_ai_config(fallback)",
        }

    def _sync_gear(self):
        """메시지 처리 직전 기어 재해소 — 상주 러너 박제 방지.

        agent_cognitive._sync_execution_gear · system_ai_core.get_system_ai_runner와
        같은 부류: 상주 싱글턴은 생성 시점 모델로 박제되므로, 일할 때마다 재해소해
        기어/핀 변경을 전파한다. 불변이면 작은 JSON 읽기로 끝(무비용)."""
        if self.ai is None:
            return
        resolved = self._resolve_ai_config()
        cur_provider = getattr(self.ai, "provider_name", None)
        cur_model = getattr(self.ai, "model", None)
        if resolved["provider"] == cur_provider and resolved["model"] == cur_model:
            return
        print(f"[SystemAIRunner] 모델 기어 전파: {cur_provider}/{cur_model} "
              f"→ {resolved['provider']}/{resolved['model']} ({resolved.get('_source')})")
        try:
            self._init_ai()
        except Exception as e:
            print(f"[SystemAIRunner] 기어 전파 재초기화 실패(기존 모델 유지): {e}")

    def _init_ai(self):
        """AI 에이전트 초기화

        WebSocket 경로 전용: execute_ibl 단일 도구로 초기화.
        HTTP API 경로(system_ai_core.py)는 get_all_system_ai_tools()로 전체 도구 로딩.
        """
        from tool_loader import load_tool_schema

        user_profile = load_user_profile()

        resolved = self._resolve_ai_config()
        print(f"[SystemAIRunner] 모델 해소: {resolved['provider']}/{resolved['model']} ({resolved.get('_source')})")
        ai_config = {
            "provider": resolved["provider"],
            "model": resolved["model"],
            "api_key": resolved["api_key"],
            "_execution_descriptor": resolved.get("_execution_descriptor", {}),
        }

        # WebSocket 경로: execute_ibl만 로딩
        ibl_schema = load_tool_schema("execute_ibl")
        tools = [ibl_schema] if ibl_schema else []

        git_enabled = (self.data_path / ".git").exists()

        system_prompt = build_system_ai_prompt(
            user_profile=user_profile,
            git_enabled=git_enabled,
            model_name=ai_config.get("model", ""),
        )

        self.ai = AIAgent(
            ai_config=ai_config,
            system_prompt=system_prompt,
            agent_name="시스템 AI",
            agent_id="system_ai",
            project_path=str(self.data_path),
            tools=tools,
            execute_tool_func=self._execute_tool
        )

    def _execute_tool(self, tool_name: str, tool_input: dict, work_dir: str = None, agent_id: str = None) -> str:
        """도구 실행 (Phase 17: execute_ibl 단일 경로)"""
        from system_tools import execute_tool
        return execute_tool(
            tool_name, tool_input,
            project_path=work_dir or str(self.data_path),
            agent_id=agent_id or "system_ai"
        )

    def _run_loop(self):
        """백그라운드 루프 (메시지 큐 폴링)"""
        import time

        while self.running and not self.cancel_event.is_set():
            try:
                self._check_internal_messages()

                # 1초마다 메시지 확인
                time.sleep(1)

            except Exception as e:
                print(f"[SystemAIRunner] 루프 에러: {e}")
                import traceback
                traceback.print_exc()
                time.sleep(5)

    def _check_internal_messages(self):
        """내부 메시지 확인 및 처리"""
        def pop():
            with SystemAIRunner._lock:
                return (SystemAIRunner.internal_messages.pop(0)
                        if SystemAIRunner.internal_messages else None)

        from delegation_tasks import received as _received_envelope
        self._release_held_reports()
        from delegation_tasks import recover_reports, SYSTEM_OWNER
        with SystemAIRunner._lock:
            queued = [self._message_task_id(m) for m in SystemAIRunner.internal_messages + SystemAIRunner.held_reports]
        reports = recover_reports(SYSTEM_OWNER, 'system_ai', queued)
        with SystemAIRunner._lock:
            for report in reports:
                SystemAIRunner.internal_messages.append(report)
        for msg_dict in runtime_work.message_stream(pop):
          if msg_dict.get('_delivery_ack') and not getattr(self, 'ai', None):
              msg_dict['_delivery_retry'] = True
              continue  # 처리자가 준비되지 않은 보고는 원장에 남긴다.
          self._sync_gear()
          if self._hold_while_turn_alive(msg_dict):
              continue
          # 봉투(origin·chain) — 훈련 자식의 완료 보고가 돌아오는 턴도 리허설로 돈다(에피소드·
          # 대화 스레드·CLI 세션). 에피소드 시작보다 먼저 세운다.
          with _received_envelope(msg_dict), ExitStack() as scopes:
            try:
                if not scopes.enter_context(self._scheduled_conversation(msg_dict)):
                    continue
                from_agent = msg_dict.get('from_agent', 'unknown')
                content = msg_dict.get('content', '')
                task_id = msg_dict.get('task_id')
                project_id = msg_dict.get('project_id', '')
                from thread_context import in_rehearsal as _in_rehearsal
                _conv_source = "rehearsal" if _in_rehearsal() else None

                # 에이전트 식별자: 에이전트명@프로젝트ID
                agent_identifier = f"{from_agent}@{project_id}" if project_id else from_agent

                print(f"[SystemAIRunner] 메시지 수신: {agent_identifier}")
                print(f"   내용: {content[:100]}..." if len(content) > 100 else f"   내용: {content}")

                # 프로젝트 에이전트 → 시스템 AI 메시지 DB 기록
                try:
                    save_conversation(
                        role="agent_report",
                        content=f"[수신] {agent_identifier} → 시스템 AI: {content}",
                        source=_conv_source or f"{agent_identifier}→system_ai"
                    )
                except Exception as e:
                    if msg_dict.get('_report_children'):
                        raise
                    print(f"[SystemAIRunner] 수신 메시지 DB 기록 실패: {e}")

                # 태스크 ID 추출
                extracted_task_id = task_id
                if not extracted_task_id:
                    task_match = re.search(r'\[task:([^\]]+)\]', content)
                    if task_match:
                        extracted_task_id = task_match.group(1)

                # 무태스크 위임에 태스크 발급 (2026-08-21 ③-b) — 스케줄러 하달·앱 버튼의
                # [others:delegate]{scope:system} 이 task 없이 와서, 이 런의 쓰기가
                # write_ledger·episode 에 무작업으로 남아 "왜 바뀌었나" 조인이 끊겼다.
                # HTTP 채팅 _process 의 task 발급과 대칭. ★자가점검은 제외(태스크 원장
                # 오염 방지 — 에피소드 제외와 같은 근거).
                if not extracted_task_id and from_agent != "__health_check__":
                    import uuid as _uuid
                    extracted_task_id = f"task_sysai_{_uuid.uuid4().hex[:8]}"
                    try:
                        create_task(
                            task_id=extracted_task_id,
                            requester=agent_identifier,
                            requester_channel="delegate",
                            original_request=content,
                            delegated_to="system_ai",
                        )
                    except Exception as e:
                        # 기록 실패해도 스레드 컨텍스트 task 는 세운다 —
                        # 원장·에피소드 조인이 우선, DB 태스크 원장은 부가.
                        print(f"[SystemAIRunner] 위임 태스크 기록 실패(계속): {e}")

                if extracted_task_id:
                    print(f"   [task_id] {extracted_task_id}")

                # 예약이 직접 맡긴 단일 작업의 원장 결과는 판단을 다시 생성하지 않고 전달한다.
                if extracted_task_id and self._finish_scheduled_report(extracted_task_id):
                    continue

                # 닫힌 작업에 뒤늦게 닿은 자식 보고 — 부모 턴이 결과를 이미 읽어 갔으면 새 턴을 열지 않는다(29회차 L29-1).
                # 읽어 가지 않은 응답이 하나라도 있으면 평소대로 전달한다(보고를 버리지 않는다).
                if extracted_task_id and self._report_already_collected(extracted_task_id):
                    print(f"[SystemAIRunner] 이미 회수된 보고 — 새 턴 없이 닫음: {extracted_task_id}")
                    continue

                # 위임 컨텍스트 복원
                delegation_context = None
                is_report_message = any(keyword in content for keyword in ['완료', '보고', '결과'])

                if is_report_message and extracted_task_id:
                    task = get_task(extracted_task_id)
                    if task and task.get('delegation_context'):
                        try:
                            delegation_context = json.loads(task['delegation_context'])
                            delegations = delegation_context.get('delegations', [])
                            print(f"   [위임 컨텍스트 복원] {len(delegations)}개 위임의 결과 수신")
                        except json.JSONDecodeError:
                            print(f"   [위임 컨텍스트] JSON 파싱 실패")

                # AI 처리
                if self.ai:
                    ai_message = content
                    history = []
                    from conversation_sessions import current as current_session
                    if current_session():
                        from system_ai_memory import get_history_for_ai
                        history = get_history_for_ai()

                    # 컨텍스트 리마인더 및 히스토리 구성
                    if delegation_context:
                        original_request = delegation_context.get('original_request', '')
                        completed = delegation_context.get('completed', [])

                        # 완료된 위임 기록을 히스토리로 변환
                        history = self._build_history_from_completed(completed)

                        # 완료된 작업 목록 포맷팅
                        completed_summary = self._format_completed_delegations(completed)

                        ai_message = f"""[위임 결과]
{content}

---
{completed_summary}
원래 요청: {original_request}

위 결과를 바탕으로:
- 추가 작업이 필요하면 다른 에이전트에게 위임하세요.
- 모든 작업이 완료되었으면 사용자에게 최종 결과를 전달하세요."""

                    from thread_context import set_current_task_id, clear_current_task_id, set_called_agent, did_call_agent, clear_called_agent, set_health_check_mode

                    if extracted_task_id:
                        set_current_task_id(extracted_task_id)
                    clear_called_agent()

                    # 건강 체크 메시지일 때 컨텍스트 설정 → IBL 실행 시 source=self_check으로 기록
                    _is_health_check = from_agent == "__health_check__"
                    if _is_health_check:
                        set_health_check_mode(True)

                    # 에피소드 로깅 — 위임 경로도 주행기록에 남긴다. 이 루프는 스케줄러의
                    # [others:delegate]{scope:system} 하달과 프로젝트 에이전트의 위임 보고 회수가
                    # 전부 지나는 단일 통로인데, 그동안 start/end 가 WebSocket 핸들러에만 배선돼
                    # 사각지대였다. ★자가점검(__health_check__)은 제외 — 12시간 전수 순찰이
                    # episode_log(최근 1000개 보존)를 밀어내 실사용 에피소드를 증발시킨다.
                    # 자가점검 기록은 self_checks 테이블이 이미 담당. 러너 전용 스레드라
                    # WebSocket 경로의 에피소드(다른 컨텍스트)와 충돌하지 않는다.
                    if not _is_health_check:
                        try:
                            from episode_logger import EpisodeLogger
                            EpisodeLogger.start_episode("system_ai", content)
                        except Exception:
                            pass

                    turn_failed = False
                    try:
                        if _is_health_check:
                            # 자가점검 프로브 — 인지 파이프라인 밖(에피소드·태스크 원장에서
                            # 빼는 것과 같은 근거). 12시간 전수 순찰마다 연상·분류·평가를
                            # 돌리면 프로브가 실사용 코퍼스를 밀어낸다.
                            # 인지 경로를 건너뛰는 순찰도 저장고 이동 이후의 사전을 쓴다.
                            prompt = build_system_ai_prompt(
                                user_profile=load_user_profile(),
                                git_enabled=(self.data_path / ".git").exists(),
                                model_name=self.ai.model,
                            )
                            self.ai.system_prompt = prompt
                            if self.ai._provider:
                                self.ai._provider.system_prompt = prompt
                            response = self.ai.process_message_with_history(
                                message_content=ai_message,
                                from_email=f"{from_agent}@internal",
                                history=history,
                                reply_to=f"{from_agent}@internal"
                            )
                        else:
                            from system_ai_core import SystemAITurnFailed
                            try:
                                response = self._process_via_cognition(ai_message, history, force_role=msg_dict.get('role') or '')
                            except SystemAITurnFailed as failure:
                                # 응답 없이 오류로 끝난 턴은 작업의 실패다 — 글로 바꿔 성공으로 닫지 않는다.
                                turn_failed = True
                                response = f"AI 응답 생성 실패: {failure}"
                        print(f"[SystemAIRunner] 응답 생성: {len(response)}자")

                        # 시스템 AI가 에이전트 보고를 받아 처리한 결과는 사용자에게 전달됨
                        # (에이전트에게 응답하는 것이 아님 - 시스템 AI는 위임만 하고 위임받지 않음)
                        # 최종 응답은 _finalize_task()에서 save_conversation("assistant", response)로 기록됨

                        called_another = did_call_agent()
                        if called_another and extracted_task_id and self._nothing_awaited(extracted_task_id):
                            # 이 턴이 맡긴 자식의 결과를 같은 턴에서 모두 읽어 갔다 — 기다릴 보고가 없으니 지금 닫는다.
                            called_another = False

                        if called_another:
                            # 새 위임이 발생함 → 태스크 유지, 위임 결과 대기
                            print(f"[SystemAIRunner] call_project_agent 호출됨 - 새 위임 사이클 시작")
                        else:
                            # 새 위임 없음 → 최종 응답, 태스크 완료 (삭제됨)
                            if extracted_task_id:
                                self._finalize_task(extracted_task_id, response, failed=turn_failed)
                            else:
                                print(f"[SystemAIRunner] 응답 (태스크 없음): {response[:200]}...")
                    finally:
                        # 기존엔 예외 시 컨텍스트 정리가 건너뛰어졌음(밖 except 가 잡고 다음
                        # 메시지로 넘어가 task_id 누수) → finally 로 이동해 에피소드 종료와 함께 확정.
                        clear_current_task_id()
                        clear_called_agent()
                        if _is_health_check:
                            set_health_check_mode(False)
                        try:
                            from episode_logger import EpisodeLogger
                            EpisodeLogger.end_episode()  # 미시작(자가점검)이면 no-op
                        except Exception:
                            pass

            except Exception as e:
                import traceback
                msg_dict['_delivery_retry'] = True
                print(f"[SystemAIRunner] 메시지 처리 실패: {e}")
                traceback.print_exc()

    @contextmanager
    def _scheduled_conversation(self, message):
        """예약 위임은 최신 생성 세션에서 시작하고, 후속 보고는 작업의 소속을 잇는다."""
        import conversation_sessions as sessions
        import system_ai_memory as memory
        from thread_context import actor_context, in_rehearsal

        task_id = self._message_task_id(message)
        if not task_id or in_rehearsal() or message.get('from_agent') == '__health_check__':
            yield True
            return

        # DB의 영속 연결을 먼저 읽는다. 재기동 뒤 첫 보고도 원래 세션을 찾아야 한다.
        memory.init_memory_db()
        store = sessions.SessionStore(memory.MEMORY_DB_PATH, 'conversations', 'system_ai')
        with sessions.connection(store.path) as conn:
            row = conn.execute("""SELECT s.id FROM conversation_task_links t
                JOIN conversation_sessions s ON s.id=t.session_id
                WHERE t.task_id=? AND s.owner=?""", (task_id, store.owner)).fetchone()
            if not row and message.get('origin') == 'scheduler':
                # updated_at은 예약 응답 자체가 갱신한다. 이를 쓰면 옛 대화가 계속 선택된다.
                row = conn.execute("""SELECT id FROM conversation_sessions WHERE owner=?
                    ORDER BY legacy ASC, created_at DESC, id DESC LIMIT 1""",
                                   (store.owner,)).fetchone()
        if not row:
            yield True
            return

        sid = row[0]
        # 대기 중 새 세션이 생겨도 이 실행의 대상은 바뀌지 않는다.
        with sessions.connection(store.path) as conn:
            conn.execute("""INSERT OR IGNORE INTO conversation_task_links(task_id,session_id,turn_id,revision)
                            VALUES (?,?,?,?)""", (task_id,sid,'',0))
        children = sorted(message.get('_report_children') or [])
        fresh = True
        try:
            if children:
                import hashlib
                key = hashlib.sha256(json.dumps([task_id, children]).encode()).hexdigest()
                binding, fresh = store.begin_request(sid, 'delegation:' + key, key)
                if not fresh:
                    fresh = store.resume_unwritten_report(binding)
            else:
                binding = store.begin(sid)
        except ValueError:
            with sessions.connection(store.path) as conn:
                busy = conn.execute("""SELECT 1 FROM conversation_turns
                    WHERE session_id=? AND state='running'""", (sid,)).fetchone()
            if not busy:
                raise
            with SystemAIRunner._lock:
                message['_delivery_deferred'] = True
                SystemAIRunner.held_reports.append(message)
            yield False
            return

        if not fresh:
            yield False
            return
        try:
            with sessions.scope(binding), actor_context(task_id=task_id):
                sessions.bind_task(task_id)
                # 예약 요청은 user가 아닌 agent_report로 저장된다. 후속 보고문 대신
                # 작업의 최초 요청으로 기본 제목만 채워 기존 제목은 보존한다.
                task = memory.get_task(task_id) or {}
                with sessions.connection(store.path) as conn:
                    sessions.touch(conn, sid, task.get('original_request'))
                yield True
        finally:
            task = memory.get_task(task_id) or {}
            state = ('failed' if message.get('_delivery_retry') else
                     'cancelled' if task.get('status') == 'cancelled' else
                     'failed' if task.get('status') == 'failed' else 'completed')
            store.finish(binding, state)

    @staticmethod
    def _message_task_id(msg_dict: dict):
        task_id = msg_dict.get('task_id')
        if not task_id:
            match = re.search(r'\[task:([^\]]+)\]', msg_dict.get('content') or '')
            task_id = match.group(1) if match else None
        return task_id

    def _hold_while_turn_alive(self, msg_dict: dict) -> bool:
        """대상 작업의 턴이 살아 있으면 메시지를 붙들어 둔다 — 턴이 끝난 뒤 큐로 돌려보낸다(긴문장 29회차 L29-1).

        부모가 자기 턴 안에서 `[self:task]{op: wait}` 로 기다리는 동안 자식의 완료 보고가 도착하면, 옛 구현은 그 보고로
        같은 작업의 새 턴을 열려다 조향 수명 충돌(RuntimeError)로 죽고 메시지를 버렸다. 같은 작업의 턴은 한 번에 하나다."""
        from steer_inbox import task_busy
        task_id = self._message_task_id(msg_dict)
        if not task_id or not task_busy(task_id):
            return False
        if not msg_dict.get('_held'):
            print(f"[SystemAIRunner] 작업 {task_id} 의 턴이 진행 중 — {msg_dict.get('from_agent', 'unknown')} 의 메시지를 턴 뒤로 미룸")
            msg_dict['_held'] = True
        with SystemAIRunner._lock:
            msg_dict['_delivery_deferred'] = True
            SystemAIRunner.held_reports.append(msg_dict)
        return True

    def _release_held_reports(self):
        """붙들어 둔 메시지 가운데 대상 턴이 끝난 것을 온 순서대로 큐에 돌려놓는다."""
        from steer_inbox import task_busy
        with SystemAIRunner._lock:
            if not SystemAIRunner.held_reports:
                return
            held, SystemAIRunner.held_reports = SystemAIRunner.held_reports, []
        still = []
        for msg_dict in held:
            if task_busy(self._message_task_id(msg_dict)):
                still.append(msg_dict)
            else:
                msg_dict.pop('_delivery_deferred', None)
                with SystemAIRunner._lock:
                    SystemAIRunner.internal_messages.append(msg_dict)
        if still:
            with SystemAIRunner._lock:
                SystemAIRunner.held_reports[:0] = still

    @staticmethod
    def _nothing_awaited(task_id: str) -> bool:
        """이 사이클의 자식이 모두 응답했고 그 응답을 부모 턴이 전부 읽어 갔는가."""
        from system_ai_memory import awaited_child_reports
        state = awaited_child_reports(task_id)
        return bool(state and not state["pending"] and not state["uncollected"])

    def _report_already_collected(self, task_id: str) -> bool:
        from system_ai_memory import awaited_child_reports
        state = awaited_child_reports(task_id)
        return bool(state and state["status"] in ("completed", "failed", "cancelled")
                    and not state["pending"] and not state["uncollected"])

    def _process_via_cognition(self, ai_message: str, history: list, force_role: str = "") -> str:
        """위임 한 턴을 인지 파이프라인으로 돌린다 (연상→분류→의식→실행→평가→반성→증류).

        ★2026-08-31: 이 루프는 그동안 `self.ai.process_message_with_history` 를 직접 불러
        파이프라인을 통째로 우회했다. 스케줄러 하달(`[others:delegate]{scope:system}`)이
        지나는 유일한 통로가 바로 여기라, **매일 도는 세 보고서가 인지 밖에서 살았다** —
        실측(ep2455 AI동향·ep2456 부동산·ep2457 AI팁, 08-31 04·05·06시): 로그에
        `[연상:실행기억]` 0줄, episode_summary 의 hippocampus_score·unconscious_decision·
        evaluation_result 전부 NULL, trajectory_event 에 model.round·validation.completed
        부재, 그날 증류된 코퍼스 4건 중 이 셋에서 온 것 0건. 같은 날 다른 에피소드는
        전부 채워져 있었다. 회상 없이 맨몸으로 짓다 보니 IBL 에 C 스타일 `//` 주석을
        넣어 파싱 실패하는 등, 코퍼스가 이미 아는 실수를 되풀이했다.

        api_agents._run_agent_command 가 2026-08-25 에 같은 부류로 합류한 자리와 동형이다
        (test_user_surface_pipeline 의 진입점 포크 관문 — 그 관문은 origin='user' 표식을
        보므로, 표식을 안 세우는 스케줄러 경로는 그물 밖이었다. 관문을 에피소드 진입점
        기준으로 넓힌다 → test_episode_entry_pipeline).

        모델 핀 보존: 위임 경로는 `system_ai_delegation` 핀(기본 고급, 2026-08-09 사용자
        판정)을 쓴다. 파이프라인 바깥에서 걸고 finally 에서 되돌린다 — 안쪽의 THINK/REPAIR
        스왑은 '진입 시점 provider' 로 복원하므로 겹쳐도 서로를 지우지 않는다.
        """
        from system_ai_core import (
            get_system_ai_runner, process_system_ai_message,
            _switch_to_role, _restore_provider,
        )
        runner = get_system_ai_runner()
        # ★핀을 턴 스코프 **안에서** 건다 (2026-08-31): 러너는 싱글턴이라 스코프 밖
        # 대입은 바탕 객체를 바꿔 동시에 도는 채팅 턴까지 이 핀에 끌려간다. 스코프는
        # 재진입 가능하므로 안쪽 파이프라인이 다시 열어도 이 사본을 잇는다(핀 유지).
        with runner.turn_ai_scope():
            original = _switch_to_role(runner, "system_ai",
                                       agent_id="system_ai_delegation")
            try:
                # ⑨ 봉투의 role=프롬프트 조립 선택(force_role), allowed=received() 가 세운 스레드 집합을 프롬프트 어휘 스코핑에도.
                from thread_context import get_allowed_nodes
                response, _images = process_system_ai_message(ai_message, history,
                                                              utterance_author="agent",
                                                              force_role=force_role or "",
                                                              allowed_set=get_allowed_nodes(),
                                                              raise_on_failure=True)
                return response
            finally:
                _restore_provider(runner, original)

    def _build_history_from_completed(self, completed: list) -> list:
        """완료된 위임 기록을 AI 히스토리 형식으로 변환

        Args:
            completed: 완료된 위임 기록 리스트

        Returns:
            AI 히스토리 형식의 리스트 [{"role": "...", "content": "..."}]
        """
        history = []
        for entry in completed:
            to_agent = entry.get('to', '')
            message = entry.get('message', '')
            result = entry.get('result', '')

            # 내가 위임한 내역 (assistant 역할)
            history.append({
                "role": "assistant",
                "content": f"[위임] {to_agent}에게 요청: {message}"
            })

            # 에이전트의 응답 (user 역할로 표현 - 외부 입력이므로)
            if result:
                history.append({
                    "role": "user",
                    "content": f"[{to_agent} 응답] {result[:500]}..." if len(result) > 500 else f"[{to_agent} 응답] {result}"
                })

        return history

    def _format_completed_delegations(self, completed: list) -> str:
        """완료된 위임 기록을 텍스트로 포맷팅

        Args:
            completed: 완료된 위임 기록 리스트

        Returns:
            포맷팅된 문자열
        """
        if not completed:
            return ""

        lines = ["[이미 완료된 작업]"]
        for i, entry in enumerate(completed, 1):
            to_agent = entry.get('to', '')
            result = entry.get('result', '')
            # 파일 경로가 포함된 결과는 그대로 표시, 아니면 500자로 요약
            if '파일로 저장' in result or '/outputs/' in result:
                result_summary = result[:800] if len(result) > 800 else result
            else:
                result_summary = result[:500] + "..." if len(result) > 500 else result
            lines.append(f"{i}. {to_agent}: {result_summary}")

        return "\n".join(lines) + "\n"

    def _finish_scheduled_report(self, task_id: str) -> bool:
        """예약의 단일 위임만, 모든 결과가 원장에 도착한 뒤 원문으로 종료한다."""
        task = get_task(task_id)
        if (not task or task.get("requester") != "scheduler"
                or task.get("requester_channel") != "scheduler"):
            return False
        try:
            context = json.loads(task.get("delegation_context") or "{}")
        except (ValueError, TypeError):
            return False
        if not isinstance(context, dict):
            return False
        delegations = context.get("delegations") or []
        if (not isinstance(delegations, list) or len(delegations) != 1 or context.get("completed")
                or not isinstance(delegations[0], dict)
                or delegations[0].get("delegation_message") != task.get("original_request")):
            return False
        child = delegations[0].get("child_task_id")
        recorded = context.get("responses")
        if not isinstance(recorded, list):
            return False
        responses = [r for r in recorded if isinstance(r, dict)
                     and child and r.get("child_task_id") == child]
        if task.get("pending_delegations") != 0 or len(responses) != 1:
            return False
        response = responses[0].get("response")
        if not isinstance(response, str) or not response.strip():
            return False
        if task.get("status") != "completed":
            # 실패·부분 완료 내용도 원문 그대로 전달한다. 작업 성공을 추측하지 않는다.
            self._finalize_task(task_id, response)
        return True

    def _finalize_task(self, task_id: str, response: str, failed: bool = False):
        """태스크 완료 처리 및 사용자에게 응답. failed=True 면 실패로 닫는다(접수증의 state 가 failed 가 된다)."""
        task = get_task(task_id)
        if not task:
            print(f"[SystemAIRunner] task를 찾을 수 없음: {task_id}")
            return

        requester = task.get('requester', '')
        channel = task.get('requester_channel', 'gui')
        ws_client_id = task.get('ws_client_id')

        from late_results import deliver_for_task
        from system_ai_memory import MEMORY_DB_PATH
        delivered = channel == 'gui' and deliver_for_task(MEMORY_DB_PATH, task_id, response)
        if not delivered and channel == 'gui' and ws_client_id:
            self._send_to_gui(ws_client_id, response)  # 전체 응답 전송
        else:
            print(f"[SystemAIRunner] 최종 응답: {response[:200]}...")

        # 대화 히스토리에 저장 — 리허설 턴은 rehearsal 스레드(주인의 대화와 섞지 않음)
        from thread_context import in_rehearsal as _in_rehearsal
        if not delivered:
            save_conversation("assistant", response, source=("rehearsal" if _in_rehearsal() else None))

        # 태스크 완료 (전문 저장 — 2026-10-05, 작업 조회가 요약밖에 못 주던 것 수리)
        from task_cancellation import requested
        if requested('system', task_id):
            from delegation_tasks import confirm_task_cancelled
            confirm_task_cancelled('system', task_id)
            return
        if failed:
            fail_task(task_id, response)
            print(f"[SystemAIRunner] 태스크 실패: {task_id}")
            return
        complete_task(task_id, response)
        print(f"[SystemAIRunner] 태스크 완료: {task_id}")

    def _send_to_gui(self, ws_client_id: str, response: str):
        """WebSocket을 통해 GUI에 응답 전송"""
        import asyncio

        try:
            from websocket_manager import manager

            if ws_client_id not in manager.active_connections:
                print(f"[SystemAIRunner] 클라이언트 연결 없음: {ws_client_id}")
                return

            asyncio.run(manager.send_message(ws_client_id, {
                "type": "system_ai_report",
                "content": response,
                "agent": "시스템 AI"
            }))
            print(f"[SystemAIRunner] WebSocket 전송 완료: {ws_client_id}")

        except Exception as e:
            print(f"[SystemAIRunner] GUI 전송 실패: {e}")
            import traceback
            traceback.print_exc()


# 편의 함수
def start_system_ai_runner(config: dict = None) -> SystemAIRunner:
    """시스템 AI Runner 시작 (+ 증류 영속 큐 재개 — boot_common 이 무장한 경우만)"""
    runner = SystemAIRunner(config)
    runner.start()
    try:
        from distill_queue import DistillQueue
        DistillQueue.get().resume()
    except Exception as e:
        print(f"[증류큐] 재개 실패 (무시): {e}")
    try:
        from task_workers import resume
        resume()
    except Exception as e:
        print(f"[과제 실행자] 재개 실패: {e}")
    return runner


def stop_system_ai_runner():
    """시스템 AI Runner 중지"""
    instance = SystemAIRunner.get_instance()
    if instance:
        instance.stop()
