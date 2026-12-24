"""실제 병렬 프로그램에서 선택된 원천만 조정하고 다른 행은 끝까지 실행한다."""
import boot_paths  # noqa: F401
from contextlib import contextmanager
from datetime import date
from pathlib import Path
import threading
import time

import pytest
import execution_signals as signals
import ibl_run_parts as parts
from ibl_v2_adapters import Adapter
from ibl_v2_entry import handle_request
from thread_context import actor_context, snapshot, restore


def eventually(read, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = read()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError('기대한 실행 상태에 도달하지 못함')


@contextmanager
def compare(tmp_path, monkeypatch, read=None, *, predicate=None, panel=False):
    monkeypatch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(tmp_path))
    entered, finished, release = (threading.Event() for _ in range(3))
    refs, output, calls = [], [], []
    inputs = [dict(id=k, path=str(tmp_path / k)) for k in 'ABC']
    for i, entry in enumerate(inputs, 1):
        Path(entry['path']).write_text(str(i * 10))

    def invoke(rt, args):
        path = Path(args['path'])
        calls.append(path.name)
        if path.name == 'A':
            refs.append(rt.journal.control['task_ref'])
            entered.set()
            assert release.wait(15)
        if path.name == 'C':
            finished.set()
        if path.name == 'B' and read:
            read()
        return int(path.read_text())

    contract = {'version': 1, 'params': {'path': 'Text'}, 'result': 'Number',
                'effects': ['read_external'], 'implementation_fingerprint': 'v1'}
    if not read:
        contract['read_resources'] = {'file': 'path'}
    monkeypatch.setattr('ibl_v2_adapters.load_registry', lambda *a, **k: {'t:read': Adapter(contract, invoke)})
    monkeypatch.setattr('ibl_v2_store.definitions', lambda: {})
    monkeypatch.setattr('tool_batch.prepared_plan', lambda *a: None)
    code = ('$rows=[table:each]{items:$sources,parallel:2}{$v=[t:read]{path:$it.path}; '
            'return {id:$it.id,revenue:$v}}; return sum(map($rows,($r)=>$r.revenue))')
    if predicate or panel:
        code = ('return [table:each]{items:$sources,parallel:2}{$v=[t:read]{path:$it.path}; '
                'return [{arrival:"14:45",n:$v},{arrival:"14:35",n:$v}]}')
    request = {'edition': 2, 'code': code, 'inputs': {'sources': inputs}}
    ctx = snapshot()
    def run():
        restore(ctx)
        output.append(handle_request(request, str(tmp_path)))
    worker = threading.Thread(target=run)
    worker.start()
    try:
        assert entered.wait(4), output
        assert finished.wait(4), output
        ref = refs[0]
        group = parts.human(ref, {'op': 'overview'})['parts']['joins'][0]
        pid = group['join_id'] + '.1'
        def view():
            return parts.human(ref, {'op': 'view', 'part_id': pid})['part']
        part = view()
        assert part['sources'], part
        if panel:
            yield ref, view, request, output, calls
            return
        watch = {'op': 'watch', 'revision': part['revision'], 'part_id': pid, 'request_id': 'listen',
                 'source_id': part['sources'][0]['id']}
        if predicate:
            watch['predicate'] = predicate
            with pytest.raises(ValueError):
                parts.human(ref, {**watch, 'predicate': 'return [t:read]{path:"other"}'})
        with pytest.raises(ValueError):
            parts.steer(ref, {**watch, 'protocol': parts.PROTOCOL}, 'forged')
        with pytest.raises(ValueError):
            parts.human(ref, {**watch, 'source_id': '/other'})
        assert parts.human(ref, watch)['part']['state'] == 'watching'
        assert parts.human(ref, watch)['part']['state'] == 'watching'
        yield ref, view, request, output, calls
    finally:
        release.set()
        worker.join(10)
        assert not worker.is_alive()


@pytest.fixture(autouse=True)
def identity():
    with actor_context(agent_id='signal-agent', task_id='signal-task'):
        yield


