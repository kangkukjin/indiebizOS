"""두 웹 대화창의 경로·장소 지도와 생성 이미지. 외부 지도망 대신 설치된 Leaflet을 쓴다."""
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import boot_paths  # noqa: F401
import pytest
from playwright.sync_api import expect, sync_playwright

from test_member_talk import enrollment, hub  # noqa: F401
from test_remote_agent_images import chat, photo  # noqa: F401

LEAFLET = Path(__file__).resolve().parents[1] / 'frontend/node_modules/leaflet/dist'
ROUTE = {'type': 'route_map', 'origin': {'name': '출발', 'lat': 37.55, 'lng': 126.97},
         'destination': {'name': '도착', 'lat': 37.58, 'lng': 127},
         'path': [[37.55, 126.97], [37.57, 126.98], [37.58, 127]]}
PLACE = {'type': 'location_map', 'markers': [
    {'name': '카페 }] " <em>가게</em>', 'lat': 37.55, 'lng': 127},
    {'name': '도서관', 'lat': 37.58, 'lng': 127.01}]}


def tag(data):
    return '[MAP:' + json.dumps(data, ensure_ascii=False) + ']'


@pytest.fixture
def mobile(photo):
    def serve(route):
        url = urlsplit(route.request.url)
        if url.hostname == 'cdn.jsdelivr.net' and url.path.endswith(('leaflet.js', 'leaflet.css')):
            return route.fulfill(path=LEAFLET / Path(url.path).name, headers={'Access-Control-Allow-Origin': '*'})
        if url.hostname == 'tile.openstreetmap.org':
            return route.fulfill(content_type='image/png', body=photo)
        route.abort()

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={'width': 390, 'height': 844}, has_touch=True, service_workers='block')
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.route('**/*', serve)
        yield page
        browser.close()
        assert not errors


def test_remote_route_image_history(mobile, photo):
    from launcher_surface_remote import launcher_html
    from surface_assets import source_build

    with source_build():
        html = launcher_html()
    path = '/base/projects/추천%20프로젝트/outputs/도보약도.png'
    answer = f'코스\n![약도]({path})\n[크게 보기]({path})\n' + tag(ROUTE) + tag(PLACE)
    reads = []

    def remote(route):
        url = urlsplit(route.request.url)
        if url.path == '/launcher/app':
            return route.fulfill(content_type='text/html', body=html)
        if url.path == '/conversations/p/image':
            reads.append(parse_qs(url.query)['path'][0])
            return route.fulfill(content_type='image/png', body=photo)
        if url.path == '/chat-sessions':
            return route.fulfill(json={'sessions': [{'id': 'a', 'title': '대화'}]})
        if url.path.startswith('/chat-sessions/'):
            return route.fulfill(json={'messages': [
                {'id': '1', 'role': 'assistant', 'content': answer, 'images': []}], 'events': []})
        return route.fulfill(json={'projects': [{'id': 'p', 'name': '프로젝트'}],
                                   'agents': [{'id': 'a', 'name': '담당'}]})

    mobile.route('https://owner.test/**', remote)
    mobile.goto('https://owner.test/launcher/app')
    expect(mobile.locator('#apBrowse')).to_contain_text('프로젝트')
    mobile.evaluate("async()=>{await apBrowseProject('p'); apPickAgent(0);}")
    msg = mobile.locator('#apMsgs .assistant')
    expect(msg.locator('ib-chat-map')).to_have_count(2)
    route = msg.locator('ib-chat-map').first
    route.scroll_into_view_if_needed()
    expect(route.locator('path.leaflet-interactive')).to_have_count(3)
    expect(route).to_contain_text('출발 → 도착')
    expect(msg.locator('ib-chat-image img')).to_have_js_property('naturalWidth', 32)
    assert reads == [path.replace('%20', ' ')]
    assert '[MAP:' not in msg.inner_text() and '/base/' not in msg.inner_text()
    assert mobile.evaluate("chatMedia.split('`outputs/약도.png`').images.has('outputs/약도.png')")
    assert mobile.evaluate("chatMedia.split('[링크](https://example.org/x.png)').images.size") == 0
    assert mobile.evaluate("chatMedia.split('일반 [MAP:{미완성').text") == '일반 [MAP:{미완성'
    mobile.evaluate("apAddMsg('user', '![질문](outputs/me.png)')")
    expect(mobile.locator('.msg.user img')).to_have_count(0)


def test_member_places_and_signed_file_after_reload(mobile, hub, photo):
    import member_home
    from member_talk_page import talk_html
    from surface_assets import source_build

    with source_build():
        html = talk_html()
    reads = []

    def member(route):
        req = route.request
        path = urlsplit(req.url).path
        if path == '/m/talk':
            return route.fulfill(content_type='text/html', body=html)
        if req.method != 'POST':
            return route.abort()
        if path.endswith('/voice-config'):
            return route.fulfill(json={'provider': 'openai'})
        headers = {k: v for k, v in req.headers.items() if k.startswith('x-member-') or k == 'content-type'}
        result = hub.post(path, headers=headers, content=req.post_data_buffer)
        if path.endswith('/enroll'):
            member_id = enrollment.approve(result.json()['request_id'])['device_id']
            root = member_home.files_root(member_id)
            (root / '내 약도.png').write_bytes(photo)
            answer = '추천 장소\n' + tag(PLACE) + '\n![약도](내%20약도.png)\n![비공개](/other/a.png)'
            member_home.execute(member_id, {'op': 'memory_save', 'task_id': 'talk-history',
                                'record': {'id': 'turn', 'user': '지도', 'assistant': answer}})
        if path == '/m/talk/file':
            reads.append((req.post_data_json['path'], result.status_code))
        route.fulfill(status=result.status_code, content_type=result.headers['content-type'], body=result.content)

    mobile.route('https://member.test/**', member)
    mobile.goto('https://member.test/m/talk')
    mobile.fill('#enrollName', '테스트')
    mobile.click('#enrollButton')
    mobile.click('#pastTalks')
    mobile.click('#pastList button', timeout=6000)
    msg = mobile.locator('#log .agent')
    for attempt in range(2):
        expect(msg.locator('path.leaflet-interactive')).to_have_count(2)
        expect(msg.locator('ib-chat-image img')).to_have_js_property('naturalWidth', 32)
        assert '[MAP:' not in msg.inner_text() and '/other/' not in msg.inner_text()
        msg.locator('path.leaflet-interactive').first.click()
        expect(msg.locator('.leaflet-popup-content')).to_have_text(PLACE['markers'][0]['name'])
        assert msg.locator('em').count() == 0
        if attempt == 0:
            mobile.reload()
    assert reads == [('내 약도.png', 200)] * 2
    mobile.click('#newTalk')
    expect(msg).to_have_count(0)


def test_only_project_output_images(chat, photo):
    client, _, root = chat
    outputs = root / 'outputs'
    outputs.mkdir()
    (outputs / '내 지도.png').write_bytes(photo)
    (root / 'private.png').write_bytes(photo)
    (outputs / 'link.png').symlink_to(root / 'private.png')
    (outputs / 'text.txt').write_text('text')
    for path in ('outputs/내 지도.png', str(outputs / '내 지도.png')):
        response = client.get('/conversations/p/image', params={'path': path})
        assert response.status_code == 200 and response.content == photo
    for path in ('outputs/link.png', 'outputs/../private.png', 'outputs/text.txt'):
        assert client.get('/conversations/p/image', params={'path': path}).status_code == 403
