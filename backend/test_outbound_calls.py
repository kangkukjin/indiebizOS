"""070 발신: 수신자 확정 전에는 걸지 않고, 한 요청은 한 통만 울리며, 결과는 원래 턴에 한 번 남는다.

docs/OUTBOUND_070_AI_ASSISTANT_DESIGN_2026_11_20.md 인수 시험 1~3 — 가짜 주소록·HTTP·sideband 로 끝까지 돈다.
"""
import asyncio
import json
from dataclasses import asdict

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api_chat_sessions as chat_api
import api_outbound_calls as calls_api
import api_voice_chat as voice
import conversation_sessions as sessions
import outbound_call_requests as calls
import outbound_call_worker as worker
import outbound_calls as ledger
import outbound_sip as sip

ENV = {'OPENAI_API_KEY': 'sk-test-key', 'SIP_DOMAIN': 'acct.sip.example.test', 'SIP_PORT': '5061',
       'SIP_TRANSPORT': 'tls', 'SIP_USERNAME': '07012340001', 'SIP_AUTH_ID': 'trunk_user', 'SIP_PASSWORD': 'trunk-secret'}
TOFU = {'recipient': '김서린', 'caller_name': '민수', 'message': '오늘 저녁 늦는다', 'questions': ['들어갈 때 사 갈 것'],
        'followups': [{'description': '장보기 목록에 적기', 'code': '$answer'}]}
END, DROP = object(), object()
PREFLIGHT = worker.preflight   # 픽스처가 가짜로 바꾸기 전의 실제 점검


class Book:
    def __init__(self):
        self.people, self.contacts = [], {}

    def add(self, name, *numbers, info=''):
        person = {'id': len(self.people) + 1, 'name': name, 'additional_info': info}
        self.people.append(person)
        self.contacts[person['id']] = [{'id': person['id'] * 10 + i, 'contact_type': 'phone', 'contact_value': n}
                                       for i, n in enumerate(numbers)]
        return person

    def get_neighbors(self, search=None):
        return [p for p in self.people if not search or search in p['name']]

    def get_contacts(self, neighbor_id):
        return list(self.contacts[neighbor_id])


class Line:
    """가짜 Live: 접수 응답과 sideband 사건을 시험이 공급하고, 허브가 보낸 것을 센다."""

    def __init__(self):
        self.queue, self.sent, self.posts, self.hung, self.attached = asyncio.Queue(), [], [], 0, 0
        self.answer = 'live_1'

    async def submit(self, body):
        self.posts.append(body)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    async def hangup(self, external):
        self.hung += 1
        self.put('session.closed', reason='close_requested')
        return True

    def connect(self, external):
        self.attached += 1
        return self

    def put(self, kind, event_id=None, **fields):
        self.count = getattr(self, 'count', 0) + 1
        self.queue.put_nowait({'type': kind, 'event_id': event_id or f'event_{self.count}', **fields})

    def say(self, who, text, at):
        self.put(f'session.{who}_transcript.delta', delta=text, start_ms=at, end_ms=at + 400)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *error):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        item = await self.queue.get()
        if item is DROP:
            raise ConnectionError('sideband dropped')
        if item is END:
            raise StopAsyncIteration
        return json.dumps(item, ensure_ascii=False)

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def close(self):
        self.queue.put_nowait(END)

    def briefed(self):
        return [m for m in self.sent if '전할 말' in m.get('content', '')]


@pytest.fixture
def hub(tmp_path, monkeypatch):
    path = tmp_path / 'conversation.db'
    with sessions.connection(path) as conn:
        conn.execute('CREATE TABLE conversations(id INTEGER PRIMARY KEY, role TEXT, content TEXT, source TEXT, '
                     'timestamp TEXT, importance INTEGER DEFAULT 0)')
    stores = {owner: sessions.SessionStore(path, 'conversations', owner) for owner in ('system_ai', 'appmaker')}
    book = Book()
    monkeypatch.setattr(calls, 'book', lambda: book)
    monkeypatch.setattr(calls, 'executor', lambda binding: (str(tmp_path), 'system_ai'))
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    for name, value in {'QUIET_S': 0.01, 'END_DELAY_S': 0.01, 'DENY_DELAY_S': 0.01, 'GUARD_S': 0.01, 'CLOSE_WAIT_S': 1}.items():
        monkeypatch.setattr(worker, name, value)
    done = []

    async def gate(job, spoken):
        heard = ' '.join(row['text'] for row in spoken if row['speaker'] == 'callee')
        return {'identity': 'confirmed' if '맞아요' in heard else 'other' if '아닌데요' in heard else 'unclear',
                'finished': '들어가세요' in heard}

    async def conclude(job, spoken, facts):
        heard = [row['text'] for row in spoken if row['speaker'] == 'callee']
        if not any('맞아요' in text for text in heard):
            return {'reached': 'other', 'delivered': False}
        answer = '두부 한 모' if any('두부' in text for text in heard) else ''
        return {'reached': 'recipient', 'delivered': True, 'answer': answer,
                'answers': [{'question': '들어갈 때 사 갈 것', 'answer': answer, 'settled': bool(answer)}],
                'followups': [{'index': 0, 'perform': bool(answer), 'why': ''}],
                'report': f'김서린님께 늦는다고 전했어요. {answer}만 사 오시면 된대요.' if answer
                          else '늦는다는 말은 전했지만 사 갈 물건은 확인하지 못했어요.'}

    async def followup(call, spec, outcome):
        done.append((call['call_id'], outcome['answer']))
        return {'success': True}

    async def notify(call, payload):
        return None

    async def preflight():
        return None

    for name, value in {'gate': gate, 'conclude': conclude, 'followup': followup, 'notify': notify,
                        'preflight': preflight}.items():
        monkeypatch.setattr(worker, name, value)
    monkeypatch.setattr(worker, 'tasks', set())

    def turn(text='김서린에게 오늘 저녁 늦는다고 전하고 사 갈 것을 물어봐', owner='system_ai', sid=None):
        store = stores[owner]
        binding = store.begin(sid or store.create()['id'])
        with sessions.connection(path) as conn:
            conn.execute('INSERT INTO conversations(role,content,source,timestamp,session_id,request_turn_id) VALUES (?,?,?,?,?,?)',
                         ('user', text, owner, sessions.now(), binding.session_id, binding.turn_id))
        return binding

    def line():
        value = Line()
        for name in ('submit', 'hangup', 'connect'):
            monkeypatch.setattr(worker, name, getattr(value, name))
        return value

    class Hub:
        pass
    hub = Hub()
    hub.path, hub.stores, hub.book, hub.turn, hub.line, hub.followups = path, stores, book, turn, line, done
    return hub


