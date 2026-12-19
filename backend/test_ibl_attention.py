"""모델이 쓰는 실행 경로와 실제 로컬 생산자. 외부 모델·원격 조회를 호출하지 않는다."""
import boot_paths  # noqa: F401
from datetime import date, timedelta
import json
import threading
from types import SimpleNamespace

import pytest
import execution_signals as signals
from ibl_v2_adapters import Adapter
from ibl_v2_entry import handle_request
from test_situation_evidence import active  # noqa: F401
from test_ibl_signal_control import eventually
from test_episode3388_repairs import Runner, isolated  # noqa: F401


CAL = '[self:manage_events]{op:"list",year:2030,month:6}'
WORLD = '[sense:world]{op:"trend",days:2}'
FILE = '[self:read]{path:$path}'
SAVE = '[t:save]{v:1}'


@pytest.fixture
def task(tmp_path, monkeypatch, active):
    import calendar_manager as calendar
    import ibl_routing
    import ibl_v2_adapters
    import world_pulse
    import world_pulse_collectors as pulse
    from system_ai_tools import _execute_manage_events

    monkeypatch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(tmp_path))
    monkeypatch.setattr(calendar, 'CALENDAR_CONFIG_PATH', tmp_path / 'calendar.json')
    manager = calendar.CalendarManagerBase()
    monkeypatch.setattr(calendar, '_calendar_instance', manager)
    monkeypatch.setitem(ibl_routing._SYSTEM_CAPS, 'manage_events', _execute_manage_events)
    monkeypatch.setitem(ibl_routing._SYSTEM_CAPS, 'world_pulse', world_pulse.execute_world_pulse)
    monkeypatch.setattr(world_pulse, 'PULSE_DB_PATH', tmp_path / 'world.json')
    monkeypatch.setattr(pulse, 'collect_snapshot', lambda: pytest.fail('new collection'))
    monkeypatch.setattr('ibl_signal_control._listen', lambda *args: pytest.fail('file watcher'))
    path = tmp_path / 'input.txt'
    path.write_text('before')
    writes = []
    entered, resume = threading.Event(), threading.Event()

    def block(rt, args):
        entered.set()
        assert resume.wait(8)
        return 0

    def adapter(effects, params, run):
        return Adapter({'version': 1, 'params': params, 'result': 'Number', 'effects': [effects],
                        'implementation_fingerprint': 'v1'}, run)

    registry = {**ibl_v2_adapters.load_registry(str(tmp_path)),
                't:other': adapter('write_external', {}, lambda rt, a: writes.append('other') or 1),
                't:block': adapter('read_external', {}, block),
                't:save': adapter('write_external', {'v': 'Unknown'}, lambda rt, a: writes.append(a['v']) or 1)}
    monkeypatch.setattr(ibl_v2_adapters, 'load_registry', lambda *a, **k: registry)
    monkeypatch.setattr('ibl_v2_store.definitions', lambda: {})
    monkeypatch.setattr('tool_batch.prepared_plan', lambda *args: None)

    def run(code, **kw):
        return handle_request({'edition': 2, 'code': code, **kw}, str(tmp_path))

    return SimpleNamespace(run=run, cal=manager, pulse=pulse, turn=active.situation, path=path,
                           cal_key=('calendar_list', str(manager.config_path)),
                           world_key=('world_trend', str(world_pulse.PULSE_DB_PATH)),
                           writes=writes, entered=entered, resume=resume, registry=registry, adapter=adapter)


def stale(task):
    return [row for row in task.turn.snapshot()['observations'] if row['availability'] == 'needs_recheck']


