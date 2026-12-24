"""Transport request bodies, lazy failures, and opaque client history boundaries."""
import boot_paths  # noqa: F401
import json
from types import SimpleNamespace

import pytest
from test_situation_evidence import active  # noqa: F401
from test_conscious_supervisor import supervisor  # noqa: F401
from execution_situation import emit
from situation_delivery import PREFIX, prepare, observed_stream


def fact():
    emit({'kind': 'service', 'device': 'test'}, 'health', 'unavailable', source='probe')


def test_baseline_metadata_roundtrip_preserves_conflicts_and_does_not_grow():
    from situation_delivery import compact_delivery, expand_delivery
    rows = [{'latest': {'subject': {'kind': 'call', 'id': 'c' * 64, 'path': [i],
                                    'context': {'task': 't' * 64}},
                        'source_ref': {'id': 'e' * 64, 'chars': 1000, 'path': [i]},
                        'value': {'unknown_effect': True, 'row': i}},
             'availability': 'needs_recheck', 'conflict': {'value': 'failed', 'observed_at': None}}
            for i in range(8)]
    delivery = {'mode': 'baseline', 'observations': rows, 'omitted': {'count': 17},
                'read_result': {'id': 'snapshot'}, 'delivery_id': 'unacknowledged'}
    compact = compact_delivery(delivery)
    assert len(json.dumps(compact)) < len(json.dumps(delivery))
    assert expand_delivery(compact) == delivery
    assert compact['observations'][0]['availability'] == 'needs_recheck'
    assert compact_delivery({**delivery, 'mode': 'delta'}) == {**delivery, 'mode': 'delta'}
    small = {'mode': 'baseline', 'observations': rows[:1]}
    assert compact_delivery(small) == small
    rows[0]['latest']['subject']['$metadata'] = 'user value'
    assert compact_delivery(delivery) == delivery


@pytest.mark.parametrize('name', ['openai', 'anthropic', 'ollama'])
def test_sdk_final_turn_receives_same_observations(active, name):
    from providers import get_provider
    provider = get_provider(name, api_key='test', model='test', system_prompt='fixed')
    fact()
    captured = []
    def create(**args):
        captured.append(args)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='done'))],
                               content=[SimpleNamespace(text='done')])
    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
                                       messages=SimpleNamespace(create=create))
    assert provider._final_turn_text([{'role': 'user', 'content': 'finish'}], 100) == 'done'
    assert 'unavailable' in captured[0]['messages'][-1]['content']
    assert active.situation.cursors


@pytest.mark.parametrize('name', ['gemini_http', 'deepseek_http'])
def test_rest_actual_body_has_context_and_failed_request_keeps_cursor(active, name, monkeypatch):
    from providers import get_provider
    provider = get_provider(name, api_key='test', model='test', system_prompt='fixed')
    fact()
    captured = []
    def post(*args, **kw):
        captured.append(kw['json'])
        return SimpleNamespace(status_code=503, text='unavailable')
    monkeypatch.setattr('requests.post', post)
    call = provider._generate if name == 'gemini_http' else provider._chat
    with pytest.raises(RuntimeError):
        call([], None)
    field = 'contents' if name == 'gemini_http' else 'messages'
    assert 'Execution situation' in json.dumps(captured[0][field])
    assert not active.situation.cursors
    monkeypatch.setattr('requests.post', lambda *a, **kw: SimpleNamespace(status_code=200, json=lambda: {}))
    call([], None)
    assert active.situation.cursors


def test_anthropic_lazy_enter_failure_is_not_delivery(active):
    from providers.anthropic import AnthropicProvider
    provider = AnthropicProvider(api_key='test', model='test', system_prompt='fixed')
    fact()
    class Stream:
        def __enter__(self):
            raise RuntimeError('connection failed')
        def __exit__(self, *args):
            pass
    provider._client = SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: Stream()))
    with pytest.raises(RuntimeError):
        with provider._create_stream_with_retry({'messages': []}):
            pass
    assert not active.situation.cursors


def test_gemini_sdk_message_shape_and_lazy_ack(active):
    from providers.gemini import GeminiProvider
    from google.genai import types
    provider = GeminiProvider(api_key='test', model='test', system_prompt='fixed')
    provider._genai_types = types
    fact()
    messages = [types.Content(role='user', parts=[types.Part.from_text(text='finish')])]
    delivery = prepare(messages, provider, shape='gemini')
    assert messages[-1].parts[0].text.startswith(PREFIX)
    def failed():
        raise RuntimeError('500')
        yield
    with pytest.raises(RuntimeError):
        list(observed_stream(failed(), delivery))
    assert not active.situation.cursors
    assert list(observed_stream(iter(['recovered']), delivery)) == ['recovered']
    assert active.situation.cursors