async def settle_all():
    while worker.tasks:
        await asyncio.gather(*list(worker.tasks), return_exceptions=True)


async def until(condition, seconds=3):
    for _ in range(int(seconds / 0.005)):
        if condition():
            return
        await asyncio.sleep(0.005)
    raise AssertionError('기다린 일이 일어나지 않았다')


def reports(hub, binding):
    with sessions.connection(hub.path) as conn:
        return [r['content'] for r in conn.execute(
            "SELECT content FROM conversations WHERE session_id=? AND request_turn_id=? AND role='assistant'",
            (binding.session_id, binding.turn_id))]


def test_recipient_and_number_are_fixed_before_any_dial(hub):
    async def scenario():
        line = hub.line()
        hub.book.add('김서린', '010-1111-2222', info='가족')
        hub.book.add('김서린', '010-3333-4444', info='회사')
        hub.book.add('박두 번호', '010-5555-0001', '02-555-0002')
        hub.book.add('번호없음')
        # 동명이인: 주소록에 실제로 있는 구별 정보로 후보만 돌려준다.
        first = hub.turn()
        asked = calls.request(first, TOFU)
        assert asked['state'] == 'choosing' and all(c['hint']['contact_types'] == ['phone'] for c in asked['candidates'])
        assert all('1111' not in json.dumps(c) or c['number'].endswith('2222') for c in asked['candidates'])
        # 한 사람의 서로 다른 번호도 고르게 한다.
        two = calls.request(hub.turn(), {**TOFU, 'recipient': '박두 번호'})
        assert two['state'] == 'choosing' and len(two['candidates']) == 2
        # 번호가 없으면 사용자가 그 턴에서 직접 말한 번호만 받는다.
        nobody = hub.turn('번호없음 씨에게 늦는다고 전해줘')
        none = calls.request(nobody, {**TOFU, 'recipient': '번호없음'})
        assert none['state'] == 'choosing' and none['candidates'][0]['number'] is None
        with pytest.raises(calls.Refused):
            calls.select(nobody, none['call_id'], number='010-9999-0000')
        with pytest.raises(calls.Refused):
            calls.request(hub.turn('김서린에게 전화해'), {**TOFU, 'recipient': '모르는 사람', 'number': '010-7777-0000'})
        # 고른 뒤 주소록이 바뀌었으면 다시 묻는다.
        hub.book.contacts[1][0]['contact_value'] = '010-1111-9999'
        again = calls.select(first, asked['call_id'], option=0)
        assert again['state'] == 'choosing' and again['candidates'][0]['number'].endswith('9999')
        assert line.posts == [] and not worker.tasks
        # 다른 대화·다른 소유자는 이 통화를 고르지 못한다.
        with pytest.raises(calls.Refused):
            calls.select(hub.turn(owner='appmaker'), asked['call_id'], option=0)
    asyncio.run(scenario())


def test_one_request_rings_once_and_a_new_order_rings_again(hub):
    async def scenario():
        line = hub.line()
        hub.book.add('김서린', '010-1111-2222')
        binding = hub.turn()
        first = calls.request(binding, TOFU)
        replay = calls.request(binding, TOFU)                       # 응답을 잃고 다시 부른 같은 요청
        assert first['state'] == 'ready' and replay['call_id'] == first['call_id']
        with pytest.raises(ValueError):
            calls.request(binding, {**TOFU, 'message': '다른 말'})   # 같은 순번에 다른 전화
        second = calls.request(binding, {**TOFU, 'order': 2})       # 사용자가 두 번 걸라고 한 경우
        assert second['call_id'] != first['call_id']
        await until(lambda: len(line.posts) == 2)
        for _ in range(2):
            line.put('transport.failed', error={'code': 'user_busy', 'message': 'busy'})
            await asyncio.sleep(0.05)
        await settle_all()
        assert len(line.posts) == 2 and len(reports(hub, binding)) == 2
        assert line.posts[0]['transport']['destination'] == '+821011112222'
    asyncio.run(scenario())


