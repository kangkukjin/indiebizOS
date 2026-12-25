"""음성 연결과 독립적인 작업 접수, 재조회, 다음 요청."""
import time

from test_member_talk import hub, turns, _until  # noqa: F401
from test_phone_chat_sessions import phone  # noqa: F401


def test_member_restore_and_queue(turns):
    import member_talk
    post, release, calls, _ = turns
    def send(text, key, **extra):
        return post('/m/talk/messages', conversation='talk-a', message=text, request_id=key, **extra)
    a = send('조사', 'r1')[1]['turn_id']
    assert send('다른 내용', 'r1')[0] == 409
    receipt = send('계속', 'r2', after_turn_id=a)[1]
    assert receipt['state'] == 'queued'
    assert send('계속', 'r2', after_turn_id=a)[1]['request_id'] == 'r2'
    assert send('삭제', 'r3', after_turn_id=a)[1]['position'] == 2
    assert post('/m/talk/cancel', conversation='talk-a', pending_id='r3')[1]['cancelled']
    assert post('/m/talk/state', conversation='talk-b', turn_id=a)[1]['state'] == 'idle'
    release.set()
    for _ in range(150):
        result = post('/m/talk/state', conversation='talk-a')[1]
        if result.get('response') == '답: 계속':
            break
        time.sleep(.02)
    assert result['state'] == 'completed' and result['turn_id'] != a
    assert calls == [('조사', 'talk-a'), ('계속', 'talk-a')]
    member_talk.TURNS.clear()
    restored = post('/m/talk/state', turn_id=a)[1]
    assert restored['response'] == '답: 조사'
    assert restored['next_turn_id'] == result['turn_id']
    assert send('조사', 'r1')[1]['turn_id'] == a
    assert post('/m/talk/state', restore=True)[1]['conversation'] == 'talk-a'


def test_phone_queue_once_and_cancel(phone):
    client, seen, started, release = phone
    sid = client.post('/chat-sessions', json={}).json()['id']
    root = '/chat-sessions/' + sid
    def send(text, key, **extra):
        return client.post(root+'/messages', json=dict(message=text, request_id=key, **extra))
    tid = send('wait', 'first').json()['turn_id']
    assert started.wait(2)
    assert send('next', 'b', after_turn_id=tid).json()['state'] == 'queued'
    assert send('next', 'b', after_turn_id=tid).json()['position'] == 1
    assert send('changed', 'b', after_turn_id=tid).status_code == 409
    assert send('skip', 'c', after_turn_id=tid).json()['position'] == 2
    assert client.post(root+'/cancel',json={'pending_id':'c'}).json()['cancelled']
    release.set()
    for _ in range(150):
        state = client.get(root+'/voice-state').json()
        if state.get('detail') == 'reply next':
            break
        time.sleep(.02)
    assert state['detail'] == 'reply next'
    assert send('next', 'b', after_turn_id=tid).json()['turn_id'] == state['turn_id']
    assert [m for m, _ in seen] == ['wait', 'next']


def test_failed_turn_is_not_an_answer(tmp_path):
    import member_home
    member_home.execute('m', {'op':'memory_save','task_id':'talk-1','record':{
        'id':'t','user':'test','assistant':'internal provider error','episode':{'success':False}}}, tmp_path)
    assert not member_home.conversation('m','talk-1',tmp_path)['turns']
    assert not member_home.execute('m', {'op':'memory_recall','task_id':'talk-2'}, tmp_path)['earlier_conversations']


def test_photo_retry_and_rejected_followup_leave_one_file(turns, tmp_path, monkeypatch):
    import base64
    post, release, calls, manager = turns

    def turn(*args, images, on_event, **kwargs):
        calls.append(images)
        on_event({'type':'image_read', 'index':0})
        release.wait(5)
        return {'success':True, 'response':'사진 분석을 마쳤습니다.'}

    monkeypatch.setattr(manager, 'turn', turn)
    payload = dict(conversation='photos', request_id='photo', message='조사',
                   images=[{'base64':base64.b64encode(b'photo').decode()}])
    tid = post('/m/talk/messages', **payload)[1]['turn_id']
    assert post('/m/talk/messages', **payload)[1]['turn_id'] == tid
    assert post('/m/talk/messages', **{**payload,'request_id':'rejected'})[0] == 409
    assert len(list(tmp_path.rglob('photo-*.jpg'))) == 1
    release.set()
    status = _until(post, tid, 'completed')
    assert status['attachments'] == 1 and status['image_read'] and len(calls) == 1


