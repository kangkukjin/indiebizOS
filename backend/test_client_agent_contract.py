"""클라이언트 요청 계약: 재전송, 주체 격리, 실제 저장 영수증, 공개 앱 입력 경계."""
import boot_paths  # noqa: F401
import base64
import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import principal as P


@pytest.fixture(autouse=True)
def state():
    import client_agent
    token = P.set_transport(P.OWNER)
    client_agent.RECORDS.clear()
    yield
    client_agent.RECORDS.clear()
    P.reset_transport(token)


def envelope(**extra):
    return {'version': 1, 'request_id': 'request-1', 'conversation_id': 'conversation-1', **extra}


def test_duplicate_request_computes_once_and_receipt_is_requester_scoped():
    import client_agent as ca
    calls = []
    manager = SimpleNamespace(turn=lambda *a, **k: calls.append((a, k)) or {'success': True, 'response': '# Report'})
    with P.narrow(P.member('a', 4, 'device-a')):
        first = ca.run(envelope(), {'message': 'report', 'output': 'report.md'}, manager=manager)
        again = ca.run(envelope(), {'message': 'report', 'output': 'report.md'}, manager=manager)
        assert again == first
        assert len(calls) == 1
        assert ca.run(envelope(message='changed'), {}, manager=manager)['error'] == 'request_id_conflict'
        artifact = first['artifacts'][0]
        assert base64.b64decode(artifact['data']) == b'# Report'
        assert first['delivery'] == 'result_ready' and not first['saved']
        receipt = dict(request_id='request-1', artifact_id=artifact['id'], sha256=artifact['sha256'], size=artifact['size'], epoch=ca.EPOCH)
        assert not ca.receipt(**{**receipt, 'sha256': 'bad'})['success']
    with P.narrow(P.member('b', 4, 'device-b')):
        assert not ca.receipt(**receipt)['success']
    with P.narrow(P.member('a', 4, 'device-a')):
        assert ca.receipt(**receipt)['type'] == 'delivered'
        assert ca.receipt(**receipt)['type'] == 'delivered'
        assert ca.run(envelope(), {'message': 'report'}, manager=manager)['saved']
        assert not ca.run(envelope(request_id='next', epoch='old-server'), {}, manager=manager)['success']


def test_concurrent_duplicate_does_not_execute_again():
    import client_agent as ca
    def turn(*args, **kwargs):
        assert ca.run(envelope(), {}, manager=manager)['error'] == 'request_in_progress'
        return {'success': True, 'response': 'done'}
    manager = SimpleNamespace(turn=turn)
    with P.narrow(P.member('a', 4, 'd')):
        assert ca.run(envelope(), {'message': 'hello'}, manager=manager)['success']




def test_hub_only_request_does_not_require_limb_connection(tmp_path, monkeypatch):
    import member_bridge
    from member_session import MemberSessionManager
    monkeypatch.setattr(member_bridge, 'connected', lambda _: False)
    monkeypatch.setattr(member_bridge, 'request', lambda *a, **kw: pytest.fail('hub-only call contacted device'))
    # table core is intentionally unavailable; validate execution reached gate, rather than no-body precheck.
    result = MemberSessionManager(tmp_path).turn('a', 'd', 4, 'a', '허브 요청', local_task_id='t', code='#!ibl edition=2\n[self:write]{path:"a",content:"b"}')
    assert not result['success']
    assert result['app_result']['diagnostic']['code']=='TOOL'
    assert '기기가 연결되어 있지 않습니다' in result['app_result']['error']


def test_report_never_claims_success_without_readable_sources(tmp_path, monkeypatch):
    import member_runtime as mr
    import threading
    from client_workflows import prepare, ClientWorkflowError
    runner = SimpleNamespace(_member_tool=lambda *args: {'success': True, 'items': []})
    with P.narrow(P.member('a', 4, 'd')), mr.turn_scope(tmp_path, 'd', 't', threading.Event(), {}):
        with pytest.raises(ClientWorkflowError):
            prepare(runner, 'research_report', 'AI 동향')


