"""
ai_agent.py - AI 에이전트 (도구 사용 지원)
IndieBiz OS Core

Anthropic, OpenAI, Google Gemini, Ollama를 지원하는 통합 AI 에이전트
- 도구(tool use) 지원
- 이미지 입력 지원
- 대화 히스토리 지원
- 스트리밍 응답 지원

모듈 구조:
- tool_loader.py: 도구 패키지 로딩/캐싱
- system_tools.py: 시스템 도구 정의/실행
- providers/: AI 프로바이더별 처리
"""

import re
from typing import Optional, List, Dict, Generator, Any, Callable

# 모듈 임포트
from tool_loader import load_agent_tools, load_installed_tools
from system_tools import SYSTEM_TOOLS, execute_tool
from providers import create_initialized_provider

# 미완료 약속 감지 — 도구 호출 없이 "하겠습니다"만 하고 끝나는 응답 방지
FORCE_EXECUTE_PROMPT = "계획을 설명하지 말고 지금 바로 도구를 사용해서 작업을 실행하세요."

_PROMISE_PATTERNS = [
    "하겠습니다", "진행하겠습니다", "시작하겠습니다",
    "분석하겠습니다", "조사하겠습니다", "검색하겠습니다",
    "작성하겠습니다", "생성하겠습니다", "수행하겠습니다",
    "파고들겠습니다", "보고드리겠습니다", "제공하겠습니다",
    "진행 중", "수행 중", "작업 계획",
    "기다려 주", "잠시만 기다려",
]


def _is_unfulfilled_promise(text: str, had_tool_calls: bool = False) -> bool:
    """도구 호출 없이 실행을 약속만 하는 응답인지 감지

    Args:
        text: AI 응답 텍스트
        had_tool_calls: 이번 턴에서 도구 호출이 있었는지

    Returns:
        True이면 미완료 약속 (도구 없이 계획만 선언)
    """
    # 도구를 사용했으면 정상 응답
    if had_tool_calls:
        return False
    # 텍스트가 짧으면 약속이 아님
    if not text or len(text) < 50:
        return False
    # 약속 패턴이 2개 이상 매칭되면 미완료 약속으로 판단
    count = sum(1 for p in _PROMISE_PATTERNS if p in text)
    return count >= 2