def test_file_change_before_other_read_returns_and_resume(tmp_path, monkeypatch):
    from situation_evidence import file_written
    with compare(tmp_path, monkeypatch) as (ref, view, request, output, calls):
        file_written(tmp_path / 'A', b'10')
        assert view()['state'] == 'watching'
        (tmp_path / 'B').write_text('22')
        for _ in range(4):
            file_written(tmp_path / 'B', b'22')
        eventually(lambda: view().get('reason') == 'source_changed')
        assert not output
    assert output[0]['diagnostic']['code'] == 'PART_PENDING', output
    part = view()
    assert part['state'] == 'held' and 'resolve:original' not in part['options']
    pid = part['part_id']
    with pytest.raises(ValueError):
        parts.human(ref, dict(op='resolve', choice='original', part_id=pid, revision=part['revision'], request_id='bad'))
    with pytest.raises(ValueError, match='새 조회 근거'):
        parts.human(ref, dict(op='propose', part_id=pid, revision=part['revision'],
                              value={'id': 'B', 'revenue': 20}, request_id='stale'))
    proposal = parts.human(ref, dict(op='propose', part_id=pid, revision=part['revision'],
                                     value={'id': 'B', 'revenue': 22}, request_id='fix'))
    parts.human(ref, dict(op='resolve', choice='candidate', part_id=pid, revision=proposal['part']['revision'],
                          candidate_ref=proposal['candidate_ref'], request_id='select'))
    out = handle_request({**request, 'resume': output[0]['resume']}, str(tmp_path))
    assert out.get('value') == 62, out
    assert sorted(calls) == ['A', 'B', 'C']
    assert ('file', str(tmp_path / 'B')) not in signals._listeners


@pytest.mark.parametrize('change', [False, True])
def test_last_check_even_if_no_notifications(tmp_path, monkeypatch, change):
    monkeypatch.setattr('ibl_signal_control._listen', lambda path: None)
    with compare(tmp_path, monkeypatch) as (ref, view, request, output, calls):
        if change:
            (tmp_path / 'B').unlink()
    if change:
        assert output[0]['diagnostic']['code'] == 'PART_PENDING'
    else:
        assert output[0].get('value') == 60, output


def test_calendar_time_only(tmp_path, monkeypatch):
    import calendar_manager as calendar
    monkeypatch.setattr(calendar, 'CALENDAR_CONFIG_PATH', tmp_path / 'calendar.json')
    manager = calendar.CalendarManagerBase()
    event = manager.add_event('약속', '2030-06-06', event_time='15:00')
    other = manager.add_event('약속', '2030-06-06', event_time='15:00')
    with compare(tmp_path, monkeypatch, manager.list_events) as (_, view, request, output, calls):
        manager.update_event(other['id'], time='13:00')
        manager.update_event(event['id'], title='변경')
        assert view()['state'] == 'watching'
        manager.update_event(event['id'], time='14:50')
        eventually(lambda: view().get('reason') == 'source_changed')
        assert not output
    assert output[0]['diagnostic']['code'] == 'PART_PENDING'


def test_world_snapshot_no_collection(tmp_path, monkeypatch):
    import world_pulse
    import world_pulse_collectors as pulse
    monkeypatch.setattr(world_pulse, 'PULSE_DB_PATH', tmp_path / 'world.json')
    snapshot = {'date': date.today().isoformat(), 'economy': {'value': 5}}
    pulse.save_snapshot(snapshot)
    with compare(tmp_path, monkeypatch, pulse.get_pulse_trend) as (_, view, request, output, calls):
        pulse.save_snapshot({**snapshot, 'economy': {'value': 6}})
        eventually(lambda: view().get('reason') == 'source_changed')
        assert not output
    assert output[0]['diagnostic']['code'] == 'PART_PENDING'


