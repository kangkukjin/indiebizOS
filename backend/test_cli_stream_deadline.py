"""CLI 프로바이더 무출력 마감 — "거절도 실패도 아닌 무한 대기"의 회귀 가드 (2026-09-01).

실측 사고(유튜브 팁 보고서 09-01 06:06): `[table:each]` 2행째의 `[self:struct]` 원샷이
**23분 동안 돌아오지 않았다**. 로그의 마지막 줄은 호출 시작(`call: session=new …`)이고
짝이 되는 `result …ms` 줄이 영영 없다. 뿌리는 이 파일이 시험하는 자리였다:

    for raw_line in proc.stdout:      # ← 한도 없음. 자식이 파이프를 연 채 침묵하면 영원.
        …
    proc.wait(timeout=DEFAULT_TIMEOUT_SEC)   # ← 한도는 **여기**, 즉 EOF 이후에만 있었다.

즉 유일한 시간 한도가 "이미 다 뱉은 자식이 안 죽는" 사실상 없는 사건을 지키고 있었고,
진짜로 멈추는 자리는 무방비였다 — 한도가 있다는 착시.

이 시험이 지키는 계약:
  ① 출력 없이 침묵하는 자식은 STREAM_IDLE_TIMEOUT_SEC 안에 **끊긴다** (무한 대기 금지).
  ② 끊김은 조용한 빈 응답이 아니라 **정직한 error 이벤트**로 나온다.
  ③ 실패 **범주**가 값으로 남는다(last_failure_kind="deadline") — 형식 되먹임 재시도를
     범주 오류로 붙이지 않기 위한 근거(oneshot_facade).
  ④ 말하는 자식(느린 실행)은 죽이지 않는다 — 침묵만이 죽음의 근거다.

실행: .venv/bin/python -m pytest backend/test_cli_stream_deadline.py
"""
import os
import sys
import time
import json
import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import boot_paths  # noqa: E402,F401

from providers.cli_provider import CliSubprocessProvider  # noqa: E402


class _FakeCli(CliSubprocessProvider):
    """실제 CLI 대신 파이썬 한 줄을 자식으로 띄우는 시험용 어댑터."""

    CLI_LABEL = "FakeCli"
    CLI_DISPLAY = "FakeCli"
    STATE_PREFIX = "fakecli"
    STREAM_IDLE_TIMEOUT_SEC = 1.0     # 시험용 — 실물은 600초
    STREAM_IDLE_POLL_SEC = 0.1

    CHILD_CODE = "import time; time.sleep(60)"   # 서브클래스가 덮는다

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._client = {"binary": sys.executable}
        self.disable_session_persistence = True

    @classmethod
    def _find_binary(cls):
        return sys.executable

    def _build_command(self, **kwargs):
        return [sys.executable, "-u", "-c", self.CHILD_CODE]

    def _build_env(self):
        return dict(os.environ)

    def _translate_stream_event(self, event, accumulated_text, start_time):
        if event.get("type") == "text":
            return [({"type": "text", "content": event.get("content", "")},
                     accumulated_text + event.get("content", ""))]
        return []

    def _mcp_bridge_acquire(self):
        return None

    def _mcp_bridge_release(self, handle):
        return None

    def _write_system_prompt_file(self):
        return None

    def _save_images_to_temp(self, images):
        return []


def _make(cls=_FakeCli, **over):
    p = cls(api_key="", model="fake", system_prompt="", tools=[])
    for k, v in over.items():
        setattr(p, k, v)
    return p


def test_침묵하는_자식은_마감에_끊긴다():
    """①②③ — 무한 대기가 유한한 정직 실패가 된다."""
    p = _make()
    started = time.time()
    events = list(p.process_message_stream("안녕", history=[]))
    elapsed = time.time() - started

    assert elapsed < 15, f"마감이 안 걸렸다 — {elapsed:.1f}초 (무한 대기 재발)"
    # ★거짓 통과 방지: 자식이 즉사해서 빨랐던 게 아니라 **마감이 끊은 것**이어야 한다.
    assert elapsed >= _FakeCli.STREAM_IDLE_TIMEOUT_SEC, (
        f"{elapsed:.2f}초 만에 끝났다 — 자식이 마감 전에 죽었다면 이 시험은 아무것도 안 지킨다")
    assert events, "이벤트가 하나도 없다 — 조용한 빈 응답은 금지"
    last = events[-1]
    assert last.get("type") == "error", f"끊김이 error 로 안 나왔다: {last}"
    assert "무응답 마감" in last.get("content", ""), last.get("content")
    assert p.last_failure_kind == "deadline", "실패 범주가 값으로 안 남았다"


def test_동기_호출도_같은_마감을_받는다():
    """process_message(원샷 경로)도 문자열 하나로 착지한다 — 매달리지 않는다."""
    p = _make()
    started = time.time()
    text = p.process_message("안녕", history=[])
    assert time.time() - started < 15
    assert "무응답 마감" in text
    assert p.last_failure_kind == "deadline"


