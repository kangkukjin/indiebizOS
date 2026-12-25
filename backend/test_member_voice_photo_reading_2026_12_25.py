"""회원 음성·사진·페이지 읽기 수리(2026-12-25, 회원 에피소드 133~136).

옆 사람에게 한 말이 다시 쓰여 작업 지시로 접수됐고, 중단 지시가 대기열에서 기다렸고, 다음 턴은 앞 턴의 사진을
보지 못했고, 로그인 화면이 읽은 본문으로 돌아왔고, 회원 저장소에서 지난 실행 이력 조회가 늘 실패했다."""
import asyncio
import base64
import hashlib
import io
import json
import sys
import threading
import time
from pathlib import Path

import boot_paths  # noqa: F401
import pytest

from test_member_talk import hub, turns, _until  # noqa: F401

WEB = Path(__file__).resolve().parents[1] / 'data/packages/installed/tools/web'
CONTEXT = '사용자 이 앨범들 값을 찾아줘\nAI 찾고 있어요.'


@pytest.fixture
def decide(monkeypatch):
    import consciousness_agent
    import launcher_chat_voice

    def run(answer, heard, turn='turn', context=CONTEXT, **extra):
        seen = {}

        def model(payload, system_prompt, **kwargs):
            seen.update(json.loads(payload), prompt=system_prompt)
            return json.dumps(answer, ensure_ascii=False)
        monkeypatch.setattr(consciousness_agent, 'oneshot_ai_call', model)
        run.seen = seen
        return asyncio.run(launcher_chat_voice.classify(heard, context, turn, **extra))
    return run


REWRITTEN = '현재 작업은 중단하고 다른 일을 진행해'


def test_the_words_sent_to_the_agent_are_the_users_own(decide):
    from voice_message import user_evidence
    heard = '아니야, 너한테 한 말 아니야'
    for kind, turn in (('steer', 'turn'), ('steer', ''), ('new', 'turn'), ('followup', 'turn'), ('clarify', '')):
        got = decide({'kind': kind, 'message': REWRITTEN}, heard, turn)
        assert REWRITTEN not in got['message'] and user_evidence(got['message'])[0] == heard, (kind, turn)
    got = decide({'kind': 'replace', 'message': REWRITTEN}, heard, active_request='앨범 값을 찾아줘')
    assert got['kind'] == 'replace' and REWRITTEN not in got['message'] and heard in got['message']


def test_long_context_never_pushes_a_steer_over_its_limit(decide):
    got = decide({'kind': 'steer'}, '3번은 빼 줘', context='사용자 ' + '가' * 2300)
    assert got == {'kind': 'steer', 'message': '3번은 빼 줘'}


def test_words_not_meant_for_the_agent_are_neither_taken_nor_stopping(decide):
    assert decide({'kind': 'ignore'}, '음', '')['kind'] == 'ignore'
    assert decide({'kind': 'ignore'}, '너한테 한 말 아니야') == {'kind': 'ignore', 'message': '너한테 한 말 아니야'}


def test_stop_with_and_without_the_next_job(decide):
    from voice_message import user_evidence
    assert decide({'kind': 'cancel'}, '그만해') == {'kind': 'cancel', 'message': '그만해'}
    heard = '그만하고 서울 날씨 알려줘'
    got = decide({'kind': 'cancel', 'next': True}, heard)
    assert got['kind'] == 'cancel' and got['next'] is True and user_evidence(got['message'])[0] == heard
    # 음성으로 맡긴 요청은 한 번에 교체하고, 도는 일이 없으면 그냥 새 요청이다.
    assert decide({'kind': 'cancel', 'next': True}, heard, active_request='앨범 값')['kind'] == 'replace'
    assert decide({'kind': 'cancel', 'next': True}, heard, '')['kind'] == 'new'