def test_provider_failure_is_private_and_holds_queue(turns, monkeypatch):
    post, release, calls, manager = turns
    def turn(*args, **kwargs):
        calls.append(args)
        release.wait(5)
        return {'success':False, 'response':'private provider body', 'error':'internal error'}
    monkeypatch.setattr(manager, 'turn', turn)
    first = post('/m/talk/messages', conversation='work', message='A', request_id='first')[1]['turn_id']
    assert post('/m/talk/messages',conversation='work', message='B', request_id='second',
                after_turn_id=first)[1]['state'] == 'queued'
    release.set()
    failed = _until(post, first, 'failed')
    assert 'private' not in str(failed) and 'internal' not in str(failed)
    assert failed['pending'][0]['state'] == 'held' and len(calls) == 1


def test_hub_background_turn_drains_in_order(tmp_path, monkeypatch):
    import asyncio
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import api_chat_sessions as chat
    import api_voice_chat as live
    import chat_session_service as service
    import conversation_sessions as sessions
    import chat_streams
    import threading

    path = tmp_path / 'chat.db'
    with sessions.connection(path) as conn:
        conn.execute('CREATE TABLE conversations(id INTEGER PRIMARY KEY, role TEXT, content TEXT, source TEXT, timestamp TEXT)')
    store = sessions.SessionStore(path, 'conversations', 'system_ai')
    monkeypatch.setattr(service, 'store_for', lambda *args: (store, {}))
    seen, release = [], threading.Event()

    async def handle(client_id, data):
        seen.append(data['message'])
        if data['message'] == 'first':
            await asyncio.to_thread(release.wait, 4)
        sessions.record_event({'type':'response','content':'답 ' + data['message']})

    monkeypatch.setattr(chat_streams, 'handle_system_ai_chat_stream', handle)
    app = FastAPI()
    app.include_router(chat.router)
    app.include_router(live.router)
    root = '/chat-sessions/' + store.create()['id']
    with TestClient(app) as client:
        tid = client.post(root+'/messages', json={'message':'first','request_id':'a'}).json()['turn_id']
        other = '/chat-sessions/' + store.create()['id']
        assert client.get(other+'/voice-state',params={'turn_id':tid}).json()['state']=='idle'
        assert client.get(root+'/voice-state',params={'turn_id':tid,'continuity':True,'revision':7}).json()['lookup']=='unavailable'
        for word in ['b','c']:
            queued = client.post(root+'/messages', json={'message':word,'request_id':word,'after_turn_id':tid})
            assert queued.json()['state']=='queued'
        release.set()
        for _ in range(200):
            if client.get(root+'/voice-state').json()['detail']=='답 c':
                break
            time.sleep(.02)
        assert seen==['first','b','c']
        assert client.get(root+'/voice-state',params={'turn_id':tid}).json()['detail']=='답 first'
        assert client.get(root).json()['pending']==[]


def test_upload_replay_and_failed_batch_leave_no_extra_files(turns, tmp_path):
    post, *_ = turns
    body = dict(request_id='doc-1', name='hello.txt', data='aGVsbG8=')
    path = post('/m/talk/upload', **body)[1]['path']
    assert post('/m/talk/upload', **body)[1]['path'] == path
    assert post('/m/talk/upload', **{**body, 'data':'b3RoZXI='})[0] == 409
    assert len(list(tmp_path.rglob('hello*.txt'))) == 1
    code, _ = post('/m/talk/messages', conversation='batch', request_id='a', message='검사',
                   images=[{'base64':'aGVsbG8='}, {'base64':'!'}])
    assert code == 422 and not list(tmp_path.rglob('photo-*.jpg'))


def test_restart_uses_saved_evidence_without_replay(tmp_path, monkeypatch):
    import member_receipts as receipts
    import member_home
    monkeypatch.setattr(member_home, 'root', lambda *args: tmp_path)
    rec = dict(member_id='u', device_id='d')
    with receipts.journal('u') as db:
        first, _ = receipts.admit(db, 'd', 'a', 'one', 'digest', '', lambda:dict(count=0,message='test'))
        receipts.admit(db, 'd', 'a', 'two', 'other', first['turn_id'], lambda:dict(count=0,message='next'))
        db.execute("UPDATE talk_receipts SET task='t1' WHERE request='one'")
        db.execute("INSERT INTO conversations VALUES('t1','test','saved',1,'a')")
    monkeypatch.setattr(receipts, '_PROCESS', 'restart')
    restored = receipts.status(rec, first['turn_id'], 'a')
    assert restored['response'] == 'saved' and restored['state'] == 'completed'
    assert restored['pending'][0]['state'] == 'held'
    assert receipts.status({**rec,'device_id':'another'}, first['turn_id'], 'a') is None


