"""청탁 앱(ask-app) — AI 에이전트가 회원 대화창의 계약으로 부탁하고 결과 파일을 받는다.

허브 쪽: 턴이 회원 폴더에 놓은 파일이 상태에 실리는가, 청탁 앱이 보낸 턴에 사실 한 줄이 붙는가,
안내 글·실행 파일이 공개 경로인가, 한 PC 의 나중 앱이 주인을 다시 거치지 않고 먼저 등록된 앱의 회원에 이어지는가.
앱 쪽: 실제 실행 파일을 진짜 HTTP 로 붙여 등록·잇기 → 부탁 → 파일 받기와 MCP 도구 호출을 끝까지 돌린다
(Go 가 없으면 건너뛴다).
"""
import boot_paths  # noqa: F401
import hashlib
import json
import shutil
import socket
import subprocess
import threading
import time
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI

import api_member_talk
import limb_keys
import member_home
import member_receipts
import member_talk
import member_web_enrollment as enrollment
from test_member_talk import Browser, _enroll, _status, hub  # noqa: F401 — hub 는 fixture

APP = Path(__file__).resolve().parents[1] / "ask-app"
PICTURE = b"\x89PNG\r\n\x1a\n" + b"picture-bytes" * 40


class Manager:
    """회원 턴의 자리 — 받은 말을 적고, '그려'가 들면 회원 폴더에 그림을 놓았다고 보고한다."""

    def __init__(self):
        self.calls, self.closed = [], []
        self.hold = threading.Event()
        self.hold.set()

    def turn(self, member, device, level, name, message, *, local_task_id='', on_event=None, images=None):
        self.calls.append({"message": message, "conversation": local_task_id, "images": len(images or [])})
        on_event({'type': 'tool_start', 'name': 'engines:image_gemini'})
        self.hold.wait(20)
        if '그려' not in message:
            return {'success': True, 'response': '답: ' + message.split('\n')[0]}
        target = member_home.files_root(member) / 'images' / 'cat.png'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(PICTURE)
        return {'success': True, 'response': '고양이를 그려 images/cat.png 에 두었습니다.',
                'files': [{'path': 'images/cat.png', 'on': 'hub_home', 'saved': True,
                           'sha256': hashlib.sha256(PICTURE).hexdigest(), 'request_key': 'k'}]}

    def close(self, member, device):
        self.closed.append((member, device))
        self.hold.set()
        return True


@pytest.fixture
def manager(monkeypatch):
    from member_session import MemberSessionManager
    value = Manager()
    monkeypatch.setattr(MemberSessionManager, 'instance', classmethod(lambda cls: value))
    monkeypatch.setattr(MemberSessionManager, '_instance', value)
    return value


def _member(hub, agent=None):
    """등록을 마친 기기 하나 → (post, 회원 열쇠). agent 를 주면 그 User-Agent 로 접속 인사까지 한다."""
    browser = Browser()
    asked = _enroll(hub, browser)
    enrollment.approve(asked['request_id'])
    key = _status(hub, browser, asked['request_id'])['key']

    def post(path, headers=None, **body):
        signed = browser.signed(path, {'key': key, **body})
        signed['headers'].update(headers or {})
        response = hub.post(path, **signed)
        return response.status_code, (response.json() if response.content else {})
    if agent:
        assert post('/m/talk/hello', headers={'user-agent': agent})[0] == 200
    return post, key


def _until(post, turn, state='completed'):
    for _ in range(300):
        value = post('/m/talk/state', turn_id=turn)[1]
        if value['state'] == state:
            return value
        time.sleep(.01)
    raise AssertionError(value)


