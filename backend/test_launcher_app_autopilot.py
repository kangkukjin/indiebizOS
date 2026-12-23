"""원격 채팅 대상 전환 시 작성문·주행 분석 초안의 수신자 경계."""
import json
from urllib.parse import urlsplit, parse_qs

import boot_paths  # noqa: F401
import pytest
from playwright.sync_api import expect, sync_playwright


@pytest.fixture
def browser_chat():
    from launcher_surface_remote import launcher_html
    from surface_assets import source_build

    with source_build():
        html = launcher_html()

    sent = []
    errors = []
    sessions = {}
    messages = {}
    turns = {}
    prompt = '#EXECUTE\n지난 주행 분석 요청\n=== 실행 로그 ===\n내부 실행 기록'

    def route(r):
        path = urlsplit(r.request.url).path
        if path == '/launcher/app':
            r.fulfill(content_type='text/html', body=html)
            return
        if path == '/world-pulse/episodes':
            data = {'episodes': [{'id': 122, 'user_message': '이전 주행'},
                                 {'id': 123, 'user_message': '선택한 주행'}]}
        elif path == '/world-pulse/episodes/123/analysis-prompt':
            data = {'prompt': prompt}
        elif path == '/ibl/actions/catalog':
            data = {'nodes':{'sense':{'actions':{'weather':{}}}}}
        elif path == '/projects':
            data = {'projects': [{'id': 'p', 'name': '프로젝트'}]}
        elif path == '/projects/p/agents':
            data = {'agents': [{'id': 'a', 'name': '에이전트 A'},
                               {'id': 'b', 'name': '에이전트 B'}]}
        elif path == '/chat-sessions':
            body = r.request.post_data_json if r.request.method == 'POST' else {k:v[0] for k,v in parse_qs(urlsplit(r.request.url).query).items()}
            key=body.get('agent_id','system')
            if key not in sessions:
                sessions[key]=[{'id':key,'title':'기존 대화','archived':1,'updated_at':'2026-10-15T00:00:00Z'}]
                messages[key]=[]
            if r.request.method == 'POST':
                row={'id':key+str(len(sessions[key])),'title':'새 세션','archived':0,'updated_at':'2026-10-16T00:00:00Z'}
                sessions[key].insert(0,row);messages[row['id']]=[];data=row
            else: data={'sessions':sessions[key]}
        elif path.startswith('/chat-sessions/'):
            sid=path.split('/')[2]
            if path.endswith('/messages'):
                body=r.request.post_data_json;sent.append((path,body))
                messages[sid]+=[{'id':str(len(messages[sid])+1),'role':'user','content':body['message'],'timestamp':'2026-10-15T00:00:00Z','images':[]},
                               {'id':str(len(messages[sid])+2),'role':'assistant','content':'응답 완료','timestamp':'2026-10-15T00:01:00Z','images':[]}]
                if body['message']=='계속 실행':turns[sid]={'id':'running-'+sid,'state':'running','stream_content':'진행 중인 답변'}
                data={'session_id':sid,'turn_id':'turn'}
            elif path.endswith('/cancel'):
                turns[sid]={'id':'running-'+sid,'state':'cancelled'};data={'cancelled':True}
            else:
                tokens = {'a': 116643, 'system': 84200}.get(sid)
                data = {'messages': messages.get(sid, []), 'has_older': False, 'turn': turns.get(sid),
                        'events': [], 'context': {'tokens': tokens, 'provider': 'codex'} if tokens else None}
        elif path.endswith('/command') or path == '/system-ai/chat':
            sent.append((path, r.request.post_data_json))
            data = {'status_url': '/test-task'}
        elif path == '/test-task':
            data = {'state': 'succeeded', 'result': '응답 완료'}
        else:
            data = {}
        r.fulfill(content_type='application/json', body=json.dumps(data))

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 390, 'height': 844})
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.route('**/*', route)
        page.goto('http://repair.test/launcher/app')
        expect(page.locator('#apBrowse')).to_contain_text('프로젝트')
        page.evaluate("async()=>{await apBrowseProject('p'); apPickAgent(0);}")
        yield page, sent, prompt
        assert errors == []
        browser.close()