class _TalkingCli(_FakeCli):
    """마감보다 촘촘히 말하면서 마감보다 오래 도는 자식 — 느림은 죽음이 아니다."""
    CHILD_CODE = (
        "import json,sys,time\n"
        "for i in range(8):\n"
        "    print(json.dumps({'type':'text','content':str(i)}));sys.stdout.flush()\n"
        "    time.sleep(0.3)\n"
    )


def test_말하는_자식은_안_죽인다():
    """④ — 총 실행시간(≈2.4초)이 마감(1초)을 넘어도 침묵이 없으면 완주한다."""
    p = _make(_TalkingCli)
    events = list(p.process_message_stream("안녕", history=[]))
    texts = [e for e in events if e.get("type") == "text"]
    assert len(texts) == 8, f"말하는 자식이 잘렸다: {events}"
    assert p.last_failure_kind is None
    assert not any(e.get("type") == "error" for e in events)


def test_replaced_history_starts_fresh_but_ordinary_followup_resumes(monkeypatch):
    """교체본이 비어 있지 않아도 옛 CLI 대화로 우회하지 않는다. 실제 spawn 경로 검사."""
    from types import SimpleNamespace
    from cognitive_consciousness import CognitiveConsciousnessMixin

    class ImmediateCli(_FakeCli):
        CHILD_CODE = "import json,sys; print(json.dumps({'type':'text','content':sys.stdin.read()}))"

        def _build_command(self, **kwargs):
            self.invocation = kwargs
            return super()._build_command(**kwargs)

    ordinary = [{"role": "user", "content": "이전 작업을 이어간다"}]
    selected = CognitiveConsciousnessMixin()._apply_consciousness_to_history(
        ordinary, {"history_summary": "제주 비교 기간은 2025년이다."})
    for history, expected_resume in [(ordinary, "old-session"), (selected, None), ([], None)]:
        cleared = []
        store = SimpleNamespace(
            load_map=lambda: {"worker": "old-session"}, load_sizes=lambda: {},
            clear_agent=lambda key: cleared.append(key), clear_size=lambda key: None,
            record_size=lambda *a: None, save_map=lambda *a: None)
        p = _make(ImmediateCli, disable_session_persistence=False)
        p.SESSION_STORE = store
        monkeypatch.setattr(p, '_get_session_key', lambda: 'worker')
        events = list(p.process_message_stream("현재 요청", history=history))
        assert not [e for e in events if e['type'] == 'error'], events
        assert p.invocation['resume_session_id'] == expected_resume
        if history is selected:
            sent = ''.join(e.get('content', '') for e in events if e['type'] == 'text')
            assert '제주 비교 기간은 2025년이다.' in sent
            assert '이전 작업을 이어간다' not in sent
        assert cleared == ([] if expected_resume else ['worker'])


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__]))


def test_total_role_deadline_stops_even_a_talking_child():
    p = _make(_TalkingCli, _request_deadline=time.monotonic() + .25)
    events = list(p.process_message_stream('classify', history=[]))
    assert p.last_failure_kind == 'deadline'
    assert events[-1]['type'] == 'error'
    assert p.last_failure_details['phase'] == 'role_deadline'


def test_oneshot_cancellation_reaps_cli_before_role_deadline():
    p = _make(_TalkingCli, _request_deadline=time.monotonic() + 15,
              _decision_cancel_check=lambda: True)
    started = time.monotonic()
    events = list(p.process_message_stream('classify', history=[]))
    assert time.monotonic() - started < 2
    assert events[-1]['type'] == 'error' and '취소' in events[-1]['content']


def test_terminal_cleanup_deadline_is_failure_not_success():
    class TerminalCli(_FakeCli):
        CHILD_CODE = "import json,time; print(json.dumps({'type':'final','content':'candidate'}),flush=True); time.sleep(60)"
        def _translate_stream_event(self, event, accumulated_text, start_time):
            return [(event, None)]
    p = _make(TerminalCli, CLEANUP_TIMEOUT_SEC=.2)
    events = list(p.process_message_stream('query', history=[]))
    assert events[-1]['type'] == 'error' and p.last_failure_kind == 'deadline'
    assert p.last_failure_details['phase'] == 'cleanup_deadline'


def test_stderr_pipe_is_drained_and_exit_failure_is_not_hidden_by_text():
    class NoisyCli(_FakeCli):
        CHILD_CODE = "import sys,json; sys.stderr.write('x'*200000); print(json.dumps({'type':'text','content':'candidate'})); sys.exit(7)"
    p = _make(NoisyCli)
    events = list(p.process_message_stream('query', history=[]))
    assert any(e['type'] == 'text' for e in events)
    assert events[-1]['type'] == 'error' and p.last_failure_kind == 'process_exit'
    assert 'xxxx' in events[-1]['content']