def test_default_empty_range_detects_new_event_and_delivers_only_to_existing_call(task):
    from providers.openai import OpenAIProvider
    from situation_delivery import PREFIX
    result = task.run('return ' + CAL)
    assert result.get('success') and not result['value']['items'], result
    assert task.cal_key in signals._listeners
    task.cal.add_event('다른 달', '2030-07-01')
    assert task.run(SAVE).get('success')
    assert not stale(task)
    task.cal.add_event('새 약속', '2030-06-05')
    eventually(lambda: stale(task))
    requests = []
    provider = OpenAIProvider(api_key='test', model='test', system_prompt='fixed')
    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda **args: requests.append(args) or iter(['response']))))
    assert not requests
    list(provider._create_stream_with_retry({'messages': [{'role': 'user', 'content': '계속'}]}))
    assert len(requests) == 1
    delivery = json.loads(requests[0]['messages'][-1]['content'].removeprefix(PREFIX))
    assert any(r['availability'] == 'needs_recheck' for r in delivery['observations'])
    task.turn.close()
    assert task.cal_key not in signals._listeners


def test_plan_limits_sources_replaces_focus_and_rechecks_without_replay(task, tmp_path):
    from system_tools_ibl import _execute_ibl_unified
    plan = ['self:manage_events']
    first = json.loads(_execute_ibl_unified({'edition': 2, 'code': 'return ' + CAL + ' & ' + WORLD,
                                            'attention': plan}, str(tmp_path)))
    assert first.get('attention', {}).get('actions') == plan, first
    assert task.cal_key in signals._listeners and task.world_key not in signals._listeners
    assert task.run('return 0', attention=[], check=True).get('ok')
    assert task.cal_key in signals._listeners
    task.cal.add_event('새 약속', '2030-06-06')
    blocked = task.run(SAVE + ' ?? 999')
    assert blocked['diagnostic']['code'] == 'ATTENTION_CHANGED', blocked
    assert not task.writes
    assert task.run('return ' + CAL).get('success')
    assert not task.run(SAVE + ' ?? 999', resume=blocked['resume'])['success']
    assert not task.writes
    assert task.run(SAVE).get('success') and task.writes == [1]
    today = date.today()
    task.pulse.save_snapshot({'date': today.isoformat(), 'weather': 'clear'})
    result = task.run('return ' + WORLD, attention=['sense:world'])
    assert result.get('attention', {}).get('active') == 1, result
    assert task.cal_key not in signals._listeners and task.world_key in signals._listeners
    task.cal.add_event('무관', '2030-06-07')
    task.pulse.save_snapshot({'date': (today - timedelta(days=2)).isoformat()})
    assert task.run(SAVE).get('success')
    task.pulse.save_snapshot({'date': (today - timedelta(days=1)).isoformat()})
    assert task.run(SAVE)['diagnostic']['code'] == 'ATTENTION_CHANGED'
    assert task.run(SAVE, attention=[]).get('success') and task.writes == [1, 1, 1]
    assert task.world_key not in signals._listeners


@pytest.mark.parametrize('explicit', [False, True])
def test_change_during_work_stops_dependent_effect(task, explicit):
    from thread_context import snapshot, restore
    context = snapshot()
    results = []
    code = '$items=' + CAL + '; $wait=[t:block]{}; return [t:save]{v:$items.items}'
    def work():
        restore(context)
        results.append(task.run(code, **({'attention': ['self:manage_events']} if explicit else {})))
    thread = threading.Thread(target=work)
    thread.start()
    try:
        assert task.entered.wait(8), results
        task.cal.add_event('신규', '2030-06-02')
        if explicit:
            eventually(lambda: any(r['latest']['value'].get('changed') is True
                                   for r in task.turn.snapshot()['observations']))
            assert not results
    finally:
        task.resume.set()
        thread.join(10)
    assert results[0].get('diagnostic', {}).get('code') == 'ATTENTION_CHANGED', results
    assert not task.writes


def test_file_change_without_notification_and_dropped_focus(task):
    a, b = task.path, task.path.with_name('b')
    b.write_text('other')
    result = task.run('$unused=[self:read]{path:$other}; return ' + FILE,
                      inputs={'path': str(a), 'other': str(b)})
    assert result['success'], result
    assert ('file', str(a)) in signals._listeners and ('file', str(b)) not in signals._listeners
    assert task.run('return 1', attention=['self:read'])['attention']['active'] == 1
    a.write_text('after')
    assert task.run(SAVE)['diagnostic']['code'] == 'ATTENTION_CHANGED'
    assert not task.writes
    assert task.run('return ' + FILE, inputs={'path': str(a)})['success']
    assert task.run(SAVE)['success']
    task.turn.close()
    assert ('file', str(a)) not in signals._listeners


