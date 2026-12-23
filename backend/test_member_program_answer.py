"""A signed member chat answers after the first temporary runner has been removed."""
from pathlib import Path
import time

import boot_paths  # noqa: F401
from test_member_talk import Browser, hub, _enroll, _status, _ident, enrollment  # noqa: F401


def test_signed_answer(hub, tmp_path, monkeypatch):
    import api_member_talk
    import api_member
    import member_profile
    import ibl_registry
    from member_session import MemberSessionManager, MemberSession
    from member_runner import MemberRunner
    from test_ibl_questions import SOURCE

    root = Path(__file__).resolve().parents[1]
    monkeypatch.setattr(member_profile, '_root', lambda: root)
    monkeypatch.setattr(ibl_registry, '_nodes_path', root / 'data/ibl_nodes.yaml')
    monkeypatch.setattr(ibl_registry, '_installed', None)
    browser = Browser()
    rid = _enroll(hub, browser)['request_id']
    enrollment.approve(rid)
    key = _status(hub, browser, rid)['key']

    def member(key):
        identity = _ident(key)
        assert api_member._principal_for(*identity)
        return identity

    def post(suffix, **body):
        path = '/m/talk/' + suffix
        return hub.post(path, **browser.signed(path, {'key': key, 'conversation': 'session01', **body}))

    def wait(request_id, **body):
        result = post('messages', request_id=request_id, message='테스트', **body)
        assert result.status_code == 200, result.text
        for _ in range(300):
            state = post('state', turn_id=result.json()['turn_id']).json()
            if state.get('state') != 'running':
                return state
            time.sleep(.04)
        raise AssertionError(state)

    class Runner(MemberRunner):
        def cognitive_stream(self, *args, **kw):
            self._member_tool('execute_ibl', {'edition': 2, 'code': SOURCE})
            yield {'type': 'final', 'content': '모델 종료'}

        def select_local_memory(self, *args):
            return []

    def init(session):
        runner = Runner.__new__(Runner)
        runner.config = {}
        runner.project_path = session.dir
        session.runner = runner

    monkeypatch.setattr(api_member_talk, '_member', member)
    monkeypatch.setattr(MemberSession, '_ensure_runner', init)
    monkeypatch.setattr(MemberSessionManager, '_instance', MemberSessionManager(tmp_path))
    assert hub.post('/m/talk/hello', **browser.signed('/m/talk/hello', {'key': key})).is_success
    import tool_loader
    monkeypatch.setattr(tool_loader, 'build_tool_package_map', lambda: {})
    real = ibl_registry.load_nodes_installed
    def catalog():
        data = real()
        return {'nodes': {'self': {'actions': {name: data['nodes']['self']['actions'][name]
                                               for name in ('ask_user', 'task')}}}}
    monkeypatch.setattr(ibl_registry, 'load_nodes_installed', catalog)
    state = wait('request01')
    assert state['state'] == 'waiting_input', state
    question = state['program_question']
    body = {'run_id': question['run_id'], 'task_ref': question['task_ref'], 'values': {'선택': 'a'}}
    bad = post('messages', request_id='request02', message='답변', program_answer={**body, 'values': {}})
    assert bad.status_code == 422, bad.text
    monkeypatch.setattr(MemberSessionManager, '_instance', MemberSessionManager(tmp_path))
    final = wait('request03', program_answer=body)
    assert final['state'] == 'completed' and final['response'] == 'a', final
