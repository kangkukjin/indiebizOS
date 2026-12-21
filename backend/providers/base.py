"""
base.py - AI 프로바이더 기본 클래스
IndieBiz OS Core

개선 사항:
- 성능 메트릭 추적 (토큰 사용량, 지연시간)
- 재시도 설정
- 에러 복구 기본 로직
"""

import time
import contextvars
import threading
from contextlib import contextmanager
from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional, Callable
from dataclasses import dataclass, field


# ── 턴 토큰 원장 (시간·토큰 선택압의 토큰 축, 2026-08-30) ──────────────────
# 토큰은 시간과 달리 도구 호출이 아니라 *모델 호출*에서 소모되고, 한 턴이 프로바이더를
# 갈아탈 수 있어(midtier/role 스왑·평가/반성의 oneshot) 인스턴스 누적치로는 턴을 못
# 가른다. 그래서 record_request 라는 단일 길목에서 contextvar 원장에 겹쳐 적는다 —
# 궤적 척추(contextvars 승계)와 같은 결. 원장이 없으면(파이프라인 밖 호출) 무기록.
_turn_token_ledger: contextvars.ContextVar = contextvars.ContextVar(
    "turn_token_ledger", default=None)
_turn_ledger_lock = threading.RLock()
_active_turn_ledgers = {}


@contextmanager
def turn_token_scope(agent_id, task_id, aliases=(), *, hard_token_limit=None, deadline_s=None):
    """주 실행과 MCP 재진입이 공유하는 턴 원장. 다른 턴·종료된 턴은 합산하지 않는다."""
    import math
    if hard_token_limit is not None and (isinstance(hard_token_limit, bool) or not isinstance(hard_token_limit, int) or hard_token_limit <= 0):
        raise ValueError("hard_token_limit는 양의 정수 또는 null이어야 합니다")
    if deadline_s is not None and (isinstance(deadline_s, bool) or not isinstance(deadline_s, (int, float)) or not math.isfinite(deadline_s) or deadline_s <= 0):
        raise ValueError("deadline_s는 유한한 양수 또는 null이어야 합니다")
    previous = _turn_token_ledger.get()
    begin_turn_token_ledger()
    ledger = _turn_token_ledger.get()
    if hard_token_limit is not None:
        ledger["hard_token_limit"] = hard_token_limit
    if deadline_s is not None:
        ledger["deadline"] = time.monotonic() + deadline_s
    keys = {(agent, task_id) for agent in (agent_id, *aliases) if agent and task_id}
    ledger["scope_owner"] = agent_id
    ledger["scope_aliases"] = [key[0] for key in keys]
    with _turn_ledger_lock:
        if any(key in _active_turn_ledgers for key in keys):
            _turn_token_ledger.set(previous)
            raise RuntimeError("이미 실행 중인 턴의 비용 원장입니다")
        for key in keys:
            _active_turn_ledgers[key] = ledger
    try:
        yield ledger
    finally:
        with _turn_ledger_lock:
            for key in keys:
                if _active_turn_ledgers.get(key) is ledger:
                    del _active_turn_ledgers[key]
        _turn_token_ledger.set(previous)


@contextmanager
def adopt_turn_token_ledger(agent_id, task_id):
    """같은 백엔드로 돌아온 도구 호출만 활성 원장에 연결하고 워커 문맥을 복원한다."""
    with _turn_ledger_lock:
        ledger = _active_turn_ledgers.get((agent_id, task_id))
    token = _turn_token_ledger.set(ledger)
    from model_call_context import adopt_call_context
    try:
        with adopt_call_context(agent_id, task_id):
            yield
    finally:
        _turn_token_ledger.reset(token)


def begin_turn_token_ledger() -> None:
    """턴 시작 — 이 컨텍스트의 토큰 원장을 새로 편다(agent_pipeline 이 턴 머리에서 호출)."""
    _turn_token_ledger.set({"input": 0, "output": 0, "cache_read": 0, "execution_calls": 0})


def note_execution_call() -> int:
    """실행 프로바이더 호출 1건을 원장에 세고, 이 호출이 턴에서 몇 번째인지(0부터) 돌려준다.

    한 인지 턴은 실행 프로바이더를 여러 번 부를 수 있다 — goal 평가 재실행
    (cognitive_eval), 미이행 약속 재시도(ai_agent). 이 되부름은
    같은 작업의 연속이라 세션을 끊으면 안 된다(ep718: 임계 150K 때 goal 재실행 3라운드가
    태스크 도중 fresh 로 끊겨 탈선). 그래서 '턴의 첫 실행 호출인가'를 프로바이더 무관하게
    여기서 판정한다. 원장이 없으면(파이프라인 밖 직접 호출) 0 — 첫 호출로 본다."""
    led = _turn_token_ledger.get()
    if led is None:
        return 0
    n = int(led.get("execution_calls", 0))
    led["execution_calls"] = n + 1
    return n


def read_turn_tokens() -> Optional[int]:
    """턴 동안 이 컨텍스트의 모델 호출이 소모한 토큰 합(input+output).

    원장이 없거나 아무 기록이 없으면 None — 0 으로 오보하지 않는다(미측정≠공짜).
    일부 프로바이더는 output 추정치만 적으므로 하한 실측으로 읽는다."""
    led = _turn_token_ledger.get()
    if not led:
        return None
    total = int(led.get("input", 0)) + int(led.get("output", 0))
    return total if total > 0 else None


def turn_limit_reason():
    from task_tree_budget import current
    tree = current()
    if tree and tree.reason():
        return tree.reason()
    ledger = _turn_token_ledger.get()
    if not ledger:
        return None
    if ledger.get("deadline") and time.monotonic() >= ledger["deadline"]:
        return {"kind": "task_deadline", "reason": "설정된 전체 작업 시간 한도에 도달했습니다"}
    if ledger.get("hard_token_limit") and (read_turn_tokens() or 0) >= ledger["hard_token_limit"]:
        return {"kind": "task_budget", "reason": "설정된 전체 작업 토큰 한도에 도달했습니다"}
    return None


def remaining_turn_tokens():
    """명시한 전체 작업 한도의 남은 관측량. 한도가 없으면 None이다."""
    ledger = _turn_token_ledger.get() or {}
    limit = ledger.get("hard_token_limit")
    return max(0, limit - (read_turn_tokens() or 0)) if limit else None


def read_turn_cache_read_tokens() -> Optional[int]:
    """턴 동안 프리픽스 캐시에 적중한 입력 토큰 합(input 의 부분집합).

    원장이 없으면 None. 기록이 0 이면 0 — 캐시 미적중은 실측값이라 None 으로 숨기지
    않는다(2026-09-02 계측: "5만 토큰 절약" 류 주장은 이 값 없이는 검증 불가)."""
    led = _turn_token_ledger.get()
    if not led:
        return None
    return int(led.get("cache_read", 0))


# ── 벤더 usage → 원장 정규화 (단일 초크포인트, 2026-09-06) ─────────────────
# 왜 여기 한 곳인가: 09-06 실측에서 원장 사각지대가 프로바이더마다 다른 모양으로 있었다 —
# claude_code 는 캐시를 안 넘기고, codex 는 출력을 스레드 누적 그대로, gemini·ollama 는
# 벤더 usage 를 아예 안 읽고 글자수÷4 로 추정, gemini_http 는 기록 자체가 없었다. 손으로
# 셋을 고친 뒤 "거론 안 한 프로바이더는?"(사용자) — 부류 수리는 관문+초크포인트로만 닫힌다.
# 규약: input = 전체 프롬프트(캐시 적중·생성 포함), cache_read ⊆ input, output = 생성 토큰
# (추론/thinking 토큰 포함 — 벤더가 따로 주면 더한다). 인식 못 하면 None(미측정≠0).
# 프로바이더 모듈은 record_request 를 직접 부르지 않는다(test_provider_usage_ledger_gate).
_USAGE_FAMILIES = (
    # Anthropic·Claude Code·Codex exec: input_tokens (Anthropic 은 캐시분이 *빠져* 있어 더하고,
    # Codex 의 cached_input_tokens 는 input_tokens 에 이미 포함이라 더하지 않는다)
    {"detect": ("input_tokens",),
     "input": ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"),
     "output": ("output_tokens",),
     "cache_read": ("cache_read_input_tokens", "cached_input_tokens"),
     "cache_create": ("cache_creation_input_tokens", "cache_write_input_tokens")},
    # OpenAI 호환(OpenAI·DeepSeek·OpenRouter·Ollama /v1): prompt_tokens 는 캐시분 포함
    {"detect": ("prompt_tokens",),
     "input": ("prompt_tokens",), "output": ("completion_tokens",),
     "cache_read": ("prompt_cache_hit_tokens", "prompt_tokens_details.cached_tokens"),
     "cache_create": ()},
    # Gemini SDK(snake) / REST(camel): prompt_token_count 는 cached_content 포함, thoughts 는 출력
    {"detect": ("prompt_token_count", "promptTokenCount"),
     "input": ("prompt_token_count|promptTokenCount",),
     "output": ("candidates_token_count|candidatesTokenCount", "thoughts_token_count|thoughtsTokenCount"),
     "cache_read": ("cached_content_token_count", "cachedContentTokenCount"),
     "cache_create": ()},
    # Ollama 네이티브 /api: prompt_eval_count / eval_count
    {"detect": ("prompt_eval_count",),
     "input": ("prompt_eval_count",), "output": ("eval_count",),
     "cache_read": (), "cache_create": ()},
)