@pytest.mark.parametrize('accepted', ['live_200', 'live_201'])
def test_tofu_call_delivers_after_identity_and_reports_the_corrected_answer(hub, accepted, monkeypatch):
    async def scenario():
        line = hub.line()
        line.answer = accepted
        hub.book.add('김서린', '010-1111-2222')
        binding = hub.turn()
        receipt = calls.request(binding, TOFU)
        call_id = receipt['call_id']
        await until(lambda: line.attached == 1)
        line.put('transport.answered')                      # 순서가 뒤바뀌어 응답이 벨보다 먼저 온다
        line.put('transport.ringing')
        line.say('output', '안녕하세요, 민수님의 AI 비서입니다. 김서린님 맞으실까요?', 1000)
        await asyncio.sleep(0.05)
        assert line.briefed() == []                         # 본인 확인 전에는 용건을 주지 않는다
        line.say('input', '네, 맞아요.', 3000)
        await until(lambda: line.briefed())
        assert '오늘 저녁 늦는다' in line.briefed()[0]['content'] and '오늘 저녁' not in json.dumps(line.posts[0], ensure_ascii=False)
        line.say('output', '오늘 저녁 좀 늦으신대요. 뭘 사 가면 좋을까요?', 5000)
        line.say('input', '우유요.', 7000)
        line.put('session.input_transcript.delta', event_id='dup', delta='아, 우유는 남았네요. 두부 한 모만요.', start_ms=9000, end_ms=9400)
        line.put('session.input_transcript.delta', event_id='dup', delta='아, 우유는 남았네요. 두부 한 모만요.', start_ms=9000, end_ms=9400)
        line.put('session.delegation.created', offset_ms=9500, delegation={'id': 'item_1', 'type': 'delegation', 'target': 'client'})
        await until(lambda: any(m['type'] == 'session.commentary.append' for m in line.sent))
        assert len(line.briefed()) == 1                     # 용건은 한 번만 전달한다
        line.say('input', '네, 들어가세요.', 12000)
        await settle_all()
        assert line.hung == 1 and len(line.posts) == 1
        call = ledger.get(hub.path, call_id)
        assert call['state'] == 'ended' and call['external_id'] == accepted
        assert [f['text'] for f in ledger.transcript(hub.path, call_id) if '두부' in f['text']] == ['아, 우유는 남았네요. 두부 한 모만요.']
        assert hub.followups == [(call_id, '두부 한 모')]
        said = reports(hub, binding)
        assert len(said) == 1 and '두부 한 모' in said[0] and '장보기 목록에 적기: 했어요' in said[0]
        # 같은 종료를 다시 처리해도 후속 일과 보고는 늘지 않는다.
        await worker.settle(hub.path, call_id)
        await worker.recover([hub.path])
        await settle_all()
        assert len(reports(hub, binding)) == 1 and len(hub.followups) == 1
        # 음성 화면은 그 턴의 통화 결과를 읽는다. 접수 턴은 이미 끝났다.
        hub.stores['system_ai'].finish(binding)
        monkeypatch.setattr(voice, 'get_store', lambda target, *a: (hub.stores[target], {}))
        state = voice.voice_state(binding.session_id, turn_id=binding.turn_id)
        assert state['state'] == 'completed' and '두부 한 모' in state['detail']
        history = hub.stores['system_ai'].history(binding.session_id)['messages']
        assert history[-1]['role'] == 'assistant' and '두부 한 모' in history[-1]['content']
        with pytest.raises(Exception):
            voice.voice_state(binding.session_id, target='appmaker', turn_id=binding.turn_id)
    asyncio.run(scenario())


def test_wrong_person_hears_no_message_and_the_user_is_told(hub):
    async def scenario():
        line = hub.line()
        hub.book.add('김서린', '010-1111-2222')
        binding = hub.turn()
        calls.request(binding, TOFU)
        await until(lambda: line.attached == 1)
        line.put('transport.ringing')
        line.put('transport.answered')
        line.say('output', '안녕하세요, 민수님의 AI 비서입니다. 김서린님 맞으실까요?', 1000)
        line.say('input', '아닌데요, 잘못 거셨어요.', 3000)
        await settle_all()
        assert line.briefed() == [] and line.hung == 1 and hub.followups == []
        said = reports(hub, binding)
        assert said == ['전화는 연결됐지만 김서린님의 답은 확인하지 못했어요. 답이 확정되지 않아 맡기신 후속 일은 하지 않았어요.']
    asyncio.run(scenario())


