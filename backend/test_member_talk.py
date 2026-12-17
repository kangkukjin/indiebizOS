"""회원 대화창: 비밀번호 없는 기기 등록(기기 서명 + 주인의 허락)과 턴 접수·상태."""
import boot_paths  # noqa: F401
import base64
import hashlib
import json
import threading
import time
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

import limb_keys
import member_talk
import member_web_enrollment as enrollment
import api_member_pcs
import api_member_talk


class Browser:
    """브라우저가 하는 일 — 기기 안의 P-256 열쇠로 요청마다 서명한다."""

    def __init__(self):
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.public = base64.b64encode(self.private.public_key().public_bytes(
            Encoding.X962, PublicFormat.UncompressedPoint)).decode()

    def signed(self, path, body, nonce=None, stamp=None):
        raw = json.dumps(body).encode()
        stamp, nonce = stamp or str(int(time.time())), nonce or uuid.uuid4().hex
        message = '\n'.join(('POST', path, hashlib.sha256(raw).hexdigest(), stamp, nonce)).encode()
        r, s = decode_dss_signature(self.private.sign(message, ec.ECDSA(hashes.SHA256())))
        signature = base64.b64encode(r.to_bytes(32, 'big') + s.to_bytes(32, 'big')).decode()
        return dict(content=raw, headers={'content-type': 'application/json', 'x-member-time': stamp,
                                          'x-member-nonce': nonce, 'x-member-signature': signature})


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setenv('INDIEBIZ_BASE_PATH', str(tmp_path))
    monkeypatch.delenv('INDIEBIZ_USERDATA', raising=False)
    monkeypatch.setattr(limb_keys, '_cache', None)
    monkeypatch.setattr(api_member_talk, '_member', lambda key: _ident(key))
    member_talk.TURNS.clear()
    app = FastAPI()
    app.include_router(api_member_talk.router)
    with TestClient(app) as client:
        yield client
    for row in member_talk.TURNS.values():
        row['state'] = 'cancelled'
    member_talk.TURNS.clear()
    monkeypatch.setattr(limb_keys, '_cache', None)


def _ident(key):
    from fastapi import HTTPException
    rec = limb_keys.validate(key)
    if not rec:
        raise HTTPException(401, '등록이 해제되었거나 만료되었습니다.')
    return rec, rec['member_id'], None


def _enroll(client, browser, name='김회원'):
    body = {'request_id': str(uuid.uuid4()), 'public_key': browser.public, 'name': name}
    response = client.post('/m/talk/enroll', **browser.signed('/m/talk/enroll', body))
    assert response.status_code == 200, response.text
    return response.json()


def _status(client, browser, request_id):
    body = {'request_id': request_id, 'public_key': browser.public}
    return client.post('/m/talk/enroll/status', **browser.signed('/m/talk/enroll/status', body)).json()


def test_device_enrolls_without_password_and_only_after_owner_approves(hub):
    browser = Browser()
    asked = _enroll(hub, browser)
    assert asked['state'] == 'pending' and len(asked['code']) == 4
    # 같은 기기의 재요청은 같은 요청·같은 확인 번호로 돌아간다.
    assert _enroll(hub, browser)['request_id'] == asked['request_id']
    assert _status(hub, browser, asked['request_id']) == {'state': 'pending', 'code': asked['code']}
    assert [row['code'] for row in enrollment.pending()] == [asked['code']]
    assert enrollment.pending()[0]['name'] == '김회원'

    approved = enrollment.approve(asked['request_id'])
    assert approved['device_id'].startswith('memberpc-') and enrollment.pending() == []
    granted = _status(hub, browser, asked['request_id'])
    assert granted['state'] == 'approved' and limb_keys.validate(granted['key'])['web']['public_key'] == browser.public
    with pytest.raises(ValueError):
        enrollment.approve(asked['request_id'])     # 한 번 허락한 요청은 다시 쓰이지 않는다

    # 열쇠만 베껴서는 통하지 않는다 — 등록한 기기의 서명이 있어야 한다.
    body = {'key': granted['key']}
    assert hub.post('/m/talk/hello', json=body).status_code == 401
    stranger = Browser()
    assert hub.post('/m/talk/hello', **stranger.signed('/m/talk/hello', body)).status_code == 401
    request = browser.signed('/m/talk/hello', body)
    assert hub.post('/m/talk/hello', **request).json()['alias'] == '김회원'
    assert hub.post('/m/talk/hello', **request).status_code == 401      # 같은 일회값의 재생
    old = browser.signed('/m/talk/hello', body, stamp=str(int(time.time()) - 600))
    assert hub.post('/m/talk/hello', **old).status_code == 401


