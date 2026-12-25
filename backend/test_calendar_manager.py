"""Calendar workers keep their original store through fixture teardown."""
import json
import threading

import calendar_manager


def test_update_returns_detached_saved_snapshot_and_bool_compatibility(tmp_path, monkeypatch):
    monkeypatch.setattr(calendar_manager, 'CALENDAR_CONFIG_PATH', tmp_path / 'calendar.json')
    manager = calendar_manager.CalendarManagerBase(lambda _: None)
    event = manager.add_event('test', event_date='2026-11-09', event_time='10:00')
    receipt = manager.update_event_result(event['id'], time='11:30', action_params={'nested': {'value': 1}})
    assert receipt == json.loads(manager.config_path.read_text())['events'][0]
    assert manager.update_event(event['id'], time='12:00') is True
    manager.config['events'][0]['action_params']['nested']['value'] = 2
    assert receipt['time'] == '11:30' and receipt['action_params']['nested']['value'] == 1
    assert manager.update_event('missing', time='12:00') is False
    assert manager.update_event_result('missing', time='12:00') is None


def test_ibl_event_update_returns_the_saved_event(tmp_path, monkeypatch):
    from system_ai_tools import _execute_manage_events
    monkeypatch.setattr(calendar_manager, 'CALENDAR_CONFIG_PATH', tmp_path / 'calendar.json')
    manager = calendar_manager.CalendarManagerBase(lambda _: None)
    monkeypatch.setattr(calendar_manager, 'get_calendar_manager', lambda: manager)
    event = manager.add_event('test', event_date='2026-11-09', event_time='10:00')
    result = json.loads(_execute_manage_events({'op': 'update', 'event_id': event['id'], 'time': '11:30'}))
    assert result['success'] and result['event'] == json.loads(manager.config_path.read_text())['events'][0]


def test_schedule_pauses_while_its_project_is_gone_and_resumes(tmp_path, monkeypatch):
    import runtime_utils
    from datetime import datetime
    from project_manager import ProjectManager
    monkeypatch.setattr(runtime_utils, 'get_base_path', lambda: tmp_path)
    monkeypatch.setattr(calendar_manager, 'CALENDAR_CONFIG_PATH', tmp_path / 'calendar.json')
    projects = ProjectManager(tmp_path)
    projects.create_project('놀이')
    manager = calendar_manager.CalendarManagerBase(lambda _: None)
    ran = []
    manager.actions = {'test': lambda task: ran.append(task['id']) or {'success': True}}
    event = manager.add_event('점검', event_type='schedule', repeat='interval', interval_hours=1,
                              event_time='00:00', action='test', owner_project_id='놀이')

    def due():
        stored = manager.config['events'][0]
        stored.pop('last_run', None)
        return manager._should_run_task(stored, datetime.now())

    assert due() and manager.explain_run_now(event['id']) is None
    projects.move_to_trash('놀이')
    assert not due() and '휴지통' in manager.explain_run_now(event['id'])
    projects.restore_from_trash('놀이')
    assert due()
    projects.create_folder('묶음')
    projects.move_to_folder('놀이', '묶음')
    projects.move_to_trash('묶음')
    assert not due()
    projects.empty_trash()
    assert not due() and manager.list_events()[0]['missing_project']
    manager._execute_task(manager.config['events'][0])
    assert ran == [] and 'paused' not in manager.config['events'][0]
    projects.create_project('놀이')
    assert due()
    manager._execute_task(manager.config['events'][0])
    assert ran == [event['id']]


def test_worker_finishing_after_path_change_keeps_original_store(tmp_path, monkeypatch):
    original = tmp_path / "isolated" / "calendar.json"
    restored = tmp_path / "restored" / "calendar.json"
    original.parent.mkdir()
    restored.parent.mkdir()
    sentinel = b'{"events":[{"id":"user-schedule"}]}'
    restored.write_bytes(sentinel)
    monkeypatch.setattr(calendar_manager, "CALENDAR_CONFIG_PATH", original)
    monkeypatch.setattr(calendar_manager, "DATA_PATH", original.parent)
    manager = calendar_manager.CalendarManagerBase(log_callback=lambda _: None)
    entered, release = threading.Event(), threading.Event()
    manager.config = {"events": [{"id": "worker", "action": "test", "repeat": "daily"}]}

    def action(_):
        entered.set()
        assert release.wait(10)
        return {"success": True}

    manager.actions = {"test": action}
    worker = threading.Thread(target=manager._execute_task, args=(manager.config["events"][0],))
    worker.start()
    try:
        assert entered.wait(10)
        monkeypatch.setattr(calendar_manager, "CALENDAR_CONFIG_PATH", restored)
    finally:
        release.set()
        worker.join(timeout=10)
    assert not worker.is_alive()
    assert restored.read_bytes() == sentinel
    assert not restored.with_suffix(".json.bak").exists()
    assert json.loads(original.read_text()) == manager.config