def test_calendar_reselects_a_list_without_waiting_for_the_other_branch(tmp_path, monkeypatch):
    import calendar_manager as calendar
    monkeypatch.setattr(calendar, 'CALENDAR_CONFIG_PATH', tmp_path / 'calendar.json')
    manager = calendar.CalendarManagerBase()
    event = manager.add_event('약속', '2030-06-06', event_time='14:50')
    rule = 'return $row.arrival <= $current.time'
    with compare(tmp_path, monkeypatch, manager.list_events, predicate=rule) as (_, view, req, output, calls):
        assert view()['selection']['indices'] == [0, 1]
        manager.update_event(event['id'], time='14:40')
        eventually(lambda: view()['selection']['indices'] == [1])
        assert not output
    assert output[0].get('success'), output
    a, b, c = output[0]['value']
    assert len(a) == len(c) == 2 and b == [{'arrival': '14:35', 'n': 20}]
    assert sorted(calls) == ['A', 'B', 'C']


@pytest.mark.parametrize('kind', ['calendar', 'world', 'file'])
def test_production_vocabulary_offers_only_real_reads(tmp_path, monkeypatch, kind):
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
    event = manager.add_event('점검', '2030-06-06', event_time='15:00')
    monkeypatch.setitem(ibl_routing._SYSTEM_CAPS, 'manage_events', _execute_manage_events)
    monkeypatch.setitem(ibl_routing._SYSTEM_CAPS, 'world_pulse', world_pulse.execute_world_pulse)
    monkeypatch.setattr(world_pulse, 'PULSE_DB_PATH', tmp_path / 'world.json')
    today = date.today().isoformat()
    pulse.save_snapshot({'date': today, 'economy': {}})
    path = tmp_path / 'local.txt'
    path.write_text('old')
    registry = ibl_v2_adapters.load_registry(str(tmp_path))
    held, end = threading.Event(), threading.Event()
    refs, result = [], []
    def block(rt, args):
        refs.append(rt.journal.control['task_ref'])
        held.set()
        assert end.wait(20)
        return 0

    registry = {**registry, 't:block': Adapter({'version': 1, 'params': {}, 'result': 'Number',
                'effects': ['read_external'], 'implementation_fingerprint': 'v1'}, block)}
    monkeypatch.setattr(ibl_v2_adapters, 'load_registry', lambda *a, **k: registry)
    code = {'calendar': '[self:manage_events]{op:"list"}', 'world': '[sense:world]{op:"trend"}',
            'file': '[self:read]{path:$path}'}[kind]
    request = {'edition': 2, 'code': 'return [t:block]{} & ' + code}
    if kind == 'file':
        request['inputs'] = {'path': str(path)}
    ctx = snapshot()
    def run():
        restore(ctx)
        result.append(handle_request(request, str(tmp_path)))
    worker = threading.Thread(target=run)
    worker.start()
    try:
        assert held.wait(5), result
        ref = refs[0]
        group = parts.human(ref, {'op': 'overview'})['parts']['joins'][0]
        pid = group['join_id'] + '.1'
        def view():
            return parts.human(ref, {'op': 'view', 'part_id': pid})['part']
        eventually(lambda: view()['execution'] in ('done', 'failed'))
        part = view()
        assert part['sources'], part
        parts.human(ref, dict(op='watch', part_id=pid, request_id='watch', revision=part['revision'],
                              source_id=part['sources'][0]['id']))
        if kind == 'calendar':
            manager.delete_event(event['id'])
        elif kind == 'world':
            pulse.save_snapshot({'date': today, 'economy': {'new': 1}})
        else:
            from situation_evidence import file_written
            path.write_text('new')
            file_written(path, b'new')
        eventually(lambda: view()['state'] == 'accepted')
    finally:
        end.set()
        worker.join(15)
    assert result[0]['diagnostic']['code'] == 'PART_PENDING', result