def test_request_must_be_signed_by_the_key_it_names(hub):
    browser, other = Browser(), Browser()
    body = {'request_id': str(uuid.uuid4()), 'public_key': browser.public, 'name': '남의 열쇠'}
    assert hub.post('/m/talk/enroll', **other.signed('/m/talk/enroll', body)).status_code == 401
    assert hub.post('/m/talk/enroll', json=body).status_code == 401
    assert enrollment.pending() == []
    # 다른 기기는 남의 요청 결과(회원 열쇠)를 받아 가지 못한다.
    asked = _enroll(hub, browser)
    enrollment.approve(asked['request_id'])
    stolen = {'request_id': asked['request_id'], 'public_key': other.public}
    assert hub.post('/m/talk/enroll/status', **other.signed('/m/talk/enroll/status', stolen)).json() == {'state': 'unknown'}


def test_reject_revoke_and_pending_cap(hub, monkeypatch):
    browser = Browser()
    asked = _enroll(hub, browser)
    assert enrollment.reject(asked['request_id']) and not enrollment.reject(asked['request_id'])
    assert _status(hub, browser, asked['request_id'])['state'] == 'rejected'
    assert _enroll(hub, browser)['state'] == 'rejected'      # 거절 기록이 남은 동안은 새 요청이 쌓이지 않는다

    second = Browser()
    asked = _enroll(hub, second)
    device = enrollment.approve(asked['request_id'], '거실 태블릿')['device_id']
    assert limb_keys.get_by_device(device)['alias'] == '거실 태블릿'
    limb_keys.update_member_pc(device, revoke_key=True)
    assert _status(hub, second, asked['request_id'])['state'] == 'revoked'
    again = _enroll(hub, second)                              # 해제된 기기는 새로 허락을 받는다
    assert again['state'] == 'pending' and again['request_id'] != asked['request_id']

    monkeypatch.setattr(enrollment, 'MAX_PENDING', 2)
    _enroll(hub, Browser())
    body = {'request_id': str(uuid.uuid4()), 'public_key': Browser().public, 'name': '넘침'}
    full = Browser()
    body['public_key'] = full.public
    assert hub.post('/m/talk/enroll', **full.signed('/m/talk/enroll', body)).status_code == 400


def test_owner_routes_list_and_decide_requests(hub, monkeypatch):
    browser = Browser()
    asked = _enroll(hub, browser)
    assert api_member_pcs.approve_request(asked['request_id'], api_member_pcs.Approval())['success']
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        api_member_pcs.reject_request(asked['request_id'])
    row = next(r for r in limb_keys.list_keys() if r['member_id'])
    assert row['web'] is True and row['member_pc']['user_label'] == '김회원'


@pytest.fixture
def turns(hub, monkeypatch):
    browser = Browser()
    asked = _enroll(hub, browser)
    enrollment.approve(asked['request_id'])
    key = _status(hub, browser, asked['request_id'])['key']
    release, calls = threading.Event(), []

    class Manager:
        closed = []
        answers = {}

        def turn(self, member, device, level, name, message, *, local_task_id='', on_event=None):
            calls.append((message, local_task_id))
            on_event({'type': 'tool_start', 'name': 'sense:search'})
            release.wait(5)
            if message == '실패':
                return {'success': False, 'error': '찾지 못했습니다'}
            return {'success': True, 'response': self.answers.get(message, '답: ' + message)}

        def close(self, member, device):
            self.closed.append((member, device))
            release.set()
            return True

    from member_session import MemberSessionManager
    manager = Manager()
    monkeypatch.setattr(MemberSessionManager, 'instance', classmethod(lambda cls: manager))
    monkeypatch.setattr(MemberSessionManager, '_instance', manager)

    def post(path, **body):
        response = hub.post(path, **browser.signed(path, {'key': key, **body}))
        return response.status_code, response.json()
    yield post, release, calls, manager
    release.set()