def _claude_wire(monkeypatch, steps, **limits):
    """Real subprocess + production Claude wire translation, without a model call."""
    from providers.claude_code import ClaudeCodeProvider

    class WireCli(_FakeCli):
        CHILD_CODE = 'import time\n' + '\n'.join(
            f'time.sleep({delay!r}); print({json.dumps(event)!r}, flush=True)'
            for delay, event in steps)

    p = _make(WireCli, CLEANUP_TIMEOUT_SEC=.15, STREAM_IDLE_POLL_SEC=.02, **limits)
    translator = ClaudeCodeProvider(api_key='', model='test', system_prompt='')
    monkeypatch.setattr(p, '_translate_stream_event', translator._translate_stream_event)
    return p


def _text(value):
    return {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': value}]}}


@pytest.mark.parametrize('initial_result', ['', 'previous response'])
def test_claude_response_after_result_disarms_cleanup(monkeypatch, initial_result):
    p = _claude_wire(monkeypatch, [
        (0, {'type': 'result', 'result': initial_result}),
        (.35 if not initial_result else .03, _text('working')),
        (.35, _text('completed')),
        (0, {'type': 'result', 'result': 'completed'}),
    ])
    events = list(p.process_message_stream('continue', history=[]))
    assert p.last_failure_kind is None, events
    assert [e['content'] for e in events if e['type'] == 'final'] == ['completed']


@pytest.mark.parametrize('receipt', [
    {'type': 'system', 'subtype': 'task_started', 'task_id': 'native-job'},
    {'type': 'user', 'tool_use_result': {'backgroundTaskId': 'native-job'}},
])
def test_claude_background_completion_continues_after_interim_result(monkeypatch, receipt):
    p = _claude_wire(monkeypatch, [
        (0, receipt),
        (0, _text('waiting')),
        (0, {'type': 'result', 'result': 'waiting'}),
        (.35, {'type': 'system', 'subtype': 'task_notification',
               'task_id': 'native-job', 'status': 'completed'}),
        (.25, _text('verified')),
        (0, {'type': 'result', 'result': 'verified'}),
    ])
    events = list(p.process_message_stream('run and verify', history=[]))
    assert p.last_failure_kind is None, events
    assert [e['content'] for e in events if e['type'] == 'final'] == ['verified']


def test_claude_completed_background_job_does_not_disable_later_cleanup(monkeypatch):
    p = _claude_wire(monkeypatch, [
        (0, {'type': 'system', 'subtype': 'task_started', 'task_id': 'job'}),
        (0, {'type': 'result', 'result': 'waiting'}),
        (.3, {'type': 'system', 'subtype': 'task_notification',
              'task_id': 'job', 'status': 'failed'}),
        (0, {'type': 'result', 'result': 'failure reported'}),
        (2, {'type': 'ignored'}),
    ])
    events = list(p.process_message_stream('run', history=[]))
    assert p.last_failure_details['phase'] == 'cleanup_deadline'
    assert events[-1]['type'] == 'error'
    assert not any(e['type'] == 'final' for e in events)


@pytest.mark.parametrize('mode', ['idle', 'cancel', 'role'])
def test_claude_background_receipt_does_not_bypass_other_deadlines(monkeypatch, mode):
    p = _claude_wire(monkeypatch, [
        (0, {'type': 'system', 'subtype': 'task_started', 'task_id': 'job'}),
        (0, {'type': 'result', 'result': 'waiting'}),
        (3, {'type': 'ignored'}),
    ], STREAM_IDLE_TIMEOUT_SEC=.6)
    start = time.monotonic()
    if mode == 'role':
        p._request_deadline = start + .3
    events = list(p.process_message_stream(
        'run', history=[], cancel_check=(lambda: time.monotonic() - start > .3)
        if mode == 'cancel' else None))
    assert events[-1]['type'] == 'error'
    if mode == 'cancel':
        assert '취소' in events[-1]['content']
    else:
        assert p.last_failure_details['phase'] == mode + '_deadline'


def test_deadline_retains_masked_diagnostics_only_in_trajectory(monkeypatch):
    import cli_lifecycle
    records = []
    monkeypatch.setattr(cli_lifecycle, 'boundary', lambda stage, **data: records.append((stage, data)))

    class BrokenCli(_FakeCli):
        CHILD_CODE = ("import sys,time; sys.stderr.write('x'*9000 + "
                      "'\\nAuthorization: Bearer private-value\\nconnection reset api_key=secret123456'); "
                      "sys.stderr.flush(); time.sleep(60)")

    p = _make(BrokenCli, STREAM_IDLE_TIMEOUT_SEC=.6)
    events = list(p.process_message_stream('query', history=[]))
    assert events[-1]['type'] == 'error' and 'connection reset' not in str(events)
    diagnostic, = [data for stage, data in records if stage == 'deadline']
    assert diagnostic['stop_reason'] == 'idle_deadline' and diagnostic['idle_ms'] >= 600
    assert diagnostic['stderr_drained'] and len(diagnostic['stderr_tail']) <= 2048
    assert 'connection reset' in diagnostic['stderr_tail']
    assert 'private-value' not in str(records) and 'secret123456' not in str(records)
