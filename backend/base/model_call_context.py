"""모델 호출의 부모·역할·목적. 같은 응답의 관측과 청구는 별개로 기록한다."""
import contextvars
import inspect
import json
import time
import threading
import uuid
import hashlib
import marshal
from functools import lru_cache
from contextlib import contextmanager
from functools import wraps

_call = contextvars.ContextVar("model_call", default=None)
_registry = {}
_lock = threading.RLock()
_purpose = contextvars.ContextVar("model_call_purpose", default="")
_usage_captures = contextvars.ContextVar("model_usage_captures", default=())


@lru_cache(maxsize=128)
def loaded_code_hash(method):
    """Identify the loaded provider entry code, never claim the disk HEAD is active."""
    method = inspect.unwrap(method)
    code = getattr(method, '__code__', None)
    return hashlib.sha256(marshal.dumps(code)).hexdigest() if code else None


@contextmanager
def capture_usage():
    """Execution-local billable observations, inherited by existing worker contexts."""
    rows = []
    token = _usage_captures.set((*_usage_captures.get(), rows))
    try:
        yield rows
    finally:
        _usage_captures.reset(token)


def record_captured_usage(usage, latency_ms, provider=''):
    if not _usage_captures.get():
        return
    row = {**fields(), 'measured': usage is not None, 'elapsed_ms': round(latency_ms)}
    if not row.get('provider') and provider:
        row['provider'] = provider
    if usage is not None:
        row.update(usage)
    with _lock:
        for capture in _usage_captures.get():
            capture.append(dict(row))


def summarize_usage(rows):
    """Cache/reasoning are reported separately as subsets, never added to totals."""
    measured = [row for row in rows if row.get('measured')]
    return {'requests': len(rows), 'measured_requests': len(measured),
            'unmeasured_requests': len(rows) - len(measured),
            **{key: sum(row[key] for row in measured if row.get(key) is not None)
               if any(row.get(key) is not None for row in measured) else None
               for key in ('input', 'output', 'cache_read', 'cache_create', 'reasoning')},
            'calls': rows}


def observe_usage(usage, *, snapshot=False, response_id=None):
    value = _call.get()
    if value and (snapshot or not value.get("_snapshot_seen")):
        if usage.get("input") or not value.get("_last_usage"):
            value["_last_usage"] = dict(usage)
        value["_snapshot_seen"] = snapshot
        if snapshot and response_id:
            row = value.setdefault("_responses", {}).setdefault(response_id, {})
            for key, count in usage.items():
                if isinstance(count, (int, float)):
                    row[key] = max(row.get(key, 0), count)


@contextmanager
def adopt_call_context(agent, task):
    from providers.base import _turn_token_ledger
    ledger = _turn_token_ledger.get() or {}
    with _lock:
        stack = _registry.get((agent, task), [])
        if not stack and agent in ledger.get("scope_aliases", []):
            stack = _registry.get((ledger.get("scope_owner"), task), [])
        value = stack[-1] if stack else None
    token = _call.set(value)
    try:
        yield
    finally:
        _call.reset(token)


def mark_partial():
    value = _call.get()
    if value is not None:
        value["usage_partial"] = True


def set_purpose(value):
    return _purpose.set(value)


def reset_purpose(token):
    _purpose.reset(token)


def call_window() -> int:
    """지금 문맥의 모델 호출이 가진 창(토큰). 호출 밖이거나 모르면 0."""
    return int((_call.get() or {}).get('_window') or 0)


def fields(*, next_round=False):
    value = _call.get()
    if not value:
        return {}
    if next_round:
        value["round_index"] += 1
    return {k: v for k, v in value.items() if not k.startswith("_")}