def _until(post, turn, state):
    for _ in range(200):
        code, value = post('/m/talk/state', turn_id=turn)
        if value['state'] == state:
            return value
        time.sleep(.01)
    raise AssertionError(value)


def test_member_choice_is_bound_to_latest_turn_and_conversation(turns, monkeypatch):
    post, release, calls, manager = turns
    questions = [{'question': '방식은?', 'options': [{'label': '요약'}]}]
    original = manager.turn
    monkeypatch.setattr(manager, 'turn', lambda *args, **kw: dict(
        success=True, response='방식은?', input_required='방식은?', questions=questions))
    _, first = post('/m/talk/messages', conversation='talk-1', message='조사', request_id='first')
    tid = first['turn_id']
    assert _until(post, tid, 'waiting_input')['questions'] == questions
    member_talk.TURNS.clear()
    assert post('/m/talk/state', conversation='talk-1')[1]['questions'] == questions
    monkeypatch.setattr(manager, 'turn', original)
    release.set()
    params = dict(message='요약', request_id='answer-' + tid, after_turn_id=tid)
    assert post('/m/talk/messages', conversation='talk-2', **params)[0] == 409
    _, second = post('/m/talk/messages', conversation='talk-1', **params)
    _until(post, second['turn_id'], 'completed')
    assert post('/m/talk/messages', conversation='talk-1', **params)[1]['turn_id'] == second['turn_id']
    assert 'questions' not in post('/m/talk/state', turn_id=tid)[1]
    params['request_id'] = 'stale'
    assert post('/m/talk/messages', conversation='talk-1', **params)[0] == 409
    assert len(calls) == 1


def test_turn_is_accepted_then_read_by_state(turns):
    post, release, calls, _ = turns
    code, first = post('/m/talk/messages', conversation='talk-1', message='날씨', request_id='r1')
    assert code == 200 and first['state'] == 'running'
    assert post('/m/talk/messages', conversation='talk-1', message='날씨', request_id='r1')[1]['turn_id'] == first['turn_id']
    assert _until(post, first['turn_id'], 'running')['turn_id'] == first['turn_id']
    assert post('/m/talk/state', conversation='talk-1')[1]['turn_id'] == first['turn_id']
    assert post('/m/talk/state', conversation='talk-2')[1]['state'] == 'idle'
    code, busy = post('/m/talk/messages', conversation='talk-1', message='또', request_id='r2')
    assert code == 409 and '진행 중' in busy['detail']
    release.set()
    done = _until(post, first['turn_id'], 'completed')
    assert done['response'] == '답: 날씨' and done['detail'] == '답: 날씨'
    assert calls == [('날씨', 'talk-1')]
    assert post('/m/talk/state', turn_id='0' * 32)[1]['state'] == 'idle'

    code, failed = post('/m/talk/messages', conversation='talk-1', message='실패', request_id='r3')
    assert _until(post, failed['turn_id'], 'failed')['response'] == '찾지 못했습니다'


def test_long_answer_is_whole_on_screen_and_trimmed_for_voice(turns):
    post, release, _, _ = turns
    release.set()
    long = '가' * 2000
    turn = post('/m/talk/messages', conversation='talk-1', message=long, request_id='r1')[1]['turn_id']
    done = _until(post, turn, 'completed')
    assert done['response'] == '답: ' + long and len(done['detail']) < 850 and '중간 생략' in done['detail']


def test_cancel_stops_only_the_running_turn_of_this_device(turns):
    post, release, _, manager = turns
    turn = post('/m/talk/messages', conversation='talk-1', message='오래', request_id='r1')[1]['turn_id']
    assert post('/m/talk/cancel', turn_id='0' * 32)[1] == {'cancelled': False}
    assert post('/m/talk/cancel', turn_id=turn)[1] == {'cancelled': True}
    assert len(manager.closed) == 1
    assert _until(post, turn, 'cancelled')['state'] == 'cancelled'      # 늦게 온 성공이 취소를 되돌리지 않는다
    assert post('/m/talk/cancel', turn_id=turn)[1] == {'cancelled': False}
    other = {'device_id': 'someone-else'}
    assert member_talk.state(other, turn)['state'] == 'idle' and member_talk.cancel(other, turn) == {'cancelled': False}


