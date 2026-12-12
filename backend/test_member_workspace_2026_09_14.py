"""회원 작업 공간: 실제 실행 관문, NDJSON 표면, 사적 경로와 공통 앱 격리."""
import boot_paths
import json
import threading

import pytest
import principal as P
import member_runtime as MR

@pytest.fixture(autouse=True)
def principal_context():
    token = P.set_transport(P.OWNER)
    yield
    P.reset_transport(token)


def test_command_is_sent_only_to_connected_local_task(tmp_path, monkeypatch):
    from member_runner import MemberRunner
    import member_bridge
    sent = []
    monkeypatch.setattr(member_bridge, 'request', lambda command, **kw: sent.append(command) or {'success': True})
    runner = MemberRunner.__new__(MemberRunner)
    with P.narrow(P.member('member-a', 4, 'device-a')), MR.turn_scope(tmp_path, 'device-a', 'hub-task', threading.Event(), {}):
        MR.current().update(local_task_id='local-task', shell_available=True)
        assert json.loads(runner._member_tool('run_command', {'command': 'echo local', 'timeout': 2}))['success']
        MR.current()['shell_available'] = False
        assert json.loads(runner._member_tool('run_command', {'command': 'echo denied'}))['error_type'] == 'permission'
    assert sent == [{'op': 'shell', 'cmd': 'echo local', 'timeout': 2}]


def test_foreign_spill_cannot_read_owner_or_symlink(tmp_path):
    from common.spill import read_ref
    owner = tmp_path / 'owner-secret.txt'
    owner.write_text('PRIVATE OWNER')
    private = tmp_path / 'member'
    private.mkdir()
    with P.narrow(P.member('a', 4, 'd')), MR.turn_scope(private, 'd', 'task', threading.Event(), {}):
        from common.spill import spill_dir
        from pathlib import Path
        spill = Path(spill_dir())
        (spill / 'link').symlink_to(owner)
        for path in [owner, spill / 'link']:
            body, error = read_ref({'path': str(path)})
            assert body is None and error
        (spill / 'mine').write_text('LOCAL')
        assert read_ref({'path': str(spill / 'mine')}) == ('LOCAL', None)


def test_app_executes_real_ibl_without_model_initialization(tmp_path, monkeypatch):
    from member_session import MemberSessionManager, MemberSession
    import member_session, member_bridge, member_profile
    monkeypatch.setattr(member_session, '_base', lambda: tmp_path)
    monkeypatch.setattr(member_bridge, 'connected', lambda device: True)
    monkeypatch.setattr(member_profile, '_package_open', lambda *args, **kw: True)
    monkeypatch.setattr(MemberSession, '_ensure_runner', lambda self: pytest.fail('앱에서 모델 초기화'))
    sent = []
    def exchange(command, **kw):
        sent.append(command)
        if command['op'] == 'memory_recall':
            return {'success': True, 'history': [], 'workspace': '/member/workspace'}
        if command['op'] == 'memory_save':
            return {'success': True, 'saved': True}
        return {'success': True, 'files': [{'name': 'local.txt'}]}
    monkeypatch.setattr(member_bridge, 'request', exchange)
    out = MemberSessionManager(tmp_path).turn('a','d',4,'member','앱 실행',local_task_id='local-task',code='#!ibl edition=2\n[self:list]{path:"."}')
    assert out['success'], out
    assert out['memory_saved'] and out['app_result']
    assert any(c == {'op': 'list', 'path': '.'} for c in sent)


@pytest.mark.parametrize(("method", "path"), [
    ("GET", "/m/app"), ("POST", "/m/requests"), ("POST", "/m/desktop/submit"), ("POST", "/m/bootstrap"), ("GET", "/m/desktop/installers"),
    ("GET", "/m/desktop/download"), ("POST", "/m/enroll/exchange"),
    ("POST", "/member-pcs/test/invite"),
])
def test_native_distribution_is_retired(method, path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api_launcher_web import is_public_remote_path
    import api_member_talk
    import api_member_pcs

    app = FastAPI()
    for router in (api_member_talk.router, api_member_pcs.router):
        app.include_router(router)
    with TestClient(app) as client:
        assert client.request(method, path).status_code == 404
    assert not is_public_remote_path(method, path)


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__, '-q']))
