"""저장된 질문은 새로 열어도 보이고, 그 세션에 한 번만 답한다."""
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright

from surface_assets import source_build


@pytest.mark.parametrize('surface', ['remote', 'phone', 'lite'])
def test_pending_question_restores_and_answers(surface):
    from launcher_lite import lite_html
    from launcher_surface_phone import phone_html
    from launcher_surface_remote import launcher_html
    with source_build():
        html = {'remote': launcher_html, 'phone': phone_html, 'lite': lite_html}[surface]()
    panel = {'status': 'pending', 'created_at': '2026-12-01T00:00:00', 'questions': [
        {'header': '선택', 'question': '어떤 방법인가요?', 'multiSelect': True,
         'options': [{'label': 'A', 'description': '<img src=x onerror=alert(1)>'}, {'label': 'B'}]},
        {'header': '기간', 'question': '언제인가요?', 'options': [{'label': '오늘'}, {'label': '내일'}]}]}
    sent, errors = [], []
    row = {'id': 'one', 'title': '최근 대화', 'updated_at': '2026-12-01T00:00:00Z'}
    rows = [dict(id='1', role='user', content='자료 조사', turn_id='first', timestamp=row['updated_at']),
            dict(id='2', role='assistant', content='기간 선택', turn_id='first', timestamp=row['updated_at'],
                 interim=['먼저 자료를 읽겠습니다.'])]
    state = {'messages': rows, 'revision': 2, 'panels': {'question': panel},
             'events': [{'type': 'interim_text', 'content': '먼저 자료를 읽겠습니다.'}],
             'turn': {'id': 'first', 'state': 'completed'}}
    lite = surface == 'lite'
    phone = surface == 'phone'

    def respond(route):
        path = urlsplit(route.request.url).path
        if path in ('/launcher/app', '/launcher/lite'):
            return route.fulfill(content_type='text/html', body=html)
        data = {}
        if path == '/launcher/config':
            data = {'has_password': False, 'host': 'phone-local' if phone else 'desktop'}
        elif path == '/chat-sessions/voice-start':
            data = {'project_id': '대화', 'agent_id': 'a', 'session': dict(row, id='empty')}
        elif path == '/chat-sessions':
            data = {'sessions': [row]}
        elif path == '/chat-sessions/one':
            data = state
        elif path == '/chat-sessions/one/messages':
            sent.append(route.request.post_data_json)
            if len(sent) == 1:
                return route.fulfill(status=503, json={'detail': '다시 시도'})
            panel['status'] = 'answered'
            rows.append(dict(id='3', role='user', content='다음 주', turn_id='next', timestamp=row['updated_at']))
            state.update(turn={'id': 'next', 'state': 'running', 'stream_content': '계산 중'},
                         events=[{'type': 'thinking', 'content': '비공개'},
                                 {'type': 'interim_text', 'content': '자료를 모았습니다.'}])
            data = {'turn_id': 'next'}
        route.fulfill(json=data)

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={'width': 375, 'height': 812})
        page.on('pageerror', lambda exc: errors.append(str(exc)))
        page.route('**/*', respond)
        if phone:
            page.add_init_script('''localStorage.setItem('remote-conversation:'+
              JSON.stringify({target:'agent',project_id:'대화',agent_id:'a'}),'one');''')
        page.goto('https://fixture.test/launcher/' + ('lite' if lite else 'app')
                  + ('?mode=conversation' if phone else ''))
        if surface == 'remote':
            expect(page.locator('#apBrowse')).to_contain_text('시스템 AI')
            page.evaluate('apPickSystem()')
        box = page.locator('#chatQuestions' if lite else '#apQuestions')
        expect(box).to_contain_text('어떤 방법인가요?')
        expect(box.locator('img')).to_have_count(0)
        draft = page.locator('#cmsg' if lite else '#apInput')
        draft.fill('보존할 초안')
        for item in box.locator('input[type=checkbox]').all():
            item.check()
        expect(box.locator('button')).to_be_disabled()
        if not lite:
            expect(box.locator('button')).to_be_in_viewport()
        box.locator('input[type=radio]').first.check()
        box.locator('textarea').last.fill('다음 주')
        if not lite:
            page.evaluate('apSessionSnapshot(apSessionContext,apSessionContext.id)')
        expect(box.locator('input:checked')).to_have_count(2)
        box.locator('button').click()
        expect(page.locator('#chatError' if lite else '#apSessionError')).to_contain_text('다시 시도')
        box.locator('button').click()
        expect(box.locator('button')).to_have_count(0)
        expect(draft).to_have_value('보존할 초안')
        assert len(sent) == 2 and sent[0] == sent[1]
        body = sent[0]
        assert body['target'] == ('agent' if phone else 'system_ai')
        assert body['question_created_at'] == panel['created_at'] and body['revision'] == 2
        assert body['panel_action'] == 'answer' and body['request_id']
        assert 'A, B' in body['message'] and '다음 주' in body['message'] and '오늘' not in body['message']
        log = page.locator('#chatlog' if lite else '#apMsgs')
        expect(log.locator('.interim')).to_have_count(2)
        expect(log).to_contain_text('계산 중')
        expect(log).not_to_contain_text('비공개')
        rows.append(dict(id='4', role='assistant', content='완료', turn_id='next',
                         interim=['자료를 모았습니다.'], timestamp=row['updated_at']))
        state.update(turn={'id': 'next', 'state': 'completed'}, events=[])
        page.reload()
        if surface == 'remote':
            expect(page.locator('#apBrowse')).to_contain_text('시스템 AI')
            page.evaluate('apPickSystem()')
        expect(log).to_contain_text('완료')
        expect(log.locator('.interim')).to_have_count(2)
        contents = log.inner_text()
        assert contents.index('먼저 자료를') < contents.index('기간 선택') < contents.index('자료를 모았습니다.') < contents.index('완료')
        assert not errors
        browser.close()