@pytest.mark.parametrize('fault,state,posts,words', [
    ('config', 'failed', 0, '걸지 못했어요'),
    (sip.Rejected('OpenAI 키 인증에 실패했습니다'), 'failed', 1, '키 인증에 실패'),
    (sip.SubmissionUnknown('접수 응답을 받지 못했습니다'), 'unknown', 1, '걸렸는지 확인하지 못했어요'),
    (RuntimeError('boom'), 'unknown', 1, '걸렸는지 확인하지 못했어요'),
    ('busy', 'failed', 1, '연결되지 않아 용건을 전하지 못했어요. 사유: user_busy'),
    ('dropped', 'ended', 1, '사 갈 물건은 확인하지 못했어요'),
])
def test_failures_are_reported_without_redial(hub, monkeypatch, fault, state, posts, words):
    async def scenario():
        line = hub.line()
        hub.book.add('김서린', '010-1111-2222')
        if fault == 'config':
            monkeypatch.delenv('SIP_PASSWORD')
        elif isinstance(fault, Exception):
            line.answer = fault
        binding = hub.turn()
        receipt = calls.request(binding, TOFU)
        if fault == 'busy':
            await until(lambda: line.attached == 1)
            line.put('transport.ringing')
            line.put('transport.failed', error={'code': 'user_busy', 'message': 'busy'})
        elif fault == 'dropped':
            await until(lambda: line.attached == 1)
            line.put('transport.answered')
            line.say('input', '네, 맞아요.', 3000)
            await until(lambda: line.briefed())
            line.put('session.closed', reason='remote_hangup')   # 전달 뒤 답을 듣기 전에 끊겼다
        await settle_all()
        assert ledger.get(hub.path, receipt['call_id'])['state'] == state and len(line.posts) == posts
        said = reports(hub, binding)
        assert len(said) == 1 and words in said[0] and hub.followups == []
        assert 'trunk-secret' not in said[0] and 'sk-test-key' not in said[0]
    asyncio.run(scenario())


def test_restart_preserves_elapsed_talk_time(hub):
    async def scenario():
        line = hub.line()
        hub.book.add(TOFU['recipient'], '010-1111-2222')
        call_id = calls.request(hub.turn(), TOFU)['call_id']
        await until(lambda: line.attached == 1)
        line.put('transport.answered')
        await until(lambda: ledger.get(hub.path, call_id)['state'] == 'answered')
        active = tuple(worker.tasks)
        for task in active:
            task.cancel()
        await asyncio.gather(*active, return_exceptions=True)
        with sessions.connection(hub.path) as conn:
            conn.execute("""UPDATE outbound_call_events SET received_at='2000-01-01T00:00:00+00:00'
                WHERE call_id=? AND type='transport.answered'""", (call_id,))
        await worker.recover([hub.path])
        await settle_all()
        assert line.hung == 1 and len(line.posts) == 1
        assert ledger.get(hub.path, call_id)['state'] == 'ended'
    asyncio.run(scenario())


def test_provider_instruction_limit_is_reported(hub):
    async def scenario():
        line = hub.line()
        hub.book.add(TOFU['recipient'], '010-1111-2222')
        binding = hub.turn()
        call_id = calls.request(binding, TOFU)['call_id']
        await until(lambda: line.attached == 1)
        line.put('transport.answered')
        line.put('error', error={'code': 'instructions_token_limit'})
        await settle_all()
        assert ledger.get(hub.path, call_id)['state'] == 'failed'
        assert line.hung == 1 and not hub.followups
        assert '16,384' in reports(hub, binding)[0]
    asyncio.run(scenario())


def test_sideband_gap_restart_and_interrupted_effect(hub):
    async def scenario():
        line = hub.line()
        hub.book.add('김서린', '010-1111-2222')
        binding = hub.turn()
        call_id = calls.request(binding, TOFU)['call_id']
        await until(lambda: line.attached == 1)
        line.put('transport.answered')
        line.queue.put_nowait(DROP)                         # 단순 WS 단절은 통화 종료가 아니다
        await until(lambda: line.attached == 2)
        assert ledger.get(hub.path, call_id)['state'] == 'answered' and line.hung == 0
        # 허브가 통화 도중 멈췄다가 다시 떴다: 같은 외부 세션에 다시 붙고 새로 걸지 않는다.
        for task in list(worker.tasks):
            task.cancel()
        await asyncio.gather(*list(worker.tasks), return_exceptions=True)
        worker.tasks.clear()
        await worker.recover([hub.path])
        await until(lambda: line.attached == 3)
        line.put('transport.answered', event_id='event_1')  # 재생된 사건
        line.say('input', '네, 맞아요.', 3000)
        await until(lambda: line.briefed())
        line.say('input', '두부 한 모만요. 들어가세요.', 9000)
        await settle_all()
        assert len(line.posts) == 1 and len(reports(hub, binding)) == 1 and len(hub.followups) == 1
        # 접수 요청 도중 멈춘 통화는 걸렸는지 모른다 — 다시 보내지 않고 그대로 알린다.
        stuck = hub.turn()
        other = ledger.create(stuck, 'turn:' + stuck.turn_id, 1, 'd', {**TOFU, 'introduction': '민수님의'}, state='submitting',
                              number='+821011112222')[0]
        # 후속 일을 수행하던 중 멈춘 통화는 다시 수행하지 않고 확인 필요로 남긴다.
        half = hub.turn()
        third = ledger.create(half, 'turn:' + half.turn_id, 1, 'd', {**TOFU, 'introduction': '민수님의'}, state='closing',
                              number='+821011112222')[0]
        ledger.close(hub.path, third['call_id'], 'closing', 'ended', {'reached': 'recipient', 'delivered': True,
                     'report': '전했어요.', 'observed': {'answered': True}}, [{'description': '장보기 목록에 적기', 'code': 'x', 'index': 0}])
        ledger.effect(hub.path, third['call_id'], 1, 'pending', 'running')
        await worker.recover([hub.path])
        await settle_all()
        assert len(line.posts) == 1 and len(hub.followups) == 1
        assert '걸렸는지 확인하지 못했어요' in reports(hub, stuck)[0]
        assert reports(hub, half) == ['전했어요. 장보기 목록에 적기: 됐는지 확인이 필요해요.']
        assert ledger.get(hub.path, other['call_id'])['state'] == 'unknown'
    asyncio.run(scenario())


