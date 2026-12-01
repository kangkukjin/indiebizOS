"""사용자가 이번 답에 지정한 원래 걸음 하나를 같은 대화에서 복원한다."""
from dataclasses import dataclass
import re
import sqlite3

from trace_read import ReadFault

_MARKER = re.compile(r"^\[\[chart-step:([1-9][0-9]{0,17}):([0-9a-f]{64}):([1-9][0-9]{0,7})\]\]$", re.M)


def _prior_step(root, episode, revision, number):
    from conversation_handoff import prior_task_episode
    from episode_trace_reader import read_episode_identity, read_trace_store_links
    from problem_chart import navigation
    from supervision_store import (read_trace_chart_link, read_trace_document, trace_store_id,
                                   validate_trace_store)

    pulse = root / 'data/world_pulse.db'
    supervision = root / 'data/spill/supervision'
    identities = read_episode_identity(pulse, episode_id=episode)['rows']
    if len(identities) != 1 or not identities[0]['ended_at']:
        return None
    task = identities[0]['task_id']
    if not task or prior_task_episode(task) != episode:
        return None
    links = read_trace_store_links(pulse, [episode])
    if links['status'] != 'ok':
        return None
    matches = []
    for link in links['rows']:
        store = trace_store_id(root, link['store'])
        validate_trace_store(supervision, store, task)
        for row in read_trace_chart_link(supervision, store, final_only=True)['rows']:
            if row['status'] == 'ok' and row.get('final') and row['name'] == revision + '.txt':
                matches.append((store, row))
    if len(matches) != 1:
        return None
    store, row = matches[0]
    page = read_trace_document(supervision, store, row['name'], 0, 4 * 1024 * 1024)
    if page['status'] != 'ok' or not page['rows']:
        return None
    text = page['rows'][0]['text']
    nav = navigation(text, row['records'])
    span = nav and nav['steps'].get(number)
    if not span:
        return None
    step = text[span['offset']:span['offset'] + span['length']]
    # 한 선택과 도착만 있는 차트에서는 바로 앞 원질문이 실제로 보이는지도 확인할 수 있다.
    only_question = ''
    if number == 1 and len(nav['steps']) == 2:
        arrival = nav['steps'][2]
        block = text[arrival['offset']:arrival['offset'] + arrival['length']]
        head, _, body = block.partition('\n')
        if head == '2. [도착 · 최종 답변]':
            original = '\n'.join(line.removeprefix('   ') for line in body.splitlines())
            if original.count('?') + original.count('？') == 1:
                only_question = original
    return step, only_question


@dataclass(frozen=True)
class ChartReply:
    text: str
    key: tuple = ()

    def observe(self, stream, binding):
        """모델 응답을 본 경우에만 같은 턴의 재조립에서 생략한다. 로그에 본문은 남기지 않는다."""
        from episode_logger import record_trajectory_event
        episode, revision, number = self.key
        receipt = {"episode_id": int(episode), "revision": revision, "step": int(number)}
        record_trajectory_event("chart.reply.prepared", receipt)
        observed = False
        try:
            for event in stream:
                if not observed and (event.get("type") == "tool_start" or
                                     event.get("type") in {"text", "final"} and event.get("content")):
                    observed = True
                    binding.chart_replies.add(self.key)
                    record_trajectory_event("chart.reply.response_observed", receipt)
                yield event
        finally:
            if hasattr(stream, "close"):
                stream.close()
            if not observed:
                record_trajectory_event("chart.reply.delivery_unconfirmed", receipt)


def reply_context(message, history, binding):
    """독립 줄의 참조만 읽는다. 최신 발화·현재 작업·소유권을 확인한 뒤 실행 입력에만 보탠다."""
    if not binding or not isinstance(message, str) or '[[chart-step:' not in message:
        return None
    import conversation_sessions
    import principal
    from runtime_utils import get_base_path
    session = conversation_sessions.current()
    if not session or session != binding.conversation or not principal.recall_allowed('associative'):
        return None
    # 조향·인계가 만든 문자열이나 인용된 이전 사용자 요청을 새 선택으로 승격시키지 않는다.
    lines = message.strip().splitlines()
    if not any(_MARKER.fullmatch(line) for line in (lines[0], lines[-1])):
        return None
    picks = _MARKER.findall(message.replace('\r\n', '\n'))
    if len(picks) != 1 or picks != _MARKER.findall(str(binding.request).replace('\r\n', '\n')):
        return None
    episode, revision, number = picks[0]
    key = (episode, revision, number)
    if key in binding.chart_replies:
        return None
    try:
        found = _prior_step(get_base_path(), int(episode), revision, int(number))
    except (ReadFault, sqlite3.Error, OSError, ValueError):
        found = None
    if not found:
        return ChartReply('선택한 과거 걸음을 이 대화에서 확인할 수 없다. 현재 대화에서 답의 대상을 확인한다.')
    step, original_question = found
    if step in message or any(step in str(row.get('content', '')) for row in history or []):
        return None
    # 바로 앞 원래 질문이 잘리지 않고 있고 이번 입력이 그 질문에 답하면 과거 판단을 반복하지 않는다.
    last = (history or [{}])[-1]
    if (last.get('role') == 'assistant' and episode in map(str, getattr(last, 'episode_ids', ()))
            and '일부 생략' not in str(last.get('content', ''))
            and (last.get('content') == original_question or
                 any(line.strip() in step for line in str(last.get('content', '')).splitlines()
                     if line.strip().endswith(('?', '？'))))):
        return None
    return ChartReply(f'사용자가 지정한 당시 판단 (에피소드 {episode}, 걸음 {number}). '
            '현재 답변·정정과 실제 업무 상태를 우선한다. 짧은 승인은 원래 질문이 지정한 대상에만 적용한다.\n' + step, key)
