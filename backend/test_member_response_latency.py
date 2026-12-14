"""회원 음성·글 대화와 일반 Codex의 완료 시점 및 실행 신원."""
import json
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import boot_paths  # noqa: F401
import execution_chart
import execution_turn
import member_player
import member_runtime
import principal
from ibl_edition import authoring_request
from member_media import media_reply
from member_cli import MemberToolBridge
from member_codex import MemberCodexProvider
from providers.codex import CodexProvider
from test_member_talk import hub, turns  # noqa: F401
from thread_context import actor_context


def test_signed_wait_wakes_on_command_and_terminal(turns, tmp_path, monkeypatch):
    post, release, _, manager = turns
    ready = threading.Event()
    send = threading.Event()

    def playback(member, device, level, name, message, *, local_task_id, on_event):
        with member_runtime.turn_scope(tmp_path, device, 'task', threading.Event(), {}) as state:
            state['on_event'] = on_event
            ready.set()
            assert send.wait(3)
            result = member_player.request(device, {'op': 'media', 'action': 'stop'})
            assert result == {'success': True, 'playing': False}
            assert state['media_reports'] == [('stop', False, '')]
            assert release.wait(3)
            return {'success': True, 'response': '정지'}

    monkeypatch.setattr(manager, 'turn', playback)
    turn = post('/m/talk/messages', conversation='chat', request_id='r', message='정지')[1]['turn_id']
    assert ready.wait(2)
    assert post('/m/talk/state', conversation='other', turn_id=turn, wait=True)[1]['state'] == 'idle'
    with ThreadPoolExecutor(1) as pool:
        def waiting():
            future = pool.submit(post, '/m/talk/state', conversation='chat', turn_id=turn, wait=True)
            for _ in range(200):
                if member_player._listeners:
                    break
                time.sleep(.005)
            assert member_player._listeners and not future.done()
            return future

        first = waiting()
        send.set()
        status = first.result(2)[1]
        assert status['push'] and status['media']['action'] == 'stop'
        assert 'media' not in post('/m/talk/state', turn_id=turn)[1]
        assert post('/m/talk/media-result', id=status['media']['id'], success=True, playing=False)[1]['accepted']
        last = waiting()
        release.set()
        assert last.result(2)[1]['response'] == '정지'
    assert not member_player._listeners


def test_reframe_across_real_member_http_bridge(tmp_path):
    from executor_self_tools import execute
    provider = MemberCodexProvider(api_key='', model='test', agent_id='member:a', system_prompt='',
                                   tools=[{'name': 'reframe', 'input_schema': {}}])

    def tool(name, args, path, agent):
        return execute(name, args, agent)

    with (principal.narrow(principal.member('a', 4, 'device')),
          actor_context('member:a', 'original', 'member'),
          member_runtime.turn_scope(tmp_path, 'device', 'original', threading.Event(), {})):
        token = execution_turn.enter(SimpleNamespace(ai=SimpleNamespace(_provider=provider)))
        execution_chart.attach(execution_turn.current())
        bridge = MemberToolBridge(provider, tool, None)
        try:
            config = bridge.config()['mcpServers']['member']
            data = json.dumps({'id': 1, 'method': 'tools/call', 'params': {'name': 'reframe',
                               'arguments': {'kind': 'chart', 'task_id': 'other'}}}).encode()
            req = urllib.request.Request(config['url'], data, headers=config['headers'])
            with urllib.request.urlopen(req, timeout=3) as response:
                text = json.load(response)['result']['content'][0]['text']
            assert json.loads(text) == {'chart': '기록한 걸음 없음'}
        finally:
            bridge.close()
            execution_turn.leave(token)


def test_lambda_shadow_is_local_and_compiles(tmp_path):
    from ibl_v2_entry import handle_request
    code = '''$row = "원래값"
    $r = [{items:[{text:"A"}]}]
    return [map($r,($a)=>map($a.items,($i)=>$i.text)), $row, "($i)=>$i"]'''
    request = authoring_request({'code': code})
    assert '($row_)=>$row_.text' in request['code']
    assert handle_request(request, str(tmp_path))['value'] == [[['A']], '원래값', '($i)=>$i']
    code = '[1] >> [table:each] {return [$i,map([{text:12}],($i)=>$i.text)]}'
    assert handle_request(authoring_request({'code': code}), str(tmp_path))['value'] == [[0, [12]]]
    assert authoring_request({'code': code, 'resume': {}})['code'] == code
    for source in ('map($r,($x,$x)=>$x)', 'map($r,($i)=>map($i,($x)=>$x))', '($i)=>$i', 'map($r,($i)=>'):
        assert authoring_request({'code': source})['code'] == source


def test_codex_final_is_delivered_before_process_exit(tmp_path, monkeypatch):
    provider = CodexProvider(api_key='', model='test', system_prompt='', project_path=str(tmp_path))
    provider._client = {'binary': sys.executable}
    provider.disable_session_persistence = True
    monkeypatch.setattr(provider, '_build_env', lambda: {'CODEX_HOME': str(tmp_path)})
    monkeypatch.setattr(provider, '_mcp_bridge_acquire', lambda: None)
    child = """import sys,json,time,pathlib
sys.stdin.read()
print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'done'}}))
print(json.dumps({'type':'turn.completed','usage':{'input_tokens':123,'output_tokens':3}}))
for _ in range(300):
    if pathlib.Path('released').exists(): break
    time.sleep(.01)
pathlib.Path('exited').touch()
"""
    monkeypatch.setattr(provider, '_build_command', lambda **kw: [sys.executable, '-u', '-c', child])
    try:
        events = list(provider.process_message_stream('test'))
        assert [e['content'] for e in events if e['type'] == 'final'] == ['done'], events
        assert provider.metrics.total_input_tokens == 123
        assert not (tmp_path / 'exited').exists()
    finally:
        (tmp_path / 'released').touch()
    for _ in range(200):
        if (tmp_path / 'exited').exists():
            break
        time.sleep(.01)
    assert (tmp_path / 'exited').exists()