def test_broken_judge_never_dials_and_a_mid_call_failure_is_named(hub, monkeypatch):
    async def scenario():
        line = hub.line()
        hub.book.add('김서린', '010-1111-2222')

        async def broken(job, spoken):
            raise RuntimeError('judge down')
        # 걸기 전 점검: 판정이 안 돌면 전화를 울리지 않고 사유를 그대로 알린다.
        monkeypatch.setattr(worker, 'preflight', PREFLIGHT)
        monkeypatch.setattr(worker, 'gate', broken)
        first = hub.turn()
        calls.request(first, TOFU)
        await settle_all()
        assert line.posts == [] and '통화 중 판정을 할 수 없어 걸지 않았어요 (RuntimeError: judge down)' in reports(hub, first)[0]
        # 걸린 뒤에 판정이 죽으면: 용건을 주지 않고 끊고, 판정 실패라고 말한다(사유는 원장에 남는다).
        async def fine():
            return None
        monkeypatch.setattr(worker, 'preflight', fine)
        second = hub.turn()
        call_id = calls.request(second, TOFU)['call_id']
        await until(lambda: line.attached == 1)
        line.put('transport.answered')
        for at in (3000, 6000, 9000):
            line.say('input', '네, 맞아요.', at)
            await asyncio.sleep(0.05)
        await settle_all()
        assert line.briefed() == [] and line.hung == 1
        assert ledger.get(hub.path, call_id)['outcome']['observed']['judge_error'] == 'RuntimeError: judge down'
        assert '통화 판정이 실패해 용건을 전하지 못하고 끊었어요' in reports(hub, second)[0]
    asyncio.run(scenario())


def test_call_work_outlives_the_request_that_started_it(monkeypatch):
    """접수 요청의 실행 허가가 닫힌 뒤에도 통화 작업은 제 허가로 스레드에 일을 넘길 수 있다(실회선 사고의 재현)."""
    import runtime_work
    registry = runtime_work.WorkRegistry('test-generation')
    registry.gate('ACTIVE')
    monkeypatch.setattr(runtime_work, '_registry', registry)
    monkeypatch.setattr(worker, 'tasks', set())
    seen = {}

    async def scenario():
        gone = asyncio.Event()

        async def late(name):
            await gone.wait()   # 요청이 끝난 뒤에 판정이 돈다
            try:
                runtime_work.reserve('executor').close()   # asyncio.to_thread 가 하는 예약
                seen[name] = 'ok'
            except runtime_work.AdmissionClosed as exc:
                seen[name] = str(exc)
        with runtime_work.scope('http-request'):
            stale = runtime_work.parent_token()   # 허가 없이 물려받기만 한 작업이 쥐게 되는 부모 자격
        with runtime_work.scope('http-request'):  # 다른 요청 — 허가가 섞이지 않게
            worker.spawn(late('owned'), 'call_test')
        gone.set()
        await asyncio.gather(*list(worker.tasks))
        # 대조군: 요청이 끝나면 물려받은 자격으로는 예약할 수 없다. 운영(uvloop)에서 띄운 작업이 놓이는 상태다.
        # create_task 추적의 설치 여부(시험 순서)에 기대지 않도록 자격을 직접 쓴다.
        with pytest.raises(runtime_work.AdmissionClosed, match='종료되었거나 다른 세대의 부모 실행'):
            registry.reserve('executor', parent=stale)
    asyncio.run(scenario())
    assert seen == {'owned': 'ok'}
    assert registry.snapshot()['owners'] == []   # 끝나면 허가를 돌려준다


def test_unobservable_call_is_hung_up_and_reported_as_such(hub, monkeypatch):
    async def scenario():
        line = hub.line()
        hub.book.add('김서린', '010-1111-2222')
        monkeypatch.setattr(worker, 'REATTACH', 1)

        def refused(external):
            line.attached += 1
            raise ConnectionError('handshake refused')
        monkeypatch.setattr(worker, 'connect', refused)
        binding = hub.turn()
        calls.request(binding, TOFU)
        await settle_all()
        # sideband 에 붙지 못한 통화는 지켜볼 수 없다 — 다시 걸지 않고 끊어 달라고 한 뒤 그대로 알린다.
        assert len(line.posts) == 1 and line.attached == 2 and line.hung == 1 and hub.followups == []
        assert reports(hub, binding) == ['전화는 접수됐지만 통화를 지켜볼 수 없어 끊었어요. 김서린님께 용건은 전하지 않았어요. '
                                         '맡기신 후속 일은 하지 않았어요.']
    asyncio.run(scenario())