@pytest.mark.parametrize('lite,active', [(False, True), (False, False), (True, True)])
def test_async_question_answers_original_turn(tmp_path, monkeypatch, lite, active):
    """실행 중에는 해당 턴으로 조향하고, 완료 뒤에는 같은 대화에서 이어간다."""
    import threading
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import api_chat_sessions as api
    import system_ai_core as core
    import system_ai_memory as memory
    import steer_inbox
    from conversation_handoff import Handoff
    from launcher_lite import lite_html
    from launcher_surface_remote import launcher_html
    from thread_context import get_current_task_id

    monkeypatch.setattr(memory, 'MEMORY_DB_PATH', tmp_path / 'system.db')
    monkeypatch.setattr(memory, '_ckpt_schedule', None)
    monkeypatch.setattr(memory, '_ckpt_apply', None)
    release = threading.Event()
    answered = threading.Event()
    received, sent = [], []

    class Runner:
        ai = SimpleNamespace(get_last_tool_images=lambda: [])

        def cognitive_stream(self, message, *args, **kwargs):
            if message == '확인해 줘':
                task = get_current_task_id()
                with steer_inbox.task_scope(['system_ai'], task, Handoff().record):
                    yield {'type': 'async_question', 'request_id': 'question-abc',
                           'questions': [{'question': '화면을 바꿀까요?',
                                          'options': [{'label': '열기'}, {'label': '유지'}]}]}
                    yield {'type': 'text', 'content': '다른 설정도 확인 중입니다.'}
                    if active:
                        assert release.wait(15)
                        received.extend(steer_inbox.drain('system_ai', task))
                        answered.set()
                    yield {'type': 'final', 'content': '확인했습니다.'}
            else:
                received.append(message)
                answered.set()
                yield {'type': 'final', 'content': '이어갑니다.'}

    monkeypatch.setattr(core, '_resolve_system_ai_config', lambda: {'provider': 'ollama'})
    monkeypatch.setattr(core, 'get_system_ai_runner', Runner)
    app = FastAPI()
    app.include_router(api.router)
    with source_build():
        html = lite_html() if lite else launcher_html()
    with TestClient(app) as client, sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={'width': 375, 'height': 720})
        sid = client.post('/chat-sessions', json={}).json()['id']
        url = '/chat-sessions/' + sid
        tid = client.post(url + '/messages', json={'message': '확인해 줘'}).json()['turn_id']

        def route_request(route):
            req = route.request
            path = urlsplit(req.url).path
            if path in ('/launcher/app', '/launcher/lite'):
                return route.fulfill(content_type='text/html', body=html)
            if path in ('/chat-sessions', url, url + '/steer', url + '/messages'):
                if req.method == 'POST':
                    sent.append((path, req.post_data_json))
                    if active and len(sent) == 1:
                        return route.fulfill(json={'accepted': False, 'reason': '다시 시도'})
                    reply = client.post(path, json=req.post_data_json)
                    release.set()
                else:
                    reply = client.get(path)
                return route.fulfill(status=reply.status_code, json=reply.json())
            route.fulfill(json={'has_password': False} if path == '/launcher/config' else {})

        page.route('**/*', route_request)
        try:
            page.goto('https://fixture.test/launcher/' + ('lite' if lite else 'app'))
            if not lite:
                expect(page.locator('#apBrowse')).to_contain_text('시스템 AI')
                page.evaluate('apPickSystem()')
            box = page.locator('#chatQuestions' if lite else '#apQuestions')
            expect(box).to_contain_text('화면을 바꿀까요?')
            expect(box.locator('button')).to_be_disabled()
            draft = page.locator('#cmsg' if lite else '#apInput')
            draft.fill('별도 초안')
            choice = box.get_by_label('유지')
            choice.check()
            if not lite:
                page.evaluate('apSessionSnapshot(apSessionContext,apSessionContext.id)')
            expect(choice).to_be_checked()
            box.locator('button').click()
            if active:
                expect(page.locator('#chatError' if lite else '#apSessionError')).to_contain_text('다시 시도')
                expect(choice).to_be_checked()
                box.locator('button').click()
                assert sent[0] == sent[1]
            expect(box.locator('button')).to_have_count(0)
            expect(draft).to_have_value('별도 초안')
            expect(page.locator('#chatlog' if lite else '#apMsgs')).to_contain_text('유지')
            path, body = sent[-1]
            assert path == url + ('/steer' if active else '/messages')
            assert body['turn_id' if active else 'after_turn_id'] == tid
            assert body['request_id'] == 'question-abc'
            assert answered.wait(3)
            assert received == ['[질문 답변]\n화면을 바꿀까요?\n유지']
        finally:
            release.set()
            browser.close()