def test_member_voice_correction_replaces_only_the_named_turn(turns, monkeypatch):
    import consciousness_agent
    import threading
    post, release, calls, manager = turns
    started, stopped = threading.Event(), threading.Event()

    def run(member, device, level, name, message, **kwargs):
        calls.append(message)
        if len(calls) == 1:
            started.set()
            assert release.wait(5)
            return dict(success=True, input_required=True, response="가수는 누구인가요?")
        return dict(success=True, response="정정한 곡")

    monkeypatch.setattr(manager, 'turn', run)
    monkeypatch.setattr(manager, 'close', lambda *_: stopped.set())

    def send(text, key, chat='same', **extra):
        return post('/m/talk/messages', conversation=chat, request_id='voice-'+key, message=text, **extra)

    first = send('액화란 노래를 틀어줘', '1')[1]['turn_id']
    assert started.wait(2)
    assert post('/m/talk/state', turn_id=first)[1]['voice_request']
    assert send('잘못된 대상', '2', chat='other', replace_turn_id=first)[0] == 409
    assert send('동시 지정', '2', after_turn_id=first, replace_turn_id=first)[0] == 422
    assert send('후속', '3', after_turn_id=first)[1]['state'] == 'queued'
    assert not stopped.is_set()

    def classify(*args, **kwargs):
        assert 'replace' in kwargs['system_prompt']
        return '{"kind":"replace","message":"백화라는 노래를 틀어줘"}'

    monkeypatch.setattr(consciousness_agent, 'oneshot_ai_call', classify)
    code, decision = post('/m/talk/voice-intent', turn_id=first, utterance='아니야, 백화야 백화',
                          context='사용자 액화란 노래를 틀어줘', voice_correction=True)
    assert code == 200 and decision['kind'] == 'replace' and not stopped.is_set()
    # 새 요청은 분류기가 쓴 문장이 아니라 앞 대화와 이번 발화 그대로다.
    assert decision['message'].endswith('아니야, 백화야 백화') and '액화란 노래를 틀어줘' in decision['message']
    code, receipt = send(decision['message'], '4', replace_turn_id=first)
    assert code == 200 and receipt['replaced_turn_id'] == first and stopped.is_set()
    second = receipt['turn_id']
    assert send(decision['message'], '4', replace_turn_id=first)[1]['turn_id'] == second
    assert send('중복 정정', '5', replace_turn_id=first)[0] == 409
    assert calls == ['액화란 노래를 틀어줘']
    assert _until(post, first, 'cancelled')['next_turn_id'] == second
    assert _until(post, second, 'running')['pending'][0]['state'] == 'held'
    release.set()
    assert _until(post, second, 'completed')['response'] == '정정한 곡'
    assert calls == ['액화란 노래를 틀어줘', decision['message']]


def test_member_correction_compares_only_the_running_voice_question(turns, monkeypatch):
    import json
    import consciousness_agent
    from voice_message import delegated_message

    post, release, _, manager = turns
    question = '한빗 주공아파트 일단지 가격 알려줘'
    original = delegated_message(question, '사용자 사진의 물건은 얼마야?\nAI 확인했습니다.')
    first = post('/m/talk/messages', conversation='apt', request_id='voice-1', message=original)[1]['turn_id']
    seen = []

    def classify(prompt, system_prompt, **kwargs):
        data = json.loads(prompt)
        seen.append(data)
        if 'active_request' not in data:
            assert 'replace' not in system_prompt
            return '{"kind":"new"}'
        assert data['active_request'] == question
        assert 'replace' in system_prompt and '고유명사' in system_prompt
        if data['utterance'] == '전세도 알아봐':
            return '{"kind":"followup"}'
        # 분류기가 번호까지 잘못 선택해도 다시 말하지 않은 번호가 지워지면 안 된다.
        return '{"kind":"replace","before":"한빗 주공아파트 일단지","after":"한빛주공아파트"}'

    monkeypatch.setattr(consciousness_agent, 'oneshot_ai_call', classify)

    def intent(text='한빛주공아파트', chat='apt', delegated=True):
        code, result = post('/m/talk/voice-intent', turn_id=first, conversation=chat, utterance=text,
                            context='사용자 앞 발화가 잘린 전사', voice_correction=delegated)
        assert code == 200
        if result['kind'] == 'replace':
            assert result['message'] == '한빛주공아파트 일단지 가격 알려줘'
        return result['kind']

    assert intent(chat='other') == 'new'
    assert intent(delegated=False) == 'new'
    assert intent('전세도 알아봐') == 'steer'
    assert intent() == intent('? 아파트 가격 한빛주공아파트') == 'replace'
    assert not manager.closed
    release.set()
    _until(post, first, 'completed')
    assert intent() == 'new'
    assert [d.get('active_request') for d in seen] == [None, None, question, question, question, None]