def test_turn_files_reach_the_state_of_that_turn_only(hub, manager):
    post, _ = _member(hub)
    first = post('/m/talk/messages', conversation='c1', message='고양이 그려 줘', request_id='r1')[1]
    done = _until(post, first['turn_id'])
    assert done['files'] == [{'path': 'images/cat.png', 'sha256': hashlib.sha256(PICTURE).hexdigest()}]
    # 파일을 만들지 않은 다음 턴에는 앞 턴의 파일이 딸려 오지 않는다.
    second = post('/m/talk/messages', conversation='c1', message='날씨', request_id='r2')[1]
    assert _until(post, second['turn_id'])['files'] == []
    assert post('/m/talk/state', turn_id=first['turn_id'])[1]['files'][0]['path'] == 'images/cat.png'
    # 허브가 다시 떠서 RAM 의 턴이 사라져도 원장에서 읽힌다.
    member_talk.TURNS.clear()
    assert post('/m/talk/state', turn_id=first['turn_id'])[1]['files'][0]['path'] == 'images/cat.png'


def test_delivery_record_keeps_only_files_placed_in_the_member_folder():
    listed = member_receipts.delivered({'files': [
        {'path': 'a.txt', 'on': 'hub_home', 'saved': True, 'sha256': 'old'},
        {'path': 'a.txt', 'on': 'hub_home', 'saved': True, 'sha256': 'new'},
        {'path': 'b.txt', 'on': 'body', 'saved': True, 'sha256': 'x'}, 'broken']})
    assert json.loads(listed) == [{'path': 'a.txt', 'sha256': 'new'}]
    assert member_receipts.delivered({}) == ''


def test_old_receipt_ledger_gains_the_files_column(tmp_path, monkeypatch):
    monkeypatch.setenv('INDIEBIZ_BASE_PATH', str(tmp_path))
    with member_home.talk_database('m1') as db:
        db.execute("""CREATE TABLE talk_receipts(
            seq INTEGER PRIMARY KEY, device TEXT, chat TEXT, request TEXT, digest TEXT,
            turn TEXT UNIQUE, task TEXT, state TEXT, process TEXT, created REAL, payload TEXT,
            attachments INTEGER, image_read INTEGER DEFAULT 0, notice TEXT DEFAULT '',
            UNIQUE(device,chat,request))""")
        db.execute("INSERT INTO talk_receipts(device,chat,request,turn,state,process,payload,attachments) "
                   "VALUES('d','c','r','t','failed','old','',0)")
    assert member_receipts.status({'member_id': 'm1', 'device_id': 'd'}, 't', '')['files'] == []


def test_turns_sent_by_the_ask_app_carry_the_fact(hub, manager):
    post, key = _member(hub, agent='IndieBizAsk/0.1.0 (Macintosh; arm64)')
    rec = limb_keys.validate(key)
    assert rec['env'] == {'client': 'talk'} and rec['last_host'] == 'Mac · AI 에이전트 앱'
    assert member_home.serves(rec)   # 자리는 대화창 회원과 같다 — 허브의 회원 폴더
    turn = post('/m/talk/messages', headers={'user-agent': 'IndieBizAsk/0.1.0 (Macintosh; arm64)'},
                conversation='c1', message='날씨', request_id='r1')[1]
    _until(post, turn['turn_id'])
    assert manager.calls[0]['message'] == '날씨' + api_member_talk.ASK_APP_FACT
    # 같은 회원이라도 대화앱이 보낸 턴에는 붙지 않는다 — 누가 보냈는지는 요청마다 본다.
    turn = post('/m/talk/messages', headers={'user-agent': 'Mozilla/5.0 (Macintosh) Chrome/130'},
                conversation='c2', message='날씨', request_id='r1')[1]
    _until(post, turn['turn_id'])
    assert manager.calls[1]['message'] == '날씨'


# ── 한 PC 의 앱들은 한 회원 ──

def _link_request(hub, app, name='이 PC 의 Claude', agent='IndieBizAsk/0.1.0 (Macintosh; arm64)'):
    body = {'request_id': str(uuid.uuid4()), 'public_key': app.public, 'name': name, 'kind': 'link'}
    signed = app.signed('/m/talk/enroll', body)
    signed['headers']['user-agent'] = agent
    response = hub.post('/m/talk/enroll', **signed)
    assert response.status_code == 200, response.text
    return response.json()


