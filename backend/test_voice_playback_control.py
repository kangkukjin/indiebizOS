"""단일 재생 제어의 분류, 기기 선택, 완료 확인, 공급자별 추론 종료."""
import asyncio
import json
import sys
import threading
import time
from types import SimpleNamespace

import boot_paths  # noqa: F401
import pytest
import local_playback
import member_runtime
import providers
from member_cli import MemberClaudeProvider, MemberToolBridge
from voice_message import playback_control

ARGS = {'code': '[limbs:youtube]{op:"stop"}', 'finish_media': True}
TOOL = {'name': 'execute_ibl', 'description': 'run', 'input_schema': {'type': 'object', 'properties': {}}}
RESULT = json.dumps({'success': True, 'executed': True, 'run_status': 'completed', 'source_complete': True})


def test_direct_intent_no_secondary_classifier(monkeypatch):
    import launcher_chat_voice
    import consciousness_agent
    monkeypatch.setattr(consciousness_agent, 'oneshot_ai_call', lambda *a, **kw: pytest.fail('추가 분류'))
    for text, expected in [('음악을 멈춰줘.', 'stop'), ('노래 꺼 주세요', 'stop'), ('음악 잠깐 멈춰', 'pause'),
                           ('음악 다시 재생해줘', 'resume'), ('볼륨을 30%로 맞춰 줘!', 'volume')]:
        decision = asyncio.run(launcher_chat_voice.classify(text, 'AI 과거 지시', ''))
        assert decision['kind'] == 'new' and decision['message'] == text
        assert decision['media']['action'] == expected
    for text in ('멈춰', '음악 멈추지 마', '음악 멈춰줘 그리고 날씨 알려줘', '음악 정지 방법',
                 '다른 폰 음악 꺼줘', '볼륨 200', '볼륨 -3', '음악 멈춰줘?', '음악 멈춰줘라고 말해'):
        assert playback_control(text) is None


@pytest.mark.parametrize('playing', [False, True, None])
def test_member_turn_no_model_and_requires_confirmation(tmp_path, monkeypatch, playing):
    import limb_keys
    import member_bridge
    import member_session
    import member_player

    monkeypatch.setattr(member_session, '_base', lambda: tmp_path)
    monkeypatch.setattr(limb_keys, 'get_by_device', lambda device: {
        'device_id': 'device', 'approved': True, 'env': {'client': 'talk'}, 'member_pc': {'enabled': True}})
    monkeypatch.setattr(member_bridge, 'connected', lambda device: False)
    monkeypatch.setattr(member_session.MemberSession, '_ensure_runner', lambda *_: pytest.fail('모델 호출'))
    seen = []

    def request(device, command):
        seen.append((device, command))
        return {'success': True, 'playing': playing}

    def emit(event):
        pass

    emit.track_receipt, emit.turn_id = True, 'turn'
    monkeypatch.setattr(member_player, 'request', request)
    manager = member_session.MemberSessionManager(tmp_path)
    result = manager.turn('mem-1', 'device', 4, '회원', '음악을 멈춰줘', local_task_id='talk-1', on_event=emit)
    assert seen == [('device', {'op': 'media', 'action': 'stop'})]
    assert result['success'] is (playing is False)
    assert ('멈췄' in result['response']) is (playing is False)
    assert result['tokens'] == 0 and result['memory_saved']


def execute(name, args, *_, **kwargs):
    assert name == 'execute_ibl' and args == {'code': ARGS['code']}
    member_runtime.current().setdefault('media_reports', []).append(('stop', False, ''))
    return RESULT


@pytest.mark.parametrize('cls', [
    providers.AnthropicProvider, providers.OpenAIProvider, providers.DeepSeekProvider,
    providers.OpenRouterProvider, providers.ExaoneProvider, providers.OllamaProvider,
    providers.GeminiProvider, providers.GeminiHTTPProvider, providers.DeepSeekHTTPProvider,
])
def test_final_after_one_verified_result_without_second_request(cls, tmp_path):
    p = cls(api_key='', model='test', system_prompt='', tools=[TOOL])
    p._last_tool_images = []
    p._pending_map_tags = []
    p._client = True
    p._agentic_loop = lambda *a, **kw: pytest.fail('추가 추론')
    fn = {'name': 'execute_ibl', 'arguments': json.dumps(ARGS)}
    call = {'id': '1', 'name': 'execute_ibl', 'input': ARGS}
    with member_runtime.turn_scope(tmp_path, 'device', 'task', threading.Event(), {}):
        if cls in (providers.DeepSeekHTTPProvider, providers.GeminiHTTPProvider):
            response = {'choices': [{'message': {'tool_calls': [{'id': '1', 'function': fn}]}}],
                        'candidates': [{'content': {'parts': [{'functionCall': {'name': fn['name'], 'args': ARGS}}]}}]}
            responses = [response]
            p._execute_with_retry = lambda *_: responses.pop()
            assert '멈췄' in p.process_message('test', execute_tool=execute)
            return
        if cls is providers.GeminiProvider:
            p._genai_client = True
            p._genai_types = None
            p._cached_gemini_tools = []
            p._build_contents = lambda *_: []
            p._build_config = lambda *_: None
            p._ensure_cache = lambda: None

            def one(*_):
                yield from ()
                return '', [SimpleNamespace(name=call['name'], args=ARGS)], None
            p._stream_single_response = one
            events = p.process_message_stream('test', execute_tool=execute)
        elif cls is providers.AnthropicProvider:
            events = p._execute_tools_and_continue([], '', [call], execute, 0)
        elif cls is providers.OllamaProvider:
            events = p._execute_tools_and_continue([], '', {'1': fn}, [], execute, 0)
        else:
            events = p._execute_tools_and_continue([], '', '', {'1': fn}, [], execute, 0)
        events = list(events)
        assert [e['type'] for e in events][-2:] == ['tool_result', 'final']
        assert '멈췄' in events[-1]['content']


