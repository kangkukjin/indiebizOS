"""Real request serializers, with the network replaced only at HTTP transport."""
import json
import socket
import threading
import uuid
from contextlib import ExitStack, contextmanager
from unittest.mock import patch
import httpx
import pytest
import requests
import boot_paths
import model_context
import steer_inbox as si
from thread_context import actor_context
from providers import get_provider

@contextmanager
def replaced_transport(send):
    """공급자 SDK 가 실제로 쓰는 전송 부품을 바꾼다 — 새 판 SDK 는 httpx 대신 httpx2 를 쓴다."""
    clients = [httpx.Client]
    try:
        import httpx2
        clients.append(httpx2.Client)
    except ImportError:
        pass
    with ExitStack() as stack:
        for client in clients:
            stack.enter_context(patch.object(client, 'send', send))
        yield


@pytest.mark.parametrize('name', ['openai', 'anthropic', 'openrouter', 'deepseek', 'exaone', 'ollama', 'gemini', 'gemini_http', 'deepseek_http'])
@pytest.mark.parametrize('mode', ['request', 'tool', 'finish', 'advice', 'both', 'revise'])
def test_request_boundary(name, mode, monkeypatch):

    def forbidden(*args, **kwargs):
        raise RuntimeError('network disabled')
    monkeypatch.setattr(socket.socket, 'connect', forbidden)
    monkeypatch.setattr(model_context, 'discover_context_window', lambda *a, **kw: None)
    calls = []
    ops = []
    journal = []
    gem = name.startswith('gemini')
    rest = name.endswith('_http')
    ant = name == 'anthropic'
    task = uuid.uuid4().hex
    model = 'qwen2.5' if name == 'ollama' else 'gemini-2.5-flash' if gem else 'probe'
    t = dict(name='read_probe', description='read marker', input_schema=dict(type='object', properties={'kind': {'type': 'string'}}, required=['kind']))
    p = get_provider(name, api_key='test', agent_id='me', model=model, system_prompt='', tools=[t], context_window_tokens=65536)
    p._test_connection = lambda: True
    p._patch_ipv4_preference = lambda: None
    assert p.init_client()

    def add():
        si.post('me', 'USER_MARK_2', task, require_active=True, request_id='u2')

    def event():
        th = threading.Thread(target=add)
        th.start()
        th.join()

    def capture(msg):
        calls.append(json.loads(msg))
        n = len(calls)
        if n == 1 and mode in ('request', 'finish'):
            event()
        tool = n == 1 and mode != 'finish'
        args = {'kind': 'marker'}
        if gem:
            part = {'functionCall': {'name': 'read_probe', 'id': 'call_1', 'args': args}} if tool else {'text': 'done'}
            out = {'candidates': [{'content': {'role': 'model', 'parts': [part]}, 'finishReason': 'STOP'}]}
            return json.dumps(out) if rest else 'data: ' + json.dumps(out) + '\n\n'
        if ant:
            data = []

            def emit(k, **kw):
                data.append('event: ' + k + '\ndata: ' + json.dumps(dict(type=k, **kw)) + '\n\n')
            emit('message_start', message=dict(id='m' + str(n), type='message', role='assistant', content=[], model=model, stop_reason=None, stop_sequence=None, usage=dict(input_tokens=21, output_tokens=0)))
            blk = dict(type='tool_use', id='call_1', name='read_probe', input={}) if tool else dict(type='text', text='')
            delta = dict(type='input_json_delta', partial_json=json.dumps(args)) if tool else dict(type='text_delta', text='done')
            emit('content_block_start', index=0, content_block=blk)
            emit('content_block_delta', index=0, delta=delta)
            emit('content_block_stop', index=0)
            emit('message_delta', delta=dict(stop_reason='tool_use' if tool else 'end_turn', stop_sequence=None), usage=dict(output_tokens=8))
            emit('message_stop')
            return ''.join(data)
        tc = dict(index=0, id='call_1', type='function', function=dict(name='read_probe', arguments=json.dumps(args)))
        v = dict(role='assistant', content=None, tool_calls=[tc]) if tool else dict(role='assistant', content='done')
        choice = dict(index=0, finish_reason='tool_calls' if tool else 'stop')
        choice['message' if rest else 'delta'] = v
        out = json.dumps(dict(id='m' + str(n), choices=[choice], created=1, model=model, object='chat.completion.chunk'))
        return out if rest else 'data: ' + out + '\n\ndata: [DONE]\n\n'

    def send(c, r, **kw):
        import importlib
        transport = importlib.import_module(type(r).__module__.split('.')[0])
        return transport.Response(200, headers={'Content-Type': 'text/event-stream'}, content=capture(r.read()).encode(), request=r)

    def sendrest(c, r, **kw):
        resp = requests.Response()
        resp.status_code = 200
        resp._content = capture(r.body).encode()
        return resp

    def tool(*a, **k):
        ops.append(a[0])
        if mode in ('tool', 'both'):
            event()
        return 'TOOL_MARK'
    import execution_turn as et
    import supervision_bus
    from types import SimpleNamespace as NS
    from collections import OrderedDict
    controller = NS(lock=threading.RLock(), log=lambda *a, **k: None, finalizing=False,
                    conditions_valid=lambda _: True, cancelled=lambda: False,
                    advice_reservations={}, _language_advice=OrderedDict())
    if mode == "revise":
        import live_input
        original = live_input.before_send

        def before_send(messages):
            if controller.advice_reservations:
                controller.conditions_valid = lambda _: False
            original(messages)

        monkeypatch.setattr(live_input, "before_send", before_send)
    if mode in ("both", "advice", "revise"):
        controller._language_advice["review"] = dict(id="a", text="ADVICE_MARK", conditions={})
    @contextmanager
    def active():
        token = et.enter(NS(ai=NS(_provider=p)), owner_turn=True)
        try:
            yield
        finally:
            et.leave(token)
    with actor_context(agent_id='me', task_id=task, origin='training'), si.task_scope(['me'], task, lambda k, v: journal.append(k)), replaced_transport(send), patch.object(requests.Session, 'send', sendrest), active(), patch.object(supervision_bus, 'current', lambda *a: controller):
        out = p.process_message('USER_MARK_1', execute_tool=tool)
        end = si.take_or_seal('me', task)
    if mode not in ('finish', 'advice', 'revise'):
        assert journal == ['steer.accepted', 'steer.reserved', 'steer.provider_accepted', 'steer.delivered']
    assert 'done' in out, (out, len(calls))
    assert 'USER_MARK_2' not in str(calls[0])
    if mode == 'finish':
        assert len(calls) == 1 and len(end) == 1 and (not ops)
    else:
        assert len(calls) == 2 and (not end) and (len(ops) == int(mode != 'request')), (len(calls), len(ops), end)
        data = str(calls[-1])
        assert data.count('call_1') == 2, data[-400:]
        assert data.count('ADVICE_MARK') == int(mode in ('advice', 'both'))
        assert data.count('USER_MARK_2') == int(mode not in ('advice', 'revise'))
        if mode == 'revise':
            assert not controller.advice_reservations and not controller._language_advice
        if mode not in ('advice', 'revise'):
            assert data.index('미실행' if mode == 'request' else 'TOOL_MARK') < data.index('USER_MARK_2')
        if mode == 'both':
            assert data.index('ADVICE_MARK') < data.index('USER_MARK_2')


