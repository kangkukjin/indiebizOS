"""회원 PC 작업 폴더. 서명·턴·기기 바인딩과 실제 Chromium 파일 핸들을 검사한다."""
import asyncio
import hashlib
import json
import threading
import time
from urllib.parse import urlsplit

import pytest
from test_member_talk import enrollment, hub, turns, _until  # noqa: F401

import member_local_tools
import member_runtime
import member_talk
import principal
from member_runner import MemberRunner
from member_session import MemberSessionManager


def test_only_the_bound_page_can_receive_and_finish_a_job(turns, monkeypatch):
    from api_launcher_web import is_public_remote_path
    post, _, _, manager = turns
    folder = 'a' * 32
    other = 'b' * 32
    completed = []
    endpoint = '/m/talk/folder-result'
    assert is_public_remote_path('POST', endpoint)

    def turn(*args, on_event, **kwargs):
        result = on_event(dict(type='pc_folder', command={'action': 'list', 'path': '.'},
                               deadline=time.monotonic() + 6))
        completed.append(result)
        return dict(success=True, response='확인')

    monkeypatch.setattr(manager, 'turn', turn)
    code, ack = post('/m/talk/messages', request_id='r', conversation='chat', message='목록', folder_id=folder)
    assert code == 200
    tid = ack['turn_id']
    for flags in ({}, {'folder_id': other}, {'folder_id': folder, 'observe': True},
                  {'folder_id': folder, 'restore': True}, {'folder_id': folder, 'conversation': 'other'}):
        assert 'folder_request' not in post('/m/talk/state', turn_id=tid, **flags)[1]
    status = post('/m/talk/state', turn_id=tid, folder_id=folder, wait=True)[1]
    job = status['folder_request']
    assert job['command']['action'] == 'list'
    args = dict(turn_id=tid, folder_id=folder, id=job['id'])
    assert post(endpoint, **args)[1]['accepted'] and not completed
    result = {'success': True, 'entries': []}
    assert not member_talk.report_folder({'device_id': 'other'}, tid, folder, job['id'], result)
    for wrong in ({'folder_id': other}, {'id': other}, {'turn_id': 'other'}):
        assert not post(endpoint, **{**args, **wrong}, result=result)[1]['accepted']
    assert post(endpoint, **args, result=result)[1]['accepted']
    assert not post(endpoint, **args, result=result)[1]['accepted']
    _until(post, tid, 'completed')
    assert completed == [result]

    _, ack = post('/m/talk/messages', request_id='s', conversation='chat', message='다시', folder_id=folder)
    tid = ack['turn_id']
    job = post('/m/talk/state', turn_id=tid, folder_id=folder, wait=True)[1]['folder_request']
    assert is_public_remote_path('POST', '/m/talk/folder-close')
    assert post('/m/talk/folder-close', folder_id=folder) == (200, {'closed': True})
    assert not post(endpoint, turn_id=tid, folder_id=folder, id=job['id'], result=result)[1]['accepted']
    _until(post, tid, 'completed')
    assert not completed[-1]['success'] and '해제' in completed[-1]['error']


def test_unlinked_and_malformed_commands_are_rejected():
    assert 'pc_folder' not in [t['name'] for t in member_local_tools.definitions({'files_available': True})]
    assert not member_local_tools.execute('pc_folder', {'action': 'read', 'path': 'a'})['success']
    for args in ({'action': 'write', 'path': 'a', 'content': 'x'},
                 {'action': 'delete', 'path': 'a', 'expected_hash': 'wrong'},
                 {'action': 'shell', 'path': 'a'}, {'action': 'edit', 'path': 'x'}):
        assert not member_local_tools._pc_request(args, {})['success']


@pytest.mark.system
def test_folder_browser(hub, tmp_path, monkeypatch):
    asyncio.run(_folder_browser(hub, tmp_path, monkeypatch))