def observe_input(provider, arguments):
    """호출별 텍스트 크기만 기록한다. 이미지·본문·캐시 비용을 추정해 원장에 넣지 않는다."""
    value = _call.get()
    if value is None or value.get("_input_observed"):
        return
    value["_input_observed"] = True
    arguments = {**arguments, **arguments.get("kwargs", {})}

    def text_chars(content):
        if isinstance(content, str):
            return len(content)
        if isinstance(content, list):
            return sum(text_chars(part) for part in content)
        if isinstance(content, dict):
            return text_chars(content.get("content", content.get("text", "")))
        return 0

    from episode_logger import record_trajectory_event
    record_trajectory_event("model.input", {
        **fields(), "accounting": "input_shape_only",
        "system_chars": text_chars(getattr(provider, "system_prompt", "")),
        "message_chars": text_chars(arguments.get("message", arguments.get("message_content", ""))),
        "history_chars": text_chars(arguments.get("history") or []),
        "tool_schema_chars": len(json.dumps(getattr(provider, "tools", None) or [], ensure_ascii=False, default=str)),
        "images": len(arguments.get("images") or []),
    })


@contextmanager
def call_scope(provider):
    from providers.base import turn_limit_reason
    stop = turn_limit_reason()
    if stop:
        from episode_logger import record_trajectory_event
        record_trajectory_event("model.hard_limit", stop)
        raise RuntimeError(stop["reason"])
    parent = _call.get()
    if parent and parent.get("_provider") == id(provider):
        yield  # process_message가 자신의 stream을 호출하는 어댑터는 한 호출이다.
        return
    from episode_logger import _current_role, record_trajectory_event
    role = _current_role.get("") or getattr(provider, "agent_role", "execution") or "execution"
    value = {"call_id": uuid.uuid4().hex, "parent_call_id": (parent or {}).get("call_id"),
             "role": role, "phase": _purpose.get() or ("execute" if role == "execution" else role),
             "provider": type(provider).__name__.removesuffix("Provider"),
             "model": getattr(provider, "model", ""), "round_index": 0,
             "_provider": id(provider), "_native_tools": getattr(provider, "native_tool_scheduling", False)}
    value['loaded_entry_sha256'] = loaded_code_hash(getattr(type(provider), 'process_message', None))
    value['loaded_entry_scope'] = 'provider.process_message_code_only'
    descriptor = getattr(provider, 'distill_descriptor', {}) or {}
    value.update({key: descriptor[key] for key in ('tier', 'source') if key in descriptor})
    # 이 호출의 모델이 가진 창. CLI 모델의 도구 호출은 MCP를 거쳐 다른 요청으로 돌아오므로, 그 요청이
    # 물려받는 이 문맥에 적어 두어야 결과를 창 크기에 맞춰 보여 줄 수 있다(call_window).
    try:
        from model_context import context_window
        value['_window'] = int(context_window(provider) or 0)
    except Exception:
        value['_window'] = 0
    from thread_context import execution_key
    key = execution_key()
    with _lock:
        if all(key):
            _registry.setdefault(key, []).append(value)
    token = _call.set(value)
    started = time.monotonic()
    value['_started_monotonic'] = started
    value["_token_estimate"] = max(1, int((getattr(provider, "_last_prompt_usage", {}) or {}).get("input", 0)) + int(getattr(provider, "max_tokens", 4096) or 4096))
    requests_before = provider.metrics.total_requests
    record_trajectory_event("model.call_started", fields())
    try:
        # Single-shot cognition/finalization calls have no tool-loop round hook.
        # Admit their first request here too; loop hooks renew the same lease.
        from task_tree_budget import start_round, finish_round
        if parent:
            finish_round(parent)  # A fallback provider replaces the waiting request.
        start_round(value)
        if not value['_native_tools']:
            from live_input import acquire
            acquire(provider, value, 'api')
        yield
    finally:
        snapshots = value.get("_responses", {})
        if snapshots and provider.metrics.total_requests == requests_before:
            usage = {k: sum(row.get(k, 0) for row in snapshots.values()) for k in ("input", "output", "cache_read", "cache_create", "reasoning")}
            value["usage_partial"] = True
            provider.metrics.record_usage((time.monotonic() - started) * 1000, {
                "input_tokens": max(0, usage["input"] - usage["cache_read"] - usage["cache_create"]),
                "output_tokens": usage["output"], "cache_read_input_tokens": usage["cache_read"],
                "cache_creation_input_tokens": usage["cache_create"],
                "output_tokens_details": {"reasoning_tokens": usage["reasoning"]}})
        if provider.metrics.total_requests == requests_before:
            record_captured_usage(None, (time.monotonic() - started) * 1000)
        record_trajectory_event("model.call_finished", {**fields(), "elapsed_ms": round((time.monotonic() - started) * 1000),
                                "accounting": "boundary_only"})
        if value.get("_last_usage"):
            provider._last_prompt_usage = value["_last_usage"]
        with _lock:
            if all(key):
                stack = _registry.get(key, [])
                stack[:] = [entry for entry in stack if entry is not value]
                if not stack:
                    _registry.pop(key, None)
        from task_tree_budget import finish_round
        finish_round(value)
        try:
            if value.get('_live_input'):
                value['_live_input'].close()
        finally:
            _call.reset(token)