@pytest.mark.parametrize("safe", [False, True])
def test_instruction_at_submit_after_batch_check(monkeypatch, safe):
    """배치를 통과한 뒤 실제 실행 콜백 직전에 지시가 접수된다."""
    from types import SimpleNamespace
    import execution_turn
    import execution_situation
    from model_call_context import call_scope

    task = uuid.uuid4().hex
    schema = {"name": "probe", "execution": {"concurrency": "reentrant",
                                             "effects": ["read_external" if safe else "write_external"]}}
    provider = get_provider("openai", api_key="test", agent_id="me", model="probe",
                            system_prompt="", tools=[schema], context_window_tokens=65536)
    original = execution_situation.run_tool
    calls = []

    def before_submit(name, arguments, execute):
        si.post("me", "대상을 바꿔", task, require_active=True)
        return original(name, arguments, execute)

    def fake_tool(*args):
        calls.append(args[0])
        return "ok"

    monkeypatch.setattr(execution_situation, "run_tool", before_submit)
    with actor_context(agent_id="me", task_id=task, origin="training"), si.task_scope(["me"], task):
        token = execution_turn.enter(SimpleNamespace(ai=SimpleNamespace(_provider=provider)), owner_turn=True)
        try:
            binding = execution_turn.current()
            binding.situation = execution_situation.Situation(
                binding.principal.key(), task, lambda *a, **kw: None,
                lambda value: {"id": execution_situation.fingerprint(value), "chars": len(str(value))})
            with call_scope(provider):
                (call, result), = provider._tool_batch([dict(id="late", name="probe", input={})], fake_tool)
            observations = binding.situation.snapshot()["observations"]
            pending = si.take_or_seal("me", task)
        finally:
            execution_turn.leave(token)
    assert pending == ["대상을 바꿔"] and call["id"] == "late"
    assert calls == (["probe"] if safe else [])
    assert result.started is safe
    execution = next(r["latest"]["value"] for r in observations if r["latest"]["facet"] == "execution")
    assert execution["state"] == ("returned" if safe else "held")
    if not safe:
        assert execution["effect"] == "not_started"
        assert json.loads(result.unwrap())["execution_status"] == "not_started"