def test_a_stop_followed_by_a_new_job_starts_without_waiting_for_the_old_answer(turns):
    post, release, calls, manager = turns
    first = post('/m/talk/messages', conversation='talk-a', message='조사', request_id='typed-1')[1]['turn_id']
    assert post('/m/talk/cancel', conversation='talk-a', turn_id=first)[1]['cancelled'] and manager.closed
    code, second = post('/m/talk/messages', conversation='talk-a', message='서울 날씨 알려줘', request_id='voice-2')
    assert code == 200 and second['state'] == 'running'
    assert _until(post, second['turn_id'], 'completed')['response'] == '답: 서울 날씨 알려줘'


# ── 앞 턴의 사진 ──

def _photo(size=(40, 30), kind='JPEG', noise=False):
    from PIL import Image
    image = Image.effect_noise(size, 90).convert('RGB') if noise else Image.new('RGB', size, 'red')
    out = io.BytesIO()
    image.save(out, kind, **({'quality': 100} if kind == 'JPEG' else {}))
    return out.getvalue()


@pytest.fixture
def folder(tmp_path, monkeypatch):
    import member_bridge
    import member_home
    import member_runtime
    import principal
    monkeypatch.setattr(member_bridge, 'home_served', lambda device: device == 'web')
    state = {'local_task_id': 'talk', 'files_available': True, 'device_id': 'web', 'task_id': 't', 'step': 0,
             'audit_base': tmp_path, 'cancel': threading.Event(), 'deadline': time.monotonic() + 60,
             'lock': threading.RLock(), 'policy': {}}
    monkeypatch.setattr(member_runtime, 'current', lambda: state)

    def save(name, data, member='a'):
        return member_home.save_upload(member, name, data, tmp_path)['path']
    with principal.narrow(principal.member('a', 4, 'web')):
        yield save, state


def _read(path):
    from member_runner import MemberRunner
    return MemberRunner._execute_member_tool(None, 'read_file', {'path': path})


@pytest.mark.parametrize('kind,name,media', [('JPEG', 'a.jpg', 'image/jpeg'), ('PNG', 'a.png', 'image/png'),
                                             ('WEBP', 'a.webp', 'image/webp')])
def test_an_earlier_photo_is_seen_again_through_its_path(folder, kind, name, media):
    save, _ = folder
    data = _photo(kind=kind)
    seen = _read(save(name, data))
    assert [i['media_type'] for i in seen['images']] == [media]
    assert base64.b64decode(seen['images'][0]['base64']) == data
    facts = json.loads(seen['content'])
    assert facts['success'] and facts['sha256'] == hashlib.sha256(data).hexdigest()
    assert seen['images'][0]['base64'] not in seen['content']


def test_a_large_photo_is_reduced_and_a_broken_one_is_reported(folder):
    from PIL import Image
    save, _ = folder
    data = _photo((3000, 2400), noise=True)
    assert len(data) > 3_500_000
    seen = _read(save('big.jpg', data))
    small = base64.b64decode(seen['images'][0]['base64'])
    assert max(Image.open(io.BytesIO(small)).size) == 2560 and len(small) < len(data)
    assert json.loads(seen['content'])['resized']
    broken = json.loads(_read(save('broken.jpg', b'\xff\xd8\xff' + b'0' * 4_000_000)))
    assert broken['success'] is False and 'image_data' not in broken


def test_photo_reading_stays_inside_the_members_own_folder(folder, tmp_path):
    save, state = folder
    other = save('other.jpg', _photo(), member='b')
    (tmp_path / 'owner.jpg').write_bytes(_photo())
    for path in (other, '../../../owner.jpg', str(tmp_path / 'owner.jpg'), None):
        got = _read(path)
        assert isinstance(got, str) and json.loads(got)['success'] is False, path
    mine = save('mine.jpg', _photo())
    state['cancel'].set()
    assert json.loads(_read(mine))['error_type'] == 'cancelled'


def test_text_files_still_read_as_text_and_the_tool_says_it_sees_photos(folder):
    import member_local_tools as tools
    save, state = folder
    assert json.loads(_read(save('memo.txt', '기록'.encode())))['content'] == '기록'
    said = {t['name']: t['description'] for t in tools.definitions(state)}
    assert '사진' in said['read_file'] and '사진' not in said['write_file']
    # 자기 PC 를 자리로 쓰는 회원의 기기는 그림을 돌려주지 않는다 — 없는 능력을 소개하지 않는다.
    assert '사진' not in {t['name']: t['description'] for t in tools.definitions({**state, 'device_id': 'pc'})}['read_file']