def trace_provider_method(method):
    if inspect.isgeneratorfunction(method):
        @wraps(method)
        def stream(self, *args, **kwargs):
            from providers.base import turn_limit_reason
            if "cancel_check" in inspect.signature(method).parameters:
                bound = inspect.signature(method).bind_partial(self, *args, **kwargs)
                previous_check = bound.arguments.get("cancel_check")
                def cancelled():
                    stop = turn_limit_reason()
                    if stop:
                        from episode_logger import record_trajectory_event
                        if not getattr(cancelled, "recorded", False):
                            record_trajectory_event("model.hard_limit", {**fields(), **stop})
                            cancelled.recorded = True
                        return True
                    return bool(previous_check and previous_check())
                bound.arguments["cancel_check"] = cancelled
                args, kwargs = bound.args[1:], bound.kwargs
            with call_scope(self):
                observe_input(self, inspect.signature(method).bind_partial(self, *args, **kwargs).arguments)
                for event in method(self, *args, **kwargs):
                    value = _call.get()
                    if isinstance(event, dict) and value and event.get('type') == 'text' and event.get('content') and not value.get('_first_text'):
                        value['_first_text'] = True
                        try:
                            from episode_logger import record_trajectory_event
                            record_trajectory_event('model.first_text', {**fields(), 'elapsed_ms': round(
                                (time.monotonic() - value['_started_monotonic']) * 1000)})
                        except Exception:
                            pass
                    yield event
        return stream
    @wraps(method)
    def call(self, *args, **kwargs):
        with call_scope(self):
            observe_input(self, inspect.signature(method).bind_partial(self, *args, **kwargs).arguments)
            return method(self, *args, **kwargs)
    return call


_EXECUTION_ROLES = ("execution", "system_ai", "system_repair")


def count_execution_rounds(rows):
    """사용자 실행(execution·system_ai)의 왕복. 배경·평가는 제외한다.

    새 원장은 호출 내 사건 번호, 옛 원장은 라운드 리셋별 최댓값을 합산한다.
    system_ai는 시스템 AI 진입점이 실행 모델을 선택할 때 붙이는 역할이다.
    system_repair 는 2026-12-03 이전 기록에만 남은 역할이다 — 옛 에피소드의 왕복을 세려고 읽기만 한다.
    """
    observed, legacy_total, previous = set(), 0, 0
    for row in rows:
        if row.get("event") != "round" or (row.get("role") or "execution") not in _EXECUTION_ROLES:
            continue
        n = int(row.get("round") or 0)
        if row.get("call_id") and row.get("round_index"):
            observed.add((row["call_id"], row["round_index"]))
        else:
            if n <= previous:
                legacy_total += previous
                previous = 0
            previous = n
    return len(observed) + legacy_total + previous


def settle_model_round():
    from task_tree_budget import finish_round
    finish_round(_call.get())


def admit_model_round():
    from task_tree_budget import start_round
    call = _call.get()
    if call is not None:
        start_round(call)


def billable_identity(data):
    """Only persisted billing identities can collapse repeated observations.

    Legacy call/round pairs follow the completed-episode accounting contract.
    Missing call identities remain distinct and unattributed.
    """
    if data.get('usage_id'):
        return ('usage', data['usage_id'])
    if data.get('call_id') and data.get('round_index') is not None:
        return ('round', data['call_id'], data['round_index'])
    return None