def _usage_get(obj, path: str):
    """dict/SDK 객체 겸용 읽기. 'a.b' 는 중첩(정본 common.field_path 위임 — 점 경로 해석은
    한 벌), 'x|y' 는 첫 존재 키. 객체 속성은 fallback 훅(호출자 정책)으로 잇는다."""
    from common.field_path import walk_path, MISSING
    for alt in path.split("|"):   # path-ok: '|' 는 대안 키 나열이지 경로 문법이 아니다
        v = walk_path(obj, alt, fallback=lambda cur, seg: getattr(cur, seg, None))
        if v is not MISSING and v is not None:
            return v
    return None


def normalize_usage(usage) -> Optional[Dict[str, int]]:
    """벤더 usage → 입출력·캐시, 제공된 경우 reasoning(출력의 부분집합). 미측정은 생략."""
    if usage is None:
        return None
    for fam in _USAGE_FAMILIES:
        if not any(_usage_get(usage, k) is not None for k in fam["detect"]):
            continue
        def _sum(keys):
            return sum(int(_usage_get(usage, k) or 0) for k in keys)
        def _first(keys):
            for k in keys:
                v = _usage_get(usage, k)
                if v:
                    return int(v)
            return 0
        n = {"input": _sum(fam["input"]), "output": _sum(fam["output"]),
             "cache_read": _first(fam["cache_read"]), "cache_create": _first(fam["cache_create"])}
        n["cache_read"] = min(n["cache_read"], n["input"])
        reasoning = _usage_get(usage, "output_tokens_details.thinking_tokens|output_tokens_details.reasoning_tokens|"
                               "completion_tokens_details.reasoning_tokens|thoughts_token_count|thoughtsTokenCount|reasoning_tokens")
        if reasoning is not None:
            n["reasoning"] = int(reasoning)  # output에 이미 포함되어 있다. 합산하지 않는다.
        return n
    return None


def extract_cached_prompt_tokens(usage) -> int:
    """프로바이더 usage 에서 프리픽스 캐시 적중 입력 토큰을 벤더 중립으로 뽑는다.

    - DeepSeek: usage.prompt_cache_hit_tokens (top-level)
    - OpenAI 호환: usage.prompt_tokens_details.cached_tokens
    - Anthropic: usage.cache_read_input_tokens
    객체(SDK pydantic)·dict 양쪽 수용. 없으면 0 — 필드 부재는 "미적중" 이 아니라
    "벤더가 안 알려줌" 이지만, 합산 원장에서는 0 으로 둔다(하한 실측)."""
    if usage is None:
        return 0
    def _get(obj, key):
        if isinstance(obj, dict):
            return obj.get(key)
        return getattr(obj, key, None)
    for key in ("prompt_cache_hit_tokens", "cache_read_input_tokens"):
        v = _get(usage, key)
        if v:
            return int(v)
    det = _get(usage, "prompt_tokens_details")
    if det is not None:
        v = _get(det, "cached_tokens")
        if v:
            return int(v)
    return 0


@dataclass
class ProviderMetrics:
    """프로바이더 성능 메트릭"""
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_cache_read_tokens: int = 0  # 입력 중 프리픽스 캐시 적중분(부분집합)
    total_requests: int = 0
    total_retries: int = 0
    total_errors: int = 0
    total_tool_calls: int = 0
    last_request_latency_ms: float = 0
    avg_request_latency_ms: float = 0
    _latencies: List[float] = field(default_factory=list)

    def record_request(self, latency_ms: float, input_tokens: int = 0, output_tokens: int = 0,
                       cache_read_tokens: int = 0):
        """요청 메트릭 기록. cache_read_tokens = input_tokens 중 캐시 적중분(별도 합산 아님)."""
        self.total_requests += 1
        self.total_input_tokens += input_tokens
        self.total_output_tokens += output_tokens
        self.total_cache_read_tokens += int(cache_read_tokens or 0)
        led = _turn_token_ledger.get()
        if led is not None:
            with _turn_ledger_lock:
                led["input"] += int(input_tokens or 0)
                led["output"] += int(output_tokens or 0)
                led["cache_read"] = led.get("cache_read", 0) + int(cache_read_tokens or 0)
        from task_tree_budget import observe
        observe(int(input_tokens or 0) + int(output_tokens or 0))
        if led is not None and led.get('checkpoint_hook'):
            led['checkpoint_hook']()
        from model_call_context import settle_model_round
        settle_model_round()
        from member_runtime import current as member_turn
        mt = member_turn()
        if mt:
            with mt['lock']:
                mt['tokens'] = mt.get('tokens', 0) + int(input_tokens or 0) + int(output_tokens or 0)
        self.last_request_latency_ms = latency_ms
        self._latencies.append(latency_ms)
        # 최근 100개만 유지
        if len(self._latencies) > 100:
            self._latencies = self._latencies[-100:]
        self.avg_request_latency_ms = sum(self._latencies) / len(self._latencies)

    def record_usage(self, latency_ms: float, usage, label: str = "", extra: str = "") -> Optional[Dict[str, int]]:
        """벤더 usage 를 원장에 적는 **유일한** 프로바이더 진입점(normalize_usage 규약).

        usage 가 None/미인식이면 지연만 적고 토큰은 미기록(None) — 0 으로 오보하지 않는다.
        label 이 있으면 표준 한 줄을 찍는다(프로바이더가 제 로그를 찍으려면 label="" 로)."""
        n = normalize_usage(usage)
        from model_call_context import record_captured_usage
        record_captured_usage(n, latency_ms, label)
        if n is None:
            self._usage_missing = True
            self.record_request(latency_ms)
            if label:
                print(f"[{label}] 토큰: 미측정 — 벤더 usage 없음(원장엔 None, 0 아님){extra}")
            return None
        from model_call_context import observe_usage
        observe_usage(n)
        self.record_request(latency_ms, n["input"], n["output"], cache_read_tokens=n["cache_read"])
        # 구조화 스텝 원장 — 관측의 진실 소스는 아래 print(산문) 가 아니라 이 한 줄이다.
        try:
            from episode_logger import notify_usage
            # ProviderMetrics 는 프로바이더 이름·모델을 모른다(label 이 유일한 단서).
            # 없으면 빈 문자열로 둔다 — 클래스명을 프로바이더로 사칭하지 않는다.
            notify_usage(label or "", "", latency_ms, n)
        except Exception:
            pass
        if label:
            cc = f", 캐시생성={n['cache_create']}" if n["cache_create"] else ""
            print(f"[{label}] 토큰: 입력={n['input']}, 출력={n['output']}{extra}, "
                  f"캐시적중={n['cache_read']}{cc}, 지연={latency_ms:.0f}ms")
        return n

    def confirm_usage(self, call_id, usage):
        """늦게 받은 호출 전체의 최종 누적값만 사용한다. 개별 라운드와 구별한다."""
        confirm = getattr(self, "_confirm_usage", None)
        totals = normalize_usage(usage)
        if not confirm or not totals or not totals["input"]:
            return False
        return confirm(call_id, totals)

    def record_retry(self):
        """재시도 기록"""
        self.total_retries += 1

    def record_error(self):
        """에러 기록"""
        self.total_errors += 1

    def record_tool_call(self, count: int = 1):
        """도구 호출 기록"""
        self.total_tool_calls += count

    def to_dict(self) -> Dict:
        """딕셔너리로 변환"""
        return {
            "total_input_tokens": self.total_input_tokens,
            "total_output_tokens": self.total_output_tokens,
            "total_cache_read_tokens": self.total_cache_read_tokens,
            "total_requests": self.total_requests,
            "total_retries": self.total_retries,
            "total_errors": self.total_errors,
            "total_tool_calls": self.total_tool_calls,
            "last_request_latency_ms": round(self.last_request_latency_ms, 2),
            "avg_request_latency_ms": round(self.avg_request_latency_ms, 2)
        }