def test_cancel_before_and_during_the_call(hub):
    async def scenario():
        line = hub.line()
        hub.book.add('김서린', '010-1111-2222')
        hub.book.add('김서린', '010-3333-4444')
        waiting = hub.turn()
        asked = calls.request(waiting, TOFU)
        assert (await calls.cancel(hub.path, asked['call_id']))['state'] == 'cancelled'
        assert reports(hub, waiting) == ['요청하신 대로 김서린님께 전화를 걸지 않았어요.'] and line.posts == []
        hub.book.people.pop()
        talking = hub.turn()
        call_id = calls.request(talking, TOFU)['call_id']
        await until(lambda: line.attached == 1)
        line.put('transport.answered')
        line.say('input', '네, 맞아요.', 3000)
        await until(lambda: line.briefed())
        await calls.cancel(hub.path, call_id)
        await settle_all()
        assert line.hung == 1 and ledger.get(hub.path, call_id)['state'] == 'cancelled' and hub.followups == []
        assert reports(hub, talking)[0].startswith('요청하신 대로 통화를 끊었어요.')
    asyncio.run(scenario())


def test_sip_selects_live_model_for_each_call():
    job = {**TOFU, 'introduction': '민수님의'}
    body = sip.payload('010-1111-2222', worker.instructions(job), worker.greeting(job), ENV)
    models = ['gpt-live-1', 'gpt-live-1.1', 'gpt-live-transcribe', 'gpt-live-9-preview',
              'gpt-live-8-2026-11-01', 'gpt-live-5-mini', 'gpt-realtime-10']
    sent = []

    def handle(request):
        assert request.headers['authorization'] == 'Bearer sk-test-key'
        if request.method == 'GET':
            assert str(request.url) == 'https://api.openai.com/v1/models' and not request.content
            return httpx.Response(200, json={'data': [{'id': name} for name in models]})
        assert request.method == 'POST' and str(request.url) == sip.LIVE
        data = json.loads(request.content)
        sent.append(data['session'].pop('model'))
        assert data == body
        assert data['session']['audio'] == {'output': {'voice': 'noeul'}}
        assert data['session']['delegation'] == {'type': 'client'}
        assert '한국어' in data['session']['instructions']
        return httpx.Response(201, json={'session': {'id': 'example'}, 'transport': {'type': 'sip'}})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            for added in ([], ['gpt-live-1.10', 'gpt-live-1.9'], ['gpt-live-2']):
                models.extend(added)
                assert await sip.submit(body, ENV, client) == 'example'
            models[:] = ['gpt-live-transcribe']
            with pytest.raises(sip.Rejected):
                await sip.submit(body, ENV, client)
    asyncio.run(scenario())
    assert sent == ['gpt-live-1.1', 'gpt-live-1.10', 'gpt-live-2']


@pytest.mark.parametrize('failure', ['timeout', 'http', 'json', 'schema'])
def test_sip_list_failure_falls_back_before_single_submission(failure):
    methods = []

    def handle(request):
        methods.append(request.method)
        if request.method == 'GET':
            if failure == 'timeout':
                raise httpx.ReadTimeout('list', request=request)
            if failure == 'http':
                return httpx.Response(503)
            if failure == 'json':
                return httpx.Response(200, text='!')
            return httpx.Response(200, json={'data': None})
        assert json.loads(request.content)['session']['model'] == 'gpt-live-1'
        raise httpx.ReadTimeout('session', request=request)

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            with pytest.raises(sip.SubmissionUnknown):
                await sip.submit(sip.payload('010-1111-2222', '지시', '인사', ENV), ENV, client)
    asyncio.run(scenario())
    assert methods == ['GET', 'POST']


@pytest.mark.parametrize('status,error,next_model', [
    (404, {'code': 'model_not_found'}, 'gpt-live-1.1'),
    (400, {'param': 'session.audio.output.voice'}, 'gpt-live-1.1'),
    (422, {'param': 'transport.type'}, 'gpt-live-1.1'),
    (400, {'param': 'transport.destination'}, 'gpt-live-2'),
    (429, {'code': 'rate_limit_exceeded'}, 'gpt-live-2'),
])
def test_sip_rejection_affects_only_future_calls_on_same_account(monkeypatch, status, error, next_model):
    monkeypatch.setattr(sip, '_rejected_until', {})
    sent = []
    body = sip.payload('010-1111-2222', '지시', '인사', ENV)

    def handle(request):
        if request.method == 'GET':
            return httpx.Response(200, json={'data': [{'id': 'gpt-live-1.1'}, {'id': 'gpt-live-2'}]})
        sent.append(json.loads(request.content)['session']['model'])
        if len(sent) == 1:
            return httpx.Response(status, json={'error': error})
        return httpx.Response(200, json={'session': {'id': 'example'}, 'transport': {'type': 'sip'}})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            with pytest.raises(sip.Rejected):
                await sip.submit(body, ENV, client)
            assert sent == ['gpt-live-2']
            await sip.submit(body, ENV, client)
            await sip.submit(body, {**ENV, 'OPENAI_API_KEY': 'other'}, client)
            for key in sip._rejected_until:
                sip._rejected_until[key] = 0
            await sip.submit(body, ENV, client)
    asyncio.run(scenario())
    assert sent == ['gpt-live-2', next_model, 'gpt-live-2', 'gpt-live-2']