def _post(hub, app, key):
    def post(path, headers=None, **body):
        signed = app.signed(path, {'key': key, **body})
        signed['headers'].update(headers or {})
        response = hub.post(path, **signed)
        return response.status_code, (response.json() if response.content else {})
    return post


def test_later_app_joins_the_member_of_the_app_enrolled_first(hub, manager):
    first = Browser()
    asked = _enroll(hub, first)
    enrollment.approve(asked['request_id'])
    key = _status(hub, first, asked['request_id'])['key']
    owner_app = _post(hub, first, key)

    later = Browser()
    wanted = _link_request(hub, later)
    assert len(wanted['code']) == 6 and wanted['state'] == 'pending'
    assert enrollment.pending() == []                      # 주인에게는 가지 않는다
    with pytest.raises(ValueError):
        enrollment.approve(wanted['request_id'])           # 주인의 허락으로 새 회원이 되지도 않는다
    assert _status(hub, later, wanted['request_id'])['state'] == 'pending'

    wrong = '0' * 6 if wanted['code'] != '0' * 6 else '1' * 6
    assert owner_app('/m/talk/link', code=wrong)[0] == 404
    seen = owner_app('/m/talk/link', code=wanted['code'])
    assert seen == (200, {'name': '이 PC 의 Claude', 'device': 'Mac · AI 에이전트 앱'})
    assert _status(hub, later, wanted['request_id'])['state'] == 'pending'      # 보기만으로는 이어지지 않는다
    assert owner_app('/m/talk/link', code=wanted['code'], confirm=True)[0] == 200

    done = _status(hub, later, wanted['request_id'])
    rec = limb_keys.validate(key)
    assert done['state'] == 'approved' and done['key'] == key and done['device_id'] == rec['device_id']
    members = [row for row in limb_keys.list_keys() if row.get('member_id')]
    assert len(members) == 1 and members[0]['web_apps'] == 2                    # 회원도, 목록의 줄도 하나

    # 이어진 앱은 제 열쇠로 서명해 같은 회원의 폴더에 닿는다.
    agent_app = _post(hub, later, key)
    turn = agent_app('/m/talk/messages', conversation='c9', message='고양이 그려 줘', request_id='r1')[1]
    _until(agent_app, turn['turn_id'])
    assert owner_app('/m/talk/files')[1]['files'][0]['path'] == 'images/cat.png'
    # 에이전트가 맡긴 일은 대화앱의 지난 대화에 보인다 — 실행자에게만 붙인 사실 문장은 걷고 짧은 표시로.
    told = agent_app('/m/talk/messages', headers={'user-agent': 'IndieBizAsk/0.1.0 (Macintosh; arm64)'},
                     conversation='c10', message='날씨', request_id='r1')[1]
    _until(agent_app, told['turn_id'])
    assert manager.calls[-1]['message'].endswith(api_member_talk.ASK_APP_FACT)
    past = {item['id']: item['title'] for item in owner_app('/m/talk/history')[1]['conversations']}
    assert past == {'c9': '고양이 그려 줘', 'c10': '[AI 에이전트의 부탁] 날씨'}
    assert owner_app('/m/talk/history/open', conversation='c10')[1]['turns'][0]['user'] == '[AI 에이전트의 부탁] 날씨'
    assert owner_app('/m/talk/state', turn_id=turn['turn_id'])[1]['state'] == 'completed'
    # 이 PC 의 등록을 풀면 두 앱이 함께 닫힌다.
    limb_keys.revoke(key)
    assert agent_app('/m/talk/hello')[0] == 401
    assert _status(hub, later, wanted['request_id'])['state'] == 'revoked'