# ── 지난 실행 이력 ──

def _member_turns(tmp_path):
    import conversation_sessions as sessions
    import member_home
    path = member_home.database('a', tmp_path)
    member_home.execute('a', {'op': 'memory_recall', 'query': '앨범', 'limit': 5}, tmp_path)   # 회원 기억의 표를 만든다
    store = sessions.SessionStore(path, None, 'member:a')
    sid = store.named('web\ntalk', '앨범')['id']
    first = store.begin_request(sid)[0]
    store.finish(first)
    return store, first, store.begin_request(sid)[0]


def test_late_results_reach_the_next_turn_of_a_member_conversation(tmp_path):
    import late_results
    store, first, second = _member_turns(tmp_path)
    assert late_results.pending(second) == []
    target = {'db_path': str(store.path), 'owner': 'member:a', 'session_id': first.session_id, 'turn_id': first.turn_id}
    late_results.deliver(target, 'continuation:1', '늦은 결과', kind='continuation')
    assert late_results.deliver(target, 'continuation:1', '늦은 결과', kind='continuation')['delivered_before']
    rows = late_results.pending(second)
    assert [(r['kind'], r['content']) for r in rows] == [('continuation', '늦은 결과')]
    late_results.acknowledge(second, rows)
    assert late_results.pending(second) == []


def test_one_unreadable_history_does_not_hide_the_other(monkeypatch):
    import sqlite3
    from types import SimpleNamespace
    import execution_history
    import late_results

    def broken(binding):
        raise sqlite3.OperationalError('no such column')
    monkeypatch.setattr(late_results, 'pending', broken)
    monkeypatch.setattr(execution_history, 'pending_receipts', lambda actor: [(1, {'request': '이미 한 일'})])
    history = execution_history.PendingExecutionHistory(SimpleNamespace(ai=SimpleNamespace(agent_id='x'), config={}))
    assert '이미 한 일' in history.message('요청') and history.late == []


# ── 읽지 못한 페이지 ──

@pytest.fixture
def crawl(monkeypatch):
    from common.pkg_utils import load_sibling
    module = load_sibling(WEB / 'handler.py', 'member_web')

    def run(url, *, body='', final=None, status=200):
        def fetch(asked):
            if status != 200:
                raise module.PageRefused(status, final or asked)
            return final or asked, body.encode(), 'text/html'
        monkeypatch.setattr(module, 'fetch_public', fetch)
        return module.execute('crawl_website', {'url': url})
    return run


def test_a_login_or_refused_page_is_reported_unread_with_the_address_to_open(crawl):
    url = 'https://records.test/search?q=korea'
    login = crawl(url, final='https://records.test/access/login.php', body='<title>Login</title>' + '<p>price guide</p>' * 200)
    assert (login['success'], login['reason']) == (False, 'login_required')
    wall = crawl(url, body='<p>Please sign in to see sold prices</p>')
    assert (wall['success'], wall['reason']) == (False, 'login_required')
    for status, reason in ((403, 'bot_blocked'), (401, 'login_required'), (404, 'http_error'), (204, 'http_error')):
        got = crawl(url, status=status)
        assert (got['success'], got['reason'], got['http_status']) == (False, reason, status)
        assert got['url'] == url and got['error'].endswith(url)
    assert login['error'].endswith(url) and 'text' not in login     # 로그인 주소가 아니라 물은 주소를 건넨다


def test_real_pages_even_short_ones_are_still_read(crawl):
    assert crawl('https://a.test/x', body='<p>BRT B2 배차 간격 10분</p>')['text'] == 'BRT B2 배차 간격 10분'
    article = crawl('https://a.test/how-login-works', body='<p>login 화면을 설명하는 글이다. captcha 도 다룬다.</p>' * 60)
    assert article['success'] and 'reason' not in article