@pytest.mark.system
def test_owner_panel_sets_condition_and_reads_new_selection(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from playwright.sync_api import sync_playwright, expect
    import api_ibl
    import calendar_manager as calendar
    monkeypatch.setattr(calendar, 'CALENDAR_CONFIG_PATH', tmp_path / 'calendar.json')
    manager = calendar.CalendarManagerBase()
    event = manager.add_event('확인', '2030-06-06', event_time='14:50')
    app = FastAPI()
    app.include_router(api_ibl.router)
    script = Path(__file__).resolve().parents[1] / 'frontend/surfaces/shared/program_questions.js'
    with TestClient(app, base_url='http://localhost') as client, sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            page.set_default_timeout(3000)
            page.route('**/*', lambda route: route.fulfill(content_type='text/html', body='<body></body>'))
            page.goto('http://localhost:8765/')
            page.add_script_tag(content=script.read_text().split('/* --- ESM export */')[0])
            def post(name, data):
                res = client.post('/ibl/' + name, json=data, headers={'origin': 'http://localhost',
                                                                       'sec-fetch-mode': 'cors'})
                assert res.status_code == 200, res.text
                return res.json()
            page.expose_function('postPart', post)
            with compare(tmp_path, monkeypatch, manager.list_events, panel=True) as (ref, view, req, out, calls):
                page.evaluate('([ref,id]) => { window.panel=showProgramPart(postPart,{task_ref:ref},id) }',
                              [ref, view()['part_id']])
                page.get_by_role('textbox').fill('return $row.arrival <= $current.time')
                page.get_by_role('button', name='기준으로 선별 후 합류').click()
                expect(page.get_by_text('2개 중 2개 선택', exact=False)).to_be_visible()
                manager.update_event(event['id'], time='14:40')
                eventually(lambda: view()['selection']['indices'] == [1])
                page.get_by_role('button', name='새로고침').click()
                expect(page.get_by_text('2개 중 1개 선택', exact=False)).to_be_visible()
                page.get_by_role('button', name='닫기').click()
            assert out[0]['value'][1] == [{'arrival': '14:35', 'n': 20}]
        finally:
            browser.close()


@pytest.mark.system
def test_os_replacement_while_branch_is_open(tmp_path, monkeypatch):
    pytest.importorskip('watchfiles')
    import ibl_signal_control as control
    with compare(tmp_path, monkeypatch) as (_, view, req, output, calls):
        # 알림 시작과 동시에 저장되면 합류 직전 대조가 별도로 보호한다.
        deadline = time.monotonic() + 4
        while view()['state'] == 'watching' and time.monotonic() < deadline:
            replacement = tmp_path / 'replacement'
            replacement.write_text('22')
            replacement.replace(tmp_path / 'B')
            time.sleep(0.15)
        assert view().get('reason') == 'source_changed' and not output
    assert output[0]['diagnostic']['code'] == 'PART_PENDING'
    assert str(tmp_path) not in control._directories


def test_world_snapshot_is_never_seen_half_written(tmp_path, monkeypatch):
    """저장 도중의 빈 파일을 읽은 감시가 '읽을 수 없음'으로 무효가 됐다(전체 시험에서 드물게, 2026-12-24)."""
    import json
    import world_pulse
    import world_pulse_collectors as pulse
    path = tmp_path / 'world.json'
    monkeypatch.setattr(world_pulse, 'PULSE_DB_PATH', path)
    day = date.today().isoformat()
    pulse.save_snapshot({'date': day, 'economy': {'value': 0}, 'pad': 'x' * 2_000_000})   # 쓰는 데 시간이 드는 크기
    broken, stop = [], threading.Event()

    def read():
        while not stop.is_set():
            try:
                json.loads(path.read_text(encoding='utf-8'))['snapshots'][day]
            except Exception as error:           # 빈 파일·반쪽 파일
                broken.append(repr(error)[:80])
                return

    reader = threading.Thread(target=read)
    reader.start()
    try:
        for value in range(1, 40):
            pulse.save_snapshot({'date': day, 'economy': {'value': value}, 'pad': 'x' * 2_000_000})
    finally:
        stop.set()
        reader.join(10)
    assert not broken, broken
    assert json.loads(path.read_text(encoding='utf-8'))['snapshots'][day]['economy'] == {'value': 39}
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith('.tmp')] == []          # 임시 파일을 남기지 않는다