def test_public_paths_and_page():
    from api_launcher_web import is_public_remote_path
    # 대화창 라우터의 POST 는 전부 회원 서명(MemberRoute)이 스스로 막는다 — 바깥 관문 목록에서 빠지면
    # 휴대폰에서 "인증이 필요합니다"로 막힌다(2026-12-10 내 파일·지난 대화·첨부가 그랬다). 라우터에서 세어 대조한다.
    import api_member_talk
    posts = [r.path for r in api_member_talk.router.routes if 'POST' in getattr(r, 'methods', ())]
    assert len(posts) >= 14
    for path in posts:
        assert is_public_remote_path('POST', path), path
    assert is_public_remote_path('GET', '/m/talk') and not is_public_remote_path('POST', '/member-pcs/requests/x/approve')
    from surface_assets import source_build
    from member_talk_page import talk_html
    with source_build():
        html = talk_html()
    assert 'function createChatVoice' in html and 'export {createChatVoice}' not in html
    assert '@@' not in html and "'/m/talk/enroll'" in html and 'id="voice"' in html


def test_installable_as_an_app():
    """홈 화면 설치 세트 — 등록 전에 읽히고, 서비스워커가 화면 주소(/m/talk)까지 맡으며, 아무것도 캐시하지 않는다."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import api_member_talk
    from api_launcher_web import is_public_remote_path
    app = FastAPI()
    app.include_router(api_member_talk.router)
    client = TestClient(app)
    manifest = client.get('/m/talk/manifest.webmanifest')
    assert manifest.status_code == 200 and manifest.headers['content-type'].startswith('application/manifest+json')
    body = manifest.json()
    assert body['start_url'] == body['scope'] == body['id'] == '/m/talk' and body['display'] == 'standalone'
    paths = ['/m/talk/manifest.webmanifest', '/m/talk/sw.js', '/m/talk/apple-touch-icon.png'] + [i['src'] for i in body['icons']]
    assert any(i.get('purpose') == 'maskable' for i in body['icons'])
    for path in paths:
        assert is_public_remote_path('GET', path), path
        assert client.get(path).status_code == 200, path
    for path in paths[2:]:
        assert client.get(path).content.startswith(b'\x89PNG')
    worker = client.get('/m/talk/sw.js')
    assert worker.headers['service-worker-allowed'] == '/m/talk' and 'caches' not in worker.text
    assert not is_public_remote_path('GET', '/m/talk/other.png') and client.get('/m/talk/other.png').status_code == 404
    from surface_assets import source_build
    from member_talk_page import talk_html
    with source_build():
        html = talk_html()
    assert 'rel="manifest" href="/m/talk/manifest.webmanifest"' in html and 'rel="apple-touch-icon"' in html
    assert "register('/m/talk/sw.js', {scope:'/m/talk'})" in html and 'beforeinstallprompt' in html


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))


def test_spoken_words_leave_a_trace_in_the_hub_log(turns, capsys):
    """음성모델이 에이전트에게 맡기지 않고 직접 답한 말도 허브 로그에서 찾는다(2026-12-10 — 제삿날 질문이
    턴이 되지 않았는데 서버에는 흔적이 없었다)."""
    post, release, calls, _ = turns
    release.set()
    assert post('/m/talk/voice-said', role='user', text='아버지 제삿날이 언제지?') == (200, {'ok': True})
    assert post('/m/talk/voice-said', role='assistant', text='제가 알 수 없어요.')[0] == 200
    out = capsys.readouterr().out
    assert "[회원대화]" in out and "음성 말 회원 — '아버지 제삿날이 언제지?'" in out and "음성 말 음성모델 — '제가 알 수 없어요.'" in out
    assert post('/m/talk/voice-said', role='system', text='x')[0] == 422 and post('/m/talk/voice-said', role='user', text='')[0] == 422
    # 대화 시작을 누른 때부터 연결까지 어디서 기다렸는지도 남는다(2026-12-12 — "5초는 걸린다"를 기록에서 가를 수 없었다).
    assert post('/m/talk/voice-ready', took={'config': 150, 'mic': 600, 'offer': 700, 'answer': 2900, 'on': 4100}) == (200, {'ok': True})
    assert "음성 준비 4.1초 (누른 뒤 설정 0.1 · 마이크 0.6 · 연결 제안 0.7 · 허브 응답 2.9 · 연결 4.1)" in capsys.readouterr().out
    assert calls == []                                              # 흔적만 남긴다 — 아무것도 실행하지 않는다


def test_voice_question_and_followup_reach_the_same_member_conversation(turns, monkeypatch):
    import consciousness_agent
    post, release, calls, manager = turns
    release.set()
    outcomes = iter([{"kind": "clarify", "message": "날짜를 알려드릴까요?"}, {"kind": "new"}])
    monkeypatch.setattr(consciousness_agent, "oneshot_ai_call",
                        lambda *a, **k: json.dumps(next(outcomes)))
    words = ["기록해 둔 기념일이 며칠이지?", "응, 그 기념일"]
    answers = ["독서 모임 기념일을 말씀하세요?", "독서 모임 기념일은 5월 10일이에요."]
    manager.answers.update(zip(words, answers))
    for i, utterance in enumerate(words):
        code, decision = post("/m/talk/voice-intent", utterance=utterance)
        assert code == 200 and decision == {"kind": "new", "message": utterance}
        code, turn = post("/m/talk/messages", conversation="talk-1", message=decision["message"],
                          request_id=f"voice-{i}")
        assert code == 200
        assert _until(post, turn["turn_id"], "completed")["detail"] == answers[i]
    assert calls == [(word, "talk-1") for word in words]


def test_browser_location_is_fresh_scoped_and_optional(hub, monkeypatch, tmp_path):
    import member_bridge
    import member_profile
    import member_runtime
    import principal
    from api_launcher_web import is_public_remote_path
    from member_session import MemberSessionManager

    assert is_public_remote_path("POST", "/m/talk/location-result")
    from pathlib import Path
    repo = Path(__file__).resolve().parents[1]
    results = []

    def turn(self, member, device, level, name, message, *, local_task_id, on_event):
        with principal.narrow(principal.member(member, 4, device), "test"), member_runtime.turn_scope(
                tmp_path, device, local_task_id, threading.Event(), {}) as state:
            state["on_event"] = on_event
            entry = member_profile.entry("sense", "here", repo)
            assert member_profile._body_supported(entry)
            results.append(member_bridge.execute(entry, {}))
        return {"success": True, "response": "검색 결과"}

    monkeypatch.setattr(MemberSessionManager, "instance", classmethod(lambda cls: cls.__new__(cls)))
    monkeypatch.setattr(MemberSessionManager, "turn", turn)

    def client():
        browser = Browser()
        registration = _enroll(hub, browser)["request_id"]
        enrollment.approve(registration)
        key = _status(hub, browser, registration)["key"]

        def post(route, **fields):
            path = "/m/talk/" + route
            return hub.post(path, **browser.signed(path, {"key": key, **fields}))
        assert post("hello").status_code == 200
        return post

    first, other = client(), client()
    samples = [{"position": {"lat": 37, "lng": 127, "accuracy_m": 20}},
               {"position": {"lat": 35, "lng": 129, "accuracy_m": 8}}, {"error": "denied"}]
    for i, sample in enumerate(samples):
        turn_id = first("messages", conversation="c", message="근처 맛집 찾아줘", request_id=str(i)).json()["turn_id"]
        for _ in range(200):
            job = first("state", turn_id=turn_id).json().get("location_request")
            if job:
                break
            time.sleep(.01)
        assert job and "location_request" not in other("state", turn_id=turn_id).json()
        report = {"turn_id": turn_id, "id": job, **sample}
        assert not other("location-result", **report).json()["accepted"]
        assert first("location-result", turn_id=turn_id, id=job,
                     position={"lat": 91, "lng": 0, "accuracy_m": 1}).status_code == 422
        assert first("location-result", **report).json()["accepted"]
        assert not first("location-result", **report).json()["accepted"]
        for _ in range(200):
            if first("state", turn_id=turn_id).json()["state"] == "completed":
                break
            time.sleep(.01)
        assert "location" not in member_talk.TURNS[turn_id]
    assert results[:2] == [{"success": True, "source": "browser", **sample["position"]} for sample in samples[:2]]
    assert results[2]["success"] is False and "권한" in results[2]["error"]
