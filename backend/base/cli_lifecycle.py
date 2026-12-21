"""CLI boundary observations and bounded cleanup owned by the invoking process."""
import threading
import time
import contextvars


def boundary(stage, **data):
    try:
        from model_call_context import fields, _call
        from episode_logger import record_trajectory_event
        started = (_call.get() or {}).get('_started_monotonic')
        record_trajectory_event('model.cli_boundary', {**fields(), 'stage': stage,
            'elapsed_ms': round((time.monotonic() - started) * 1000) if started else None, **data})
    except Exception:
        pass  # Instrumentation cannot change delivery.


def reap_after_reply(proc, drain, timeout, cleanup=None, *, stop=False):
    """Final usage and reply are committed. Only the child, pipes and private files travel."""
    import subprocess
    files = cleanup.pop_all() if cleanup is not None else None

    def finish():
        try:
            if stop and proc.poll() is None:
                proc.kill()
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                print(f"[CLI] 답변 전달 후 종료 마감 pid={proc.pid}")
                proc.kill()
                proc.wait()
            if proc.returncode and not stop:
                print(f"[CLI] 답변 전달 후 종료 코드 {proc.returncode} pid={proc.pid}")
        finally:
            drain.close()
            proc.stdout.close()
            if files:
                files.close()

    try:
        threading.Thread(target=finish, name='cli-reap', daemon=False).start()
    except RuntimeError:
        finish()


class CliWatch:
    def __init__(self, provider, proc, cancel_check, observation=None):
        self.provider, self.proc, self.cancel_check = provider, proc, cancel_check
        self.observation = observation
        self.context = contextvars.copy_context()
        self.state = {'last': time.monotonic(), 'fired': 0.0, 'cancelled': False,
                      'terminal': None, 'reason': None}
        self.lock = threading.RLock()
        self.background_tasks = set()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.watch, daemon=True, name=f'{provider.STATE_PREFIX}-idle-watchdog')
        self.thread.start()

    def terminal(self):
        with self.lock:
            if self.state['terminal'] is None:
                self.state['terminal'] = time.monotonic()
                boundary('terminal_received')

    def activity(self, event):
        """A result ends one response, not necessarily the CLI's execution."""
        kind = event.get('type')
        if kind not in {'text', 'thinking', 'tool_start', 'tool_result',
                        'task_started', 'task_progress', 'task_finished'}:
            return False
        with self.lock:
            task_id = event.get('id')
            if kind in {'task_started', 'task_progress'} and task_id:
                self.background_tasks.add(task_id)
            elif kind == 'task_finished':
                self.background_tasks.discard(task_id)
            if self.state['terminal'] is not None:
                self.state['terminal'] = None
                boundary('execution_resumed', event_type=kind)
            self.state['last'] = time.monotonic()
        return True

    def watch(self):
        from completion_lease import cancel_channel, is_waiting, pending_tickets
        p, state = self.provider, self.state
        interval = min(p.STREAM_IDLE_POLL_SEC, 0.1) if getattr(p, '_request_deadline', None) else p.STREAM_IDLE_POLL_SEC
        while not self.stop.wait(interval):
            if self.observation:
                self.context.run(self.observation.poll)
            if self.proc.poll() is not None:
                return
            with self.lock:
                now = time.monotonic()
                decision_cancel = getattr(p, '_decision_cancel_check', None)
                if ((self.cancel_check and self.cancel_check()) or
                        (decision_cancel and decision_cancel())):
                    state['cancelled'] = True
                    if callable(getattr(self.proc, 'live_interrupt', None)):
                        self.proc.live_interrupt()
                    cancel_channel(p._completion_channel)
                elif getattr(p, '_request_deadline', None) and now >= p._request_deadline:
                    state.update(fired=now - state['last'], reason='role_deadline')
                elif (state['terminal'] is not None and not self.background_tasks
                      and not pending_tickets(p._completion_channel)
                      and now - state['terminal'] >= p.CLEANUP_TIMEOUT_SEC):
                    state.update(fired=now - state['terminal'], reason='cleanup_deadline')
                elif is_waiting(p._completion_channel):
                    state['last'] = now
                    continue
                elif now - state['last'] > p.STREAM_IDLE_TIMEOUT_SEC:
                    state.update(fired=now - state['last'], reason='idle_deadline')
                else:
                    continue
                try:
                    p._terminate_cli(self.proc)
                except ProcessLookupError:
                    pass
                return

    def close(self):
        self.stop.set()
        self.thread.join(timeout=1)


class StderrDrain:
    """Drain stderr concurrently so a full pipe cannot deadlock stdout/exit."""
    def __init__(self, stream):
        self.text = ''
        self.stream = stream
        self.thread = threading.Thread(target=self.read, daemon=True, name='cli-stderr-drain')
        self.thread.start()

    def read(self):
        try:
            while self.stream:
                chunk = self.stream.read(4096)
                if not chunk:
                    break
                self.text = (self.text + chunk)[-64000:]
        except (OSError, ValueError):
            pass

    def close(self):
        self.thread.join(timeout=1)

    def deadline_diagnostics(self, state):
        """Only the local trajectory receives the masked tail. Never feed it to the model."""
        import re
        from logging_utils import mask_secrets
        text = self.text
        details = {"stop_reason": state["reason"], "idle_ms": round(state["fired"] * 1000),
                   "stderr_drained": not self.thread.is_alive(), "stderr_retained_chars": len(text)}
        if text:
            # 인증 헤더와 URL 질의는 값의 형식에 관계없이 통째로 제외한다.
            safe = re.sub(r"(?im)^.*(?:authorization|cookie)\s*[:=].*$", "[redacted]", text)
            safe = re.sub(r"(https?://[^?\s]+)\?[^\s]+", r"\1?[redacted]", safe)
            details["stderr_tail"] = mask_secrets(safe).strip()[-2048:]
        return details