def test_no_new_authority_or_implicit_read(task):
    import principal
    for invalid in [['bogus:unknown'], ['self:read'] * 2, {'path': str(task.path)}, [42]]:
        result = task.run(SAVE, attention=invalid)
        assert not result.get('executed') and not task.writes
    out = task.run('return 0', attention=['self:manage_events'])
    assert out['attention']['active'] == 0
    assert task.cal_key not in signals._listeners
    with principal.narrow(principal.ANONYMOUS):
        assert task.run('return 0', attention=[])['attention']['reason'] == 'no_active_owner_turn'
    assert task.turn.attention.plan == ['self:manage_events']
    task.turn.close()
    assert task.run('return ' + CAL, attention=['self:manage_events'])['attention']['active'] == 0
    assert task.cal_key not in signals._listeners


def test_missing_planned_observation_cannot_pass_as_checked(task):
    out = task.run(SAVE, attention=['self:manage_events'])
    assert out['diagnostic']['code'] == 'ATTENTION_UNAVAILABLE' and not task.writes
    assert task.run('return ' + CAL)['success']
    assert task.run(SAVE)['success']
    task.turn.close()
    assert task.run(SAVE, attention=['self:manage_events'])['diagnostic']['code'] == 'ATTENTION_UNAVAILABLE'
    assert task.writes == [1]


def test_steady_state_no_polling_or_repeated_content_reads(task, monkeypatch):
    from pathlib import Path
    reads = []
    original = Path.read_text

    def count(path, *args, **kwargs):
        if path == task.cal.config_path:
            reads.append(path)
        return original(path, *args, **kwargs)

    task.cal.add_event('기존 일정', '2030-06-06')
    monkeypatch.setattr(Path, 'read_text', count)
    assert task.run('return ' + CAL, attention=['self:manage_events'])['success']
    assert len(reads) == 1
    for _ in range(5):
        task.turn.refresh()
    assert task.run(SAVE + '; ' + SAVE + '; ' + SAVE)['success']
    assert len(reads) == 1 and task.writes == [1, 1, 1]
    assert len(signals._listeners[task.cal_key]) == 1


@pytest.mark.parametrize('end', ['success', 'cancel', 'failure', 'checkpoint_failure'])
def test_turn_finally_releases_subscriptions(task, tmp_path, end):
    import execution_turn
    from situation_evidence import attach
    from supervision_store import TurnStore
    from thread_context import actor_context

    with actor_context(agent_id='executor', task_id='second-task'):
        token = execution_turn.enter(SimpleNamespace(config={}, ai=None), cancel_check=lambda: end == 'cancel')
        binding = execution_turn.current()
        attach(binding, TurnStore(tmp_path / 'second'))
        try:
            out = task.run('return ' + CAL, attention=['self:manage_events'])
            assert out['success'] and len(signals._listeners[task.cal_key]) == 1
            assert not task.turn.signals
            if end == 'failure':
                assert not task.run('return 1/0')['success']
            if end == 'checkpoint_failure':
                def fail(*a, **kw):
                    raise OSError('checkpoint')
                binding.situation.persist = fail
        finally:
            if end == 'checkpoint_failure':
                with pytest.raises(OSError, match='checkpoint'):
                    execution_turn.leave(token)
            else:
                execution_turn.leave(token)
        assert binding.situation.closed and not binding.situation.signals
        assert task.cal_key not in signals._listeners


def meeting(task):
    item = task.cal.add_event('약속', '2030-06-01', event_time='12:00')
    return {'action': 'self:manage_events', 'match': {'id': item['id']},
            'fields': ['time'], 'before': ['t:save']}


