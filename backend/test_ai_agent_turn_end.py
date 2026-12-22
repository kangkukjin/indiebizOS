"""모델의 답을 하네스가 '실행하라'로 되받지 않는다(ep7979)."""
from types import SimpleNamespace as NS

import boot_paths  # noqa: F401
import pytest

from ai_agent import AIAgent

ASK = ('앞 설명은 그대로 유지됩니다. 언어 개정은 사용자님이 판정하기로 정해 두신 일이라 여쭌 것입니다.\n\n'
       '컴프리헨션, 여러 값 풀어 받기, 상한이 있는 `while`을 넣을지 정해 주시면 구현을 시작하겠습니다.')
PROMISE = '먼저 자료를 조사하겠습니다. 그다음 결과를 정리해 보고서를 작성하겠습니다. 이어서 표도 생성하겠습니다.'


def agent(provider):
    ai = AIAgent.__new__(AIAgent)
    ai.__dict__.update(config={}, system_prompt='', agent_name='시험', agent_id=None, project_path='.', tools=[],
                       role='execution', _custom_execute_tool=lambda *a, **k: '', _provider=provider,
                       _last_tool_images=[], _last_tool_results=[], _last_tool_calls=[])
    return ai


@pytest.mark.parametrize('answer', [ASK, PROMISE])
@pytest.mark.parametrize('path', ['stream', 'batch_stream', 'batch'])
def test_answer_ends_the_turn_with_one_model_call(answer, path):
    calls = []

    def once(message, **kw):
        calls.append(message)
        return answer

    def stream(message, **kw):
        calls.append(message)
        yield {'type': 'text', 'content': answer}
        yield {'type': 'final', 'content': answer}
        yield {'type': 'final', 'content': ''}          # 늦은 빈 종료가 답을 지우지 않는다

    provider = NS(is_ready=True, process_message=once)
    if path == 'stream':
        provider.process_message_stream = stream
    ai = agent(provider)
    if path == 'batch':
        assert ai.process_message_with_history('어때?') == answer
    else:
        events = list(ai.process_message_stream('어때?'))
        assert [e['content'] for e in events if e['type'] == 'final'] == [answer]
        assert not [e for e in events if e['type'] == 'thinking']
    assert len(calls) == 1