class AIAgent:
    """AI 에이전트 - 도구 사용 지원"""

    def __init__(
        self,
        ai_config: dict,
        system_prompt: str,
        agent_name: str = "에이전트",
        agent_id: str = None,
        project_path: str = ".",
        tools: List[Dict] = None,
        execute_tool_func: Callable = None,
        role: str = "execution",
    ):
        self.config = ai_config
        self.system_prompt = system_prompt
        self.agent_name = agent_name
        self.agent_id = agent_id
        self.project_path = project_path
        self.role = role

        # 커스텀 도구 실행 함수 (시스템 AI 등에서 사용)
        self._custom_execute_tool = execute_tool_func

        # 시스템 도구 + 프로젝트 기본 도구 + 에이전트별 도구
        if tools is not None:
            self.tools = tools
        else:
            agent_tools = load_agent_tools(project_path, agent_id)
            self.tools = SYSTEM_TOOLS + agent_tools
        if role == "execution":
            from supervision_bus import execution_tool_schema
            self.tools = list(self.tools)
            if not any(t.get("name") == "supervision" for t in self.tools):
                self.tools.append(execution_tool_schema())

        self.provider_name = ai_config.get("provider", "anthropic")
        self.model = ai_config.get("model", "claude-sonnet-4-20250514")
        self.api_key = ai_config.get("api_key", "")

        # 도구 실행 중 수집된 이미지 (턴 단위)
        self._last_tool_images = []
        # 도구 실행 결과 (턴 단위) — non-streaming 경로에서 evaluator 입력용 (legacy: 결과 문자열만)
        self._last_tool_results: List[str] = []
        # 도구 호출 구조화 이력 (턴 단위) — evaluator가 시퀀스 자체를 근거로 쓸 수 있도록
        # {name, input, result, is_error} 형태로 누적. _last_tool_results보다 정보가 풍부.
        self._last_tool_calls: List[Dict] = []

        # 프로바이더 초기화
        self._provider = None
        self._init_provider()

    def _init_provider(self):
        """프로바이더 초기화"""
        try:
            thinking_budget = self.config.get("thinkingBudget", 0)
            self._provider = create_initialized_provider(
                self.provider_name,
                api_key=self.api_key,
                model=self.model,
                system_prompt=self.system_prompt,
                tools=self.tools,
                project_path=self.project_path,
                agent_name=self.agent_name,
                agent_id=self.agent_id,
                thinking_budget=thinking_budget
            )
            from model_resolver import freeze_descriptor
            prior = self.config.get("_execution_descriptor") or {}
            desc = {**self.config, "provider": self.provider_name, "model": self.model,
                    "source": self.config.get("_gear_source") or prior.get("source") or "execution_instance"}
            self._provider.distill_descriptor = freeze_descriptor(
                {**prior, **desc}, role=prior.get("role", self.role), pin_key=prior.get("pin_key", self.agent_id))
            self._provider.agent_role = self.role
            if self.role == "consciousness":
                self._provider.max_role_rounds = 12
            if thinking_budget > 0:
                print(f"[AIAgent] Extended Thinking 활성화 (budget={thinking_budget})")
        except Exception as e:
            print(f"[AIAgent] 프로바이더 초기화 실패: {e}")
            self._provider = None

    @property
    def _client(self):
        """하위 호환성을 위한 client 속성"""
        return self._provider._client if self._provider else None

    def get_last_tool_images(self):
        """현재 턴에서 도구가 반환한 이미지 목록 반환 후 초기화"""
        images = self._last_tool_images
        self._last_tool_images = []
        return images if images else None

    def get_last_tool_results(self) -> List[str]:
        """현재 턴에서 도구가 반환한 결과 텍스트 목록 반환 후 초기화.

        non-streaming 경로에서 evaluator(_run_goal_evaluation_stream의 tool_results 인자)에
        전달하기 위해 사용. provider가 _last_tool_results 속성으로 누적한 것을 가져온다.
        """
        results = self._last_tool_results
        self._last_tool_results = []
        return results

    def get_last_tool_calls(self) -> List[Dict]:
        """현재 턴에서 호출된 도구의 구조화 이력 반환 후 초기화.

        각 항목: {name, input, result, is_error}.
        non-streaming 경로에서 evaluator의 tool_calls 인자로 전달하기 위해 사용.
        평가자가 호출 시퀀스(어떤 도구를 어떤 순서로) 자체를 근거로 쓸 수 있다.
        """
        calls = self._last_tool_calls
        self._last_tool_calls = []
        return calls

    def process_message_with_history(
        self,
        message_content: str,
        from_email: str = "",
        history: List[Dict] = None,
        reply_to: str = "",
        task_id: str = None,
        images: List[Dict] = None
    ) -> str:
        """
        메시지 처리 (히스토리 포함, 도구 사용 지원)
        미완료 약속 감지: 도구 호출 없이 "하겠습니다"만 하고 끝나면 자동으로 실행 유도

        Args:
            message_content: 사용자 메시지
            from_email: 발신자
            history: 대화 히스토리 [{"role": "user/assistant", "content": "..."}]
            reply_to: 답장 대상
            task_id: 태스크 ID
            images: 이미지 데이터 [{"base64": "...", "media_type": "image/png"}]

        Returns:
            AI 응답 텍스트
        """
        if not self._provider or not self._provider.is_ready:
            return "AI가 초기화되지 않았습니다. API 키를 확인해주세요."

        history = history or []

        # 커스텀 execute_tool이 있으면 사용, 없으면 기본 execute_tool 사용
        from supervision_bus import wrap
        tool_executor = wrap(self._custom_execute_tool or execute_tool)

        try:
            self._last_tool_images = []  # 턴 시작 시 초기화
            self._last_tool_results = []  # 턴 시작 시 초기화
            self._last_tool_calls = []  # 턴 시작 시 초기화
            response = self._provider.process_message(
                message=message_content,
                history=history,
                images=images,
                execute_tool=tool_executor
            )

            # 프로바이더에서 수집된 도구 이미지 가져오기
            if hasattr(self._provider, '_last_tool_images') and self._provider._last_tool_images:
                self._last_tool_images.extend(self._provider._last_tool_images)
                self._provider._last_tool_images = []

            # 프로바이더에서 수집된 도구 실행 결과 가져오기 (evaluator 입력용 — legacy)
            if hasattr(self._provider, '_last_tool_results') and self._provider._last_tool_results:
                self._last_tool_results.extend(self._provider._last_tool_results)
                self._provider._last_tool_results = []

            # 프로바이더에서 수집된 도구 호출 구조화 이력 가져오기 (evaluator 입력용 — 신규)
            if hasattr(self._provider, '_last_tool_calls') and self._provider._last_tool_calls:
                self._last_tool_calls.extend(self._provider._last_tool_calls)
                self._provider._last_tool_calls = []

            # 미완료 약속 감지 → 실행 유도 (1회)
            # had_tool_calls 미전달이면 기본값 False가 먹어 도구를 실제로 쓴 정상 응답도
            # "도구 안 씀"으로 취급됐다(2026-08-15 수리). 판정 근거는 바로 위에서
            # 프로바이더로부터 회수한 이 턴의 도구 이력(턴 시작 시 리셋됨).
            # 이력 속성이 없는 프로바이더(anthropic 등 in-process 계열)는 빈 리스트
            # 그대로라 옛 동작(False)과 동일 — 회귀 없음, 가드 실효는 claude_code 경로.
            _had_tools = bool(self._last_tool_calls or self._last_tool_results)
            if self.role == "execution" and _is_unfulfilled_promise(response, _had_tools):
                print(f"[AIAgent] ⚡ 미완료 약속 감지, 실행 유도")
                retry_history = list(history) + [
                    {"role": "user", "content": message_content},
                    {"role": "assistant", "content": response}
                ]
                response = self._provider.process_message(
                    message=FORCE_EXECUTE_PROMPT,
                    history=retry_history,
                    images=None,
                    execute_tool=tool_executor
                )

            return response
        except Exception as e:
            import traceback
            traceback.print_exc()
            return f"AI 응답 생성 실패: {str(e)}"

    def process_message_stream(
        self,
        message_content: str,
        history: List[Dict] = None,
        images: List[Dict] = None,
        cancel_check: Callable = None
    ) -> Generator[Dict[str, Any], None, None]:
        """
        스트리밍 메시지 처리
        미완료 약속 감지: 도구 호출 없이 "하겠습니다"만 하고 끝나면 자동으로 실행 유도

        Args:
            message_content: 사용자 메시지
            history: 대화 히스토리
            images: 이미지 데이터
            cancel_check: 중단 여부를 확인하는 콜백 함수

        Yields:
            스트리밍 이벤트 딕셔너리:
            - {"type": "text", "content": "..."} - 텍스트 청크
            - {"type": "tool_start", "id": "...", "name": "...", "input": {...}} - 도구 시작
            - {"type": "tool_result", "id": "...", "name": "...", "input": {...},
               "result": "...", "is_error": bool} - 도구 결과
              (id = start↔result 페어링 키, is_error = 성공/실패 판정. 둘 다 표면까지
               그대로 나른다 — chat_streams.tool_event_payload 가 이 계약의 유일한 통로다.)
            - {"type": "thinking", "content": "..."} - AI 사고 과정
            - {"type": "final", "content": "..."} - 최종 응답
            - {"type": "error", "content": "..."} - 에러
        """
        if not self._provider or not self._provider.is_ready:
            yield {"type": "error", "content": "AI가 초기화되지 않았습니다."}
            return

        history = history or []

        # 커스텀 execute_tool이 있으면 사용, 없으면 기본 execute_tool 사용
        from supervision_bus import wrap
        tool_executor = wrap(self._custom_execute_tool or execute_tool)

        from clue_memory import RECALL_GUIDE, bind as bind_clues
        bound = bind_clues(self, tool_executor)
        if bound is not tool_executor:
            # 재개한 CLI 턴도 같은 원칙을 본다. 후보나 검색어는 주입하지 않는다.
            message_content = f"<clue_policy>{RECALL_GUIDE}</clue_policy>\n{message_content}"
            tool_executor = bound

        # 프로바이더가 스트리밍을 지원하는지 확인
        if hasattr(self._provider, 'process_message_stream'):
            try:
                # 이벤트 수집 — final 이벤트는 미완료 약속 체크 후 전달
                had_tool_calls = False
                final_content = ""
                self._last_tool_images = []  # 턴 시작 시 초기화

                for event in self._provider.process_message_stream(
                    message=message_content,
                    history=history,
                    images=images,
                    execute_tool=tool_executor,
                    cancel_check=cancel_check
                ):
                    event_type = event.get("type", "")

                    if event_type in ("tool_start", "tool_result"):
                        had_tool_calls = True

                    # tool_result에서 이미지 수집
                    if event_type == "tool_result" and event.get("images"):
                        self._last_tool_images.extend(event["images"])

                    if event_type == "final":
                        _c = event.get("content", "")
                        # ★빈 final 은 채워진 final 을 덮지 못한다 — 프로바이더가 늦게 흘린
                        #  잔여 종료 이벤트가 실제 응답을 지우던 부류(2026-08-19 ep1251·1253·1254).
                        if _c or not final_content:
                            final_content = _c
                        # final은 아직 전달하지 않음 — 미완료 약속 체크 후 결정
                        continue

                    yield event

                # 미완료 약속 감지 → 실행 유도 (1회)
                if self.role == "execution" and _is_unfulfilled_promise(final_content, had_tool_calls):
                    print(f"[AIAgent] ⚡ 미완료 약속 감지 (스트리밍), 실행 유도")
                    yield {"type": "thinking", "content": "⚡ 실행 유도 — 계획이 아닌 실행을 시작합니다"}

                    retry_history = list(history) + [
                        {"role": "user", "content": message_content},
                        {"role": "assistant", "content": final_content}
                    ]

                    for event in self._provider.process_message_stream(
                        message=FORCE_EXECUTE_PROMPT,
                        history=retry_history,
                        images=None,
                        execute_tool=tool_executor,
                        cancel_check=cancel_check
                    ):
                        yield event
                else:
                    yield {"type": "final", "content": final_content}

            except Exception as e:
                import traceback
                traceback.print_exc()
                yield {"type": "error", "content": f"AI 응답 생성 실패: {str(e)}"}
        else:
            # 스트리밍 미지원 프로바이더는 일괄 응답
            try:
                response = self._provider.process_message(
                    message=message_content,
                    history=history,
                    images=images,
                    execute_tool=tool_executor
                )

                # 미완료 약속 감지 → 실행 유도 (1회)
                # 도구 사용 여부는 프로바이더 수집 이력으로 판정 (기본값 False 함정 수리,
                # 2026-08-15 — 이력 속성이 없는 프로바이더만 옛 동작대로 False).
                _had_tools = bool(
                    getattr(self._provider, '_last_tool_calls', None)
                    or getattr(self._provider, '_last_tool_results', None)
                )
                if self.role == "execution" and _is_unfulfilled_promise(response, _had_tools):
                    print(f"[AIAgent] ⚡ 미완료 약속 감지 (일괄), 실행 유도")
                    retry_history = list(history) + [
                        {"role": "user", "content": message_content},
                        {"role": "assistant", "content": response}
                    ]
                    response = self._provider.process_message(
                        message=FORCE_EXECUTE_PROMPT,
                        history=retry_history,
                        images=None,
                        execute_tool=tool_executor
                    )

                yield {"type": "final", "content": response}
            except Exception as e:
                yield {"type": "error", "content": f"AI 응답 생성 실패: {str(e)}"}


# ============ 하위 호환성을 위한 함수 export ============

# 기존 코드에서 직접 import하는 경우를 위해 re-export
from tool_loader import (
    load_agent_tools,
    load_installed_tools,
    load_tool_handler as _load_tool_handler,
    build_tool_package_map as _build_tool_package_map,
    get_all_tool_names,
)

from system_tools import (
    SYSTEM_TOOLS,
    execute_tool,
)