def test_voice_correction_requires_a_unique_source_and_spoken_change(monkeypatch):
    import asyncio
    import json
    import pytest
    import consciousness_agent
    import launcher_chat_voice
    from fastapi import HTTPException

    def decide(original, heard, before, after):
        answer = json.dumps(dict(kind='replace', before=before, after=after))
        monkeypatch.setattr(consciousness_agent, 'oneshot_ai_call', lambda *a, **kw: answer)
        return asyncio.run(launcher_chat_voice.classify(heard, '', 'turn', active_request=original))

    assert decide('한빛 도서관 가자', '한빛도서관', '한빛 도서관', '한빛도서관')['kind'] == 'clarify'
    assert decide('2번 출구까지', '3번이야', '2', '3')['message'] == '3번 출구까지'
    for source, target in [('1번', '3번'), ('2번', '4번'), ('역', '3번')]:
        with pytest.raises(HTTPException):
            decide('가역 2번 출구에서 나역까지', '3번이야', source, target)


def test_cancel_then_resubmit_during_cleanup(turns, monkeypatch):
    import threading
    post, release, calls, manager = turns
    started = threading.Event()
    run = manager.turn

    def turn(*args, **kwargs):
        started.set()
        return run(*args, **kwargs)

    monkeypatch.setattr(manager, 'turn', turn)
    monkeypatch.setattr(manager, 'close', lambda *_: True)
    first = post('/m/talk/messages', conversation='chat', request_id='typed-1', message='a')[1]['turn_id']
    assert started.wait(2)
    assert post('/m/talk/messages', conversation='chat', request_id='voice-2', message='b',
                replace_turn_id=first)[0] == 409
    assert post('/m/talk/cancel', turn_id=first)[1]['cancelled']
    second = post('/m/talk/messages', conversation='chat', request_id='voice-3', message='c')[1]['turn_id']
    third = post('/m/talk/messages', conversation='chat', request_id='voice-4', message='d',
                 replace_turn_id=second)[1]['turn_id']
    release.set()
    assert _until(post, third, 'completed')['response'] == '답: d'
    assert calls == [('a', 'chat'), ('d', 'chat')]


def test_correction_while_original_finishes_with_question(turns, monkeypatch):
    post, _, calls, manager = turns

    def turn(*args, **kwargs):
        calls.append(args[4])
        return dict(success=True, input_required=len(calls) == 1, response='답')

    monkeypatch.setattr(manager, 'turn', turn)
    first = post('/m/talk/messages', conversation='chat', request_id='voice-a', message='a')[1]['turn_id']
    _until(post, first, 'waiting_input')
    code, receipt = post('/m/talk/messages', conversation='chat', request_id='voice-b', message='b',
                         replace_turn_id=first)
    assert code == 200 and 'replaced_turn_id' not in receipt and not manager.closed
    _until(post, receipt['turn_id'], 'completed')
    assert calls == ['a', 'b']


def _hub(tmp_path, monkeypatch, handle):
    from fastapi import FastAPI
    import api_chat_sessions as chat
    import api_voice_chat as live
    import chat_session_service as service
    import conversation_sessions as sessions
    import chat_streams

    path = tmp_path / 'chat.db'
    with sessions.connection(path) as conn:
        conn.execute('CREATE TABLE conversations(id INTEGER PRIMARY KEY, role TEXT, content TEXT, source TEXT, timestamp TEXT)')
    store = sessions.SessionStore(path, 'conversations', 'system_ai')
    monkeypatch.setattr(service, 'store_for', lambda *args: (store, {}))
    monkeypatch.setattr(chat_streams, 'handle_system_ai_chat_stream', handle)
    app = FastAPI()
    app.include_router(chat.router)
    app.include_router(live.router)
    return store, app


