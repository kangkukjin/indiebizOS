"""주 실행 전용 stdio. 구독은 깨우기만 하고 쓰기와 수신 대조는 호출별 한 작업자가 맡는다."""
import contextvars
import functools
import json
import os
import queue
import re
import subprocess
import threading
import time
import uuid

import advice_delivery
import execution_signals
import execution_turn
import live_input
import steer_inbox
import supervision_bus

_leases = set()
_lock = threading.Lock()
_WAKE = object()
_CANCEL = object()


@functools.lru_cache(maxsize=16)
def _verified(binary, mtime, name):
    try:
        version = subprocess.run([binary, '--version'], capture_output=True, timeout=4,
                                 text=True, check=True).stdout.strip().split()
        return ('0.179.0-alpha.5.1' if name == 'Codex' else '2.1.353') in version
    except (OSError, subprocess.SubprocessError):
        return False


def select(provider, cmd, cwd, resume, stored):
    from member_runtime import is_member
    from model_call_context import _call
    binding = execution_turn.current()
    name = provider.CLI_LABEL
    if (name not in ('Codex', 'ClaudeCode') or not binding or not binding.owner_turn or is_member()
            or getattr(provider, 'no_tools', False) or getattr(provider, 'execution_profile', '') == 'coding'
            or not os.path.isfile(cmd[0]) or os.environ.get("INDIEBIZ_LIVE_CLI") == "0"):
        return
    run = steer_inbox.current_run(binding.agent, binding.task)
    if not run or not run.durable or not _verified(cmd[0], os.stat(cmd[0]).st_mtime_ns, name):
        return
    route = live_input.acquire(provider, _call.get() or {}, name)
    if not route:
        return
    session = Session(route, cmd, cwd, resume, stored)
    if resume:
        with _lock:
            if (name, resume) in _leases:
                route.close()
                raise RuntimeError("같은 공급자 세션이 이미 실행 중입니다")
            _leases.add((name, resume))
    return session