def test_copy_one_message_from_history_in_lan_browser(browser_chat):
    page, _, _ = browser_chat
    question = '첫 줄 <원문> & "인용"\n두 번째 줄'
    page.locator('#apInput').fill(question)
    page.locator('#apSend').click()
    messages = page.locator('#apMsgs')
    expect(messages).to_contain_text('응답 완료')
    # HTTP LAN 주소에서 브라우저가 실제로 발생시킨 copy 이벤트의 선택 본문을 관측한다.
    page.evaluate("""document.addEventListener('copy', () => {
        const field = document.activeElement;
        window.copiedText = field.value.slice(field.selectionStart, field.selectionEnd);
    })""")
    for role, content in [('user', question), ('assistant', '응답 완료')]:
        button = messages.locator('.msg.' + role).get_by_role('button', name='복사', exact=True)
        button.click()
        expect(messages.locator('.msg.' + role)).to_contain_text('복사됨')
        assert page.evaluate('window.copiedText') == content


@pytest.mark.parametrize('source,target', [('system', 'a'), ('a', 'system'), ('a', 'b')])
def test_draft_does_not_cross_chat_targets(browser_chat, source, target):
    page, sent, _ = browser_chat
    pick = {'system': 'apPickSystem()', 'a': 'apPickAgent(0)', 'b': 'apPickAgent(1)'}
    page.evaluate(pick[source])
    page.locator('#apInput').fill('이전 상대에게 작성하던 내용\n\n')
    page.evaluate('apExitChat()')
    page.evaluate(pick[target])
    expect(page.locator('#apInput')).to_have_value('')
    page.locator('#apInput').press_sequentially('현재 사용자 메시지')
    page.locator('#apSend').click()
    expect(page.locator('#apMsgs')).to_contain_text('응답 완료')
    path, body = sent.pop()
    assert path == f'/chat-sessions/{target}/messages'
    assert body.get('message', body.get('command')) == '현재 사용자 메시지'
    assert not sent


def test_pdf_picker_to_agent_document_input(browser_chat, tmp_path, monkeypatch):
    import fitz
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import api_launcher_web
    from chat_streams import _process_documents

    page, sent, _ = browser_chat
    app = FastAPI()
    app.include_router(api_launcher_web.router)
    client = TestClient(app)
    monkeypatch.setattr(api_launcher_web, '_UPLOAD_DIR', str(tmp_path / 'uploads'))
    attempts = []

    def upload(route):
        attempts.append(route.request.post_data_buffer)
        if len(attempts) == 1:
            route.fulfill(status=503, json={'error': '다시 시도해 주세요'})
            return
        response = client.post('/launcher/upload', params={'name': '전체조판.pdf'},
                               content=route.request.post_data_buffer)
        route.fulfill(status=response.status_code, json=response.json())

    page.route('**/launcher/upload?*', upload)
    phrase = 'The violet clock struck thirteen.'
    with fitz.open() as pdf:
        pdf.new_page().insert_text((72, 72), phrase)
        raw = pdf.tobytes()
    expect(page.locator('#apSend')).to_be_enabled()
    with page.expect_file_chooser() as chosen:
        page.locator('#apAttach').click()
    assert 'application/pdf' in chosen.value.element.get_attribute('accept')
    chosen.value.set_files({'name': '전체조판.pdf', 'mimeType': 'application/pdf', 'buffer': raw})
    expect(page.locator('#apChips')).to_contain_text('전체조판.pdf')
    page.locator('#apSend').click()
    expect(page.locator('#apSessionError')).to_contain_text('다시 시도')
    with page.expect_response('**/chat-sessions/a?*'):
        pass
    expect(page.locator('#apSessionError')).to_contain_text('다시 시도')
    assert not sent
    page.locator('#apSend').click()
    expect(page.locator('#apChips')).to_be_hidden()
    assert attempts == [raw, raw]
    [(path, body)] = sent
    assert path == '/chat-sessions/a/messages' and body['agent_id'] == 'a'
    assert phrase not in body['message'] and body['images'] == []
    assert body['documents'][0]['fileName'] == '전체조판.pdf'
    assert phrase in _process_documents(body['documents'], body['message'])