def test_hub_voice_correction_replaces_the_running_turn(tmp_path, monkeypatch):
    """주인 대화(원격런처·데스크톱)도 회원 대화창처럼, 실행 중인 음성 질문의 이름을 고쳐 말하면
    앞 작업을 멈추고 고친 요청을 맡는다 — 정정이 틀린 이름의 조사 뒤에 줄 서지 않는다(2026-12-16)."""
    import asyncio
    import json
    import consciousness_agent
    import chat_streams
    import conversation_sessions as sessions
    from fastapi.testclient import TestClient
    from voice_message import delegated_message

    seen = []

    async def handle(client_id, data):
        seen.append(data['message'])
        if len(seen) == 1:
            while not chat_streams.is_cancelled(client_id):
                await asyncio.sleep(.02)
            return
        sessions.record_event({'type':'response','content':'답 ' + data['message']})

    store, app = _hub(tmp_path, monkeypatch, handle)
    question = '해솔역 2번 출구 근처 약국 찾아줘'
    original = delegated_message(question, '사용자 오늘 날씨 어때?\nAI 맑아요.')
    root = '/chat-sessions/' + store.create()['id']
    with TestClient(app) as client:
        send = lambda **body: client.post(root+'/messages', json=body)
        first = send(message=original, request_id='voice-1').json()['turn_id']
        for _ in range(100):
            if seen:
                break
            time.sleep(.02)
        state = client.get(root+'/voice-state').json()
        assert state['turn_id'] == first and state['voice_request'] is True

        asked = []

        def classify(payload, **kwargs):
            asked.append(json.loads(payload))
            return '{"kind":"replace","before":"해솔","after":"해송"}'

        monkeypatch.setattr(consciousness_agent, 'oneshot_ai_call', classify)
        decision = client.post(root+'/voice-intent', json={'utterance':'? 약국 해송역', 'turn_id':first,
                                                            'voice_correction':True}).json()
        assert asked[0]['active_request'] == question         # 앞 대화가 아니라 실행 중인 그 질문만 대조한다
        assert decision == {'kind':'replace', 'message':'해송역 2번 출구 근처 약국 찾아줘'}

        assert send(message='x', request_id='typed-1', replace_turn_id=first).status_code == 422
        receipt = send(message=decision['message'], request_id='voice-2', replace_turn_id=first).json()
        assert receipt['replaced_turn_id'] == first and receipt['turn_id'] != first
        second = receipt['turn_id']
        assert send(message=decision['message'], request_id='voice-2', replace_turn_id=first).json()['turn_id'] == second
        for _ in range(200):
            result = client.get(root+'/voice-state', params={'turn_id':second}).json()
            if result['state'] == 'completed':
                break
            assert result['state'] == 'running'                # 앞 턴이 멈추는 동안에도 끝난 것으로 읽히지 않는다
            time.sleep(.02)
        assert result['detail'] == '답 해송역 2번 출구 근처 약국 찾아줘'
        assert client.get(root+'/voice-state', params={'turn_id':first}).json()['state'] == 'cancelled'
        assert seen == [original, '해송역 2번 출구 근처 약국 찾아줘']
        # 앞 작업이 이미 끝났으면 고친 요청은 보통 요청으로 접수된다.
        late = send(message='다시 찾아줘', request_id='voice-3', replace_turn_id=first).json()
        assert late['turn_id'] and 'replaced_turn_id' not in late


def test_phone_voice_correction_replaces_the_running_turn(phone, monkeypatch):
    import consciousness_agent
    client, seen, started, release = phone
    root = '/chat-sessions/' + client.post('/chat-sessions', json={}).json()['id']
    send = lambda **body: client.post(root+'/messages', json=body)
    first = send(message='wait', request_id='voice-1').json()['turn_id']
    assert started.wait(2)
    assert client.get(root+'/voice-state').json()['voice_request'] is True
    monkeypatch.setattr(consciousness_agent, 'oneshot_ai_call',
                        lambda payload, **kwargs: '{"kind":"replace","before":"wait","after":"next"}' if 'active_request' in payload
                        else '{"kind":"new"}')
    decision = client.post(root+'/voice-intent', json={'utterance':'아니 next', 'turn_id':first,
                                                        'voice_correction':True}).json()
    assert decision == {'kind':'replace', 'message':'next'}
    receipt = send(message='next', request_id='voice-2', replace_turn_id=first).json()
    assert receipt['replaced_turn_id'] == first
    for _ in range(200):
        result = client.get(root+'/voice-state', params={'turn_id':receipt['turn_id']}).json()
        if result['state'] == 'completed':
            break
        time.sleep(.02)
    assert result['detail'] == 'reply next' and not release.is_set()   # 앞 작업은 풀어 주지 않아도 멈췄다
    assert [m for m, _ in seen] == ['wait', 'next']