def test_compaction_restores_baseline_and_does_not_remove_user_text(active):
    provider = SimpleNamespace(agent_role='execution')
    fact()
    user_text = PREFIX + '{"delivery_id":"not-issued-by-harness"}'
    messages = [{'role': 'user', 'content': user_text}]
    first = prepare(messages, provider)
    assert messages[0]['content'] == user_text
    first.acknowledge()
    assert prepare(messages, provider) is None
    messages[:] = [{'role': 'user', 'content': 'compacted summary'}]
    second = prepare(messages, provider)
    assert second.payload['mode'] == 'baseline'


def test_native_context_is_additional_data_and_does_not_change_permission(active):
    from supervision_hook import context_output
    fact()
    context = prepare([], SimpleNamespace(agent_role='execution')).payload
    output = context_output({'tool_name': 'Read', 'tool_input': {'path': 'x'}}, json.dumps(context))
    assert set(output['hookSpecificOutput']) == {'hookEventName', 'additionalContext'}
    shell = context_output({'tool_name': 'Bash', 'tool_input': {'command': 'echo ok'}}, json.dumps(context))
    assert shell['hookSpecificOutput']['updatedInput']['command'] == 'set -o pipefail\necho ok'
    assert 'permissionDecision' not in shell['hookSpecificOutput']


def test_other_role_does_not_consume_executor_cursor(active):
    fact()
    assert prepare([], SimpleNamespace(agent_role='consciousness')) is None
    assert not active.situation.cursors


def test_supervisor_reads_owner_projection_without_consuming_executor_cursor(supervisor):
    import execution_turn
    from situation_evidence import attach
    from thread_context import actor_context
    token = execution_turn.enter(supervisor.runner, request='original')
    try:
        binding = execution_turn.current()
        attach(binding, supervisor.store)
        fact()
        with actor_context(agent_id=supervisor.supervisor_id):
            snapshot = supervisor.state()['execution_situation']
        assert snapshot['projection_revision'] == binding.situation.revision
        assert not binding.situation.cursors
    finally:
        execution_turn.leave(token)


def test_http_hook_and_mcp_share_compact_projection_not_ack(active, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api_supervision import router
    from supervision_hook import situation_context, context_output
    from test_execution_situation import mixed_workload
    import supervision_hook
    mixed_workload(active.situation)
    app = FastAPI()
    app.include_router(router, prefix='/ibl')
    monkeypatch.setenv('INDIEBIZOS_SITUATION', '1')
    monkeypatch.setenv('INDIEBIZOS_AGENT_ID', active.agent)
    monkeypatch.setenv('INDIEBIZOS_TASK_ID', active.task)
    with TestClient(app) as client:
        class Response:
            def __init__(self, value):
                self.data = json.dumps(value).encode()
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def read(self):
                return self.data
        def open_request(request, **kwargs):
            response = client.post('/ibl/situation', json=json.loads(request.data))
            assert response.status_code == 200
            return Response(response.json())
        monkeypatch.setattr(supervision_hook.urllib.request, 'urlopen', open_request)
        context = situation_context({'tool_use_id': 'native-read'})
        assert 'boot_failed' in context and '"id":"move"' in context
        output = context_output({'tool_name': 'Read'}, context)
        assert output['hookSpecificOutput']['additionalContext'] == context
        mcp = client.post('/ibl/situation', json={'agent_id': active.agent, 'task_id': active.task,
                                                'payload': {'channel': 'mcp'}}).json()['context']
        assert 'boot_failed' in mcp and '"id":"move"' in mcp
    assert not active.situation.cursors
    assert {'mcp:' + active.agent, 'claude_hook:' + active.agent} <= active.situation.pending.keys()


def test_acknowledged_wait_has_no_new_messages_and_compaction_restores(active):
    from test_execution_situation import mixed_workload
    mixed_workload(active.situation)
    provider = SimpleNamespace(agent_role='execution')
    messages = [{'role': 'user', 'content': 'continue'}]
    first = prepare(messages, provider)
    first.acknowledge()
    # The only state is included, omitted historical details are not an automatic queue.
    for _ in range(100):
        assert prepare(messages, provider) is None
    messages[:] = [{'role': 'user', 'content': 'compacted'}]
    restored = prepare(messages, provider)
    assert restored.payload['mode'] == 'baseline'
    assert 'boot_failed' in messages[-1]['content']
    assert '"id":"move"' in messages[-1]['content']


if __name__ == '__main__':
    import sys
    import pytest
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))