async def _folder_browser(hub, tmp_path, monkeypatch):
    from playwright.async_api import async_playwright, expect
    from member_talk_page import talk_html
    from surface_assets import source_build

    errors, replies, dropped = [], [], []
    finished = threading.Event()

    class Manager:
        def turn(self, member, device, level, name, message, *, local_task_id, on_event):
            runner = MemberRunner.__new__(MemberRunner)
            with principal.narrow(principal.member(member, None, device)), member_runtime.turn_scope(
                    tmp_path, device, 'test', threading.Event(), {'deadline_s': 35}) as state:
                state.update(local_task_id=local_task_id, files_available=True, on_event=on_event)
                if 'pc_folder' not in runner._get_available_tools():
                    return dict(success=True, response='연결 없음')

                def tool(action, path, **params):
                    raw = runner._member_tool('pc_folder', dict(action=action, path=path, **params))
                    replies.append(json.loads(raw))
                    return replies[-1]

                try:
                    tool('list', '.')
                    tool('read', '../escape')
                    tool('read', r'C:\system')
                    original = tool('read', '장부.txt')
                    tool('edit', '장부.txt', old_string='1월', new_string='2월', expected_hash=original['sha256'])
                    tool('write', '장부.txt', expected_hash=original['sha256'], content='구판')
                    tool('mkdir', '결과')
                    tool('write', '결과/요약.txt', content='새 파일', expected_hash='missing')
                    first = tool('import', '장부.txt')
                    copy = tool('export', '사본.txt', hub_path=first['hub_path'], expected_hash='missing')
                    tool('delete', '사본.txt', expected_hash=copy['sha256'])
                    tool('delete', '사본.txt', expected_hash=copy['sha256'])
                    tool('write', '장부.txt', expected_hash=first['sha256'], content='덮어쓸 내용')
                except Exception as error:
                    errors.append(str(error))
                finally:
                    finished.set()
                return dict(success=True, response='작업 확인')

    monkeypatch.setattr(MemberSessionManager, 'instance', classmethod(lambda cls: Manager()))
    with source_build():
        html = talk_html()

    async def respond(route):
        req = route.request
        path = urlsplit(req.url).path
        if path == '/m/talk':
            return await route.fulfill(content_type='text/html', body=html)
        if req.method != 'POST':
            return await route.abort()
        headers = {k: v for k, v in req.headers.items() if k.startswith('x-member-') or k == 'content-type'}
        if path.endswith('/folder-result') and not dropped and len(replies) == 4:
            body = req.post_data_json
            if body.get('result', {}).get('success'):
                dropped.append(body['id'])
                return await route.abort()
        result = await asyncio.to_thread(hub.post, path, headers=headers, content=req.post_data_buffer)
        if path.endswith('/enroll'):
            enrollment.approve(result.json()['request_id'])
        if result.status_code != 200:
            errors.append((path, result.status_code))
        await route.fulfill(status=result.status_code, content_type=result.headers.get('content-type'),
                            body=result.content)

    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            page = await browser.new_page(service_workers='block')
            page.on('pageerror', lambda error: errors.append(str(error)))
            await page.route('**/*', respond)
            # OS 선택창만 대체한다. 읽기·쓰기·삭제는 격리된 Chromium OPFS 파일 핸들이다.
            await page.add_init_script("""window.showDirectoryPicker = async () => {
                window.work = await (await navigator.storage.getDirectory()).getDirectoryHandle('업무',{create:true});
                window.writeLedger = async text => {
                  const file = await work.getFileHandle('장부.txt',{create:true});
                  const stream = await file.createWritable();
                  await stream.write(text);
                  await stream.close();
                };
                await writeLedger('1월 매출');
                return work;
            }""")
            await page.goto('https://member.test/m/talk')
            await page.fill('#enrollName', '검증')
            await page.click('#enrollButton')
            await page.click('#pcFolder')
            await page.click('#folderChoose')
            await expect(page.locator('#pcFolder')).to_contain_text('업무')
            await page.fill('#message', '장부 작업')
            await page.click('#sendButton')
            approvals = [(4, '덮어쓰기'), (6, '폴더 만들기'), (7, '파일 만들기'), (8, '사본 보내기'),
                         (9, '파일 만들기'), (10, '파일 삭제'), (11, '파일 삭제'), (12, '덮어쓰기')]
            for step, title in approvals:
                for _ in range(500):
                    if len(replies) >= step or errors:
                        break
                    await asyncio.sleep(.01)
                assert len(replies) == step
                await expect(page.locator('#folderConfirm')).to_be_visible()
                await expect(page.locator('#folderAction')).to_have_text(title)
                if step == 12:
                    await page.evaluate("writeLedger('외부 수정')")
                await page.click('#folderDeny' if step == 10 else '#folderAllow')
            await expect(page.locator('#log')).to_contain_text('작업 확인')
            assert finished.is_set()
            assert not errors and len(dropped) == 1
            assert replies[0]['entries'] == [{'name': '장부.txt', 'kind': 'file'}]
            assert not replies[1]['success'] and not replies[2]['success']
            assert replies[3]['content'] == '1월 매출'
            assert replies[4]['sha256'] == hashlib.sha256('2월 매출'.encode()).hexdigest()
            assert not replies[5]['success']
            assert all(r['success'] for r in replies[6:10])
            assert replies[9]['sha256'] == replies[4]['sha256']
            assert not replies[10]['success'] and replies[11]['success']
            assert not replies[12]['success']
            assert await page.evaluate("""async () => {
              const dir = await work.getDirectoryHandle('결과');
              const text = async (d,p) => (await (await d.getFileHandle(p)).getFile()).text();
              return [await text(work,'장부.txt'), await text(dir,'요약.txt'),
                      await work.getFileHandle('사본.txt').then(()=>true,()=>false)];
            }""") == ['외부 수정', '새 파일', False]
            await page.click('#newTalk')
            await expect(page.locator('#pcFolder')).to_have_text('작업 폴더 연결')
            await page.fill('#message', '연결 검사')
            await page.click('#sendButton')
            await expect(page.locator('#log')).to_contain_text('연결 없음')
        except Exception:
            print(errors, replies, await page.locator('body').inner_text())
            raise
        finally:
            await browser.close()