def test_sip_request_contract_and_ambiguous_responses(monkeypatch):
    body = sip.payload('010-1111-2222', '지시', '인사', ENV)
    assert body['transport'] == {'type': 'sip', 'destination': '+821011112222', 'trunk': {
        'provider_url': 'sips:acct.sip.example.test:5061', 'caller_number': '+827012340001',
        'auth': {'type': 'digest', 'username': 'trunk_user', 'password': 'trunk-secret'}}}
    assert body['session']['store'] is False and 'format' not in body['session']['audio']
    assert body['session']['input'][0]['role'] == 'developer'
    for bad in ({**ENV, 'SIP_TRANSPORT': 'udp'}, {**ENV, 'SIP_PORT': '5060'}, {k: v for k, v in ENV.items() if k != 'SIP_AUTH_ID'}):
        with pytest.raises(sip.ConfigError):
            sip.trunk(bad)
    with pytest.raises(ValueError):
        sip.e164('+14155550123')                            # 이 회선은 국제 발신을 하지 않는다

    def answer(status, data=None, error=None):
        def handler(request):
            if request.method == 'GET':
                return httpx.Response(200, json={'data': [{'id': 'gpt-live-1.1'}]})
            if error:
                raise error('x', request=request)
            assert request.headers['authorization'] == 'Bearer sk-test-key'
            return httpx.Response(status, json=data if data is not None else {})
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def post(*args, **kwargs):
        async with answer(*args, **kwargs) as client:
            return await sip.submit(body, ENV, client)
    ok = {'session': {'id': 'live_123'}, 'transport': {'type': 'sip'}}
    assert asyncio.run(post(200, ok)) == asyncio.run(post(201, ok)) == 'live_123'
    for status, data, kind in [(200, {'session': {}}, sip.SubmissionUnknown), (201, {'session': {'id': 'x'}, 'transport': {'type': 'webrtc'}}, sip.SubmissionUnknown),
                               (401, {'error': {'message': 'bad key trunk-secret'}}, sip.Rejected), (400, {}, sip.Rejected),
                               (502, {}, sip.Rejected), (504, {}, sip.SubmissionUnknown), (500, {}, sip.SubmissionUnknown)]:
        with pytest.raises(kind) as raised:
            asyncio.run(post(status, data))
        assert 'trunk-secret' not in str(raised.value)
    with pytest.raises(sip.SubmissionUnknown):
        asyncio.run(post(0, error=httpx.ReadTimeout))
    with pytest.raises(sip.Rejected):
        asyncio.run(post(0, error=httpx.ConnectError))


def test_hub_accepts_calls_only_from_a_running_owner_turn_and_replays_message_keys(hub, monkeypatch):
    line, started = hub.line(), []
    hub.book.add('김서린', '010-1111-2222')
    hub.book.add('김서린', '010-3333-4444')
    monkeypatch.setattr(chat_api, 'get_store', lambda target, *a: (hub.stores[target], {}))
    from chat_runs import registry
    monkeypatch.setattr(registry, 'start', lambda handler, client, data, *a: started.append(data['_session_binding']))
    app = FastAPI()
    app.include_router(calls_api.router)
    app.include_router(chat_api.router)
    with TestClient(app) as client:
        running = hub.turn()
        finished = hub.turn()
        hub.stores['system_ai'].finish(finished)
        assert client.post('/outbound-calls', json={'args': TOFU}).status_code == 403
        assert client.post('/outbound-calls', json={'args': TOFU, 'origin': {'conversation': asdict(finished)}}).status_code == 403
        forged = {**asdict(running), 'owner': 'appmaker'}
        assert client.post('/outbound-calls', json={'args': TOFU, 'origin': {'conversation': forged}}).status_code == 403
        made = client.post('/outbound-calls', json={'args': TOFU, 'origin': {'conversation': asdict(running)}}).json()
        assert made['success'] and made['items'][0]['state'] == 'choosing' and line.posts == []
        # 음성·글 요청의 재전송: 같은 키·같은 내용은 최초 턴의 영수증이고 새 턴을 만들지 않는다.
        sid = hub.stores['system_ai'].create()['id']
        message = {'message': '김서린에게 전화해 줘', 'request_id': 'voice-item_1'}
        first = client.post(f'/chat-sessions/{sid}/messages', json=message).json()
        again = client.post(f'/chat-sessions/{sid}/messages', json=message).json()
        assert again == {**first, 'replayed': True} and len(started) == 1
        assert client.post(f'/chat-sessions/{sid}/messages', json={**message, 'message': '다른 말'}).status_code == 409
        hub.stores['system_ai'].finish(started[0])
        fresh = client.post(f'/chat-sessions/{sid}/messages', json={'message': '김서린에게 전화해 줘'}).json()
        assert fresh['turn_id'] != first['turn_id'] and len(started) == 2


def test_visible_user_utterances_are_session_scoped(hub):
    first = hub.turn('전에 말한 번호는 010-1234-5678')
    hub.stores['system_ai'].finish(first)
    second = hub.turn('그 번호로 걸어줘', sid=first.session_id)
    assert calls.spoken_number(second, '01012345678') == '+821012345678'
    with pytest.raises(calls.Refused):
        calls.spoken_number(hub.turn(), '01012345678')
    with sessions.connection(hub.path) as conn:
        conn.execute("INSERT INTO conversation_hidden_messages SELECT session_id,id FROM conversations WHERE request_turn_id=?",
                     (first.turn_id,))
        conn.execute("""INSERT INTO conversations(role,content,session_id,request_turn_id) VALUES
            ('assistant','010-1234-5678',?,?),('tool','010-1234-5678',?,?)""",
                     (second.session_id,second.turn_id,second.session_id,second.turn_id))
    with pytest.raises(calls.Refused):
        calls.spoken_number(second, '01012345678')


