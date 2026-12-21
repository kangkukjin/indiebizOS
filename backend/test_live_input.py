"""Real request serializers, with the network replaced only at HTTP transport."""
import json
import socket
import threading
import uuid
from unittest.mock import patch
import httpx
import pytest
import requests
import boot_paths
import model_context
import steer_inbox as si
from thread_context import actor_context
from providers import get_provider

@pytest.mark.parametrize('name', ['openai', 'anthropic', 'openrouter', 'deepseek', 'exaone', 'ollama', 'gemini', 'gemini_http', 'deepseek_http'])
@pytest.mark.parametrize('mode', ['request', 'tool', 'finish', 'advice', 'both'])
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
        return httpx.Response(200, headers={'Content-Type': 'text/event-stream'}, content=capture(r.read()).encode(), request=r)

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
    controller = NS(lock=threading.RLock(), log=lambda *a, **k: None)
    advice = [dict(id='a', instruction='ADVICE_MARK')] if mode in ('both', 'advice') else []
    controller._take_language_advice = lambda **kw: advice.pop() if advice else None
    from contextlib import contextmanager

    @contextmanager
    def active():
        token = et.enter(NS(ai=NS(_provider=p)), owner_turn=True)
        try:
            yield
        finally:
            et.leave(token)
    with actor_context(agent_id='me', task_id=task, origin='training'), si.task_scope(['me'], task, lambda k, v: journal.append(k)), patch.object(httpx.Client, 'send', send), patch.object(requests.Session, 'send', sendrest), active(), patch.object(supervision_bus, 'current', lambda *a: controller):
        out = p.process_message('USER_MARK_1', execute_tool=tool)
        end = si.take_or_seal('me', task)
    if mode != 'finish' and mode != 'advice':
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
        assert data.count('USER_MARK_2') == int(mode != 'advice')
        if mode != 'advice':
            assert data.index('미실행' if mode == 'request' else 'TOOL_MARK') < data.index('USER_MARK_2')
        if mode == 'both':
            assert data.index('ADVICE_MARK') < data.index('USER_MARK_2')