# ============ 도구 루프 상한 (전 프로바이더 공통) ============
#
# 프로바이더마다 따로 자란 상수(anthropic·openai·ollama=30 / gemini 계열=70)를
# 2026-08-17 하나로 통일. 같은 시스템에서 어느 모델을 타느냐로 상한이 두 배 갈리던
# 것은 설계가 아니라 드리프트였다.
MAX_TOOL_ROUNDS = 100

# 상한 도달 시 '마지막 턴'에 주입하는 지시.
# ★상한 도달을 에러로 처리하지 않는다 — 하드 에러는 그때까지의 작업을 통째로 버린다.
#   대신 도구 없이 한 번 더 불러 "여기까지 했고 남은 건 이것"을 받아낸다.
FINAL_TURN_INSTRUCTION = """[시스템] 도구 사용 라운드 상한({limit}회)에 도달했다. 이번 턴에는 도구를 쓸 수 없다.

지금까지 실제로 한 일만 가지고 사용자에게 보고하라:
1. 완료한 것 — 파일 경로·변경 내용·산출물을 구체적으로
2. 착수했으나 끝내지 못한 것
3. 남은 일과, 이어서 하려면 무엇부터 하면 되는지

확인하지 못한 것을 완료했다고 쓰지 마라. 도구로 검증하지 못한 부분은 검증하지 못했다고 적어라."""

# 마지막 턴 호출마저 실패했을 때의 폴백 — 그래도 에러보다는 낫다.
FINAL_TURN_FALLBACK = (
    "(도구 사용 라운드 상한({limit}회)에 도달해 작업을 중단했습니다. "
    "마무리 보고 생성에도 실패해 진행 상황을 요약하지 못했습니다. "
    "직전까지의 도구 호출 기록을 확인해 주세요.)"
)


def build_final_turn_messages(messages: List[Dict], limit: int) -> List[Dict]:
    """마지막 턴용 메시지 = 지금까지의 대화 + 보고 지시 (OpenAI/Ollama/Anthropic 공용 형식)

    ★마지막이 이미 user면 새 메시지를 덧붙이지 않고 그 안에 이어 쓴다 — 상한에 걸리는
    시점의 마지막 메시지는 보통 tool_result(user 역할)이고, Anthropic은 연속 user
    메시지를 거절한다."""
    instruction = FINAL_TURN_INSTRUCTION.format(limit=limit)
    out = list(messages)

    if out and out[-1].get("role") == "user":
        last = dict(out[-1])
        content = last.get("content")
        if isinstance(content, list):
            last["content"] = list(content) + [{"type": "text", "text": instruction}]
        else:
            last["content"] = f"{content}\n\n{instruction}"
        out[-1] = last
        return out

    out.append({"role": "user", "content": instruction})
    return out


@dataclass
class RetryConfig:
    """재시도 설정"""
    max_retries: int = 3
    base_delay_seconds: float = 1.0
    max_delay_seconds: float = 30.0
    exponential_backoff: bool = True
    retryable_errors: tuple = (
        "rate_limit", "timeout", "server_error", "500", "502", "503", "504",
        "overloaded", "capacity", "INTERNAL"
    )

    def get_delay(self, attempt: int) -> float:
        """재시도 대기 시간 계산 (exponential backoff)"""
        if self.exponential_backoff:
            delay = self.base_delay_seconds * (2 ** attempt)
        else:
            delay = self.base_delay_seconds
        return min(delay, self.max_delay_seconds)

    def is_retryable(self, error: Exception) -> bool:
        """재시도 가능한 에러인지 확인"""
        from model_request_budget import failure_kind
        if failure_kind(error) == 'input_too_large':
            return False
        error_str = str(error).lower()
        return any(err in error_str for err in self.retryable_errors)


