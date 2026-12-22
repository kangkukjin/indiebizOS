"""원격런처의 음성대화는 보고 있던 대화에서 그대로 시작한다(2026-12-23). 폰 대화 모드는 자기 '대화' 프로젝트를 쓴다."""
import boot_paths  # noqa: F401
import json
import pytest
from urllib.parse import urlsplit, parse_qs

from surface_assets import source_build


@pytest.mark.parametrize("surface", ["system", "agent", "phone"])
def test_ready_voice_screen_prepares_before_click_and_stays_in_its_session(surface):
    from playwright.sync_api import sync_playwright, expect
    from launcher_web_shell import load_shell_html
    from launcher_web_app import load_app_js
    from launcher_web_render import load_render_js
    from launcher_surface_phone import phone_html
    phone = surface == 'phone'
    with source_build():
        html = phone_html() if phone else load_shell_html() + load_app_js() + load_render_js()
    calls, posted, rooms = [], [], iter(['room1', 'room2'])
    state = {'room': None}

    def respond(route):
        url = urlsplit(route.request.url)
        path, query = url.path, parse_qs(url.query)
        if path == '/launcher/app':
            route.fulfill(content_type='text/html', body=html)
            return
        calls.append((route.request.method, path, query))
        body = {}
        if path == '/launcher/config':
            body = {'has_password': False, 'host': 'phone-local' if phone else 'desktop'}
        elif path == '/chat-sessions/voice-start':
            state['room'] = next(rooms)
            body = {'target': 'agent', 'project_id': '대화', 'agent_id': 'agent_001',
                    'session': {'id': state['room'], 'title': '새 세션', 'updated_at': '2026-12-09T00:00:00Z'}}
        elif path == '/chat-sessions':
            if query.get('project_id') == ['대화']:
                body = {'sessions': [{'id': state['room'], 'title': '새 세션', 'updated_at': '2026-12-09T00:00:00Z'}]}
            else:
                body = {'sessions': [{'id': 'sample', 'title': '시스템 대화', 'updated_at': '2026-12-09T00:00:00Z'}]}
        elif path.startswith('/chat-sessions/') and path.count('/') == 2:
            body = {'revision': 1, 'continuity': 1, 'has_older': False, 'turn': None,
                    'messages': [{'id': 1, 'role': 'user', 'content': '글로 친 말'}] if path.endswith('/sample') else []}
        elif path.endswith('/voice-config'):
            body = {'provider': 'openai'}
        elif path.endswith('/voice'):
            posted.append((path, route.request.post_data_json))
            route.fulfill(status=503, content_type='application/json',
                          body=json.dumps({'detail': '시험에서는 음성 연결을 열지 않습니다.'}))
            return
        elif path == '/projects':
            body = {'projects': []}
        route.fulfill(content_type='application/json', body=json.dumps(body))

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=['--use-fake-ui-for-media-stream',
                                                          '--use-fake-device-for-media-stream'])
        try:
            page = browser.new_page(viewport={'width': 390, 'height': 844})
            page.add_init_script("localStorage.setItem('indiebiz_ui_locale','ko');window.WebSocket=class {close(){}};")
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.route('**/*', respond)
            page.goto('https://remote.test/launcher/app' + ('?mode=conversation' if phone else ''))
            expect(page.locator('#app')).to_have_class('app on')
            page.wait_for_load_state('networkidle')  # 부팅이 대화 화면을 다시 그리기 전에 열면 닫힌다
            if phone:
                page.wait_for_function("performance.getEntriesByType('resource').some(r => new URL(r.name).pathname === '/chat-sessions/room1/voice-config')")
                assert not any(path.endswith(('/voice', '/voice-token')) for _, path, _ in calls)
                page.locator('#phoneVoice').click()
                expect(page.locator('#phoneVoiceStatus')).to_have_text('시험에서는 음성 연결을 열지 않습니다.', timeout=15000)
                assert [path for _, path, _ in calls if path.endswith('/voice')] == ['/chat-sessions/room1/voice']
                assert [path for _, path, _ in calls if path.endswith('/voice-start')] == ['/chat-sessions/voice-start']
                assert not errors
                return
            if surface == 'system':
                page.evaluate('apPickSystem()')
                target = {'target': 'system_ai'}
            else:
                page.evaluate("apAgents=[{id:'agent_001',name:'연구'}];apAgProject={id:'study',name:'연구'};apPickAgent(0)")
                target = {'target': 'agent', 'project_id': 'study', 'agent_id': 'agent_001'}
            voice = page.locator('#apVoice')
            expect(voice).to_be_visible(timeout=15000)
            page.wait_for_function("performance.getEntriesByType('resource').some(r => new URL(r.name).pathname === '/chat-sessions/sample/voice-config')")
            assert [path for _, path, _ in calls if '/voice' in path] == ['/chat-sessions/sample/voice-config']
            # A repeated snapshot of the same chat shouldn't start another lookup.
            page.evaluate("apSessionSnapshot(apSessionContext, apSessionContext.id)")
            assert sum(path == '/chat-sessions/sample/voice-config' for _, path, _ in calls) == 1
            title = page.locator('#apTitle').inner_text()
            for attempt in (1, 2):   # 끊긴 뒤 다시 시작해도 같은 대화
                voice.click()
                page.wait_for_function("n => performance.getEntriesByType('resource').filter(r => new URL(r.name).pathname === '/chat-sessions/sample/voice').length === n", arg=attempt)
                expect(page.locator('#apVoiceNotice')).to_have_text('시험에서는 음성 연결을 열지 않습니다.', timeout=15000)
                expect(voice).to_have_text('음성대화 시작')
            assert [path for path, _ in posted] == ['/chat-sessions/sample/voice'] * 2
            assert all(target.items() <= body.items() for _, body in posted)
            assert page.evaluate('apSessionContext.id') == 'sample'
            assert page.locator('#apTitle').inner_text() == title
            expect(page.locator('#apMsgs')).to_contain_text('글로 친 말')
            assert not any(path.endswith('/voice-start') or (m == 'POST' and path == '/chat-sessions') for m, path, _ in calls)
            assert not errors
        finally:
            browser.close()