def test_think_reframe_and_relevant_writes(task):
    from ibl_attention import apply_framing
    from reframe import TurnChannel, accept_revision, merge_revision
    from prompt_builder import compile_user_command
    rule = meeting(task)
    plan = merge_revision({}, {'task_framing': '도착 시각에 맞춰 저장', 'attention': [rule]})
    assert 'self:manage_events' in compile_user_command('저장', plan)
    apply_framing(plan)
    assert not task.turn.signals
    assert task.run('[t:other]{}')['success']
    assert task.run(SAVE)['diagnostic']['code'] == 'ATTENTION_UNAVAILABLE'
    assert task.run('return ' + CAL)['success']
    task.cal.add_event('다른 약속', '2030-06-02')
    task.cal.update_event(rule['match']['id'], title='이름만 변경')
    assert task.run(SAVE)['success'] and not stale(task)
    task.cal.update_event(rule['match']['id'], time='10:00')
    eventually(lambda: stale(task))
    assert task.run('[t:other]{}')['success']
    assert task.run(SAVE)['diagnostic']['code'] == 'ATTENTION_CHANGED'
    channel = TurnChannel('executor', None, '저장', [], '', plan, 'test')
    assert accept_revision(channel, {'attention': []}, {'trigger': 'executor'})['revised']
    assert task.cal_key not in signals._listeners
    assert task.run(SAVE)['success'] and task.writes == ['other', 1, 'other', 1]


def test_select_live_while_another_call_is_blocked(task):
    from thread_context import snapshot, restore
    context = snapshot()
    rule = dict(meeting(task), rows='options', where='return $row.arrival <= $current.time')
    options = [{'arrival': '11:00'}, {'arrival': '09:40'}]
    results = []

    def work():
        restore(context)
        results.append(task.run('$events=' + CAL + '; $slow=[t:block]{}; return $options',
                                inputs={'options': options}, attention=[rule]))

    thread = threading.Thread(target=work)
    thread.start()
    try:
        assert task.entered.wait(4), results
        task.cal.update_event(rule['match']['id'], time='10:00')
        eventually(lambda: any(r['latest']['value'].get('selection', {}).get('indices') == [1]
                               for r in task.turn.snapshot()['observations']))
        assert not results
    finally:
        task.resume.set()
        thread.join(10)
    out, = results
    assert out.get('value') == options[1:], out
    assert len(options) == 2 and out['attention']['selection']['indices'] == [1]
    assert task.run(SAVE)['diagnostic']['code'] == 'ATTENTION_CHANGED'
    assert not task.writes


def test_bad_rule_and_lost_source_never_return_original_rows(task):
    rule = dict(meeting(task), rows='a', where='return $row.time <= $current.time')
    code = '$x=' + CAL + '; return $a'
    for bad in [dict(rule, where='return [t:save]{v:1}'), dict(rule, before=['invalid:action']),
                dict(rule, fields=[]), dict(rule, match={'id': {}}), dict(rule, rows='b')]:
        assert task.run(code, attention=[bad], inputs={'a': [{'time': '11:00'}]})['diagnostic']['code'] == 'ATTENTION'
    out = task.run(code, attention=[dict(rule, match={'id': 'absent'})], inputs={'a': [{'time': '11:00'}]})
    assert out['diagnostic']['code'] == 'ATTENTION_UNAVAILABLE' and 'value' not in out
    assert not task.writes


def observe_local(task, read, *, effect='read_external'):
    def observe(rt, args):
        read()
        return 1

    task.registry['t:local'] = task.adapter(effect, {}, observe)
    rule = {'action': 't:local', 'before': ['t:save']}
    out = task.run('return [t:local]{}', attention=[rule])
    assert out.get('attention', {}).get('active') == 1, out
    assert task.run(SAVE).get('success')


def assert_notified(task):
    eventually(lambda: any(r['latest']['value'].get('action') == 't:local'
                           and r['latest']['value'].get('changed') is True
                           for r in task.turn.snapshot()['observations']
                           if isinstance(r['latest']['value'], dict)))
    assert task.run(SAVE)['diagnostic']['code'] == 'ATTENTION_CHANGED'
    assert task.writes == [1]