class BaseProvider(ABC):
    """AI 프로바이더 기본 클래스

    개선 사항:
    - 성능 메트릭 추적 (토큰 사용량, 지연시간)
    - 재시도 설정 및 기본 로직
    - 에러 복구 기본 패턴
    """

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        from model_call_context import trace_provider_method
        for name in ("process_message", "process_message_stream"):
            if name in cls.__dict__:
                setattr(cls, name, trace_provider_method(cls.__dict__[name]))

    def _tool_batch(self, calls, execute_tool, cancel_check=None):
        from tool_batch import execute

        calls = list(calls)
        final = None

        def invoke(call):
            nonlocal final
            if call.get('parse_error'):
                raise ValueError('도구 입력 JSON 파싱 오류')
            if execute_tool is None:
                raise ValueError('도구 실행 함수가 없습니다')
            raw, reply = self._execute_with_reply(execute_tool, call['name'], call['input'],
                                                  cancel_check=cancel_check, single=len(calls) == 1)
            if reply:
                final = reply
            return raw

        for call, outcome in execute(calls, self.tools, invoke, project_path=self.project_path,
                                     agent_id=self.agent_id, cancel_check=cancel_check):
            if final and not outcome.stops() and not (cancel_check and cancel_check()):
                outcome.final_reply = final
            yield call, outcome

    def _execute_with_reply(self, execute_tool, name, args, *, cancel_check=None, single=True):
        """CLI와 API 모두 같은 도구 호출 안에서 확인된 기기 회신만 최종 답으로 쓴다."""
        state = None
        payload = args
        if name == 'execute_ibl' and isinstance(args, dict) and 'finish_media' in args:
            import member_runtime
            state = member_runtime.current()
            if state is not None:
                payload = {k: v for k, v in args.items() if k != 'finish_media'}
                before = len(state.get('media_reports', ()))
        raw = self._execute_tool_to_completion(execute_tool, name, payload, cancel_check=cancel_check)
        from execution_situation import HeldForInstruction
        if isinstance(raw, HeldForInstruction):
            return raw, None
        if (single and state is not None and args['finish_media'] is True
                and not state['cancel'].is_set() and not (cancel_check and cancel_check())):
            from member_media import media_reply
            return raw, media_reply(payload, raw, state.get('media_reports', ())[before:])
        return raw, None

    def _execute_tool_to_completion(self, execute_tool, name, arguments, *, cancel_check=None):
        """All API adapters cross the same terminal-result boundary."""
        from tool_completion import await_completion, observe_wait, CompletionWaitError
        if cancel_check and cancel_check():
            return json.dumps({'success': False, 'error': '도구 제출 전 취소됨',
                               'completion_wait': 'cancelled', 'execution_status': 'not_started'}, ensure_ascii=False)
        def execute():
            from model_context import active_window
            from tool_batch import submission
            with active_window(self), submission(self.tools, name, arguments, self.project_path, self.agent_id) as allowed:
                if not allowed:
                    return HeldForInstruction()
                raw = execute_tool(name, arguments, self.project_path, self.agent_id)
            try:
                return await_completion(raw, cancel_check=cancel_check, notify=observe_wait)
            except CompletionWaitError as exc:
                return json.dumps(exc.result, ensure_ascii=False)
        from execution_situation import HeldForInstruction, run_tool
        return run_tool(name, arguments, execute)

    def __init__(
        self,
        api_key: str,
        model: str,
        system_prompt: str,
        tools: List[Dict] = None,
        project_path: str = ".",
        agent_name: str = "에이전트",
        agent_id: str = None,
        thinking_budget: int = 0,
        context_window_tokens: int = None
    ):
        self.context_window_tokens = context_window_tokens
        self.api_key = api_key
        self.model = model
        self.system_prompt = system_prompt
        self.tools = tools or []
        self.project_path = project_path
        self.agent_name = agent_name
        self.agent_id = agent_id
        self._client = None

        # Extended Thinking: 0이면 비활성, 양수면 해당 토큰 수만큼 thinking 예산
        self.thinking_budget = thinking_budget

        # 성능 메트릭
        self.metrics = ProviderMetrics()

        # 재시도 설정
        self.retry_config = RetryConfig()

        # 내부 상태
        self._pending_map_tags: List[str] = []

        # ★직전 턴의 실패 종류 (2026-09-01) — 텍스트 또는 예외 반환과 별도로
        # 실패 **범주**를 원샷 호출자에게 실어 나르는 자리.
        # 지금 쓰는 값: None(정상/미분류) · "deadline"(마감으로 끊음),
        # OpenAI SDK 계열 동기 호출의 "provider_error"·"empty_response"·"unavailable".
        # 왜 필요한가: 마감으로 끊긴 호출에 "JSON 형식이 틀렸으니 다시 출력하라"는
        # 재시도를 붙이면 범주 오류다 — 출력이 틀린 게 아니라 **없다**. 문자열을
        # 냄새 맡아 분기하면(문구 매칭) 문구가 바뀌는 날 조용히 죽으므로 값으로 나른다.
        self.last_failure_kind: Optional[str] = None

    def oneshot_view(self):
        """독립 원샷 상태. 연결 클라이언트는 공유하고 프롬프트·버퍼·계측은 호출별로 둔다."""
        import copy
        view = copy.copy(self)
        for name, value in vars(self).items():
            if isinstance(value, (dict, list, set)):
                setattr(view, name, copy.copy(value))
        view.no_tools = True
        view.agent_role = "oneshot"
        view.disable_session_persistence = True
        view.tools = []
        view.metrics = ProviderMetrics()
        view.last_failure_kind = None
        view._pending_map_tags = []
        for name in ("_last_tool_images", "_last_tool_results", "_last_tool_calls"):
            if hasattr(view, name):
                setattr(view, name, [])
        return view

    def _notify_round(self, round_no: int, budget: int):
        """도구 루프 라운드 시작 1건 — 구조화 스텝 원장 기록 + 사람용 마커 print.

        (2026-08-14) execution_rounds 관측이 `[Gemini] 라운드` 정규식에 결박돼 프로바이더
        전환만으로 조용히 끊겼던 결함의 수리 — 모든 프로바이더 루프가 이 한 줄을 부른다.
        episode_logger 부재(비정상 환경)면 print 폴백으로 강등(라운드 표시는 항상 남음)."""
        from member_runtime import current as member_turn
        mt = member_turn()
        if mt:
            with mt["lock"]:
                count = mt.get("model_calls", 0)
                limit = mt["policy"].get("max_model_calls")
                if (limit is not None and count >= int(limit)) or mt["cancel"].is_set() or __import__("time").monotonic() >= mt["deadline"]:
                    raise RuntimeError("회원 턴의 모델 호출 한도 또는 취소에 도달했습니다")
                mt["model_calls"] = count + 1
        hard_limit = turn_limit_reason()
        if hard_limit:
            raise RuntimeError(hard_limit["reason"])
        if round_no > getattr(self, "max_role_rounds", budget):
            raise RuntimeError("의식 역할의 호출 라운드 예산에 도달했습니다")
        name = type(self).__name__.replace("Provider", "")
        from model_call_context import admit_model_round
        admit_model_round()
        try:
            from episode_logger import notify_round
            notify_round(name, getattr(self, "model", "?"), round_no, budget)
        except Exception:
            print(f"[{name}] 라운드 {round_no}/{budget} 시작")

    def _final_turn(self, messages: List[Dict], max_tokens: int = 2048,
                    limit: int = MAX_TOOL_ROUNDS):
        """도구 루프 상한 착지 — 도구 없이 한 번 더 불러 성과·잔여를 받아낸다.

        상한 도달을 에러로 끝내면 그때까지의 라운드가 통째로 버려진다(사용자에게는
        "제한에 도달했습니다" 한 줄만 남는다). 여기서는 도구를 뗀 채 한 번 더 불러
        보고를 받아 정상 응답(final)으로 착지시킨다.

        프로바이더는 `_final_turn_text`만 구현하면 된다."""
        name = type(self).__name__.replace("Provider", "")
        print(f"[{name}] 도구 라운드 상한({limit}회) 도달 — 마무리 보고 턴 실행")

        text = ""
        try:
            text = (self._final_turn_text(
                build_final_turn_messages(messages, limit), max_tokens
            ) or "").strip()
        except Exception as e:
            print(f"[{name}] 마무리 보고 턴 실패: {str(e)[:200]}")

        if text:
            text += f"\n\n(도구 사용 라운드 상한 {limit}회에 도달해 여기서 중단했습니다.)"
        else:
            text = FINAL_TURN_FALLBACK.format(limit=limit)

        yield {"type": "final", "content": text}

    def _final_turn_wrap(self, text: str, limit: int) -> str:
        """마지막 턴 결과 → 사용자 응답 (문자열 반환 프로바이더용 공통 마무리)"""
        text = (text or "").strip()
        if text:
            return f"{text}\n\n(도구 사용 라운드 상한 {limit}회에 도달해 여기서 중단했습니다.)"
        return FINAL_TURN_FALLBACK.format(limit=limit)

    def _final_turn_text(self, messages: List[Dict], max_tokens: int) -> str:
        """마지막 턴 1회 비스트리밍 호출(★도구 없이). 프로바이더가 오버라이드한다.

        미구현 프로바이더는 빈 문자열 → `_final_turn`이 폴백 문구로 착지."""
        return ""

    @abstractmethod
    def init_client(self) -> bool:
        """클라이언트 초기화. 성공 시 True 반환"""
        pass

    @abstractmethod
    def process_message(
        self,
        message: str,
        history: List[Dict] = None,
        images: List[Dict] = None,
        execute_tool: Callable = None
    ) -> str:
        """
        메시지 처리

        Args:
            message: 사용자 메시지
            history: 대화 히스토리 [{"role": "user/assistant", "content": "..."}]
            images: 이미지 데이터 [{"base64": "...", "media_type": "image/png"}]
            execute_tool: 도구 실행 함수

        Returns:
            AI 응답 텍스트
        """
        pass

    @property
    def is_ready(self) -> bool:
        """클라이언트 준비 상태"""
        return self._client is not None

    def get_metrics(self) -> Dict:
        """성능 메트릭 조회"""
        return self.metrics.to_dict()

    def reset_metrics(self):
        """메트릭 초기화"""
        self.metrics = ProviderMetrics()

    def _execute_with_retry(self, func: Callable, *args, **kwargs) -> Any:
        """재시도 로직으로 함수 실행

        Args:
            func: 실행할 함수
            *args, **kwargs: 함수 인자

        Returns:
            함수 실행 결과

        Raises:
            마지막 에러 (재시도 모두 실패 시)
        """
        last_error = None

        for attempt in range(self.retry_config.max_retries + 1):
            try:
                start_time = time.time()
                result = func(*args, **kwargs)
                latency_ms = (time.time() - start_time) * 1000
                self.metrics.record_request(latency_ms)
                return result

            except Exception as e:
                last_error = e
                self.metrics.record_error()

                if attempt < self.retry_config.max_retries and self.retry_config.is_retryable(e):
                    delay = self.retry_config.get_delay(attempt)
                    self.metrics.record_retry()
                    print(f"[{self.__class__.__name__}] 재시도 {attempt + 1}/{self.retry_config.max_retries} "
                          f"({delay:.1f}s 후): {str(e)[:100]}")
                    time.sleep(delay)
                else:
                    raise

        raise last_error if last_error else Exception("Unknown error")

    # ========== Session Pruning (Atomic Message Grouping) ==========
    # 컨텍스트 관리를 위한 설정
    #
    # ★프루닝은 '컨텍스트 압력이 있을 때만' 돈다 (2026-08-17).
    #   그 전까지는 매 라운드 무조건 돌면서 최근 3라운드 밖의 도구 결과를 통째로 지웠다.
    #   컨텍스트가 35K/200K 로 텅 비어 있어도 지웠고, 지운 결과를 다음 라운드로 그대로
    #   넘기므로 소실은 영구적이었다 → 에이전트가 읽은 파일을 3라운드마다 잃고 다시 읽는
    #   러닝머신(ep1173: 30라운드 중 마지막 10라운드가 같은 파일 재-cat, 쓰기 0건).
    #   게다가 프루닝이 먼저 크기를 깎아버려 *요약해서 보존하는* compaction 이 임계값에
    #   영원히 못 닿았다(864,612자 → 9,591자, compaction 임계 410,000자 = 발동 0회).
    #   두 층의 목적은 같다("컨텍스트 초과 방지") — 그렇다면 조건도 같아야 하고,
    #   순서는 '보존(요약)이 먼저, 삭제는 최후'여야 한다.
    TOOL_RESULT_SOFT_LIMIT = 4000  # 이 이상이면 soft-trim
    TOOL_RESULT_HEAD = 1500  # head 유지 길이
    TOOL_RESULT_TAIL = 1500  # tail 유지 길이
    KEEP_RECENT_TOOL_ROUNDS = 3  # 최근 N 라운드의 도구 호출-결과 쌍을 전체 유지
    KEEP_RECENT_TOOL_RESULTS = KEEP_RECENT_TOOL_ROUNDS  # 하위 호환 alias

    # 압축은 모델 창 근처에서만. 모델 한도와 출력 여유의 정본은 model_context.
    CONTEXT_PROVIDER = "openai"
    COMPACTION_MIN_ROUNDS = 5
    PRUNE_CHAR_THRESHOLD = None

    @property
    def COMPACTION_CHAR_THRESHOLD(self):
        from model_context import input_budget
        return input_budget(self) * 2  # 기존 한글 혼합 텍스트 추정: 2자/토큰

    COMPACTION_PROMPT = """아래는 사용자의 요청을 처리하기 위해 지금까지 진행한 작업 기록입니다.
이 기록을 요약해주세요. 요약의 목적은 이후 작업을 이어갈 때 핵심 정보를 유지하는 것입니다.

반드시 포함할 내용:
1. 원래 사용자 요청의 핵심
2. 지금까지 완료된 작업 (성공/실패 구분)
3. 현재 페이지/화면의 상태 (URL, 선택된 값, 보이는 요소 등)
4. 중요한 식별자 (ref ID, 요소 이름, 선택한 옵션값 등)
5. 다음에 해야 할 작업
6. 실패한 접근법과 그 이유 (같은 실수 반복 방지)

<summary> 태그로 감싸서 작성하세요."""

    # ========== Auto-Continue 설정 ==========
    MAX_AUTO_CONTINUES = 3  # max_tokens 초과 시 이어쓰기 최대 횟수
    CONTINUATION_PROMPT = "이전 응답이 잘렸습니다. 중단된 곳에서 이어서 작성해주세요."

    # 원샷(분류·평가·증류·번역) 계약용 — True면 하이브리드 thinking 모델의 추론 모드를 끈다.
    # 지원 프로바이더만 해석(DeepSeek/Gemini/OpenRouter 등), 나머지는 무시. ep889: thinking이
    # max_tokens를 전부 태워 텍스트 0자 → Auto-Continue/빈응답 재시도 연쇄로 증류 1건에 7콜 4.5분.
    disable_thinking = False
    # 턴 단위 추론 예산 — 차선(EXECUTE/THINK)이 정한다(model_resolver.reasoning_for_lane).
    # "off"=이 턴의 요청에서 확장 추론·하이브리드 thinking 을 싣지 않는다(프로바이더가 자기 표기로
    # 번역: DeepSeek thinking disabled / Anthropic·Gemini budget 0 / o-시리즈 effort 생략).
    # "default"=티어·프로바이더 기본. 턴 사본(per_turn_provider_view)에만 찍혀 캐시 객체는 불변.
    reasoning_mode = "default"
    # 원샷 버킷(분류·증류·brief 등 도구 없는 1회 호출) — 지원 프로바이더(claude_code)는 내장 도구
    # 스키마·MCP 브리지·도구 정책을 싣지 않는다(컨텍스트 29.5K→3.9K 실측, 2026-08-21).
    no_tools = False
    # thinking 차단 파라미터를 400 거부하는 모델(gemini flash-latest 부류) 자가치유 표식 —
    # 한 번 거부되면 그 프로바이더 인스턴스(=모델별 캐시)에선 차단 시도를 접는다.
    _thinking_off_unsupported = False

    def _soft_trim_content(self, content: str) -> str:
        """긴 텍스트를 head + tail로 soft-trim"""
        if len(content) <= self.TOOL_RESULT_SOFT_LIMIT:
            return content

        head = content[:self.TOOL_RESULT_HEAD]
        tail = content[-self.TOOL_RESULT_TAIL:]
        original_len = len(content)
        return f"{head}\n\n... [중략: 원본 {original_len}자] ...\n\n{tail}"

    # ========== Atomic Message Grouping ==========
    # tool_use(assistant) ↔ tool_result(user/tool) 쌍을 원자적 그룹으로 묶어
    # pruning 시 쌍이 깨지지 않도록 보장한다.

    def _build_message_groups_anthropic(self, messages: List[Dict]) -> List[tuple]:
        """Anthropic 형식에서 원자적 메시지 그룹 빌드

        Anthropic 패턴:
          messages[i]   = {"role": "assistant", "content": [...tool_use blocks...]}
          messages[i+1] = {"role": "user", "content": [...tool_result blocks...]}

        Returns:
            [(assistant_idx 또는 None, [result_indices]), ...]
        """
        groups = []
        for j, msg in enumerate(messages):
            if msg.get("role") != "user":
                continue
            content = msg.get("content", [])
            if not isinstance(content, list):
                continue
            if not any(c.get("type") == "tool_result" for c in content):
                continue

            # tool_result user 메시지 발견 → 이전 assistant의 tool_use 쌍 찾기
            assistant_idx = None
            if j > 0 and messages[j - 1].get("role") == "assistant":
                asst_content = messages[j - 1].get("content", [])
                if isinstance(asst_content, list) and any(
                    c.get("type") == "tool_use" for c in asst_content
                ):
                    assistant_idx = j - 1

            groups.append((assistant_idx, [j]))
        return groups

    def _build_message_groups_openai(self, messages: List[Dict]) -> List[tuple]:
        """OpenAI/Ollama 형식에서 원자적 메시지 그룹 빌드

        OpenAI 패턴:
          messages[i]     = {"role": "assistant", "tool_calls": [...]}
          messages[i+1..] = {"role": "tool", "tool_call_id": "...", "content": "..."}

        Returns:
            [(assistant_idx, [result_indices]), ...]
        """
        groups = []
        i = 0
        while i < len(messages):
            msg = messages[i]
            if msg.get("role") == "assistant" and msg.get("tool_calls"):
                result_indices = []
                j = i + 1
                while j < len(messages) and messages[j].get("role") == "tool":
                    result_indices.append(j)
                    j += 1
                if result_indices:
                    groups.append((i, result_indices))
                i = j
            else:
                i += 1
        return groups

    def _build_message_groups_gemini(self, contents: List) -> List[tuple]:
        """Gemini 형식에서 원자적 메시지 그룹 빌드

        Gemini 패턴:
          contents[i]   = model Content with functionCall parts
          contents[i+1] = tool Content with functionResponse parts

        Returns:
            [(model_idx 또는 None, [result_indices]), ...]
        """
        groups = []
        for j, msg in enumerate(contents):
            parts = self._gemini_get_parts(msg)
            if not any(self._gemini_has_function_response(p) for p in parts):
                continue

            # functionResponse 메시지 발견 → 이전 model의 functionCall 쌍 찾기
            model_idx = None
            if j > 0:
                prev_parts = self._gemini_get_parts(contents[j - 1])
                if any(self._gemini_has_function_call(p) for p in prev_parts):
                    model_idx = j - 1

            groups.append((model_idx, [j]))
        return groups

    @staticmethod
    def _gemini_get_parts(msg) -> List:
        """Gemini 메시지에서 parts 추출 (dict 또는 Content 객체)"""
        if isinstance(msg, dict):
            return msg.get("parts", [])
        return getattr(msg, "parts", [])

    @staticmethod
    def _gemini_has_function_response(part) -> bool:
        """part에 functionResponse가 있는지 확인"""
        if isinstance(part, dict):
            return "functionResponse" in part
        return getattr(part, "function_response", None) is not None

    @staticmethod
    def _gemini_has_function_call(part) -> bool:
        """part에 functionCall이 있는지 확인"""
        if isinstance(part, dict):
            return "functionCall" in part
        return getattr(part, "function_call", None) is not None

    # ========== Pruning 메서드 (Atomic Grouping 기반) ==========

    def _prune_messages_anthropic(self, messages: List[Dict], keep_recent: int = None) -> List[Dict]:
        """Anthropic 형식 메시지에서 오래된 도구 결과를 원자적 그룹 단위로 마스킹

        원자적 그룹: assistant(tool_use) + user(tool_result) 쌍
        - old 그룹: tool_result 내용을 마스킹 (assistant 구조는 API 호환 위해 보존)
        - recent 그룹: soft-trim 적용
        """
        keep_recent = keep_recent or self.KEEP_RECENT_TOOL_ROUNDS

        groups = self._build_message_groups_anthropic(messages)
        if not groups:
            return messages

        # old/recent 그룹 분리
        if len(groups) <= keep_recent:
            old_groups = []
            recent_groups = groups
        else:
            old_groups = groups[:-keep_recent]
            recent_groups = groups[-keep_recent:]

        # 인덱스 세트 구축
        old_result_indices = set()
        for _, result_indices in old_groups:
            old_result_indices.update(result_indices)

        recent_result_indices = set()
        for _, result_indices in recent_groups:
            recent_result_indices.update(result_indices)

        pruned = []
        for i, msg in enumerate(messages):
            if i in old_result_indices:
                # old 그룹의 tool_result → 마스킹
                new_content = []
                for c in msg.get("content", []):
                    if c.get("type") == "tool_result":
                        # [images] 이미지 포함 tool_result(list)도 텍스트로 대체
                        if isinstance(c.get("content"), list):
                            new_content.append({**c, "content": "[이전 스크린샷 및 도구 결과 생략됨]"})
                        else:
                            new_content.append({**c, "content": "[이전 도구 결과 생략됨]"})
                    else:
                        new_content.append(c)
                pruned.append({"role": msg["role"], "content": new_content})
            elif i in recent_result_indices:
                # recent 그룹의 tool_result → soft-trim
                new_content = []
                for c in msg.get("content", []):
                    if c.get("type") == "tool_result" and isinstance(c.get("content"), str):
                        new_content.append({**c, "content": self._soft_trim_content(c["content"])})
                    elif c.get("type") == "tool_result" and isinstance(c.get("content"), list):
                        # [images] 이미지 포함 최근 tool_result → 이미지 유지, 텍스트만 trim
                        trimmed_content = []
                        for block in c["content"]:
                            if block.get("type") == "text":
                                trimmed_content.append({**block, "text": self._soft_trim_content(block["text"])})
                            else:
                                trimmed_content.append(block)  # 이미지 블록 유지
                        new_content.append({**c, "content": trimmed_content})
                    else:
                        new_content.append(c)
                pruned.append({"role": msg["role"], "content": new_content})
            else:
                # assistant 메시지 및 일반 메시지 → 그대로 보존
                pruned.append(msg)

        return pruned

    def _prune_messages_openai(self, messages: List[Dict], keep_recent: int = None) -> List[Dict]:
        """OpenAI/Ollama 형식 메시지에서 오래된 도구 결과를 원자적 그룹 단위로 마스킹

        원자적 그룹: assistant(tool_calls) + role="tool" 메시지들
        - old 그룹: tool 메시지 내용을 마스킹 (assistant 구조는 보존)
        - recent 그룹: soft-trim 적용
        """
        keep_recent = keep_recent or self.KEEP_RECENT_TOOL_ROUNDS

        groups = self._build_message_groups_openai(messages)
        if not groups:
            return messages

        # old/recent 그룹 분리
        if len(groups) <= keep_recent:
            old_groups = []
            recent_groups = groups
        else:
            old_groups = groups[:-keep_recent]
            recent_groups = groups[-keep_recent:]

        # 인덱스 세트 구축
        old_result_indices = set()
        for _, result_indices in old_groups:
            old_result_indices.update(result_indices)

        recent_result_indices = set()
        for _, result_indices in recent_groups:
            recent_result_indices.update(result_indices)

        pruned = []
        for i, msg in enumerate(messages):
            if i in old_result_indices:
                # old 그룹의 tool → 마스킹
                # [images] 이미지 주입된 user 메시지도 텍스트로 대체
                content = msg.get("content", "")
                if isinstance(content, list):
                    pruned.append({**msg, "content": "[이전 스크린샷 및 도구 결과 생략됨]"})
                else:
                    pruned.append({**msg, "content": "[이전 도구 결과 생략됨]"})
            elif i in recent_result_indices:
                # recent 그룹의 tool → soft-trim
                content = msg.get("content", "")
                if isinstance(content, str):
                    pruned.append({**msg, "content": self._soft_trim_content(content)})
                elif isinstance(content, list):
                    # [images] 이미지 포함 최근 메시지 → 이미지 유지, 텍스트만 trim
                    trimmed = []
                    for block in content:
                        if isinstance(block, dict) and block.get("type") == "text":
                            trimmed.append({**block, "text": self._soft_trim_content(block["text"])})
                        else:
                            trimmed.append(block)
                    pruned.append({**msg, "content": trimmed})
                else:
                    pruned.append(msg)
            else:
                # assistant 메시지 및 일반 메시지 → 그대로 보존
                pruned.append(msg)

        return pruned

    def _prune_messages_gemini(self, contents: List, keep_recent: int = None) -> List:
        """Gemini 형식 메시지에서 오래된 도구 결과를 원자적 그룹 단위로 마스킹

        원자적 그룹: model(functionCall) + tool(functionResponse) 쌍
        - old 그룹: functionResponse를 마스킹 (dict만, Content 객체는 immutable)
        - recent 그룹: 그대로 보존
        """
        keep_recent = keep_recent or self.KEEP_RECENT_TOOL_ROUNDS

        groups = self._build_message_groups_gemini(contents)
        if not groups:
            return contents

        # old/recent 그룹 분리
        if len(groups) <= keep_recent:
            old_groups = []
        else:
            old_groups = groups[:-keep_recent]

        old_result_indices = set()
        for _, result_indices in old_groups:
            old_result_indices.update(result_indices)

        pruned = []
        for i, msg in enumerate(contents):
            if i in old_result_indices:
                # dict만 마스킹 (Content 객체는 immutable이므로 그대로)
                if isinstance(msg, dict):
                    new_parts = []
                    for p in msg.get("parts", []):
                        if "functionResponse" in p:
                            new_parts.append({
                                "functionResponse": {
                                    "name": p["functionResponse"].get("name", "unknown"),
                                    "response": {"result": "[이전 도구 결과 생략됨]"}
                                }
                            })
                        else:
                            new_parts.append(p)
                    pruned.append({"role": msg.get("role"), "parts": new_parts})
                else:
                    pruned.append(msg)
            else:
                pruned.append(msg)

        return pruned

    def _verify_tool_result(self, tool_name: str, tool_input: Dict, tool_output: str) -> tuple[str, bool]:
        """도구 결과 검증 (기본 구현)

        Args:
            tool_name: 도구 이름
            tool_input: 도구 입력
            tool_output: 도구 출력

        Returns:
            (검증된 출력, 에러 여부)
        """
        # 빈 결과 검증
        if not tool_output or tool_output.strip() == "":
            return f"도구 '{tool_name}'이 빈 결과를 반환했습니다.", True

        # None 결과 검증
        if tool_output == "None":
            return f"도구 '{tool_name}'이 None을 반환했습니다.", True

        # API·MCP 모두 실행기의 구조화 상태를 운반한다. 본문은 업무 값이다.
        from ibl_result_transport import tool_result_is_error
        return tool_output, tool_result_is_error(tool_output)

    # ========== Rolling Compaction ==========

    def _estimate_content_size(self, messages_or_contents) -> int:
        """메시지/컨텐츠의 총 글자 수 추정

        Gemini Content 객체, OpenAI dict, Anthropic dict 모두 처리
        """
        import json as _json
        total = 0
        for msg in messages_or_contents:
            if isinstance(msg, dict):
                total += len(_json.dumps(msg, ensure_ascii=False, default=str))
            else:
                # Gemini Content 객체
                parts = getattr(msg, "parts", [])
                for part in parts:
                    if hasattr(part, "text") and part.text:
                        total += len(part.text)
                    elif hasattr(part, "function_call") and part.function_call:
                        total += len(str(part.function_call))
                    elif hasattr(part, "function_response") and part.function_response:
                        total += len(str(part.function_response))
                    else:
                        total += 100  # 이미지 등 기타
        return total

    def _should_compact(self, messages_or_contents, iteration: int, output_tokens=None) -> bool:
        """Compaction이 필요한지 판단

        조건:
        1. 최소 라운드 이상 진행
        2. 컨텐츠 크기가 임계값 초과
        """
        if iteration < self.COMPACTION_MIN_ROUNDS:
            return False

        from model_context import input_budget, request_chars
        content_size = request_chars(self, messages_or_contents)
        threshold = input_budget(self, output_tokens) * 2
        should = content_size >= threshold
        if should:
            print(f"[Compaction] 모델 창 근접: {content_size:,}자 >= {threshold:,}자 (iteration={iteration})")
        return should

    # ── 공유 compaction 절차 (프로바이더는 '요약 1회 호출'만 채운다) ──────
    # ★2026-08-19: 요약→교체 절차는 프로바이더마다 같고, 다른 건 요약을 부르는 방법뿐이다.
    #   그래서 절차를 여기 한 벌 두고 프로바이더는 _summarize_for_compaction 만 구현한다.
    #   그전엔 절차가 openai/gemini/anthropic 에 복제돼 있었고, http 변종 2종은 복제조차
    #   못 받아 COMPACTION_CHAR_THRESHOLD 만 선언한 채 부르는 쪽이 없었다(선언-호출 분리 드리프트).

    def _summarize_for_compaction(self, summary_input: str) -> str:
        """요약 1회 호출 — 프로바이더가 구현한다. 빈 문자열이면 compaction 포기(프루닝 폴백).

        ★원샷 계약이므로 추론을 반드시 꺼야 한다: 하이브리드 thinking 모델은 추론이
          max_tokens 를 전부 태워 본문 0자를 돌려주고, 그러면 보존 층이 무너진다(ep1177).
        기본 구현은 빈 문자열 = 미구현 프로바이더는 지금까지처럼 프루닝만 한다."""
        return ""

    def _compaction_summary_input(self, summary_text: str) -> str:
        """이전 요약 + 이번 작업 기록을 합쳐 요약 입력을 만든다(과길면 양끝 보존 중략)."""
        prev = getattr(self, "_compaction_summary", None)
        prev_summary = f"\n\n[이전 요약]\n{prev}\n\n" if prev else ""
        summary_input = f"{prev_summary}[작업 기록]\n{summary_text}"
        if len(summary_input) > 100000:
            summary_input = summary_input[:50000] + "\n\n... (중략) ...\n\n" + summary_input[-50000:]
        return summary_input

    @staticmethod
    def _unwrap_summary_tag(summary: str) -> str:
        """<summary>...</summary> 로 감싸 왔으면 벗긴다."""
        import re as _re
        m = _re.search(r'<summary>(.*?)</summary>', summary or "", _re.DOTALL)
        return m.group(1).strip() if m else (summary or "").strip()

    def _compaction_preamble_text(self, summary: str) -> str:
        return (f"<compaction_summary>\n{summary}\n</compaction_summary>\n\n"
                "위 요약은 이전 작업 기록의 압축본입니다. 이 맥락을 유지하면서 작업을 계속하세요.")

    _COMPACTION_ACK = "이전 작업 요약을 확인했습니다. 요약된 맥락을 유지하며 작업을 계속하겠습니다."

    def _openai_compaction_ack(self):
        """OpenAI형 compaction 뒤에 넣을 확인 턴.

        보통 OpenAI 호환 프로바이더에는 무해하지만, DeepSeek thinking+tools 규약은
        assistant 턴의 reasoning_content 재전송을 요구한다. 모델이 실제로 만들지 않은
        합성 ACK에는 되돌려 보낼 추론이 없으므로 DeepSeek 두 경로가 None으로 끈다.
        """
        return {"role": "assistant", "content": self._COMPACTION_ACK}

    def _log_compaction_size(self, label: str, before, after) -> None:
        before_size = self._estimate_content_size(before)
        after_size = self._estimate_content_size(after)
        if before_size:
            pct = (1 - after_size / before_size) * 100
            print(f"[Compaction][{label}] 크기 변화: {before_size:,}자 → {after_size:,}자 ({pct:.0f}% 감소)")

    def _compact_openai_shape(self, messages: List[Dict], label: str) -> List[Dict]:
        """OpenAI 형식(role/content/tool_calls) 메시지의 rolling compaction — 공유 구현.

        openai.py 와 deepseek_http.py 가 함께 쓴다. ★고아 tool 메시지 제거가 이 안에 있으므로
        이 함수를 쓰는 쪽은 400("Messages with role 'tool' must be a response to a preceding
        message with 'tool_calls'", ep1176)을 자동으로 면한다 — 배선하는 쪽이 잊을 수 없게."""
        keep_recent = self.KEEP_RECENT_TOOL_ROUNDS * 2 + 2
        system_messages = [m for m in messages if m.get("role") == "system"]
        non_system = [m for m in messages if m.get("role") != "system"]

        summary_text, recent_messages = self._extract_text_for_summary(non_system, keep_recent)
        if not summary_text:
            return messages

        print(f"[Compaction][{label}] 요약 시작: {len(summary_text):,}자 → AI 요약 요청")
        try:
            summary = self._unwrap_summary_tag(
                self._summarize_for_compaction(self._compaction_summary_input(summary_text)))
            if not summary:
                print(f"[Compaction][{label}] 요약 생성 실패, 프루닝으로 대체")
                return messages

            self._compaction_summary = summary
            print(f"[Compaction][{label}] 요약 완료: {len(summary):,}자")

            compacted = list(system_messages)
            compacted.append({"role": "user",
                              "content": self._compaction_preamble_text(summary)})
            ack = self._openai_compaction_ack()
            if ack:
                compacted.append(ack)
            # 최근 메시지 추가 (+ 고아 tool 메시지 최후 방어선 — 남으면 400 으로 작업이 죽는다)
            compacted.extend(recent_messages)
            compacted = self._drop_orphan_tool_messages(compacted)

            self._log_compaction_size(label, messages, compacted)
            return compacted
        except Exception as e:
            print(f"[Compaction][{label}] 요약 생성 예외: {e}, 프루닝으로 대체")
            return messages

    def _compact_gemini_http_shape(self, contents: List, label: str) -> List:
        """Gemini REST 형식({role, parts}) 컨텐츠의 rolling compaction — gemini_http 전용.

        SDK 판(gemini.py)은 Content 객체를 다뤄 자기 구현을 쓴다. 여기선 dict 만 만든다.
        고아 방어는 _extract_text_for_summary 의 경계 스냅이 담당한다
        (functionResponse 로 시작하는 자리는 스냅이 앞으로 밀어 잘리지 않는다)."""
        keep_recent = self.KEEP_RECENT_TOOL_ROUNDS * 2 + 2
        summary_text, recent_contents = self._extract_text_for_summary(contents, keep_recent)
        if not summary_text:
            return contents

        print(f"[Compaction][{label}] 요약 시작: {len(summary_text):,}자 → AI 요약 요청")
        try:
            summary = self._unwrap_summary_tag(
                self._summarize_for_compaction(self._compaction_summary_input(summary_text)))
            if not summary:
                print(f"[Compaction][{label}] 요약 생성 실패, 프루닝으로 대체")
                return contents

            self._compaction_summary = summary
            print(f"[Compaction][{label}] 요약 완료: {len(summary):,}자")

            compacted = [
                {"role": "user",
                 "parts": [{"text": self._compaction_preamble_text(summary)}]},
                {"role": "model", "parts": [{"text": self._COMPACTION_ACK}]},
            ]
            compacted.extend(recent_contents)

            self._log_compaction_size(label, contents, compacted)
            return compacted
        except Exception as e:
            print(f"[Compaction][{label}] 요약 생성 예외: {e}, 프루닝으로 대체")
            return contents

    def _should_prune(self, messages_or_contents, iteration: int = None, output_tokens=None) -> bool:
        """프루닝(삭제)이 필요한지 판단 — 컨텍스트 압력이 있을 때만 True.

        압력이 없으면 지우지 않는다. 도구 결과는 이미 실행 시점에
        MAX_TOOL_RESULT_LENGTH 로 한 번 잘려 들어오므로, 압력 전까지는
        '읽은 것을 그대로 들고 있는' 편이 항상 낫다.

        ★COMPACTION_MIN_ROUNDS 전에는 지우지 않는다: 그 구간은 compaction 이
        자격 미달이라, 여기서 지우면 '보존(요약)이 먼저'라는 순서가 깨진다
        (ep1176 실측 — 라운드 5 에서 프루닝이 먼저 삭제했고 요약은 9라운드에야 돌았다)."""
        if iteration is not None and iteration < self.COMPACTION_MIN_ROUNDS:
            return False
        from model_context import input_budget, request_chars
        threshold = self.PRUNE_CHAR_THRESHOLD or input_budget(self, output_tokens) * 2
        content_size = request_chars(self, messages_or_contents)
        should = content_size >= threshold
        if should:
            print(f"[Pruning] 압력 도달: {content_size:,}자 >= {threshold:,}자 → 오래된 도구 결과 마스킹")
        return should

    @staticmethod
    def _is_dependent_continuation(msg) -> bool:
        """앞 메시지(도구 호출)에 딸린 '응답' 메시지인가 — 여기서 잘리면 고아가 된다.

        세 형식을 모두 본다:
        - OpenAI/Ollama: role == "tool"
        - Anthropic: role == "user" + content 안에 tool_result 블록
        - Gemini: parts 안에 functionResponse (dict) / function_response (Content 객체)
        """
        if isinstance(msg, dict):
            if msg.get("role") == "tool":
                return True
            content = msg.get("content")
            if msg.get("role") == "user" and isinstance(content, list):
                if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
                    return True
            parts = msg.get("parts")
            if isinstance(parts, list):
                if any(isinstance(p, dict) and "functionResponse" in p for p in parts):
                    return True
            return False

        # Gemini types.Content 객체
        parts = getattr(msg, "parts", None)
        if isinstance(parts, list):
            return any(getattr(p, "function_response", None) is not None for p in parts)
        return False

    def _drop_orphan_tool_messages(self, messages: List[Dict]) -> List[Dict]:
        """앞선 tool_calls 를 잃은 고아 tool 메시지 제거 (OpenAI/Ollama 형식, 최후 방어선).

        경계 스냅이 제대로 되면 여기서 걸릴 게 없다. 그래도 두는 이유 = 이 부류의 실패가
        400 으로 *작업 전체*를 죽이기 때문. 조용히 버리지 않고 무엇을 버렸는지 남긴다."""
        pending = set()
        out = []
        for msg in messages:
            role = msg.get("role")
            if role == "assistant" and msg.get("tool_calls"):
                pending = {tc.get("id") for tc in msg["tool_calls"] if isinstance(tc, dict)}
                out.append(msg)
                continue
            if role == "tool":
                if msg.get("tool_call_id") in pending:
                    out.append(msg)
                else:
                    print(f"[Compaction] 고아 tool 메시지 제거: id={msg.get('tool_call_id')}")
                continue
            if role in ("user", "assistant", "system"):
                pending = set()
            out.append(msg)
        return out

    def _snap_cut_to_group_boundary(self, messages_or_contents, cut: int) -> int:
        """자를 위치를 원자적 그룹의 시작으로 당긴다(앞으로 민다).

        cut 위치의 메시지가 '앞선 도구 호출에 딸린 응답'이면 그 호출까지 최근 쪽에
        포함되도록 cut 을 하나씩 줄인다. 짝을 깨는 것보다 덜 요약하는 편이 항상 낫다."""
        cut = max(0, min(cut, len(messages_or_contents) - 1))
        while cut > 0 and self._is_dependent_continuation(messages_or_contents[cut]):
            cut -= 1
        return cut

    def _extract_text_for_summary(self, messages_or_contents, keep_recent: int = 3) -> tuple:
        """요약 대상 텍스트 추출 및 최근 메시지 분리

        Returns:
            (summary_text: str, recent_messages: list)
            - summary_text: 오래된 메시지들을 텍스트로 변환한 것
            - recent_messages: 유지할 최근 메시지들
        """
        import json as _json
        total = len(messages_or_contents)

        if total <= keep_recent:
            return "", messages_or_contents

        # ★자를 위치를 '원자적 그룹 경계'로 스냅한다 (2026-08-17).
        #   그냥 인덱스로 자르면 assistant(tool_calls) + tool(결과) 쌍이 한가운데서 끊겨
        #   앞선 호출을 잃은 고아 tool 메시지가 남고, API 가 400 으로 거절한다
        #   ("Messages with role 'tool' must be a response to a preceding message with
        #   'tool_calls'" — ep1176 실측으로 작업 전체가 죽었다).
        #   경계는 항상 *앞으로* 민다 = 최근 쪽에 더 담는다(짝을 깨느니 덜 요약한다).
        cut = self._snap_cut_to_group_boundary(messages_or_contents, total - keep_recent)
        if cut <= 0:
            return "", messages_or_contents

        old_messages = messages_or_contents[:cut]
        recent_messages = messages_or_contents[cut:]

        # 오래된 메시지를 텍스트로 변환
        lines = []
        for msg in old_messages:
            if isinstance(msg, dict):
                role = msg.get("role", "unknown")
                content = msg.get("content", "")
                if isinstance(content, list):
                    # Anthropic/OpenAI의 복합 content
                    text_parts = []
                    for c in content:
                        if isinstance(c, dict):
                            if c.get("type") == "text":
                                text_parts.append(c.get("text", ""))
                            elif c.get("type") == "tool_result":
                                tr_content = c.get("content", "")
                                if isinstance(tr_content, str):
                                    text_parts.append(f"[도구결과:{c.get('tool_use_id','')}] {tr_content[:500]}")
                                else:
                                    text_parts.append(f"[도구결과:{c.get('tool_use_id','')}] (복합데이터)")
                            elif c.get("type") == "tool_use":
                                text_parts.append(f"[도구호출:{c.get('name','')}] {_json.dumps(c.get('input',{}), ensure_ascii=False)[:300]}")
                        elif isinstance(c, str):
                            text_parts.append(c)
                    content = "\n".join(text_parts)
                elif isinstance(content, str) and "[이전 도구 결과 생략됨]" in content:
                    content = "(생략됨)"

                # content가 None인 경우 빈 문자열로 처리
                if content is None:
                    content = ""

                # OpenAI tool_calls
                if msg.get("tool_calls"):
                    tc_names = [tc.get("function", {}).get("name", "") for tc in msg["tool_calls"]]
                    content += f" [도구호출: {', '.join(tc_names)}]"

                # Gemini REST 형식({role, parts}) — "content" 키가 없어 위에서 빈 문자열이 된다.
                # ★2026-08-19: 이 갈래가 없으면 gemini_http 의 요약 입력이 통째로 빈 줄이 되어
                #   요약이 무의미해진다(SDK 판은 아래 Content 객체 갈래가 받는다).
                if not content and isinstance(msg.get("parts"), list):
                    part_texts = []
                    for p in msg["parts"]:
                        if not isinstance(p, dict):
                            continue
                        if p.get("text"):
                            part_texts.append(str(p["text"])[:1000])
                        elif "functionCall" in p:
                            part_texts.append(f"[도구호출:{(p['functionCall'] or {}).get('name', '')}]")
                        elif "functionResponse" in p:
                            fr = p["functionResponse"] or {}
                            part_texts.append(
                                f"[도구결과:{fr.get('name', '')}] {str(fr.get('response', ''))[:500]}")
                    content = " | ".join(part_texts)

                lines.append(f"[{role}] {content[:1000]}")
            else:
                # Gemini Content 객체
                role = getattr(msg, "role", "unknown")
                parts = getattr(msg, "parts", [])
                part_texts = []
                for part in parts:
                    if hasattr(part, "text") and part.text:
                        part_texts.append(part.text[:1000])
                    elif hasattr(part, "function_call") and part.function_call:
                        fc = part.function_call
                        part_texts.append(f"[도구호출:{getattr(fc, 'name', '')}]")
                    elif hasattr(part, "function_response") and part.function_response:
                        fr = part.function_response
                        result = getattr(fr, "response", {})
                        if isinstance(result, dict):
                            result_text = str(result.get("result", ""))[:500]
                        else:
                            result_text = str(result)[:500]
                        part_texts.append(f"[도구결과:{getattr(fr, 'name', '')}] {result_text}")
                lines.append(f"[{role}] {' | '.join(part_texts)}")

        summary_text = "\n".join(lines)
        return summary_text, recent_messages
