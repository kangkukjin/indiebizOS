"""등록부터 재접속까지 실제 회원 화면과 서명된 API. 모델만 대역이다."""
import pytest
from test_member_talk import hub, enrollment  # noqa: F401


@pytest.mark.system
def test_member_status_after_reload(hub, monkeypatch):
    from playwright.sync_api import sync_playwright, expect
    from member_session import MemberSessionManager
    import launcher_chat_voice
    import member_talk
    from member_talk_page import talk_html
    from surface_assets import source_build
    from urllib.parse import urlsplit
    import threading

    calls, errors = [], []
    release = threading.Event()
    answer = '분석 결과 ' + '긴 내용 ' * 180 + '기존 배송비 조건'

    class Manager:
        def turn(self, *args, **kwargs):
            calls.append(args[4])
            release.wait(12)
            return {'success':True,'response':answer if args[4]=='분석 요청' else '답변 '+args[4]}

        def close(self, *args):
            release.set()

    async def classify(text, context, turn, *, allow_replace=False):
        if text == '아니야, 백화야 백화':
            assert allow_replace and turn and '액화' in context
            return {'kind': 'replace', 'message': '백화라는 노래를 틀어줘'}
        return {'kind':'status' if text=='하고 있어?' else 'new','message':text}

    manager = Manager()
    monkeypatch.setattr(MemberSessionManager, '_instance', manager)
    monkeypatch.setattr(MemberSessionManager,'instance',classmethod(lambda cls:manager))
    monkeypatch.setattr(launcher_chat_voice,'classify',classify)
    with source_build():
        html = talk_html()

    def respond(route):
        req = route.request
        path = urlsplit(req.url).path
        if path == '/m/talk':
            return route.fulfill(content_type='text/html', body=html)
        if path.endswith('/voice'):
            return route.fulfill(json={'sdp': 'mock'})
        if path.endswith('/voice-config'):
            return route.fulfill(json={'provider':'openai'})
        if req.method != 'POST':
            return route.abort()
        headers = {k:v for k,v in req.headers.items() if k.startswith('x-member-') or k=='content-type'}
        result = hub.post(path, headers=headers, content=req.post_data_buffer)
        if path.endswith('/enroll'):
            enrollment.approve(result.json()['request_id'])
        route.fulfill(status=result.status_code, content_type='application/json',body=result.content)

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(service_workers='block')
            page.on('pageerror',lambda error:errors.append(str(error)))
            page.route('**/*',respond)
            page.goto('https://member.test/m/talk')
            page.fill('#enrollName','테스트')
            page.click('#enrollButton')
            page.fill('#message','분석 요청')
            page.click('#sendButton')
            expect(page.locator('#log')).to_contain_text('중단')
            page.reload()
            expect(page.locator('#log')).to_contain_text('분석 요청')
            release.set()
            expect(page.locator('#log')).to_contain_text('기존 배송비 조건')
            member_talk.TURNS.clear()
            page.reload()
            expect(page.locator('#log')).to_contain_text('기존 배송비 조건')
            page.fill('#message','하고 있어?')
            page.click('#sendButton')
            expect(page.locator('#log')).to_contain_text('작업이 끝났습니다')
            expect(page.locator('.bubble.agent')).to_have_count(1)
            page.click('#newTalk')
            page.reload()
            expect(page.locator('#message')).to_be_visible()
            expect(page.locator('.bubble.agent')).to_have_count(0)
            assert calls==['분석 요청'] and not errors

            release.clear()
            for text in ('첫째', '둘째', '셋째'):
                page.fill('#message',text)
                page.click('#sendButton')
                expect(page.locator('#message')).to_have_value('')
            expect(page.locator('#log')).to_contain_text('대기 2')
            release.set()
            expect(page.locator('.bubble.agent')).to_have_text(
                ['답변 첫째','답변 둘째','답변 셋째'],timeout=12000)
            assert calls==['분석 요청','첫째','둘째','셋째'] and not errors
            # 실제 서명·접수·추적을 거친다. 마이크와 WebRTC 서버는 위임 사건으로 대신한다.
            page.click('#newTalk')
            release.clear()
            page.evaluate("""() => {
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
            page.click('#voice')
            expect(page.locator('#voiceStatus')).to_contain_text('듣고 있습니다')
            page.evaluate("speak('액화란 노래를 틀어줘',100)")
            expect(page.locator('#log')).to_contain_text('중단')
            page.evaluate("speak('아니야, 백화야 백화',2000)")
            expect(page.locator('#log')).to_contain_text('정정한 요청을 접수')
            expect(page.locator('.bubble.agent')).to_have_text(['답변 백화라는 노래를 틀어줘'])
            assert calls[4:] == ['액화란 노래를 틀어줘', '백화라는 노래를 틀어줘'] and not errors
        finally:
            release.set()
            browser.close()