def click_analysis(page):
    page.locator('#t-manual').click()
    page.locator('#jHeadBtn').click()
    page.locator('#jBody button[onclick="jAnalyze(123)"]').click()


def test_analysis_click_sends_selected_run_once_and_shows_answer(browser_chat):
    page, sent, prompt = browser_chat
    click_analysis(page)
    reply = page.locator('#apMsgs .msg.assistant')
    expect(reply).to_be_visible()
    expect(reply).to_contain_text('응답 완료')
    # 한 차례 더 폴링해도 선택한 주행은 다시 전송되지 않는다.
    with page.expect_response('**/chat-sessions/system?*'):
        pass
    [(path, body)] = sent
    assert path == '/chat-sessions/system/messages'
    assert body['target'] == 'system_ai' and body['message'] == prompt and body['request_id']
    expect(page.locator('#apInput')).to_have_value('')


def test_analysis_draft_cannot_leak_to_agent(browser_chat):
    page, sent, prompt = browser_chat
    held = []
    page.route('**/chat-sessions?target=system_ai', lambda route: held.append(route))
    click_analysis(page)
    expect(page.locator('#apInput')).to_have_value(prompt)
    assert held
    page.evaluate('apExitChat(); apPickAgent(0)')
    held.pop().fulfill(json={'sessions': [{'id': 'system'}]})
    expect(page.locator('#apInput')).to_have_value('')
    page.locator('#apInput').press_sequentially('현재 사용자 메시지')
    page.locator('#apSend').click()
    expect(page.locator('#apMsgs')).to_contain_text('응답 완료')
    assert len(sent) == 1 and sent[0][1].pop('request_id')
    assert sent == [('/chat-sessions/a/messages',
                     {'target':'agent','project_id':'p','agent_id':'a','message':'현재 사용자 메시지','images':[]})]


def test_analysis_has_no_delayed_write_into_next_chat(browser_chat):
    page, sent, prompt = browser_chat
    held = []
    page.route('**/123/analysis-prompt', lambda route: held.append(route))
    click_analysis(page)
    page.locator('#t-autopilot').click()
    page.evaluate('apPickAgent(1)')
    page.locator('#apInput').fill('새 초안')
    with page.expect_response('**/123/analysis-prompt'):
        held.pop().fulfill(json={'prompt': prompt})
    expect(page.locator('#apSessionTitle')).to_have_text('기존 대화')
    expect(page.locator('#apInput')).to_have_value('새 초안')
    assert not sent