def test_no_dial_on_partial_or_homonym_without_number(hub):
    line = hub.line()
    hub.book.add('김서린', '01012345678', info='비공개 메모')
    partial = calls.request(hub.turn(), {**TOFU, 'recipient':'서린'})
    assert partial['state'] == 'choosing'
    hub.book.add('김서린')
    asked = calls.request(hub.turn(), TOFU)
    assert asked['state'] == 'choosing' and len(asked['candidates']) == 2
    assert asked['candidates'][1]['number'] is None
    assert '비공개' not in str(asked) and not line.posts


def test_followups_compile_before_dial_and_preserve_input(hub):
    binding = hub.turn()
    with pytest.raises(calls.Refused, match='컴파일 실패'):
        calls.request(binding, {**TOFU, 'followups':[{'code':'[broken:'}]})
    with sessions.connection(hub.path) as db:
        assert db.execute("SELECT count(*) FROM outbound_calls").fetchone()[0] == 0
    text = '긴 말씀 🌏' * 400
    asked = calls.request(binding, {**TOFU, 'message':text, 'questions':['긴 질문' * 100] * 10,
                                   'followups':TOFU['followups'] * 6})
    assert asked['message_length'] == len(text) and asked['question_count'] == 10
    job = calls.owned(binding, asked['call_id'])['job']
    assert len(job['followups']) == 6 and all('function_refs' in s for s in job['followups'])
    chunks = list(worker.instruction_chunks(worker.brief(job)))
    assert ''.join(chunks) == worker.brief(job) and max(len(s.encode()) for s in chunks) <= 500


def test_task_status_transcript_pruning_and_history(hub):
    import late_results
    b = hub.turn()
    result = calls.request(b, TOFU)
    cid, ref = result['call_id'], result['task_ref']
    ledger.add_event(hub.path, cid, 'external', {'type':'session.input_transcript.delta',
                     'event_id':'sample','start_ms':10,'end_ms':40,'delta':'번호는 010-1234-5678'})
    assert ledger.close(hub.path, cid, 'choosing', 'ended', {'report':'통화가 끝났습니다'}, [])
    with sessions.scope(b):
        assert calls.task_status(ref)['state'] == 'running'
        asyncio.run(worker.settle(hub.path, cid))
        view = calls.task_status(ref)
        assert view['state'] == 'succeeded' and 'transcript' not in view['result']
        report = view['result']['report']
        assert report['message_id'] and report['content']
        full = calls.receipt(calls.owned(b, cid), transcript=True)
        assert full['transcript'][0]['start_ms'] == 10 and '1234' not in full['transcript'][0]['text']
    hub.stores['system_ai'].finish(b)
    next_turn = hub.turn('뭐래?', sid=b.session_id)
    rows = late_results.pending(next_turn)
    assert len(rows) == 1 and rows[0]['content'] == report['content']
    late_results.acknowledge(next_turn, rows)
    assert not late_results.pending(next_turn)
    with sessions.scope(hub.turn()):
        assert calls.task_status(ref)['state'] == 'unknown'
    with sessions.connection(hub.path) as conn:
        conn.execute("UPDATE outbound_call_effects SET updated_at='2000-01-01'")
    ledger.prune_transcripts(hub.path, 0)
    assert ledger.transcript(hub.path, cid)
    ledger.prune_transcripts(hub.path, 7)
    assert not ledger.transcript(hub.path, cid) and calls.owned(b, cid)['outcome']


def test_uvloop_task_outlives_request(after_request, uvloop_runner):
    import runtime_work
    async def spawn_work(gate):
        await gate.wait()
        return await asyncio.to_thread(lambda: runtime_work.reserve('judgement').close())
    uvloop_runner(after_request(lambda gate: asyncio.create_task(spawn_work(gate))))


@pytest.mark.parametrize('end,expected', [('ended','succeeded'), ('cancelled','failed'), ('unknown','failed')])
def test_real_task_wait_resumes_in_original_conversation(hub, monkeypatch, tmp_path, end, expected):
    import ibl_continuations
    import ibl_run_journal
    from ibl_v2_entry import handle_request
    import task_receipts
    monkeypatch.setattr(ibl_run_journal, 'runs_root', lambda: tmp_path / 'runs')
    task_receipts.register('outbound_call', calls.task_status, calls.task_cancel)
    b = hub.turn()
    with sessions.scope(b):
        ref = calls.request(b, {**TOFU, 'followups':[]})['task_ref']
        program = {'edition':2, 'inputs':{'ref':ref},
                   'code':'$w=[self:task]{op:"wait",ref:$ref,timeout:0,suspend:true}\nreturn $w.result.report.content'}
        first = handle_request(program, str(tmp_path), 'system_ai')
        assert first.get('suspended'), first
    assert ledger.close(hub.path, ref['task_id'], 'choosing', end, {'report':'테스트 결과'}, [])
    asyncio.run(worker.settle(hub.path, ref['task_id']))
    hub.stores['system_ai'].finish(b)
    with sessions.scope(None):
        ibl_continuations.sweep()
        assert ibl_continuations.task_status(first['task_ref'])['state'] == expected
        ibl_continuations.sweep()
    with sessions.connection(hub.path) as conn:
        assert conn.execute("SELECT count(*) FROM conversation_late_results WHERE kind='continuation'").fetchone()[0] == 1