def test_multiple_calls_and_old_receipt_never_finish(tmp_path):
    p = providers.OpenAIProvider(api_key='', model='test', system_prompt='', tools=[TOOL])
    call = {'name': 'execute_ibl', 'input': ARGS}
    with member_runtime.turn_scope(tmp_path, 'device', 'task', threading.Event(), {}):
        assert not any(result.final_reply for _, result in p._tool_batch([call, call], execute))
        assert not list(p._tool_batch([call], lambda *_: RESULT))[0][1].final_reply


def test_claude_code_matches_one_receipt_and_usage(tmp_path):
    p = MemberClaudeProvider(api_key='', model='test', system_prompt='', tools=[TOOL])
    with member_runtime.turn_scope(tmp_path, 'device', 'task', threading.Event(), {}):
        bridge = p._member_bridge = MemberToolBridge(p, execute, None)
        try:
            start = time.time()
            block = {'type': 'tool_use', 'name': 'mcp__member__execute_ibl', 'input': ARGS, 'id': 'x'}
            assistant = {'type': 'assistant', 'message': {'id': 'm1', 'content': [block],
                         'usage': {'input_tokens': 42, 'output_tokens': 3}}}
            assert not p._confirmed_reply(assistant, [], start)
            bridge.dispatch({'id': 1, 'method': 'tools/call', 'params': {'name': 'execute_ibl', 'arguments': ARGS}})
            event = {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 'x'}]}}
            assert p._confirmed_reply(event, [], start)['media_confirmed']
            assert bridge.closed and p.metrics.total_input_tokens == 42
        finally:
            bridge.close()


def test_phone_volume_binds_to_playback_id_and_rejects_stale_stop(monkeypatch):
    class Phone:
        def streamStatus(self):
            return '{"playing":true,"playback_id":"active"}'

        def setStreamVolumeIf(self, key, volume):
            assert (key, volume) == ('active', 35)
            return '{"requested_volume":35,"playing":true}'

        def stopStreamIf(self, key):
            return '{"stopped":false}'

    monkeypatch.setitem(sys.modules, 'java', SimpleNamespace(jclass=lambda _: Phone()))
    assert '조절했' in local_playback.phone_control('음량 35로 맞춰', lambda: False)
    assert '확인하지 못' in local_playback.phone_control('음악 멈춰줘', lambda: False)


def test_desktop_only_stops_single_current_player(monkeypatch):
    from weakref import WeakKeyDictionary
    monkeypatch.setattr(local_playback, '_players', WeakKeyDictionary())
    stopped = []

    class Playback:
        exited = None

        def poll(self):
            return self.exited

        def kill(self):
            self.exited = 0

        def wait(self, timeout):
            assert self.exited == 0

    first, second = Playback(), Playback()
    local_playback.track(first, threading.Lock(), lambda: first, lambda: stopped.append(first))
    local_playback.track(second, threading.Lock(), lambda: second, lambda: stopped.append(second))
    assert not local_playback.control('음악 멈춰줘', lambda: False)
    second.exited = 0
    assert '멈췄' in local_playback.control('음악 멈춰줘', lambda: False)
    assert stopped == [first]


def test_desktop_voice_controls_playback_from_any_conversation_window(monkeypatch):
    import chat_streams
    monkeypatch.setattr(local_playback, 'control', lambda message, cancelled: '멈췄어요.' if '멈춰' in message else None)

    def reply(author='owner', message='음악 멈춰줘', **data):
        return chat_streams._voice_playback_reply('fixture', data, message, author)
    assert reply(desktop_voice=True) == '멈췄어요.'
    assert reply(desktop_voice=True, message='날씨 알려줘') is None
    assert reply() is None   # 글로 친 말은 에이전트가 받는다
    assert reply(author='schedule', desktop_voice=True) is None
    assert reply(desktop_voice=True, images=['x']) is None