def test_mcp_delivery_becomes_a_delta_only_after_the_client_stream_shows_it(active):
    """ep7999(2026-12-24): 48 MCP results each carried the whole state again — 168K characters, 82% repeated.

    The CLI provider sees its own tool results in the stream; a delivery seen there is in the model's
    history, so the next one carries only what changed. Nothing is acknowledged on a guess.
    """
    from api_supervision import situation_context
    from situation_delivery import client_received, client_history_lost, split_result
    consumer = 'mcp:' + active.agent

    def deliver():
        context = situation_context(active.agent, active.task).get('context')
        return (context, split_result('{"success":true}\n' + context)[1]) if context else (None, None)

    fact()
    text, first = deliver()
    assert first['mode'] == 'baseline'
    # Not seen in the stream (a lost result, a parallel call): the whole state again, not a guessed delta.
    _, again = deliver()
    assert again['mode'] == 'baseline' and not active.situation.cursors
    # A delivery the client cut, or an id the harness did not issue last, acknowledges nothing.
    client_received({}, active.agent, active.task)
    client_received(first, active.agent, active.task)          # superseded by `again`
    assert not active.situation.cursors
    client_received(again, active.agent, active.task)
    assert active.situation.retained(consumer) == [again['delivery_id']]
    # Nothing changed: no block at all.
    assert deliver() == (None, None)
    # Something changed: only that, far smaller than the baseline.
    emit({'kind': 'service', 'device': 'other'}, 'health', 'degraded', source='probe')
    changed_text, changed = deliver()
    assert changed['mode'] == 'delta' and changed['base_revision'] == again['projection_revision']
    assert 'degraded' in changed_text and 'unavailable' not in changed_text
    assert len(changed_text) < len(text)
    client_received(changed, active.agent, active.task)
    assert deliver() == (None, None)
    # Compaction: acknowledged deliveries may be gone from the model's history.
    client_history_lost(active.agent, active.task)
    restored_text, restored = deliver()
    assert restored['mode'] == 'baseline' and 'unavailable' in restored_text and 'degraded' in restored_text
    # Another turn's or another agent's receipt does not move this cursor.
    client_received(restored, active.agent, 'other-task')
    client_received(restored, 'someone-else', active.task)
    assert not active.situation.cursors


def test_hook_context_stays_a_standalone_state(active):
    from api_supervision import situation_context
    from situation_delivery import client_received, split_result
    fact()
    first = split_result('{}\n' + situation_context(active.agent, active.task)['context'])[1]
    client_received(first, active.agent, active.task)
    hook = situation_context(active.agent, active.task, channel='claude_hook')['context']
    assert split_result('{}\n' + hook)[1]['mode'] == 'baseline'      # no observable receipt on this channel


def test_cli_provider_reports_what_its_stream_showed(active):
    """The provider, not the MCP boundary, is the witness: executor results count, the supervisor's and
    a subagent's do not, and compaction or a fresh session starts again from a baseline."""
    from api_supervision import situation_context
    from providers.claude_code import ClaudeCodeProvider
    from situation_delivery import split_result
    consumer = 'mcp:' + active.agent

    def provider(role='execution'):
        p = ClaudeCodeProvider(api_key='', model='opus', system_prompt='test')
        p.agent_id, p.agent_role = active.agent, role
        p._current_task_id = lambda: active.task
        return p

    def stream(p, parent=None):
        text = '{"success":true}\n' + situation_context(active.agent, active.task)['context']
        p._translate_stream_event({'type': 'user', 'parent_tool_use_id': parent, 'message': {'content': [
            {'type': 'tool_result', 'tool_use_id': 'toolu_1', 'content': [{'type': 'text', 'text': text}]}]}}, '', 0)
        return split_result(text)[1]

    fact()
    stream(provider('consciousness'))
    stream(provider(), parent='toolu_agent')
    assert not active.situation.cursors
    executor = provider()
    seen = stream(executor)
    assert active.situation.retained(consumer) == [seen['delivery_id']]
    executor._note_compaction({'trigger': 'auto'})
    assert not active.situation.cursors