def test_link_needs_a_registered_signer_and_guessing_is_capped(hub, manager):
    first = Browser()
    asked = _enroll(hub, first)
    enrollment.approve(asked['request_id'])
    key = _status(hub, first, asked['request_id'])['key']
    stranger = Browser()
    wanted = _link_request(hub, stranger)
    # 회원 열쇠를 알아도 등록된 앱의 서명이 아니면 스스로를 이을 수 없다.
    assert _post(hub, stranger, key)('/m/talk/link', code=wanted['code'], confirm=True)[0] == 401
    post = _post(hub, first, key)
    codes = [f'{n:06d}' for n in range(7) if f'{n:06d}' != wanted['code']]
    assert [post('/m/talk/link', code=code)[0] for code in codes[:5]] == [404] * 5
    assert post('/m/talk/link', code=wanted['code'], confirm=True)[0] == 429
    # 받아 줄 쪽을 주인으로 바꾸면 잇기 요청은 거둬진다.
    again = _enroll(hub, stranger, name='따로 등록')
    assert len(again['code']) == 4 and [row['name'] for row in enrollment.pending()] == ['따로 등록']
    assert enrollment.link_preview(wanted['code']) is None


def test_guide_and_download_are_public_and_name_this_address(hub, tmp_path):
    from api_launcher_web import is_public_remote_path
    assert is_public_remote_path('GET', '/m/ask') and is_public_remote_path('GET', '/m/ask/app/darwin-arm64')
    assert not is_public_remote_path('POST', '/m/ask')
    page = hub.get('/m/ask', headers={'host': 'hub.example.net', 'x-forwarded-proto': 'https'})
    assert page.status_code == 200 and 'https://hub.example.net/m/ask/app/$(uname -s' in page.text
    assert 'indiebiz-ask join https://hub.example.net' in page.text
    assert 'indiebiz-ask enroll https://hub.example.net' in page.text
    assert hub.get('/m/ask', headers={'host': 'bad host"; rm'}).status_code == 400
    assert hub.get('/m/ask/app/darwin-arm64').status_code == 404      # 이 시험 허브에는 빌드가 없다
    built = tmp_path / 'ask-app' / 'dist'
    built.mkdir(parents=True)
    (built / 'indiebiz-ask-mac-arm64').write_bytes(b'binary')
    assert hub.get('/m/ask/app/Darwin-arm64').content == b'binary'
    assert hub.get('/m/ask/app/..%2f..%2fsecret').status_code == 404


# ── 실제 실행 파일 ──

@pytest.fixture(scope='module')
def binary(tmp_path_factory):
    if not shutil.which('go'):
        pytest.skip('Go 가 없어 청탁 앱을 빌드하지 못한다')
    out = tmp_path_factory.mktemp('ask') / 'indiebiz-ask'
    built = subprocess.run(['go', 'build', '-o', str(out), '.'], cwd=APP, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr
    return str(out)


@pytest.fixture
def served(hub, manager, tmp_path):
    """같은 시험 허브를 진짜 포트에 올린다 — 실행 파일은 TestClient 가 아니라 HTTP 로 붙는다."""
    import uvicorn
    app = FastAPI()
    app.include_router(api_member_talk.router)
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level='error', lifespan='off'))
    thread = threading.Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(.02)
    base = f'http://127.0.0.1:{listener.getsockname()[1]}'
    env = {'INDIEBIZ_ASK_HOME': str(tmp_path / 'ask-home'), 'PATH': '/usr/bin:/bin', 'HOME': str(tmp_path)}
    yield base, env
    server.should_exit = True
    thread.join(5)