def test_media_final_needs_real_report_whole_task_and_usage(tmp_path):
    provider = MemberCodexProvider(api_key='', model='test', system_prompt='',
                                   tools=[{'name': 'execute_ibl', 'input_schema': {'type':'object'}}])
    args = {'code': '[limbs:youtube]{op:"stop"}', 'finish_media': True}
    result = {'executed': True, 'success': True, 'source_complete': True, 'run_status':'completed'}
    reports = [('stop', False, '')]
    for invalid in ([], reports * 2, [('stop', True, '')]):
        assert not media_reply({'code': args['code']}, result, invalid)
    assert not media_reply({'code': args['code'] + '; return 2'}, result, reports)
    assert not media_reply({'code': args['code']}, dict(result, success=False), reports)

    def execute(name, payload, *rest):
        assert payload == {'code': args['code']}
        state['media_reports'] = reports
        return json.dumps(result)

    with member_runtime.turn_scope(tmp_path, 'device', 'original', threading.Event(), {}) as state:
        bridge = provider._member_bridge = MemberToolBridge(provider, execute, None)
        try:
            reply = bridge.dispatch({'id': 1, 'method':'tools/call',
                                     'params': {'name': 'execute_ibl', 'arguments': args}})
            item = {'type':'mcp_tool_call','server':'member','tool':'execute_ibl','status':'completed',
                    'arguments':args, 'result':reply['result']}
            event = {'type': 'item.completed', 'item': item}
            assert not provider._confirmed_reply(event, [], time.time())
            state['media_reports'] = []
            bridge.dispatch({'id': 2, 'method':'tools/call', 'params': {'name':'execute_ibl','arguments':args}})
            provider._response_ledger = SimpleNamespace(turn_usage={'input_tokens': 80, 'output_tokens': 15})
            final = provider._confirmed_reply(event, [], time.time())
            assert final['media_confirmed'] and '멈췄' in final['content']
            assert bridge.closed and provider.metrics.total_input_tokens == 80
        finally:
            bridge.close()


def test_codex_handoff_preserves_session_and_rejects_intermediate_events(tmp_path, monkeypatch):
    provider = CodexProvider(api_key='', model='test', system_prompt='', project_path=str(tmp_path))
    provider._client = {'binary': sys.executable}
    provider.disable_session_persistence = False
    monkeypatch.setattr(provider._store, 'map_path', lambda: tmp_path / 'map.json')
    monkeypatch.setattr(provider._store, 'size_path', lambda: tmp_path / 'sizes.json')
    monkeypatch.setattr(provider, '_build_env', lambda: {'CODEX_HOME': str(tmp_path)})
    monkeypatch.setattr(provider, '_mcp_bridge_acquire', lambda: None)
    resumes = []

    def command(**kwargs):
        resumes.append(kwargs['resume_session_id'])
        messages = [{'type': 'thread.started', 'thread_id': 'isolated'},
                    {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'ok'}},
                    {'type': 'turn.completed', 'usage': {'input_tokens': 33, 'output_tokens': 4}}]
        return [sys.executable, '-u', '-c', 'import sys; sys.stdin.read(); print(' +
                repr('\n'.join(map(json.dumps, messages))) + ')']

    monkeypatch.setattr(provider, '_build_command', command)
    for history in ([], [{'role': 'assistant', 'content': 'ok'}]):
        assert list(provider.process_message_stream('next', history=history))[-1]['content'] == 'ok'
    assert resumes == [None, 'isolated']
    finals = [{'type': 'final', 'content': 'candidate'}]
    assert not provider._confirmed_reply({'type': 'item.completed'}, finals, 0)
    assert not provider._confirmed_reply({'type': 'turn.failed'}, finals, 0)
    provider._started_items.add('unfinished')
    assert not provider._confirmed_reply({'type': 'turn.completed', 'usage': {}}, finals, 0)


def test_signed_music_stop_through_member_session_without_model(turns, tmp_path, monkeypatch):
    import member_session
    post, _, _, manager = turns
    real = member_session.MemberSessionManager(tmp_path)
    monkeypatch.setattr(manager, 'turn', real.turn)
    def unexpected_model(*_):
        raise AssertionError('모델 호출')

    monkeypatch.setattr(member_session.MemberSession, '_ensure_runner', unexpected_model)
    assert post('/m/talk/hello')[0] == 200
    started = time.monotonic()
    intent = post('/m/talk/voice-intent', utterance='음악을 멈춰줘', context='', turn_id='')[1]
    assert intent['media'] == {'action': 'stop'}
    req = dict(conversation='chat', request_id='voice-stop', message=intent['message'])
    turn = post('/m/talk/messages', **req)[1]['turn_id']
    for _ in range(4):
        status = post('/m/talk/state', conversation='chat', turn_id=turn, wait=True)[1]
        if status.get('media') or status.get('state') != 'running':
            break
    assert status.get('media', {}).get('action') == 'stop', status
    elapsed = time.monotonic() - started
    assert post('/m/talk/media-result', id=status['media']['id'], success=True, playing=False)[1]['accepted']
    final = post('/m/talk/state', conversation='chat', turn_id=turn, wait=True)[1]
    assert final['state'] == 'completed' and '멈췄' in final['response'], final
    print(f'local stop delivered={elapsed:.3f}s confirmed={time.monotonic() - started:.3f}s')
    assert post('/m/talk/messages', **req)[1]['turn_id'] == turn