def test_sessions_create_resume_reload_and_responsive_layout(browser_chat, tmp_path):
    page,sent,_=browser_chat
    expect(page.locator('#apSessions')).to_be_visible()
    expect(page.locator('#apSend')).to_be_enabled()
    size = page.locator('#apContextSize')
    expect(size).to_have_text('11.7만')
    page.evaluate('apSessionContext.older=true;apSessionControls(apSessionContext)')
    expect(page.locator('#apSessionBar')).not_to_be_visible()
    for width in (390, 320):
        page.set_viewport_size({'width':width,'height':844})
        boxes=[page.locator(selector).bounding_box() for selector in ('#apSessionTitle','#apContextSize','#apSessionOlder','#apHistory','#apSessionNew','#apDictionary')]
        assert max(b['y'] for b in boxes) < min(b['y']+b['height'] for b in boxes)
        assert all(b['x'] >= 0 and b['x']+b['width'] <= width for b in boxes)
    page.locator('#apDictionary').click()
    expect(page.locator('#apDictionaryDialog')).to_be_visible()
    page.locator('#palette').get_by_text('weather',exact=True).click()
    expect(page.locator('#apDictionaryDialog')).not_to_be_visible()
    expect(page.locator('#apInput')).to_have_value('[sense:weather]{} ')
    expect(page.locator('#paletteHome #palette')).to_have_count(1)
    page.locator('#apInput').fill('이전 세션의 질문');page.locator('#apSend').click()
    expect(page.locator('#apMsgs')).to_contain_text('응답 완료')
    page.locator('#apSessionNew').click()
    expect(page.locator('#apSessionTitle')).to_have_text('새 세션')
    expect(size).to_be_hidden()
    expect(page.locator('#apMsgs')).not_to_contain_text('이전 세션의 질문')
    page.locator('#apInput').fill('새 세션의 질문');page.locator('#apSend').click()
    expect(page.locator('#apMsgs')).to_contain_text('응답 완료')
    assert [path for path,_ in sent]==['/chat-sessions/a/messages','/chat-sessions/a1/messages']
    page.locator('#apHistory').click()
    page.locator('#apSessionList').get_by_role('button',name='기존 대화',exact=True).click()
    expect(page.locator('#apMsgs')).to_contain_text('이전 세션의 질문')
    expect(size).to_have_text('11.7만')
    expect(page.locator('#apMsgs')).not_to_contain_text('새 세션의 질문')
    expect(page.locator('#apSessionHistory')).not_to_be_visible()
    page.locator('#apHistory').click()
    page.locator('#apSessionList').get_by_role('button',name='새 세션',exact=True).click()
    page.reload()
    expect(page.locator('#apBrowse')).to_contain_text('프로젝트')
    page.evaluate("async()=>{await apBrowseProject('p');apPickAgent(0)}")
    expect(page.locator('#apMsgs')).to_contain_text('새 세션의 질문')
    page.screenshot(path=str(tmp_path/'remote-mobile-sessions.png'))
    page.set_viewport_size({'width':1280,'height':850})
    page.evaluate('apPickAgent(0)')
    expect(page.locator('#apSessionList')).to_contain_text('2026-10-16')
    menu=page.locator('#apSessions').bounding_box();chat=page.locator('#apMsgs').bounding_box()
    assert menu['y']+menu['height']<=chat['y']
    assert chat['width']>1100
    expect(page.locator('#apSessionHistory')).not_to_be_visible()
    page.screenshot(path=str(tmp_path/'remote-wide-sessions.png'))
    page.locator('#apHistory').click()
    expect(page.locator('#apSessionHistory').get_by_role('searchbox')).to_have_count(0)
    expect(page.locator('#apSessionList button')).to_have_count(2)
    box=page.locator('#apSessionHistory').bounding_box()
    assert box['width'] >= 1000 and box['height'] >= 650
    expect(page.locator('#apSessionArchived')).to_have_count(0)
    page.locator('#apSessionHistory').get_by_role('button',name='새 세션',exact=True).click()
    page.evaluate('apPickSystem()')
    expect(size).to_have_text('8.4만')


def test_late_snapshot_does_not_replace_new_session(browser_chat):
    page,_,_=browser_chat
    expect(page.locator('#apSend')).to_be_enabled()
    held=[]
    page.route('**/chat-sessions/a?*',lambda route:held.append(route))
    page.evaluate('void apSessionSnapshot(apSessionContext,apSessionContext.id)')
    page.locator('#apSessionNew').click()
    expect(page.locator('#apSessionTitle')).to_have_text('새 세션')
    assert held
    for route in held:
        route.fulfill(content_type='application/json',body=json.dumps({'messages':[{'id':'1','role':'assistant','content':'늦은 이전 응답','images':[]}],'has_older':False,'turn':None,'events':[]}))
    page.evaluate('void 0')
    expect(page.locator('#apMsgs')).not_to_contain_text('늦은 이전 응답')
    assert page.evaluate('apSessionContext.id')=='a1'