def test_resident_job_uses_committed_state_and_exact_generation(task):
    import resident_store as resident
    device = {'device_id': 'desktop', 'registration': {'generation': 'g', 'state': 'active'}}
    job = resident.submit(device, {'op': 'probe'}, 'only')
    observe_local(task, lambda: resident.history(job=job))
    assert ('resident', 'desktop', 'g', job) in signals._listeners
    resident.observe(device, [{'job_id': job, 'event_id': 'done', 'kind': 'result', 'payload': {'exit': 0}}])
    assert_notified(task)


@pytest.mark.parametrize('accepted,end', [(False, 'completed'), (True, 'completed'),
                                          (True, 'failed'), (True, 'unknown')])
def test_delegated_task_keeps_only_status(task, tmp_path, monkeypatch, accepted, end):
    import sqlite3
    import delegation_tasks as delegates
    from contextlib import closing
    path = tmp_path / 'isolated.db'
    monkeypatch.setattr(delegates, '_owner_db_path', lambda owner: path)
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE tasks(task_id TEXT, status TEXT)")
        db.execute("INSERT INTO tasks VALUES('child', 'queued')")
        db.commit()
        observe_local(task, lambda: delegates.follow_delegation('system', 'child', 'queued', accepted=accepted),
                      effect='write_external')
        db.execute("UPDATE tasks SET status=?", (end,))
        db.commit()
        signals.task_changed({'kind': 'delegation', 'owner': 'system', 'task_id': 'child'})
        if accepted and end == 'completed':
            assert task.run(SAVE)['success'] and not stale(task)
        else:
            assert_notified(task)


@pytest.mark.parametrize('failed', [False, True])
def test_in_memory_job_publishes_after_completion(task, tmp_path, monkeypatch, failed):
    import media_ops as media
    import task_receipts
    monkeypatch.setattr(media, '_JOBS', {})
    monkeypatch.setattr(task_receipts, '_STATUS', dict(task_receipts._STATUS))
    def run():
        assert task.resume.wait(6)
        if failed:
            raise ValueError('conversion failed')
        return 1

    try:
        observe_local(task, lambda: media._start_job('demo', tmp_path, run, {}), effect='write_external')
    finally:
        task.resume.set()
    if failed:
        assert_notified(task)
    else:
        eventually(lambda: next(iter(media._JOBS.values()))['state'] == 'succeeded')
        assert task.run(SAVE)['success'] and not stale(task)


