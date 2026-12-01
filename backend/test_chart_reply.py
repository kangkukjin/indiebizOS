"""주행기록이 발행한 걸음을 같은 대화의 실제 판본으로만 복원한다."""
import json
import sqlite3
from types import SimpleNamespace

import boot_paths  # noqa: F401
import chart_reply
import conversation_sessions as sessions
import execution_chart
import principal
from execution_identity import record
from test_conversation_handoff import store  # noqa: F401
from test_episode3388_repairs import isolated  # noqa: F401

from test_execution_chart import PICKUP, active, invoke
from test_execution_trace import ACCESS, trace  # noqa: F401


def test_reply_from_journal_through_verified_document(trace, store, monkeypatch):
    service, root = trace
    monkeypatch.setattr('runtime_utils.get_base_path', lambda: root)
    monkeypatch.setattr('common.spill.spill_dir', lambda: str(root / 'data/spill'))
    sid = store.create()['id']
    old = store.begin(sid)
    with sessions.scope(old), active('shared-task') as binding:
        record(store.path, 'worker@session:' + sid, binding.task, 1, session=old)
        assert 'recorded' in invoke(binding.task)
        execution_chart.finish(binding, '시각을 알려 주세요?')
        directory = binding.chart.store.directory
    with sqlite3.connect(root / 'data/world_pulse.db') as conn:
        conn.execute('INSERT INTO trajectory_event VALUES(?,?,?,?,?,?,?,?,?)',
                     ('chart',1,1,'shared-task','','','supervision.turn.opened',
                      json.dumps({'store':str(directory)}),'test'))
    store.finish(old)
    chart, = service.query(ACCESS, episode_id=1, chart_navigation=True)['path']['charts']
    from problem_chart import HISTORICAL_CONTEXT
    archive = service.document(ACCESS, chart['source_ref'], episode_id=1)
    assert archive['read_context'] == HISTORICAL_CONTEXT
    assert HISTORICAL_CONTEXT not in archive['text']
    mark = f"[[chart-step:1:{chart['revision']}:1]]"
    prompt = mark + '\n11:15 NZDT.'
    current = store.begin(sid)

    def read(message=prompt, history=()):
        b = SimpleNamespace(request=message, conversation=sessions.current(), chart_replies=set())
        result = chart_reply.reply_context(message, history, b)
        return result.text if result else ''

    with sessions.scope(current):
        answer = read()
        assert PICKUP['chart']['judgment'] in answer and PICKUP['progress'] in answer
        assert '시각을 알려 주세요?' not in answer
        b = SimpleNamespace(request=prompt, conversation=current, chart_replies=set())
        reply = chart_reply.reply_context(prompt, [], b)
        assert reply.text == answer
        assert list(reply.observe(iter([{'type':'error'}]), b)) == [{'type':'error'}]
        assert chart_reply.reply_context(prompt, [], b) == reply
        list(reply.observe(iter([{'type':'tool_start'}]), b))
        assert not chart_reply.reply_context(prompt, [], b)
        assert not read(history=[{'role':'assistant','content': answer}])
        visible = sessions.HistoryMessage({'role':'assistant','content':'시각을 알려 주세요?'}, [1])
        assert not read(history=[visible])
        wrong = sessions.HistoryMessage({'role':'assistant','content':'다른 문의가 있나요?'}, [1])
        assert PICKUP['progress'] in read(history=[wrong])
        assert not read(message='Yes.')
        assert not read(message=prompt + '\n' + mark)
        assert PICKUP['progress'] not in read(message=mark.replace(':1]]', ':99]]'))
        assert PICKUP['progress'] not in read(message=mark.replace(chart['revision'], '0'*64))
        with principal.narrow(principal.ANONYMOUS):
            assert not read()
    with sessions.scope(store.begin(store.create()['id'])):
        assert PICKUP['progress'] not in read()
    with sessions.scope(current):
        (directory / (chart['revision'] + '.txt')).write_text('corrupted')
        assert PICKUP['progress'] not in read()


def test_selected_step_reaches_existing_think_and_execute_requests(tmp_path, monkeypatch, isolated):
    from test_episode3388_repairs import Runner

    monkeypatch.setattr('world_pulse._load_config', lambda: {'conscious_supervisor': {'enabled': False}})
    monkeypatch.setattr(chart_reply, '_prior_step', lambda *args: ('원래 걸음의 판단과 다음 행동', ''))
    msg = '[[chart-step:1:' + 'a'*64 + ':1]]\n11:15 NZDT.'
    planned, executed = [], []
    def plan(message, history, memory):
        planned.append(memory)
        return {'task_framing':'일정 이동', 'history_summary':''}

    def stream(**kwargs):
        executed.append(kwargs['message_content'])
        yield {'type':'final','content':'달력을 확인했습니다.'}

    fake = sessions.Binding(str(tmp_path/'unused.db'), 'session', 'system_ai')
    with sessions.scope(fake):
        runner = Runner(tmp_path, stream)
        monkeypatch.setattr(runner, '_run_consciousness_or_reuse', plan)
        # 이 시험은 제품 입력 조립을 본다. 대화 결속과 디스크 검증은 위 시험이 검사한다.
        for lane in ('EXECUTE','THINK'):
            monkeypatch.setattr(runner, '_decide_request_type', lambda *args: (lane,None))
            events=list(runner.cognitive_stream(msg, []))
            assert any(e['type']=='final' for e in events), events
    assert len(planned) == 1 and '원래 걸음의 판단과 다음 행동' in planned[0]
    assert len(executed) == 2 and all(v.count('원래 걸음의 판단과 다음 행동')==1 for v in executed)