def _enrolled(binary, served):
    base, env = served
    asking = subprocess.Popen([binary, 'enroll', base + '/m/talk', '--name', '시험 PC 의 Claude', '--wait', '30'],
                              env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    for _ in range(300):
        waiting = enrollment.pending()
        if waiting:
            break
        time.sleep(.02)
    assert waiting and waiting[0]['name'] == '시험 PC 의 Claude' and 'AI 에이전트 앱' in waiting[0]['device']
    enrollment.approve(waiting[0]['id'])
    out, err = asking.communicate(timeout=30)
    assert asking.returncode == 0, err
    assert waiting[0]['code'] in out and '등록되었습니다' in out and 'claude mcp add' in out
    return base, env


def test_binary_enrolls_asks_and_receives_the_file(binary, served, manager, tmp_path):
    base, env = _enrolled(binary, served)
    identity = json.loads((tmp_path / 'ask-home' / 'identity.json').read_text())
    assert identity['key'] and identity['base'] == base
    assert (tmp_path / 'ask-home' / 'identity.json').stat().st_mode & 0o077 == 0

    note, photo = tmp_path / '메모.txt', tmp_path / 'photo.png'
    note.write_text('참고할 글')
    photo.write_bytes(PICTURE)
    out = tmp_path / 'received'
    asked = subprocess.run([binary, 'ask', '고양이 그려 줘', '--file', str(note), '--file', str(photo),
                            '--out', str(out), '--json', '--wait', '30'],
                           env=env, capture_output=True, text=True, timeout=60)
    assert asked.returncode == 0, asked.stderr
    result = json.loads(asked.stdout)
    assert result['state'] == 'completed' and '고양이' in result['response']
    saved = Path(result['files'][0]['local'])
    assert saved == (out / 'images' / 'cat.png').resolve() and saved.read_bytes() == PICTURE
    call = manager.calls[-1]
    assert call['images'] == 1 and '메모.txt' in call['message'] and call['message'].endswith(api_member_talk.ASK_APP_FACT)

    # 기다릴 시간 안에 끝나지 않으면 번호만 받고(종료 코드 2), result 로 이어 받는다.
    manager.hold.clear()
    slow = subprocess.run([binary, 'ask', '고양이 또 그려 줘', '--out', str(out), '--wait', '1'],
                          env=env, capture_output=True, text=True, timeout=60)
    assert slow.returncode == 2 and '아직 진행 중' in slow.stdout
    busy = subprocess.run([binary, 'ask', '다른 일'], env=env, capture_output=True, text=True, timeout=60)
    assert busy.returncode == 1 and '끝나지 않았습니다' in busy.stderr
    manager.hold.set()
    later = subprocess.run([binary, 'result', '--out', str(out), '--wait', '30'],
                           env=env, capture_output=True, text=True, timeout=60)
    assert later.returncode == 0 and str(saved) in later.stdout

    # 등록이 풀리면 중앙이 준 까닭을 그대로 전한다.
    limb_keys.revoke(identity['key'])
    gone = subprocess.run([binary, 'ask', '또'], env=env, capture_output=True, text=True, timeout=60)
    assert gone.returncode == 1 and gone.stderr.strip()


def test_binary_serves_the_ask_tool_over_mcp(binary, served, manager, tmp_path):
    _, env = _enrolled(binary, served)
    out = tmp_path / 'mcp-out'
    lines = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "ask", "_meta": {"progressToken": "p1"},
            "arguments": {"message": "고양이 그려 줘", "save_dir": str(out), "wait_seconds": 30}}},
    ]
    manager.hold.clear()                                  # 잠깐 도는 턴 — 진행 알림이 한 번은 나간다
    threading.Timer(1.5, manager.hold.set).start()
    ran = subprocess.run([binary, 'mcp'], env=env, capture_output=True, text=True, timeout=60,
                         input=''.join(json.dumps(line, ensure_ascii=False) + '\n' for line in lines))
    assert ran.returncode == 0, ran.stderr
    replies = [json.loads(line) for line in ran.stdout.splitlines()]
    by_id = {reply['id']: reply for reply in replies if 'id' in reply}
    assert by_id[1]['result']['serverInfo']['name'] == 'indiebiz-ask'
    assert [tool['name'] for tool in by_id[2]['result']['tools']] == ['ask', 'result', 'cancel']
    answer = by_id[3]['result']
    assert answer['isError'] is False and str((out / 'images' / 'cat.png').resolve()) in answer['content'][0]['text']
    assert any(reply.get('method') == 'notifications/progress' for reply in replies)
    assert (out / 'images' / 'cat.png').read_bytes() == PICTURE