def test_public_reader_rejects_private_dns_and_alternate_ports(monkeypatch):
    path = Path(__file__).parents[1] / 'data/packages/installed/tools/web/member_web.py'
    spec = importlib.util.spec_from_file_location('external_web_test', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    monkeypatch.setattr(module.socket, 'getaddrinfo', lambda *a, **k: [(2, 1, 6, '', ('127.0.0.1', 80))])
    for url in ['http://localhost/', 'https://example.com', 'file:///private', 'http://example.com:8765/', 'https://user:pass@example.com']:
        with pytest.raises(ValueError):
            module.public_address(url)
    monkeypatch.setattr(module.socket, 'getaddrinfo', lambda *a, **k: [(2, 1, 6, '', ('1.1.1.1', 443))])
    assert module.public_address('https://example.com')[2][4][0] == '1.1.1.1'
    assert not module.execute('search', {'source': 'gnews', 'curate': True})['success']
    assert not module.execute('publish_newspaper', {})['success']


def test_public_reader_counts_page_size_after_squeezing_blank_lines(monkeypatch):
    """템플릿이 빈 줄을 수 MB 쏟는 페이지(세종도시교통공사 4.2MB 중 4.0MB 공백, 2026-12-10)는 내용 크기로 센다.
    공백을 줄여도 큰 페이지는 여전히 10MB 에서 막는다."""
    path = Path(__file__).parents[1] / 'data/packages/installed/tools/web/member_web.py'
    spec = importlib.util.spec_from_file_location('external_web_squeeze', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'public_address', lambda url: (module.urlsplit(url), 80, (2, 1, 6, '', ('1.1.1.1', 80))))

    class Sock:
        def __init__(self, *a): pass
        def settimeout(self, *a): pass
        def connect(self, *a): pass
        def close(self): pass

    def serve(body):
        class Response:
            status = 200
            def __init__(self): self.left = body
            def getheader(self, name, default=None): return 'text/html; charset=utf-8' if name == 'Content-Type' else default
            def read1(self, n):
                chunk, self.left = self.left[:65536], self.left[65536:]
                return chunk
        class Connection:
            def __init__(self, *a, **k): self.sock = None
            def request(self, *a, **k): pass
            def getresponse(self): return Response()
            def close(self): pass
        monkeypatch.setattr(module.http.client, 'HTTPConnection', Connection)
        monkeypatch.setattr(module.socket, 'socket', Sock)

    page = b'<html><body>' + (b'<li>BRT B2</li>' + b'\n   \t\r\n' * 20000) * 30 + b'</body></html>'
    assert len(page) > 3 * 1024 * 1024
    serve(page)
    url, data, mime = module.fetch_public('http://example.test/a')
    assert data.count(b'BRT B2') == 30 and len(data) < 2000 and b'\n\n' not in data
    serve(b'<p>' + b'x' * (11 * 1024 * 1024) + b'</p>')
    with pytest.raises(ValueError, match='10MB'):
        module.fetch_public('http://example.test/b')


def test_clarification_releases_worker_and_resumes_only_same_conversation(tmp_path, monkeypatch):
    import member_bridge
    import member_runtime
    from member_runner import MemberRunner
    from member_session import MemberSession, MemberSessionManager
    seen = []
    class Runner:
        config = {}
        def cognitive_stream(self, message, history, **kwargs):
            seen.append((message, history))
            if message == 'question':
                MemberRunner._member_tool(self, 'ask_user_question', {'question': '어느 기간인가요?'})
                yield {'type': 'tool_result'}
                pytest.fail('질문 뒤에도 모델 실행을 계속함')
            yield {'type': 'final', 'content': 'answer'}
    monkeypatch.setattr(member_bridge, 'connected', lambda _: False)
    monkeypatch.setattr(MemberSession, '_ensure_runner', lambda self: setattr(self, 'runner', Runner()))
    mgr = MemberSessionManager(tmp_path)
    first = mgr.turn('a', 'd', 4, 'a', 'question', local_task_id='one')
    assert first['input_required'] == '어느 기간인가요?'
    assert mgr.active['a'] == 0
    assert mgr.turn('a', 'd', 4, 'a', 'this month', local_task_id='one')['success']
    assert seen[1][1][-1]['content'] == '어느 기간인가요?'
    assert mgr.turn('a', 'd', 4, 'a', 'different task', local_task_id='two')['success']
    assert seen[2][1] == []


def test_new_http_contract_resolves_action_and_rejects_attachment_corruption(monkeypatch):
    import api_member
    import member_apps
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from member_session import MemberSessionManager
    calls = []
    manager = SimpleNamespace(turn=lambda *a, **kw: calls.append((a, kw)) or {'success': True, 'response': 'done'}, close=lambda *a: None)
    monkeypatch.setattr(MemberSessionManager, 'instance', lambda: manager)
    monkeypatch.setattr(api_member, '_member_of', lambda key: (({'device_id': 'd', 'session': 'generation'}, 'a', 4), None) if key == 'qa-key' else (None, {'success': False}))
    monkeypatch.setattr(member_apps, 'resolve_request', lambda action, args: {'message': 'resolved by server', 'code': '[self:list]{path:"."}'})
    app = FastAPI(); app.include_router(api_member.router)
    with TestClient(app) as client:
        body = {'key': 'qa-key', 'request_id': 'http-1', 'task_id': 'conversation', 'message': '', 'action_id': 'files:list', 'args': {}}
        result = client.post('/m/requests', json=body)
        rows = [json.loads(row) for row in result.text.splitlines()]
        assert rows[0]['event']['type'] == 'accepted'
        assert rows[-1]['result']['success']
        assert calls[0][0][-1] == 'resolved by server'
        assert calls[0][1]['client_context']['request_id'] == 'http-1'
        assert client.post('/m/requests', json={**body, 'key': 'invalid'}).json()['success'] is False
        assert client.post('/m/requests', json={**body, 'body_session': 'old'}).json()['error'] == 'stale_browser_session'
        assert client.post('/m/requests', json={**body, 'attachments': [{'id': 'a', 'text': 'tampered', 'sha256': 'bad'}]}).json()['error'] == 'attachment_integrity'


def test_old_browser_poll_cannot_consume_new_generation_job():
    import phone_jobs
    device = 'qa-client-generation-test'
    new = phone_jobs.enqueue(device, json.dumps({'member': True, 'body_session': 'new', 'op': 'write'}))
    assert phone_jobs.pull_blocking(device, 0, 'old') == []
    jobs = phone_jobs.pull_blocking(device, 0, 'new')
    assert [j['id'] for j in jobs] == [new]
    # owner/legacy clients retain the old queue contract
    old = phone_jobs.enqueue(device, 'owner native command')
    assert phone_jobs.pull_blocking(device, 0, 'new') == []
    assert [j['id'] for j in phone_jobs.pull_blocking(device, 0)] == [old]


def test_member_result_read_uses_current_turn_store_and_describe_filters_owner(tmp_path):
    import member_runtime as mr
    import threading
    from member_runner import MemberRunner
    from model_result_view import evidence_store
    from thread_context import actor_context
    runner = MemberRunner.__new__(MemberRunner)
    runner.project_path = tmp_path
    runner.config = {'allowed_nodes': ['self', 'sense']}
    with P.narrow(P.member('a', 4, 'd')), mr.turn_scope(tmp_path/'a', 'd', 'turn-a', threading.Event(), {}), actor_context(agent_id='member:a', task_id='turn-a'):
        ref = evidence_store().evidence({'items': [{'text': 'PRIVATE RESULT A'}]})
        result = json.loads(runner._member_tool('execute_ibl', {'code': '', 'read_result': {'id': ref['id']}}))
        assert 'PRIVATE RESULT A' in result['text']
        denied = json.loads(runner._member_tool('execute_ibl', {'code': '', 'describe': ['self:config']}))
        assert denied['success'] is False
    with P.narrow(P.member('b', 4, 'other')), mr.turn_scope(tmp_path/'b', 'other', 'turn-b', threading.Event(), {}), actor_context(agent_id='member:b', task_id='turn-b'):
        result = json.loads(runner._member_tool('execute_ibl', {'code': '', 'read_result': {'id': ref['id']}}))
        assert result['success'] is False


def test_member_tool_schema_advertises_only_forwarded_arguments():
    from member_runner import MemberRunner
    runner = MemberRunner.__new__(MemberRunner)
    runner.config = {'allowed_nodes': ['self', 'sense']}
    with P.narrow(P.member('a', 4, 'd')):
        tool = runner._build_ibl_tools()[0]
    properties = tool['input_schema']['properties']
    assert set(properties) == {'code', 'edition', 'inputs', 'check', 'resume', 'reuse', 'describe', 'read_result'}
    assert 'files_from' not in json.dumps(tool)
    assert 'gnews' not in properties['code']['description']


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__, '-q']))