def package_module(path, monkeypatch):
    import importlib.util
    import sys
    from pathlib import Path
    monkeypatch.setattr(sys, 'path', list(sys.path))
    root = Path(__file__).resolve().parents[1] / 'data/packages/installed/tools'
    spec = importlib.util.spec_from_file_location('attention_test', root / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_web_registry_empty_list_follows_local_saves(task, tmp_path, monkeypatch):
    registry = package_module('web-builder/tools/registry.py', monkeypatch)
    observe_local(task, lambda: registry.list_sites(tmp_path))
    registry.save_sites([{'id': 'demo', 'name': 'demo'}], tmp_path)
    assert_notified(task)


def test_location_only_follows_existing_observation(task, tmp_path, monkeypatch):
    location = package_module('android/handler.py', monkeypatch)
    monkeypatch.setenv('INDIEBIZ_BASE_PATH', str(tmp_path))
    monkeypatch.setattr(location, '_here_os_location', lambda: pytest.fail('GPS'))
    probes = []
    monkeypatch.setattr(location, '_here_net_fingerprint', lambda: probes.append(1) or 'same')
    cache = str(tmp_path / 'data/here_cache.json')
    data = {'success': True, 'lat': 12.345678, 'lng': 123.456789}
    location._here_cache_put(cache, 'same', data)
    observe_local(task, lambda: location._here_desktop({}))
    location._here_cache_put(cache, 'same', {**data, 'lat': 34.567891})
    assert_notified(task)
    assert probes == [1]
    assert '34.567891' not in str(task.turn.snapshot())


def test_initial_plan_applies_in_existing_pipeline_and_leaves_no_watch(tmp_path, monkeypatch, isolated):
    from execution_situation import current
    from thread_context import actor_context
    from consciousness_agent import ConsciousnessAgent
    plan = {'task_framing': '파일 상태를 읽고 저장한다',
            'attention': [{'action': 'self:read', 'before': ['self:write']}]}
    calls, turns = [], []

    def think(**kwargs):
        calls.append('plan')
        return ConsciousnessAgent.__new__(ConsciousnessAgent)._parse_response(json.dumps(plan))

    def stream(**kwargs):
        calls.append('execute')
        turns.append(current())
        assert turns[-1].attention.rules['self:read']['before'] == ['self:write']
        assert 'self:read' in kwargs['message_content']
        yield {'type': 'final', 'content': '상태 확인'}

    monkeypatch.setattr('consciousness_agent.get_consciousness_agent',
                        lambda: SimpleNamespace(is_ready=True, process=think))
    monkeypatch.setattr('consciousness_agent.get_world_pulse_text', lambda: '')
    with actor_context(agent_id='agent_test', task_id='attention-task', origin='training'):
        events = list(Runner(tmp_path, stream).cognitive_stream('파일 확인', []))
    assert not [e for e in events if e['type'] == 'error'], events
    assert calls == ['plan', 'execute']
    assert turns[0].closed and turns[0].attention is None and not turns[0].signals


def test_same_job_launch_and_status_keep_independent_baselines(task):
    key = ('local', 'same')
    state = ['queued']

    def read(rt, args):
        signals.offer_state(key, '작업 상태', state[0], lambda: state[0])
        return 1

    def wait(rt, args):
        read(rt, args)
        state[0] = 'done'
        return read(rt, args)

    task.registry['t:start'] = task.adapter('write_external', {}, read)
    task.registry['t:wait'] = task.adapter('read_external', {}, wait)
    rules = [{'action': 't:start', 'before': ['t:other']}, {'action': 't:wait', 'before': ['t:save']}]
    out = task.run('[t:start]{}; return [t:wait]{}', attention=rules)
    assert out['attention']['active'] == 2
    assert task.run(SAVE)['success']
    assert task.run('[t:other]{}')['diagnostic']['code'] == 'ATTENTION_CHANGED'
    assert task.writes == [1]
    task.turn.close()
    assert key not in signals._listeners


def test_sync_device_completion_binds_returned_state(task):
    """7713과 같은 접수 → 같은 호출 안에서 대기 → 완료 결과 사용."""
    import resident_store as resident
    device = {'device_id': 'desktop', 'registration': {'generation': 'g', 'state': 'active'}}

    def play(rt, args):
        job = resident.submit(device, {'op': 'ibl'}, 'only')
        resident.observe(device, [{'job_id': job, 'event_id': 'done', 'kind': 'result',
                                   'payload': {'exit': 0}}])
        assert resident.wait_result(job, 1)['exit'] == 0
        return 7

    task.registry['t:play'] = task.adapter('write_external', {}, play)
    out = task.run('return [t:play]{}')
    assert out['success'], out
    assert not stale(task)
    assert task.run(SAVE, attention=['t:play'])['success']
    assert task.writes == [1]


@pytest.mark.parametrize('end', ['succeeded', 'failed', 'cancelled', 'unknown', 'expired', 'queued', None])
def test_device_progress_and_exceptions(task, end):
    import resident_store as resident
    import phone_jobs
    device = {'device_id': 'desktop', 'registration': {'generation': 'g', 'state': 'active'}}
    jobs = []
    observe_local(task, lambda: jobs.append(resident.submit(device, {'op': 'probe'}, 'only')),
                  effect='write_external')
    job, = jobs
    resident.observe(device, [{'job_id': job, 'event_id': 'started', 'kind': 'started'}])
    assert task.run(SAVE)['success'] and not stale(task)
    if end == 'succeeded':
        resident.observe(device, [{'job_id': job, 'event_id': 'done', 'kind': 'result',
                                   'payload': {'exit': 0}}])
        assert task.run(SAVE)['success'] and not stale(task)
        return
    with phone_jobs._db() as db:
        if end is None:
            db.execute("DELETE FROM resident_tasks WHERE id=?", (job,))
        else:
            db.execute("UPDATE resident_tasks SET state=? WHERE id=?", (end, job))
    signals.publish(('resident', 'desktop', 'g', job))
    eventually(lambda: stale(task))
    assert task.run(SAVE)['diagnostic']['code'] == 'ATTENTION_CHANGED'
    assert task.writes == [1, 1]


def test_execute_selects_and_adjusts_in_existing_call(task, tmp_path, isolated):
    from execution_situation import current
    from thread_context import actor_context
    turns = []

    def stream(**kwargs):
        turns.append(current())
        assert 'attention' in kwargs['message_content']
        assert '일정 확인' in kwargs['message_content']
        first = task.run('return ' + CAL)
        assert first['attention']['mode'] == 'automatic'
        assert first['attention']['actions'] == ['self:manage_events']
        assert 'attention' not in task.run('return ' + CAL)
        second = task.run('return ' + WORLD, attention=['sense:world'])
        assert second['attention']['actions'] == ['sense:world']
        assert task.cal_key not in signals._listeners and task.world_key in signals._listeners
        yield {'type': 'final', 'content': '상태 확인'}

    runner = Runner(tmp_path, stream)
    runner._decide_request_type = lambda *a: ('EXECUTE', None)
    runner._run_consciousness_or_reuse = lambda *a, **kw: pytest.fail('unexpected planning call')
    with actor_context(agent_id='agent_test', task_id='attention-task', origin='training'):
        events = list(runner.cognitive_stream('일정 확인', []))
    assert not [e for e in events if e['type'] == 'error'], events
    turn, = turns
    assert turn.closed and turn.attention is None and task.world_key not in signals._listeners


@pytest.mark.parametrize('source', ['calendar', 'derived', 'file'])
def test_automatic_reference_rechecks_only_dependent_writes(task, tmp_path, monkeypatch, source):
    from supervision_store import TurnStore
    from system_tools_ibl import _execute_ibl_unified
    store = TurnStore(tmp_path / 'evidence')
    monkeypatch.setattr('model_result_view.evidence_store', lambda: store)

    def run(code, result):
        ref = store.evidence(result)['id']
        request = {'edition': 2, 'code': code, 'inputs': {'prior': {'$ref': ref}}}
        return json.loads(_execute_ibl_unified(request, str(tmp_path)))

    def read():
        if source == 'file':
            return task.run('return ' + FILE, inputs={'path': str(task.path)})
        return task.run('return ' + CAL)

    previous = read()
    if source == 'derived':
        previous = run('return $prior.items', previous)
        assert previous['success'], previous
    use = 'return [t:save]{v:$prior' + ('.items' if source == 'calendar' else '') + '}'
    assert run(use, previous)['success']
    if source == 'file':
        task.path.write_text('after')
    else:
        task.cal.add_event('새 약속', '2030-06-05')
    assert run(SAVE, previous)['success']
    stale_use = run(use, previous)
    assert stale_use.get('diagnostic', {}).get('code') == 'ATTENTION_CHANGED', stale_use
    fresh = read()
    assert run(use, previous)['diagnostic']['code'] == 'ATTENTION_CHANGED'
    assert run('return [t:save]{v:$prior}', fresh)['success']
    assert len(task.writes) == 3
    assert task.run('return 1', attention=[])['success']
    assert run(use, previous)['success']


@pytest.mark.parametrize('end', ['succeeded', 'cancel_requested'])
def test_launch_receipt_can_be_forwarded_during_progress(task, end):
    state = ['queued']

    def launch(rt, args):
        signals.offer_state(('local', 'job'), '작업', state[0], lambda: state[0], progress=signals.job_progress)
        return 31

    def advance(rt, args):
        state[0] = end
        return 0

    task.registry['t:launch'] = task.adapter('write_external', {}, launch)
    task.registry['t:advance'] = task.adapter('read_external', {}, advance)
    out = task.run('$id=[t:launch]{}; [t:advance]{}; return [t:save]{v:$id}')
    if end == 'succeeded':
        assert out['success'] and task.writes == [31]
    else:
        assert out['diagnostic']['code'] == 'ATTENTION_CHANGED' and not task.writes