def _link_code():
    with limb_keys._lock:
        rows = limb_keys._load().get('web_requests', {})
        return [row['code'] for row in rows.values() if row.get('kind') == 'link' and row['state'] == 'pending']


def _wait_for(read):
    for _ in range(300):
        value = read()
        if value:
            return value
        time.sleep(.02)
    raise AssertionError('기다리던 것이 오지 않았다')


def test_binary_joins_the_talk_app_of_this_pc_and_waits_its_turn(binary, served, manager, tmp_path, hub):
    base, env = served
    human = Browser()
    asked = _enroll(hub, human)
    enrollment.approve(asked['request_id'])
    key = _status(hub, human, asked['request_id'])['key']
    talk = _post(hub, human, key)

    joining = subprocess.Popen([binary, 'join', base, '--wait', '30'], env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    code = _wait_for(_link_code)[0]
    assert enrollment.pending() == []                      # 주인은 다시 불리지 않는다
    assert talk('/m/talk/link', code=code, confirm=True)[0] == 200
    out, err = joining.communicate(timeout=30)
    assert joining.returncode == 0, err
    assert code in out and '이어졌습니다' in out and 'claude mcp add' in out
    assert json.loads((tmp_path / 'ask-home' / 'identity.json').read_text())['key'] == key

    # 대화앱이 맡긴 일이 도는 동안의 부탁은 거절로 끝나지 않고, 그 일이 끝난 뒤 접수된다.
    manager.hold.clear()
    busy = talk('/m/talk/messages', conversation='h1', message='긴 일', request_id='r1')[1]
    threading.Timer(2, manager.hold.set).start()
    received = tmp_path / 'received'
    asked = subprocess.run([binary, 'ask', '고양이 그려 줘', '--out', str(received), '--json', '--wait', '30'],
                           env=env, capture_output=True, text=True, timeout=60)
    assert asked.returncode == 0, asked.stderr
    assert json.loads(asked.stdout)['state'] == 'completed' and (received / 'images' / 'cat.png').read_bytes() == PICTURE
    assert [call['message'].split('\n')[0] for call in manager.calls] == ['긴 일', '고양이 그려 줘']
    assert manager.calls[1]['message'].endswith(api_member_talk.ASK_APP_FACT) and manager.calls[0]['message'] == '긴 일'
    assert talk('/m/talk/state', turn_id=busy['turn_id'])[1]['state'] == 'completed'
    # 기다릴 시간이 다 되도록 그 일이 끝나지 않으면 까닭을 말하고 돌아온다.
    manager.hold.clear()
    talk('/m/talk/messages', conversation='h1', message='더 긴 일', request_id='r2')
    late = subprocess.run([binary, 'ask', '또 그려 줘', '--wait', '2'], env=env, capture_output=True, text=True, timeout=60)
    assert late.returncode == 1 and '대화앱에서 맡긴 일' in late.stderr


def test_talk_app_opened_later_is_joined_by_the_binary(binary, served, manager, tmp_path, hub):
    _, env = _enrolled(binary, served)
    key = json.loads((tmp_path / 'ask-home' / 'identity.json').read_text())['key']
    human = Browser()
    wanted = _link_request(hub, human, name='대화앱', agent='Mozilla/5.0 (Macintosh) Chrome/130')
    missed = subprocess.run([binary, 'link', '000000' if wanted['code'] != '000000' else '111111'],
                            env=env, capture_output=True, text=True, timeout=30)
    assert missed.returncode == 1 and '찾지 못했습니다' in missed.stderr
    linked = subprocess.run([binary, 'link', wanted['code']], env=env, capture_output=True, text=True, timeout=30)
    assert linked.returncode == 0, linked.stderr
    assert '대화앱' in linked.stdout and '이었습니다' in linked.stdout
    done = _status(hub, human, wanted['request_id'])
    assert done['state'] == 'approved' and done['key'] == key
    assert _post(hub, human, key)('/m/talk/hello')[0] == 200
