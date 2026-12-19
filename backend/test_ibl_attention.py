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
                           writes=writes, entered=entered, resume=resume)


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
