"""통지는 기존 소비자의 상태 재확인을 앞당긴다. 권한·결과·시간 한도는 원래 경로의 것이다."""
import boot_paths  # noqa: F401
import threading

import execution_signals as signals
from execution_situation import Situation
import task_receipts as tasks


def test_cursor_advances_even_without_progress_and_survives_restore():
    def situation():
        return Situation('me', 'task', lambda *a, **k: None, lambda value: {})

    def send(target, value, n):
        target.observe({'kind': 'test'}, 'version', value, source='fixture', source_cursor=n)

    state = situation()
    for i in range(1, 1001):
        send(state, 'A', i)
    assert len(state.seen) == 0 and state.revision == 1
    assert list(state.source_cursors.values()) == [1000]
    restored = situation()
    restored.restore(state.snapshot(), {'id': 'checkpoint'})
    for target in (state, restored):
        send(target, 'B', 999)
        row = target.snapshot()['observations'][0]
        assert row['latest']['value'] == 'A' and row['late']['value'] == 'B'
        send(target, 'B', 1000)
        assert target.snapshot()['observations'][0]['availability'] == 'conflict'
        send(target, 'A', 1001)
        assert 'conflict' not in target.snapshot()['observations'][0]


def test_notification_inside_read_and_cross_owner_noise(monkeypatch):
    ref = tasks.ref('signal-test', 'same', 'one')
    visits = []
    def read(r):
        visits.append(r)
        if len(visits) == 1:
            signals.task_changed({**r, 'owner': 'two'})
            signals.task_changed(r)
            signals.task_changed(r)
            return tasks.view(r, tasks.RUNNING)
        return tasks.view(r, tasks.SUCCEEDED, result=77)

    monkeypatch.setitem(tasks._STATUS, ref['kind'], read)
    with signals.waiting({**ref, 'owner': 'another'}) as _:
        completed = threading.Event()
        result = []
        def check():
            result.append(tasks.wait(ref, timeout=5, poll=5))
            completed.set()
        worker = threading.Thread(target=check)
        worker.start()
        assert completed.wait(2)
        worker.join()
    assert len(visits) == 2 and result[0]['result'] == 77
    assert signals.task_key(ref) not in signals._listeners


def test_coalesced_while_handler_busy_and_unsubscribe():
    key = ('fixture', 'X')
    started, proceed, done = threading.Event(), threading.Event(), threading.Event()
    calls = []
    def check():
        calls.append(1)
        started.set()
        proceed.wait(5)
        if len(calls) == 2:
            done.set()
    sub = signals.Subscription(key, check, deferred=True)
    try:
        signals.publish(key)
        assert started.wait(2)
        for _ in range(100000):
            signals.publish(key)
        proceed.set()
        assert done.wait(2)
    finally:
        proceed.set()
        sub.close()
    signals.publish(key)
    assert len(calls) == 2 and key not in signals._listeners


def test_task_signal_is_scoped_to_principal_and_owner():
    import principal
    ref = tasks.ref('question', 'id', 'project')
    hit = threading.Event()
    sub = signals.Subscription(signals.task_key(ref), hit.set)
    try:
        signals.task_changed({**ref, 'owner': 'unrelated'})
        with principal.narrow(principal.member('reader', 1, 'device')):
            signals.task_changed(ref)
        assert not hit.is_set()
        signals.task_changed(ref)
        assert hit.is_set()
    finally:
        sub.close()


def test_registered_question_targets_its_own_continuation(tmp_path, monkeypatch):
    import ibl_continuations as continuation
    import ibl_questions as questions
    import ibl_run_journal
    from test_ibl_questions import run
    # 먼저 임포트된 질문 조회 모듈도 이번 시험의 격리 원장으로 맞춘다.
    monkeypatch.setattr(questions, 'runs_root', ibl_run_journal.runs_root)
    monkeypatch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(tmp_path))
    monkeypatch.setattr(questions, '_notify', lambda title: None)
    monkeypatch.setattr('notify_dispatch.notify_user', lambda *a, **kw: True)
    monkeypatch.setattr(continuation, '_stop', threading.Event())
    monkeypatch.setattr(continuation, '_worker', threading.current_thread())
    monkeypatch.setattr(continuation, '_changed', threading.Event())
    monkeypatch.setattr(continuation, '_subscriptions', {})
    monkeypatch.setattr(continuation, '_targets', set())
    try:
        out = run(tmp_path)
        assert out['suspended']
        wake, = continuation._targets
        continuation._targets.clear()
        ref = out['waiting']['task_ref']
        signals.task_changed({**ref, 'task_id': 'unrelated'})
        assert not continuation._targets
        questions.answer(ref, {'선택': 'a'}, channel='local')
        assert continuation._targets == {wake}
        continuation.sweep(tuple(continuation._targets))
        assert continuation.task_status(out['task_ref'])['result'] == 'a'
        assert not continuation._subscriptions and not wake.exists()
    finally:
        continuation.stop()


def test_registered_device_arrival_updates_turn_without_prepare(tmp_path, monkeypatch):
    import resident_store
    monkeypatch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(tmp_path))
    device = {'device_id': 'desktop', 'registration': {'generation': 'g', 'state': 'active'}}
    job = resident_store.submit(device, {'op': 'probe'}, 'only')
    seen = threading.Event()
    def record(kind, **data):
        if kind == 'situation.observed' and data['observation']['value']['state'] == 'succeeded':
            seen.set()
    state = Situation('owner', 'task', record, lambda row: {'id': 'receipt'})
    key = ('resident', 'desktop', 'g', job)
    try:
        resident_store.watch_reference(state, {'kind': 'resident_job', 'device': 'desktop',
                                              'generation': 'g', 'id': job})
        resident_store.observe(device, [{'job_id': job, 'event_id': 'done', 'kind': 'result',
                                         'payload': {'exit': 0}}])
        assert seen.wait(3)
        assert state.snapshot()['observations'][0]['latest']['value']['result_observed']
    finally:
        state.close()
    assert key not in signals._listeners