def test_remote_text_after_completion():
    from launcher_surface_remote import launcher_html
    with source_build():
        html = launcher_html()
    check_remote_text_after_completion(html)


def check_remote_text_after_completion(html):
    """제공된 런처 HTML에서도 실행할 수 있도록 대화 API만 대역으로 둔다."""
    from playwright.sync_api import sync_playwright, expect

    question = '언어에 대한 조언은 어땠지?'
    posts = []
    session = '/chat-sessions/sample'
    turn = {'id': 'previous', 'state': 'completed'}
    messages = [{'id': 1, 'role': 'assistant', 'content': '비교 결과입니다.'}]

    def respond(route):
        request = route.request
        path = urlsplit(request.url).path
        if path == '/launcher/app':
            return route.fulfill(content_type='text/html', body=html)
        if request.method == 'POST' and path.startswith('/chat-sessions/'):
            posts.append((path, request.post_data_json))
        body = {}
        if path == '/launcher/config':
            body = {'has_password': False, 'host': 'desktop'}
        elif path == '/projects':
            body = {'projects': []}
        elif path == '/chat-sessions':
            body = {'sessions': [{'id': 'sample', 'title': '분석', 'updated_at': '2026-12-21T00:21:02Z'}]}
        elif path == session:
            body = {'revision': 0, 'continuity': 1, 'turn': turn, 'messages': messages}
        elif path == session + '/voice-state':
            body = {'session_id': 'sample', 'turn_id': turn['id'], 'state': turn['state'], 'continuity': 1}
        elif path == session + '/voice-intent':
            body = {'kind': 'status', 'message': question}
        elif path == session + '/messages':
            messages.append({'id': 2, 'role': 'user', 'content': request.post_data_json['message']})
            turn.update(id='next', state='running')
            body = {'turn_id': 'next'}
        route.fulfill(json=body)

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(service_workers='block')
            page.add_init_script("localStorage.setItem('indiebiz_ui_locale','ko');window.WebSocket=class {close(){}};")
            page.route('**/*', respond)
            page.goto('https://remote.test/launcher/app', wait_until='networkidle')
            page.evaluate("""() => {
                apAgents = [{id:'agent_001', name:'연구'}];
                apAgProject = {id:'study', name:'연구'};
                apPickAgent(0);
            }""")
            expect(page.locator('#apMsgs')).to_contain_text('비교 결과입니다.')
            page.fill('#apInput', question)
            page.click('#apSend')
            expect(page.locator('#apInput')).to_have_value('')
            assert [path for path, _ in posts] == [session + '/messages'], posts
            payload = posts[0][1]
            assert payload['message'] == question and payload['project_id'] == 'study'
            assert payload['agent_id'] == 'agent_001' and payload['request_id']
            assert 'after_turn_id' not in payload and 'replace_turn_id' not in payload
            expect(page.locator('#apMsgs')).to_contain_text(question)
        finally:
            browser.close()