def test_chat_poll_recovers_while_visiting_cockpit(browser_chat):
    page, _, _ = browser_chat
    expect(page.locator('#apSend')).to_be_enabled()
    error = page.locator('#apSessionError')
    page.route('**/chat-sessions/a?*', lambda route: route.abort())
    expect(error).to_have_text('Failed to fetch')
    page.locator('#t-manual').click()
    page.unroute('**/chat-sessions/a?*')
    expect(error).to_have_text('')
    page.locator('#t-autopilot').click()
    expect(error).to_be_hidden()
    expect(page.locator('#apSend')).to_be_enabled()


def test_initial_list_recovers_and_opens_saved_chat(browser_chat):
    page, _, _ = browser_chat
    expect(page.locator('#apSend')).to_be_enabled()
    page.route('**/chat-sessions?*', lambda route: route.abort())
    page.evaluate('apPickAgent(0)')
    error = page.locator('#apSessionError')
    expect(error).to_have_text('Failed to fetch')
    page.unroute('**/chat-sessions?*')
    expect(page.locator('#apSessionTitle')).to_have_text('기존 대화')
    expect(page.locator('#apSend')).to_be_enabled()
    expect(error).to_be_hidden()


def test_late_poll_failure_is_scoped_to_selected_session(browser_chat):
    page, _, _ = browser_chat
    expect(page.locator('#apSend')).to_be_enabled()
    held = []
    page.route('**/chat-sessions/a?*', lambda route: held.append(route))
    with page.expect_request('**/chat-sessions/a?*'):
        pass
    page.locator('#apSessionNew').click()
    expect(page.locator('#apSessionTitle')).to_have_text('새 세션')
    assert held
    # The next poll starts only after the old request's catch handler returns.
    with page.expect_request('**/chat-sessions?*'):
        held[0].abort()
    expect(page.locator('#apSessionError')).to_be_hidden()


def test_switching_running_session_keeps_run_and_cancel_scoped(browser_chat):
    page,sent,_=browser_chat
    page.locator('#apInput').fill('계속 실행');page.locator('#apSend').click()
    expect(page.locator('#apSessionStop')).to_be_visible()
    expect(page.locator('#apSend')).to_be_disabled()
    page.locator('#apSessionNew').click()
    expect(page.locator('#apSessionTitle')).to_have_text('새 세션')
    expect(page.locator('#apSessionStop')).to_be_hidden()
    expect(page.locator('#apSend')).to_be_enabled()
    page.locator('#apHistory').click()
    page.locator('#apSessionList').get_by_role('button',name='기존 대화',exact=True).click()
    expect(page.locator('#apMsgs')).to_contain_text('진행 중인 답변')
    page.locator('#apSessionStop').click()
    expect(page.locator('#apSessionStop')).to_be_hidden()
    expect(page.locator('#apSend')).to_be_enabled()
    assert len(sent)==1


def test_new_session_during_initial_list_load_keeps_user_selection(browser_chat):
    page,_,_=browser_chat
    expect(page.locator('#apSend')).to_be_enabled()
    held=[];created=[]
    page.route('**/chat-sessions?*',lambda route:held.append(route))
    page.route('**/chat-sessions',lambda route:created.append(route))
    page.evaluate('apPickAgent(0)')
    page.locator('#apSessionNew').click()
    for _ in range(200):     # 누른 뒤 요청이 가로채지기까지는 한 박자가 있다 — 바로 단정하면 부하에서 빈다
        if held and created:break
        page.wait_for_timeout(25)
    assert held and created
    for route in held:
        route.fulfill(content_type='application/json',body=json.dumps({'sessions':[
            {'id':'a','title':'기존 대화','archived':0}]}))
    page.evaluate('void 0')
    for route in created:route.fallback()
    expect(page.locator('#apSessionTitle')).to_have_text('새 세션')
    assert page.evaluate('apSessionContext.id')=='a1'


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__]))
