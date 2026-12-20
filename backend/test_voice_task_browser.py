"""등록부터 재접속까지 실제 회원 화면과 서명된 API. 모델만 대역이다."""
import asyncio

import pytest
from test_member_talk import hub, enrollment  # noqa: F401


@pytest.mark.system
def test_member_status_after_reload(hub, monkeypatch):
    asyncio.run(_member_status_after_reload(hub, monkeypatch))


async def _member_status_after_reload(hub, monkeypatch):
    from playwright.async_api import async_playwright, expect
    from member_session import MemberSessionManager
    import launcher_chat_voice
    import member_talk
    from member_talk_page import talk_html
    from surface_assets import source_build
    from urllib.parse import urlsplit
    import threading

    calls, errors, images, uploads, submissions = [], [], [], [], []
    lose_receipt = False
    release = threading.Event()
    answer = '분석 결과 ' + '긴 내용 ' * 180 + '기존 배송비 조건'

    class Manager:
        def turn(self, *args, **kwargs):
            calls.append(args[4])
            images.append(kwargs.get('images', []))
            if args[4] == '분석 요청':
                import conversation_sessions as sessions
                import member_home
                event = kwargs['on_event']
                store = sessions.SessionStore(member_home.database(args[0]), None, 'member')
                binding = store.begin_request(store.create()['id'], turn_id=event.turn_id)[0]
                with sessions.scope(binding):
                    event({'type': 'text', 'content': '비용을 살펴봅니다.'})
                    event({'type': 'tool_start', 'name': 'read'})
                    event({'type': 'text', 'content': '기존 배송비 조건'})
                    event({'type': 'tool_start', 'name': 'read'})
                    release.wait(18)
                store.finish(binding)
            if args[4] == '날짜 정하기':
                return dict(success=True, input_required='언제가 좋을까요?', response='언제가 좋을까요?')
            if args[4] == '방법 정하기':
                return dict(success=True, input_required='어떻게 할까요?', response='어떻게 할까요?',
                            questions=[{'question':'어떻게 할까요?', 'options':[{'label':'유지'}, {'label':'변경'}]}])
            release.wait(12)
            return {'success':True,'response':answer if args[4]=='분석 요청' else '답변 '+args[4]}

        def close(self, *args):
            release.set()

    async def classify(text, context, turn, *, active_request=""):
        assert text != '천오프 거리는 어때?', '완료 후 글은 의도 분류 대상이 아니다'
        if text == '아니야, 백화야 백화':
            assert active_request == '액화란 노래를 틀어줘' and turn and '액화' in context
            return {'kind': 'replace', 'message': '백화라는 노래를 틀어줘'}
        if text == '? 아파트 가격 한빛주공아파트':
            assert active_request == '한빗 주공아파트 일단지 가격 알려줘'
            return {'kind': 'replace', 'message': '한빛주공아파트 일단지 가격 알려줘'}
        if text == '이 사진도 봐줘':
            assert not active_request
        return {'kind':'status' if text=='하고 있어?' else 'new','message':text}

    manager = Manager()
    monkeypatch.setattr(MemberSessionManager, '_instance', manager)
    monkeypatch.setattr(MemberSessionManager,'instance',classmethod(lambda cls:manager))
    monkeypatch.setattr(launcher_chat_voice,'classify',classify)
    with source_build():
        html = talk_html()

    async def respond(route):
        nonlocal lose_receipt
        req = route.request
        path = urlsplit(req.url).path
        if path == '/m/talk':
            return await route.fulfill(content_type='text/html', body=html)
        if path.endswith('/voice'):
            return await route.fulfill(json={'sdp': 'mock'})
        if path.endswith('/voice-config'):
            return await route.fulfill(json={'provider':'openai'})
        if req.method != 'POST':
            return await route.abort()
        headers = {k:v for k,v in req.headers.items() if k.startswith('x-member-') or k=='content-type'}
        # 상태 조회는 다음 메시지가 도착할 때까지 열려 있을 수 있다.
        # 동기 TestClient가 브라우저의 다른 요청 처리까지 막지 않도록 한다.
        result = await asyncio.to_thread(hub.post, path, headers=headers, content=req.post_data_buffer)
        if path.endswith('/enroll'):
            enrollment.approve(result.json()['request_id'])
        if path.endswith('/upload'):
            uploads.append(result.json()['path'])
        if path.endswith('/messages'):
            submissions.append(req.post_data_json['request_id'])
            if lose_receipt:
                lose_receipt = False
                return await route.abort()
        await route.fulfill(status=result.status_code, content_type='application/json',body=result.content)

    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            page = await browser.new_page(service_workers='block')
            page.on('pageerror',lambda error:errors.append(str(error)))
            await page.route('**/*',respond)
            await page.goto('https://member.test/m/talk')
            await page.fill('#enrollName','테스트')
            await page.click('#enrollButton')
            await page.fill('#message','분석 요청')
            await page.click('#sendButton')
            await expect(page.locator('#log')).to_contain_text('중단')
            interim = page.locator('.agent.interim')
            await expect(interim).to_have_text(['비용을 살펴봅니다.', '기존 배송비 조건'])
            await page.reload()
            await expect(page.locator('#log')).to_contain_text('분석 요청')
            await expect(interim).to_have_text(['비용을 살펴봅니다.', '기존 배송비 조건'])
            await page.fill('#message','하고 있어?')
            await page.click('#sendButton')
            await expect(page.locator('#log')).to_contain_text('작업 중입니다')
            assert calls == ['분석 요청']
            release.set()
            await expect(page.locator('.bubble.agent')).to_have_text(['비용을 살펴봅니다.', answer])
            member_talk.TURNS.clear()
            await page.reload()
            await expect(page.locator('#log')).to_contain_text('기존 배송비 조건')
            await page.fill('#message','천오프 거리는 어때?')
            await page.click('#sendButton')
            await expect(page.locator('.bubble.agent')).to_have_text(
                ['비용을 살펴봅니다.', answer, '답변 천오프 거리는 어때?'])
            await page.reload()
            await expect(page.locator('#log')).to_contain_text('답변 천오프 거리는 어때?')
            assert calls == ['분석 요청', '천오프 거리는 어때?'] and not errors
            calls.clear()
            await page.click('#newTalk')
            await page.reload()
            await expect(page.locator('#message')).to_be_visible()
            await expect(page.locator('.bubble.agent')).to_have_count(0)
            assert not calls and not errors

            release.clear()
            for text in ('첫째', '둘째', '셋째'):
                await page.fill('#message',text)
                await page.click('#sendButton')
                await expect(page.locator('#message')).to_have_value('')
            await expect(page.locator('#log')).to_contain_text('대기 2')
            release.set()
            await expect(page.locator('.bubble.agent')).to_have_text(
                ['답변 첫째','답변 둘째','답변 셋째'],timeout=12000)
            assert calls==['첫째','둘째','셋째'] and not errors
            # 실제 서명·접수·추적을 거친다. 마이크와 WebRTC 서버는 위임 사건으로 대신한다.
            await page.click('#newTalk')
            release.clear()
            await page.evaluate("""() => {
              navigator.mediaDevices.getUserMedia = async () => ({getTracks:()=>[]});
              window.RTCPeerConnection = class {
                iceGatheringState = 'complete';
                createDataChannel() {
                  return window.channel = {readyState:'open', send(){}, close(){}};
                }
                createOffer() {return {sdp:'offer'};}
                setLocalDescription(offer) {this.localDescription = offer;}
                setRemoteDescription() {emit({type:'session.started'});}
                getStats() {return [];}
                close() {}
              };
              window.emit = value => channel.onmessage({data:JSON.stringify(value)});
              window.speak = (text,start) => {
                emit({type:'session.input_transcript.delta',delta:text,start_ms:start,end_ms:start+300});
                emit({type:'session.delegation.created',offset_ms:start+350,
                  delegation:{id:'call-'+start,target:'client'}});
              };
            }""")
            await page.click('#voice')
            await expect(page.locator('#voiceStatus')).to_contain_text('듣고 있습니다')
            await page.evaluate("speak('액화란 노래를 틀어줘',100)")
            await expect(page.locator('#log')).to_contain_text('중단')
            await page.evaluate("speak('아니야, 백화야 백화',2000)")
            await expect(page.locator('#log')).to_contain_text('정정한 요청을 접수')
            await expect(page.locator('.bubble.agent')).to_have_text(['답변 백화라는 노래를 틀어줘'])
            assert calls[3:] == ['액화란 노래를 틀어줘', '백화라는 노래를 틀어줘'] and not errors

            # 직전 대화가 있어도 선택한 사진·파일은 음성 질문에 한 번만 보낸다.
            await page.set_viewport_size({'width': 360, 'height': 740})
            await page.click('#voice')
            await page.fill('#message', '쓰던 글')
            await _pick(page, '사진 촬영', 'takePhoto', await _photo(page))
            await _pick(page, '파일 선택', 'attachFile',
                        {'name': 'list.txt', 'mimeType': 'text/plain', 'buffer': b'item'})
            await expect(page.locator('#chips span')).to_have_count(2)
            await page.click('#voice')
            await expect(page.locator('#voiceStatus')).to_contain_text('듣고 있습니다')
            async with page.expect_response('**/voice-intent'):
                await page.evaluate("speak('하고 있어?',4000)")
            await expect(page.locator('#chips span')).to_have_count(2)
            assert not uploads
            lose_receipt = True
            await page.evaluate("speak('이런 걸 살려면 어디서 사지? 얼마나 해',6000)")
            await expect(page.locator('#log')).to_contain_text('서버에 연결하지 못했습니다')
            await expect(page.locator('#chips span')).to_have_count(2)
            await page.evaluate("speak('이런 걸 살려면 어디서 사지? 얼마나 해',8000)")
            await expect(page.locator('#chips')).to_be_hidden()
            await expect(page.locator('#log .shots img')).to_have_count(1)
            await expect(page.locator('#message')).to_have_value('쓰던 글')
            await expect(page.locator('.bubble.agent')).to_have_count(2)
            assert len(calls) == 6 and len(uploads) == 1
            assert submissions[-1] == submissions[-2] and submissions[-1].startswith('voice-')
            assert calls[-1].startswith('이런 걸 살려면 어디서 사지? 얼마나 해\n')
            assert '사진 1:' in calls[-1] and '파일: ' + uploads[0] in calls[-1]
            assert len(images[-1]) == 1 and images[-1][0]['media_type'] == 'image/jpeg'
            assert images[-1][0]['base64'].startswith('/9j/')
            await page.evaluate("speak('다음 질문',10000)")
            await expect(page.locator('.bubble.agent')).to_have_count(3)
            assert calls[-1] == '다음 질문' and not images[-1]

            # 갤러리 사진을 글로 보낼 때와 대화 전환 때도 첨부가 남지 않는다.
            await _pick(page, '갤러리', 'gallery', await _photo(page))
            await page.click('#sendButton')
            await expect(page.locator('.bubble.agent')).to_have_count(4)
            assert calls[-1].startswith('쓰던 글\n') and len(images[-1]) == 1

            # 실행 중 추가한 사진은 앞 작업을 교체하지 않고 질문과 함께 대기한다.
            release.clear()
            await page.evaluate("speak('먼저 조사해 줘',12000)")
            await expect(page.get_by_role('button', name='중단', exact=True)).to_be_visible()
            await _pick(page, '갤러리', 'gallery', await _photo(page))
            await page.evaluate("speak('이 사진도 봐줘',14000)")
            await expect(page.locator('#log')).to_contain_text('후속 요청을 저장했습니다')
            await expect(page.locator('#chips')).to_be_hidden()
            release.set()
            await expect(page.locator('.bubble.agent')).to_have_count(6, timeout=10000)
            assert calls[-2] == '먼저 조사해 줘' and calls[-1].startswith('이 사진도 봐줘\n')
            assert not images[-2] and len(images[-1]) == 1

            # 분류를 기다리는 동안 뺀 사진이 몰래 전송되거나 질문만 접수되지 않는다.
            await _pick(page, '갤러리', 'gallery', await _photo(page))
            await page.evaluate("""() => {
                speak('이건 뭐야?',16000);
                document.querySelector('#chips button').click();
            }""")
            await expect(page.locator('#log')).to_contain_text('첨부가 바뀌었습니다')
            assert calls[-1].startswith('이 사진도 봐줘\n')
            await _pick(page, '갤러리', 'gallery', await _photo(page))
            await page.click('#newTalk')
            await expect(page.locator('#chips')).to_be_hidden()
            # ‘아니’ 없이 명칭만 정정해도 앞 턴이 끝날 때까지 대기하지 않는다.
            release.clear()
            await page.click('#voice')
            await expect(page.locator('#voiceStatus')).to_contain_text('듣고 있습니다')
            await page.evaluate("speak('한빗 주공아파트 일단지 가격 알려줘',100)")
            await expect(page.get_by_role('button', name='중단', exact=True)).to_be_visible()
            await page.evaluate("speak('? 아파트 가격 한빛주공아파트',3000)")
            await expect(page.locator('#log')).to_contain_text('정정한 요청을 접수')
            await expect(page.locator('.bubble.agent')).to_have_text(['답변 한빛주공아파트 일단지 가격 알려줘'])
            await expect(page.locator('#log')).not_to_contain_text('후속 요청을 저장')
            assert calls[-2:] == ['한빗 주공아파트 일단지 가격 알려줘', '한빛주공아파트 일단지 가격 알려줘']
            await page.click('#newTalk')
            release.set()
            await page.fill('#message', '날짜 정하기')
            await page.click('#sendButton')
            await expect(page.locator('.agent.question')).to_have_text('언제가 좋을까요?')
            member_talk.TURNS.clear()
            await page.reload()
            await expect(page.locator('.agent.question')).to_have_text('언제가 좋을까요?')
            await expect(page.locator('.bubble.agent')).to_have_count(1)
            await page.fill('#message', '내일')
            await page.click('#sendButton')
            await expect(page.locator('#log')).to_contain_text('답변 내일')
            await expect(page.locator('.agent.question')).to_have_count(0)
            assert calls[-2:] == ['날짜 정하기', '내일']
            await page.fill('#message', '방법 정하기')
            await page.click('#sendButton')
            panel = page.locator('.agent.question')
            await expect(panel.get_by_role('radio')).to_have_count(2)
            member_talk.TURNS.clear()
            await page.reload()
            await expect(panel.get_by_role('button', name='응답 제출')).to_be_disabled()
            await page.fill('#message', '다른 초안')
            await panel.get_by_label('유지').check()
            lose_receipt = True
            await panel.get_by_role('button').click()
            await expect(panel.get_by_role('button')).to_be_enabled()
            await expect(panel.get_by_label('유지')).to_be_checked()
            await panel.get_by_role('button').click()
            await expect(panel).to_have_count(0)
            await expect(page.locator('#message')).to_have_value('다른 초안')
            assert submissions[-2] == submissions[-1]
            assert calls[-2:] == ['방법 정하기', '[질문 답변]\n어떻게 할까요?\n유지']
            assert not errors
        finally:
            release.set()
            await browser.close()


async def _photo(page):
    import base64
    data = await page.evaluate("document.createElement('canvas').toDataURL('image/png')")
    return {'name': 'photo.png', 'mimeType': 'image/png', 'buffer': base64.b64decode(data.split(',')[1])}


async def _pick(page, label, picker, file):
    from playwright.async_api import expect
    await page.click('#attach')
    menu = page.locator('#attachMenu')
    await expect(menu.locator('[data-picker]')).to_have_text(['사진 촬영', '갤러리', '파일 선택'])
    async with page.expect_file_chooser() as event:
        await menu.get_by_role('button', name=label).click()
    chooser = await event.value
    assert await chooser.element.get_attribute('id') == picker
    assert chooser.is_multiple() == (picker != 'takePhoto')
    assert await chooser.element.get_attribute('capture') == ('environment' if picker == 'takePhoto' else None)
    assert await chooser.element.get_attribute('accept') == (None if picker == 'attachFile' else 'image/*')
    await chooser.set_files(file)
    await expect(page.locator('#attachHint')).to_contain_text('다음 음성 질문')