class Session:
    def __init__(self, route, cmd, cwd, resume=None, stored=None):
        self.route, self.cwd, self.resume = route, cwd, resume
        self.codex = route.path == 'Codex'
        self.can_inject = not resume and not stored and live_input.advice_enabled()
        self.retired = self.started = self.finished = self.rejected = False
        self.thread_id = self.turn_id = self.final_text = None
        self.usage = {}
        self.pending, self.rpc = {}, {}
        self.active_tools = set()
        self.serial = 0
        self.incoming, self.output = queue.Queue(), queue.Queue()
        self.closed = threading.Event()
        self.ready = False
        self.closing_turn = self.settle_by = None
        self.interrupted = threading.Event()
        self.early = []
        self.command = list(cmd)
        if self.codex:
            self.command = [cmd[0], 'app-server']
            self.params = dict(cwd=str(cwd or os.getcwd()), approvalPolicy='never',
                               sandbox='danger-full-access' if '--dangerously-bypass-approvals-and-sandbox' in cmd else 'read-only')
            self.images = []
            for flag, value in zip(cmd, cmd[1:]):
                if flag == '-c':
                    self.command.extend([flag, value])
                elif flag == '-m':
                    self.params['model'] = value
                elif flag == '--image':
                    self.images.append({'type': 'localImage', 'path': value})
        else:
            self.command += ['--input-format', 'stream-json', '--replay-user-messages']

    def start(self, proc, prompt):
        self.proc, self.prompt = proc, prompt
        proc.live_interrupt = self.interrupt
        self.sub = execution_signals.Subscription(self.route.run.signal, lambda: self.incoming.put(_WAKE))
        ctx = contextvars.copy_context()
        threading.Thread(target=self.read, daemon=True).start()
        threading.Thread(target=ctx.run, args=(self.pump,), daemon=True).start()

    def read(self):
        try:
            for line in self.proc.stdout:
                try:
                    self.incoming.put(json.loads(line))
                except ValueError:
                    continue
        finally:
            self.incoming.put(None)

    def lines(self):
        while True:
            item = self.output.get()
            if item is None:
                return
            if isinstance(item, Exception):
                raise item
            yield json.dumps(item, ensure_ascii=False)

    def interrupt(self):
        if self.codex and self.turn_id and not self.finished:
            self.incoming.put(_CANCEL)
            self.interrupted.wait(.25)

    def close(self):
        if self.closed.is_set():
            return
        self.closed.set()
        self.incoming.put(None)
        if hasattr(self, 'sub'):
            self.sub.close()
        try:
            self.route.close()
        finally:
            if self.resume:
                with _lock:
                    _leases.discard((self.route.path, self.resume))

    def send(self, obj):
        self.proc.stdin.write(json.dumps(obj, ensure_ascii=False) + '\n')
        self.proc.stdin.flush()

    def call(self, method, params, ref=None):
        self.serial += 1
        self.rpc[self.serial] = (method, ref)
        self.send(dict(id=self.serial, method=method, params=params))

    def claude(self, ident, text):
        self.send(dict(type='user', uuid=ident, session_id='', parent_tool_use_id=None,
                       message=dict(role='user', content=text)))

    def pump(self):
        try:
            if self.codex:
                self.call('initialize', dict(clientInfo=dict(name='indiebizos', version='1.0'),
                                             capabilities=dict(experimentalApi=True)))
            else:
                self.started = True
                self.claude(str(uuid.uuid4()), self.prompt)
                self.ready = True
                self.flush()
            while not self.closed.is_set() and not self.finished:
                try:
                    remaining = self.settle_by - time.monotonic() if self.settle_by is not None else None
                    if remaining is not None and remaining <= 0:
                        raise queue.Empty
                    event = self.incoming.get(timeout=remaining)
                except queue.Empty:
                    raise RuntimeError("추가 지시 수신을 확인할 수 없습니다")
                if event is _CANCEL:
                    self.call('turn/interrupt', dict(threadId=self.thread_id, turnId=self.turn_id))
                    self.interrupted.set()
                    break
                if event is None:
                    break
                if event is not _WAKE:
                    if self.codex:
                        self.codex_event(event)
                    else:
                        self.claude_event(event)
                if self.closing_turn and not self.pending:
                    self.complete_turn(self.closing_turn)
                self.flush()
            if not self.finished and not self.closed.is_set():
                raise RuntimeError("실행 연결이 최종 응답 확인 전에 닫혔습니다")
        except Exception as exc:
            self.output.put(exc)
        finally:
            self.sub.close()
            for method, ref in self.rpc.values():
                if method == "thread/inject_items":
                    advice_delivery.settle(*ref, "uncertain")
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            self.output.put(None)

    def flush(self):
        if not self.ready or self.finished or self.rejected or self.closed.is_set():
            return
        run = self.route.run
        if not run.waiting() and not (self.codex and self.active_tools and self.can_inject):
            return
        if self.route.cancelled():
            return
        attempt = run.reserve(self.route)
        if attempt:
            if self.route.cancelled() or not attempt.valid():
                attempt.mark('released')
                return
            self.pending[attempt.id] = attempt
            if self.codex:
                self.call('turn/steer', dict(threadId=self.thread_id, expectedTurnId=self.turn_id,
                          clientUserMessageId=attempt.id, input=[dict(type='text', text=attempt.text)]), attempt)
            else:
                self.claude(attempt.id, attempt.text)
            return
        if self.codex and self.can_inject and self.active_tools and not self.pending and not self.final_text:
            c = supervision_bus.current(*run.key)
            if not c:
                return
            with c.lock:
                if not c._language_advice or run.waiting() or c.pending or c.finalizing:
                    return
                notice = advice_delivery.reserve(c, "thread/inject_items")
            if notice:
                ident = notice["id"]
                if self.route.cancelled() or run.waiting():
                    advice_delivery.settle(c, ident, "invalid")
                    return
                if not advice_delivery.submit(c, ident):
                    return
                # 이 자식에서 새로 생성해 아직 저장하지 않은 스레드만 사용한다.
                self.retired = True
                self.call('thread/inject_items', dict(threadId=self.thread_id, items=[
                    dict(type='function_call', name='supervisor_advice', arguments='{}', call_id=ident),
                    dict(type='function_call_output', call_id=ident, output=notice["instruction"])]), (c, ident))

    def claude_event(self, event):
        kind = event.get('type')
        if kind == 'user' and event.get('isReplay'):
            attempt = self.pending.get(event.get('uuid'))
            if attempt:
                attempt.mark('provider_accepted', evidence='uuid_replay')
                attempt.replayed = True
                self.settle_by = None
            return
        if kind == 'assistant':
            for ident, attempt in list(self.pending.items()):
                if getattr(attempt, 'replayed', False):
                    attempt.mark('delivered', evidence='replay_then_assistant')
                    del self.pending[ident]
        if kind == 'result':
            if self.pending and not event.get('is_error'):
                event['_intermediate'] = True
                if not any(getattr(a, 'replayed', False) for a in self.pending.values()):
                    self.settle_by = time.monotonic() + 2
            else:
                self.finished = True
        self.output.put(event)

    def codex_event(self, event):
        method, p = event.get('method'), event.get('params') or {}
        if 'id' in event:
            if method:
                self.send(dict(id=event['id'], error=dict(code=-32601, message='Unsupported server request')))
                return
            action, ref = self.rpc.pop(event['id'], ('', None))
            result = event.get('result') or {}
            if action == 'turn/steer':
                if 'error' in event:
                    if ref.valid() and not getattr(ref, 'observed', False):
                        ref.mark('released')
                        self.rejected = True
                        self.pending.pop(ref.id, None)
                elif result.get('turnId') == self.turn_id:
                    ref.mark('provider_accepted', turn_id=self.turn_id)
                    ref.accepted = True
                    self.confirm(ref)
                return
            if action == 'thread/inject_items':
                c, ident = ref
                advice_delivery.settle(c, ident, "uncertain" if "error" in event else "provider_accepted",
                                       evidence="thread_only")
                return
            if 'error' in event:
                raise RuntimeError(f"Codex {action} 실패 · {event['error'].get('code')}")
            if action == 'initialize':
                self.send(dict(method='initialized'))
                if self.resume:
                    self.call('thread/resume', dict(self.params, threadId=self.resume))
                else:
                    self.call('thread/start', self.params)
            elif action in ('thread/resume', 'thread/start'):
                self.thread_id = result['thread']['id']
                if self.resume and self.resume != self.thread_id:
                    raise RuntimeError("Codex 스레드 불일치")
                self.output.put(dict(type='thread.started', thread_id=self.thread_id))
                self.started = True
                self.call('turn/start', dict(threadId=self.thread_id,
                          input=self.images + [dict(type='text', text=self.prompt)]))
            elif action == 'turn/start':
                self.turn_id = result['turn']['id']
                self.ready = True
                for early in self.early:
                    self.codex_event(early)
            return
        if not self.thread_id or p.get('threadId') != self.thread_id:
            return
        if not self.turn_id:
            self.early.append(event)
            return
        turn = p.get('turn', {})
        if p.get('turnId', turn.get('id')) != self.turn_id:
            return
        if method == 'thread/tokenUsage/updated':
            self.usage = snake(p['tokenUsage']['total'])
        elif method in ('item/started', 'item/completed'):
            item = snake(p['item'])
            kind = item['type'] = key(item['type'])
            completed = method == 'item/completed'
            if kind == 'file_change':
                for change in item.get('changes', []):
                    if isinstance(change.get('kind'), dict):
                        change['kind'] = change['kind'].get('type')
            if kind == 'user_message':
                attempt = self.pending.get(item.get('client_id'))
                if attempt and not getattr(attempt, 'observed', False):
                    attempt.mark('input_observed', evidence='userMessage.clientId', turn_id=self.turn_id)
                    attempt.observed = True
                    self.final_text = None
                    self.confirm(attempt)
            if kind == 'agent_message' and completed and item.get('phase') != 'commentary':
                self.final_text = item.get('text')
            if kind in ('command_execution', 'mcp_tool_call', 'file_change'):
                (self.active_tools.discard if completed else self.active_tools.add)(item['id'])
            self.output.put(dict(type='item.completed' if completed else 'item.started', item=item))
        elif method == 'turn/completed':
            self.ready = False
            if self.pending and turn.get('status') == 'completed':
                self.closing_turn = turn
                self.settle_by = time.monotonic() + 2
            else:
                self.complete_turn(turn)

    def complete_turn(self, turn):
        self.finished = True
        self.closing_turn = None
        if turn.get('status') != 'completed' or not self.final_text:
            self.output.put(dict(type='turn.failed', error=turn.get('error') or '최종 답변 미확인'))
        else:
            self.output.put(dict(type='turn.completed', usage=self.usage, live_final=self.final_text))

    def confirm(self, attempt):
        if getattr(attempt, 'accepted', False) and getattr(attempt, 'observed', False):
            attempt.mark('delivered', evidence='turn_and_client_id', turn_id=self.turn_id)
            self.pending.pop(attempt.id, None)


def key(name):
    return re.sub(r'(?<!^)(?=[A-Z])', '_', name).lower()


def snake(obj):
    # 도구 인자·MCP 결과 본문은 외부 데이터다. 키 이름을 변경하지 않는다.
    return {key(k): v for k, v in obj.items()}
