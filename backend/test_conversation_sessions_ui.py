"""실제 React 화면: 세션 전환·진행 중 새 대화·재접속·기존 연구 연결 유지."""
import json
import os
from pathlib import Path
import socket
import subprocess
import time
from urllib.parse import urlparse, parse_qs
from urllib.request import urlopen

import pytest


@pytest.mark.system
def test_session_workspace_in_browser(tmp_path):
    from playwright.sync_api import sync_playwright, expect
    root = Path(__file__).resolve().parents[1]
    vite = root / 'frontend/node_modules/.bin/vite'
    if not vite.exists():
        pytest.skip('frontend dependencies are not installed')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    log = (tmp_path/'vite.log').open('w')
    server = subprocess.Popen([str(vite), '--host', '127.0.0.1', '--port', str(port)],
                              cwd=root/'frontend', stdout=log, stderr=subprocess.STDOUT)
    items = [{'id':'old','title':'회의 준비','archived':0,'running':0,'updated_at':'2026-10-15T01:00:01Z'}]
    records = {'old':[{'id':'51','role':'user','content':'지난 회의의 결정은 보존해줘.', 'timestamp':'2026-10-14T17:00:00Z','images':[]},
                      {'id':'52','role':'assistant','content':'**결정 사항**을 보존했습니다.', 'timestamp':'2026-10-15T01:00:01Z','images':[]}]}
    records['old'] = [{'id':str(i),'role':'user','content':f'오래된 대화 {i}',
        'timestamp':f'2026-10-{13 if i <= 2 else 14}T01:00:00Z','images':[]} for i in range(1,51)] + records['old']
    turns, sent, steering, steer_requests = {}, [], {}, []
    panels = {}
    events = {}
    research_answers = []
    steering_mode = {'reject': False, 'drop': False}
    def api(route):
        request = route.request
        path = urlparse(request.url).path
        body = request.post_data_json if request.post_data else {}
        result = {}
        if path == '/ibl/execute' and body.get('inputs', {}).get('project_ref') == 'research-fixture':
            inputs = body['inputs']
            if inputs['op'] == 'thread_send':
                research_answers.append(inputs)
                result = {'success': True, 'steered': True}
            elif inputs['op'] == 'thread_messages':
                message = dict(id=1, role='assistant', status='running', content='조사 중', attachments=[],
                               run_id='run', message_time='2026-10-16T01:00:00Z')
                if not research_answers:
                    message.update(async_question_id='question-research',
                                   questions=[{'question':'기간은?', 'options':[{'label':'지난달'}]}])
                result = {'success': True, 'active_run':'run', 'items':[message]}
        elif path == '/chat-sessions':
            if request.method == 'POST':
                item = next((i for i in items if not records[i['id']] and i['id'] not in turns), None)
                if item is None:
                    item = {'id':f'new{len(items)}','title':'새 세션','archived':0,'running':False,'updated_at':'2026-10-16T01:00:00Z'}
                    items.insert(0,item); records[item['id']] = []
                result = item
            else: result = {'sessions':items}
        elif path.startswith('/chat-sessions/'):
            sid = path.split('/')[2]
            if path.endswith('/messages'):
                sent.append((sid,body['message']))
                records[sid].append({'id':str(10+len(sent)),'role':'user','content':body['message'], 'timestamp':'2026-10-15T02:00:00Z','images':[]})
                turns[sid]={'id':('turn-' if len(sent) == 1 else f'turn{len(sent)}-')+sid,'state':'running','stream_content':'진행 중인 답변'}
                next(i for i in items if i['id']==sid).update(running=True,title=body['message'])
                result={'session_id':sid,'turn_id':turns[sid]['id']}
            elif path.endswith('/steer'):
                steer_requests.append((sid, body))
                result = {'accepted': not steering_mode['reject'], 'reason': '실행이 종료되어 접수하지 않았습니다.'}
                rows = steering.setdefault(sid, [])
                prior = next((r for r in rows if r['request_id'] == body['request_id']), None)
                if result['accepted'] and not prior:
                    rows.append({'id':str(len(rows)), 'request_id':body['request_id'],
                                 'turn_id':body['turn_id'], 'instruction':body['message'],
                                 'timestamp':'2026-10-15T02:01:00Z'})
                if steering_mode['drop']:
                    steering_mode['drop'] = False
                    turns[sid]['state'] = 'completed'
                    next(i for i in items if i['id'] == sid)['running'] = False
                    route.abort('failed')
                    return
            elif path.endswith('/cancel'):
                turns[sid]['state']='cancelled';next(i for i in items if i['id']==sid)['running']=False
                result={'cancelled':True}
            elif request.method == 'PATCH':
                item=next(i for i in items if i['id']==sid); item.update({k:v for k,v in body.items() if k in ('title','archived')});result=item
            else:
                before=int(parse_qs(urlparse(request.url).query).get('before',['999999'])[0])
                rows=[r for r in records[sid] if int(r['id']) < before]
                result={'messages':rows[-50:],'has_older':len(rows)>50,'events':events.get(sid, []), 'turn':turns.get(sid),'panels':panels.get(sid, {}),
                        'steering':steering.get(sid, [])}
        route.fulfill(status=200,content_type='application/json',body=json.dumps(result),headers={'Access-Control-Allow-Origin':'*','Access-Control-Allow-Headers':'*'})
    try:
        for _ in range(100):
            try:
                with urlopen(url,timeout=1): break
            except Exception:
                if server.poll() is not None: pytest.fail((tmp_path/'vite.log').read_text())
                time.sleep(.1)
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True)
            try:
                context=browser.new_context(viewport={'width':1280,'height':900},timezone_id='Asia/Seoul')
                page=context.new_page()
                errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
                page.route('http://127.0.0.1:8765/**',api)
                # Reproduce a long-lived Vite server serving the pre-session catalog.
                stale_catalog=json.loads((root/'frontend/i18n/catalog.json').read_text())
                stale_catalog['messages']={k:v for k,v in stale_catalog['messages'].items()
                    if not any(name in v.get('context','') for name in ('SessionWorkspace.tsx','SessionHistory.tsx'))}
                page.route('**/i18n/catalog.json*',lambda route:route.fulfill(
                    content_type='application/javascript',body='export default '+json.dumps(stale_catalog)))
                page.goto(url+'/#/system-ai')
                expect(page.get_by_text('지난 회의의 결정은 보존해줘.',exact=True)).to_be_visible()
                expect(page.get_by_role('complementary',name='대화 세션')).to_have_count(0)
                textbox=page.locator('textarea').last
                menu=page.get_by_label('대화 세션 메뉴').bounding_box()
                assert menu['y']+menu['height'] <= textbox.bounding_box()['y']
                for width in (1280, 390, 320):
                    page.set_viewport_size({'width':width,'height':850})
                    header=page.locator('.chat-header:visible')
                    expect(header).not_to_contain_text('IndieBiz OS 도우미')
                    assert header.bounding_box()['height'] <= 44
                    controls=[header.get_by_text('회의 준비',exact=True),header.get_by_role('button',name='이전 대화 읽기',exact=True),header.get_by_role('button',name='히스토리',exact=True),header.get_by_role('button',name='새 세션',exact=True),header.get_by_role('button',name='IBL 사전',exact=True)]
                    boxes=[control.bounding_box() for control in controls]
                    assert max(b['y'] for b in boxes) < min(b['y']+b['height'] for b in boxes)
                    assert all(b['x'] >= 0 and b['x']+b['width'] <= width for b in boxes)
                page.set_viewport_size({'width':1280,'height':850})
                page.get_by_role('button',name='새 세션',exact=True).click()
                expect(page.get_by_text('지난 회의의 결정은 보존해줘.',exact=True)).not_to_be_visible()
                page.get_by_role('button',name='새 세션',exact=True).click()
                page.get_by_role('button',name='히스토리',exact=True).click()
                expect(page.get_by_role('dialog',name='대화 히스토리').get_by_role('button',name='새 세션',exact=True)).to_have_count(1)
                page.get_by_role('dialog',name='대화 히스토리').get_by_role('button',name='새 세션',exact=True).click()
                textbox.fill('새 주제 조사');textbox.press('Enter')
                expect(page.get_by_text('진행 중인 답변',exact=False)).to_be_visible()
                assert sent == [('new1','새 주제 조사')]
                panels['new1'] = {'todo': {'session_id': 'new1', 'turn_id': 'previous-turn', 'revision': 0,
                    'todos': [{'content': '옛 완료 목록', 'activeForm': '옛 작업 중', 'status': 'completed'}]}}
                page.reload()
                expect(page.get_by_text('진행 중인 답변',exact=False)).to_be_visible()
                expect(page.get_by_text('옛 완료 목록',exact=True)).to_have_count(0)
                panels['new1']['todo'].update(turn_id='turn-new1', todos=[
                    {'content': '이번 요청 목록', 'activeForm': '이번 요청 처리 중', 'status': 'in_progress'}])
                expect(page.get_by_text('이번 요청 처리 중',exact=True)).to_be_visible()
                expect(textbox).to_be_enabled()
                textbox.fill('국내 자료만 사용해줘');textbox.press('Enter')
                expect(textbox).to_have_value('')
                expect(page.get_by_text('국내 자료만 사용해줘',exact=True)).to_be_visible()
                assert steer_requests[-1][0] == 'new1'
                assert steer_requests[-1][1]['turn_id'] == 'turn-new1'
                assert len(sent) == 1
                expect(page.get_by_text('이번 요청 처리 중',exact=True)).to_be_visible()
                steering_mode['reject'] = True
                textbox.fill('거절되어도 보존할 입력');textbox.press('Enter')
                expect(page.get_by_text('실행이 종료되어 접수하지 않았습니다.',exact=True)).to_be_visible()
                expect(textbox).to_have_value('거절되어도 보존할 입력')
                assert len(steering['new1']) == 1
                steering_mode['reject'] = False
                textbox.fill('')
                page.get_by_role('button',name='새 세션',exact=True).click()
                expect(page.get_by_text('진행 중인 답변',exact=False)).not_to_be_visible()
                assert turns['new1']['state']=='running'
                page.get_by_role('button',name='히스토리',exact=True).click()
                page.get_by_role('button',name='새 주제 조사 진행 중').click()
                expect(page.get_by_text('진행 중인 답변',exact=False)).to_be_visible()
                page.reload()
                expect(page.get_by_text('진행 중인 답변',exact=False)).to_be_visible()
                expect(page.get_by_text('이번 요청 처리 중',exact=True)).to_be_visible()
                expect(page.get_by_text('국내 자료만 사용해줘',exact=True)).to_have_count(1)
                # 두 번째 창에도 같은 접수 기록이 보이며 다른 새 작업을 만들지 않는다.
                second = page.context.new_page()
                second.route('http://127.0.0.1:8765/**', api)
                second.goto(url+'/#/system-ai')
                expect(second.get_by_text('국내 자료만 사용해줘',exact=True)).to_be_visible()
                second.locator('textarea').last.fill('출처도 표시해줘')
                second.locator('textarea').last.press('Enter')
                expect(page.get_by_text('출처도 표시해줘',exact=True)).to_be_visible()
                assert len(sent) == 1
                second.close()
                events['new1'] = [{'type':'async_question','request_id':'question-a','turn_id':'turn-new1',
                                   'questions':[{'question':'표시 방식은?', 'options':[{'label':'각주'}]}]}]
                page.get_by_label('각주', exact=True).check()
                page.get_by_role('button',name='응답 제출').click()
                expect(page.get_by_text('[질문 답변]',exact=False)).to_have_count(1)
                assert steer_requests[-1][1]['request_id'] == 'question-a'
                assert steer_requests[-1][1]['message'] == '[질문 답변]\n표시 방식은?\n각주'
                events['new1'].append({'type':'handoff.steer.accepted','source':'user',**steering['new1'][-1]})
                expect(page.get_by_role('button',name='응답 제출')).to_have_count(0)
                expect(page.get_by_text('[질문 답변]',exact=False)).to_have_count(1)
                # 접수 뒤 HTTP 응답만 유실되고 실행까지 끝나도 원래 신원으로 확인한다.
                steering_mode['drop'] = True
                textbox.fill('결론은 세 줄로');textbox.press('Enter')
                expect(page.get_by_title('작업 중단')).to_have_count(0)
                expect(textbox).to_have_value('결론은 세 줄로')
                lost_request = steer_requests[-1]
                textbox.press('Enter')
                expect(textbox).to_have_value('')
                assert steer_requests[-1] == lost_request
                assert len(sent) == 1
                expect(page.get_by_text('결론은 세 줄로',exact=True)).to_have_count(1)
                page.reload()
                expect(page.get_by_text('결론은 세 줄로',exact=True)).to_have_count(1)
                # 완료/미완료에 무관하게 다음 요청에 이전 패널을 다시 붙이지 않는다.
                textbox.fill('다음 요청');textbox.press('Enter')
                expect(page.get_by_text('진행 중인 답변',exact=False)).to_be_visible()
                expect(page.get_by_text('이번 요청 처리 중',exact=True)).not_to_be_visible()
                page.reload()
                expect(page.get_by_text('진행 중인 답변',exact=False)).to_be_visible()
                expect(page.get_by_text('이번 요청 처리 중',exact=True)).not_to_be_visible()
                page.get_by_role('button',name='히스토리',exact=True).click()
                page.get_by_role('button',name='회의 준비',exact=True).click()
                expect(page.get_by_text('지난 회의의 결정은 보존해줘.',exact=True)).to_be_visible()
                expect(page.get_by_text('0',exact=True)).to_have_count(0)
                expect(page.locator('[data-message-day="2026-10-14"]')).to_be_visible()
                expect(page.locator('[data-message-day="2026-10-15"]:visible')).to_have_count(1)
                expect(page.locator('[data-message-day="2026-10-13"]')).to_have_count(0)
                page.get_by_role('button',name='이전 대화 읽기',exact=True).click()
                expect(page.get_by_text('오래된 대화 1',exact=True)).to_be_visible()
                expect(page.locator('[data-message-day="2026-10-13"]')).to_be_visible()
                expect(page.get_by_role('button',name='이전 대화 읽기',exact=True)).to_have_count(0)
                items.append({'id':'archived','title':'과거 기록','archived':1,'updated_at':'2026-10-10T01:00:00Z'})
                records['archived']=[{'id':'100','role':'user','content':'보관한 대화 원문','timestamp':'2026-10-10T01:00:00Z','images':[]}]
                page.get_by_role('button',name='히스토리',exact=True).first.click()
                history=page.get_by_role('dialog',name='대화 히스토리')
                expect(history.locator('[data-session-day="2026-10-10"]')).to_be_visible()
                for width in (1280, 390, 320):
                    page.set_viewport_size({'width':width,'height':850})
                    box=history.bounding_box()
                    assert abs(box['x'] + box['width']/2 - width/2) < 2
                    assert min(1000, width * .90) <= box['width'] <= width
                    assert 650 <= box['height'] <= 850
                page.set_viewport_size({'width':1280,'height':850})
                expect(history.locator('button[title]')).to_have_count(0)
                expect(history.get_by_text('0', exact=True)).to_have_count(0)
                expect(history.get_by_role('searchbox')).to_have_count(0)
                page.screenshot(path=str(tmp_path/'session-history.png'))
                expect(history.get_by_role('button',name='회의 준비')).to_be_visible()
                history.get_by_role('button',name='과거 기록',exact=True).click()
                expect(history).to_have_count(0)
                expect(page.get_by_text('보관한 대화 원문',exact=True)).to_be_visible()
                expect(page.get_by_text('보관된 세션입니다. 복원 후 이어갈 수 있습니다.')).to_have_count(0)
                page.reload()
                expect(page.get_by_text('보관한 대화 원문',exact=True)).to_be_visible()
                textbox.fill('이 대화에서 계속');textbox.press('Enter')
                expect(page.get_by_text('진행 중인 답변',exact=False)).to_be_visible()
                assert sent[-1] == ('archived', '이 대화에서 계속')
                page.get_by_role('button',name='히스토리',exact=True).first.click()
                history.get_by_role('button',name='회의 준비',exact=True).click()
                expect(page.get_by_text('지난 회의의 결정은 보존해줘.',exact=True)).to_be_visible()
                # The production display compiler and live loader preserve the hook owner.
                payload = json.loads(subprocess.check_output(['node', 'frontend/scripts/owner-display.mjs'], cwd=root))
                import hashlib
                payload['code'] = payload['code'].replace('chat-header ', 'chat-header display-updated ').replace('pageSize:50', 'pageSize:25')
                payload['version'] = hashlib.sha256(json.dumps({k:v for k,v in payload.items() if k != 'version'}, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
                textbox.fill('모듈 교체 중인 초안')
                textbox.evaluate("el=>{window.savedInput=el;el.focus();el.setSelectionRange(2,5)}")
                commands_before = list(sent)
                page.evaluate("async value => { const m=await import('/src/lib/owner-display.ts');await m.applyOwnerDisplay(value); }", payload)
                expect(page.locator('.chat-header.display-updated:visible')).to_have_count(1)
                assert page.evaluate('getConversation().pageSize') == 25
                assert textbox.evaluate("el=>savedInput===el")
                expect(textbox).to_have_value('모듈 교체 중인 초안')
                assert page.evaluate('savedInput.selectionStart') == 2
                assert sent == commands_before
                broken = dict(payload, code='throw Error("failed display")')
                broken['version'] = hashlib.sha256(json.dumps({k:v for k,v in broken.items() if k != 'version'}, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
                assert page.evaluate("async value => { try { await (await import('/src/lib/owner-display.ts')).applyOwnerDisplay(value); return false; } catch { return true; } }", broken)
                expect(textbox).to_have_value('모듈 교체 중인 초안')
                errors[:] = [e for e in errors if 'failed display' not in e]
                page.screenshot(path=str(tmp_path/'system-ai-sessions.png'))
                # Reuse the real React component with project/research adapters, not a copied UI.
                page.evaluate("""async () => {
                  const React = (await import('/node_modules/.vite/deps/react.js')).default;
                  const {createRoot} = (await import('/node_modules/.vite/deps/react-dom_client.js')).default;
                  const {ChatView} = await import('/src/components/chat/ChatView.tsx');
                  document.getElementById('root').style.display='none';
                  const mount=document.createElement('div'); document.body.append(mount);
                  window.fixtureRoot=createRoot(mount);window.fixtureReact=React;window.fixtureChat=ChatView;
                  fixtureRoot.render(React.createElement('div',{style:{display:'flex',height:'800px'}},
                    React.createElement('aside',{style:{width:'240px'}},'에이전트 목록',React.createElement('div',{id:'project-sessions',style:{height:'650px'}})),
                    React.createElement(ChatView,{chatTarget:{type:'agent',projectId:'fixture',agent:{id:'a',name:'자료 정리',ai:{model:'test'}}},layout:'fullpage'})));
                }""")
                expect(page.locator('#project-sessions')).to_be_empty()
                expect(page.get_by_role('button',name='새 세션',exact=True)).to_be_visible()
                page.screenshot(path=str(tmp_path/'project-agent-sessions.png'))
                page.evaluate("""() => {
                  fixtureRoot.render(fixtureReact.createElement(fixtureChat,{chatTarget:{type:'session',id:'research-topic',title:'연구 주제'},
                    session:{messages:[{id:'r1',role:'assistant',content:'이 주제의 자료와 분석',timestamp:new Date()}],loading:false,
                    questions:[{header:'요청',question:'어떻게 할까요?',options:[]}],
                    loadOlder:async()=>{},send:async text=>{window.fixtureReply=text;return true},cancel:async()=>{}}}));
                }""")
                expect(page.get_by_text('이 주제의 자료와 분석',exact=True)).to_be_visible()
                page.get_by_label('어떻게 할까요?').fill('작성만 해주세요')
                page.get_by_role('button', name='응답 제출').click()
                assert '어떻게 할까요?\n작성만 해주세요' in page.evaluate('fixtureReply')
                expect(page.get_by_role('complementary',name='대화 세션')).to_have_count(0)
                expect(page.get_by_role('button',name='새 세션',exact=True)).not_to_be_visible()
                page.evaluate("""async () => {
                  const {useResearchSession}=await import('/src/components/research/useResearchSession.ts');
                  const changed=()=>{};
                  function Topic(){
                    const session=useResearchSession('research-fixture','topic',true,changed);
                    return fixtureReact.createElement(fixtureChat,{chatTarget:{type:'session',id:'topic',title:'연구 주제'},session});
                  }
                  fixtureRoot.render(fixtureReact.createElement(Topic));
                }""")
                page.get_by_label('지난달', exact=True).check(timeout=10000)
                page.get_by_role('button',name='응답 제출').click()
                expect(page.get_by_role('button',name='응답 제출')).to_have_count(0)
                assert len(research_answers) == 1
                assert research_answers[0]['request_id'] == 'question-research'
                assert research_answers[0]['thread_ref'] == 'topic'
                assert research_answers[0]['message'] == '[질문 답변]\n기간은?\n지난달'
            finally: browser.close()
    finally:
        server.terminate()
        try: server.wait(timeout=10)
        except subprocess.TimeoutExpired: server.kill();server.wait()
        log.close()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
