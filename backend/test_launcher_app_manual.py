"""Remote cockpit footer information on the real assembled browser surface."""
import boot_paths  # noqa: F401
import json
from urllib.parse import urlsplit

import pytest

from surface_assets import source_build


@pytest.fixture(scope='module')
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        instance = pw.chromium.launch(headless=True)
        yield instance
        instance.close()


@pytest.fixture(params=['source', 'localized'])
def cockpit(request, browser):
    from launcher_surface_remote import launcher_html
    with source_build():
        if request.param == 'source':
            # Import again under source_build: dynamic modules deliberately use snapshots.
            from launcher_web_shell import load_shell_html
            from launcher_web_app import load_app_js
            from launcher_web_render import load_render_js
            html = load_shell_html() + load_app_js() + load_render_js()
        else:
            html = launcher_html(display=False)
            assert 'window.__ui=' in html, 'Build the UI catalog before acceptance tests'
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    page.add_init_script("localStorage.setItem('indiebiz_ui_locale','ko');window.WebSocket=class {close(){}};")
    calls, errors = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    attack = '''기록 "'<img src=x onerror="window.cockpitXSS=1">'''
    state = {'fail_limbs': False, 'expired': False}

    def respond(route):
        path = urlsplit(route.request.url).path
        if path == '/launcher/app':
            route.fulfill(content_type='text/html', body=html)
            return
        calls.append((path, route.request.method, route.request.post_data))
        result = {}
        status = 200
        if path == '/launcher/config':
            result = {'has_password': False, 'host': state.get('host', 'desktop')}
        elif path == '/projects':
            result = {'projects': []}
        elif path == '/member-pcs/requests/pending':
            result = {'requests': []}
        elif path == '/launcher/instruments':
            result = {'instruments': []}
        elif path == '/world-pulse/dashboard':
            result = {'ibl_health': {'healthy': False, 'stale': False, 'checked_at': '2026-10-17T12:00:00',
                      'action_count': 178, 'items': [{'key': 'fixture', 'label': '통화 점검', 'ok': False,
                                                    'detail': attack}]},
                      'disk_free_gb': 123, 'services': {'scheduler': True, 'channel_poller': False}}
            status = 401 if state['expired'] else 200
        elif path == '/remote-pcs':
            result = {'usb': {'ready': True, 'folder': '/work/helper'}, 'items': [
                {'alias': attack, 'connected': True, 'registration': {'state': 'active', 'kind': 'phone'},
                 'phone_update': state.get('phone_update', {'state': 'awaiting_confirmation', 'current_version': 4, 'latest_version': 5})}]}
            status = 503 if state['fail_limbs'] else 200
        route.fulfill(status=status, content_type='application/json', body=json.dumps(result))

    page.route('**/*', respond)
    page.goto('http://cockpit.test/launcher/app')
    yield page, calls, errors, attack, state
    page.close()


def test_information_panels_mobile_and_desktop(cockpit, tmp_path):
    from playwright.sync_api import expect
    page, calls, errors, attack, _ = cockpit
    expect(page.locator('#app')).to_have_class('app on')
    assert not any(path == '/nodes/active-work' for path, _, _ in calls)
    page.locator('#t-manual').click()
    expect(page.locator('#cpHealthSummary')).to_have_text('IBL 주의')
    assert page.locator('#p-manual .wrap').evaluate("el=>el.firstElementChild.classList.contains('dash-head')")
    footer = page.locator('#p-manual .wrap').evaluate("el=>Array.from(el.children).slice(-5).map(x=>x.id)")
    assert footer == ['cpLimbs', 'cpStatus', 'cpModelTiers', 'cpVoice', 'cpMembers']
    assert page.locator('#p-manual .cockpit-info').count() == 5
    for removed in ('cpActive', 'cpStructure', 'cpLogs', 'cpBody', 'cpPursuits', 'cpRecall', 'cpHistory'):
        expect(page.locator('#'+removed)).to_have_count(0)
    expect(page.locator('#gearLever')).to_be_attached()
    expect(page.locator('#mJournal')).to_be_visible()
    expect(page.locator('#mIntent')).to_be_visible()
    assert not any(path == '/remote-pcs' for path, _, _ in calls)
    for panel in ['cpStatus', 'cpLimbs']:
        page.locator('#'+panel+' > summary').click()
    expect(page.locator('#cpStatusBody')).to_contain_text('디스크 123GB')
    expect(page.locator('#cpStatusBody')).to_contain_text('채널 폴러 · 중지')
    expect(page.locator('#cpLimbsBody')).to_contain_text('폰에서 Android 설치 확인 필요')
    expect(page.locator('#cpLimbsBody')).to_contain_text(attack)
    removed_paths = {'/nodes/active-work', '/system-logs', '/ibl/pursuits', '/ibl/execute',
                     '/system-ai/recall-preview', '/xray/doc/anatomy/raw'}
    assert not any(path in removed_paths for path, _, _ in calls)
    assert page.evaluate('window.cockpitXSS') is None
    assert page.locator('.cockpit-info img').count() == 0
    detail = page.locator('#cpStatusBody .cp-entry [data-ui-system]').last
    assert detail.get_attribute('data-ui-system') == attack
    assert detail.evaluate('el=>el.attributes.length') == 1
    for width in (320, 390, 1280):
        page.set_viewport_size({'width': width, 'height': 900})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert page.locator('#p-manual').evaluate('el=>el.scrollWidth<=el.clientWidth')
    page.screenshot(path=str(tmp_path / 'cockpit.png'), full_page=True)
    assert not errors


def test_member_requests_use_owner_session_and_real_enrollment(cockpit, tmp_path, monkeypatch):
    import base64
    import uuid

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from playwright.sync_api import expect

    import api_launcher_web
    import api_member_pcs
    import limb_keys
    import member_web_enrollment as enrollment

    page, calls, errors, _, _ = cockpit
    monkeypatch.setenv('INDIEBIZ_BASE_PATH', str(tmp_path))
    monkeypatch.delenv('INDIEBIZ_USERDATA', raising=False)
    monkeypatch.setattr(limb_keys, '_cache', None)
    token = uuid.uuid4().hex
    monkeypatch.setitem(api_launcher_web.sessions, token, {})
    app = FastAPI()
    app.include_router(api_member_pcs.router)
    base = '/member-pcs/requests/'
    assert not any(path.startswith(base) for path, _, _ in calls)
    name = '<img src=x onerror="window.x=1">'
    key = base64.b64encode(b'a' * 65).decode()
    first = enrollment.request(str(uuid.uuid4()), key, name, 'Android')
    other = enrollment.request(str(uuid.uuid4()), base64.b64encode(b'b' * 65).decode(), '다른 회원', 'PC')
    with TestClient(app, base_url='https://cockpit.test') as client:
        assert client.post(base + 'pending').status_code == 403
        client.cookies.set('launcher_session', token)
        listed = client.post(base + 'pending')
        assert listed.headers['cache-control'] == 'no-store'
        assert listed.json() == {'requests': enrollment.pending()} and key not in listed.text

        def forward(route):
            req = route.request
            response = client.request(req.method, urlsplit(req.url).path, content=req.post_data,
                                      headers={'content-type': 'application/json'})
            route.fulfill(status=response.status_code, json=response.json())

        page.route('**/member-pcs/requests/**', forward)
        page.locator('#t-manual').click()
        panel = page.locator('#cpMembers')
        expect(panel.locator('summary')).to_contain_text('2')
        panel.locator('summary').click()
        row = panel.locator('.cp-entry').first
        expect(row).to_contain_text(name)
        expect(row).to_contain_text('Android')
        expect(row).to_contain_text(first['code'])
        assert panel.locator('img').count() == 0
        page.set_viewport_size({'width': 320, 'height': 700})
        assert panel.evaluate('el=>el.scrollWidth<=el.clientWidth')
        page.once('dialog', lambda dialog: dialog.dismiss())
        row.get_by_text('허락', exact=True).click()
        assert len(enrollment.pending()) == 2
        page.on('dialog', lambda dialog: dialog.accept())
        row.get_by_text('허락', exact=True).click()
        expect(panel.locator('summary')).to_contain_text('1')
        assert enrollment.status(first['request_id'], key)['state'] == 'approved'
        assert client.post(base + first['request_id'] + '/approve', json={}).status_code == 409
        # PC에서 먼저 처리한 요청에는 성공을 표시하지 않고 목록을 갱신한다.
        assert enrollment.reject(other['request_id'])
        row.get_by_text('허락', exact=True).click()
        expect(panel.get_by_role('status')).to_contain_text('대기 중인 등록 요청이 아닙니다')
        expect(panel).to_contain_text('대기 중인 신청이 없습니다')
        enrollment.request(str(uuid.uuid4()), base64.b64encode(b'c' * 65).decode(), '새 회원')
        page.evaluate('cpSync()')
        expect(row).to_contain_text('새 회원')
        row.get_by_text('거절', exact=True).click()
        expect(panel.get_by_role('status')).to_contain_text('거절했습니다')
        expect(panel.locator('summary')).to_contain_text('0')
        assert not enrollment.pending()
        page.locator('#t-autopilot').click()
        expect(panel.locator('#cpMembersBody')).to_be_empty()
        assert not errors


def test_remote_tier_model_selection(cockpit):
    from playwright.sync_api import expect
    page, calls, errors, _, _ = cockpit
    configs = {path: {'enabled': False, 'provider': 'google', 'model': 'existing',
                      'providerModels': {'codex': 'family:high'}}
               for path in ['/lightweight-ai', '/midtier-ai', '/system-ai']}
    writes = []
    fail = True

    def tier_route(route):
        path = urlsplit(route.request.url).path
        if route.request.method == 'PUT':
            writes.append((path, route.request.post_data_json))
            if fail:
                route.fulfill(status=503, json={'detail': 'Temporarily unavailable'})
                return
            configs[path].update(route.request.post_data_json)
        route.fulfill(json={'config': configs[path]})

    for path in configs:
        page.route('**' + path, tier_route)
    page.route('**/codex/models', lambda route: route.fulfill(json={
        'items': [{'slug': 'version-id', 'display_name': 'Version', 'reasoning_efforts': ['high', 'low']}],
        'families': [{'alias': 'family', 'display_name': 'Version', 'reasoning_efforts': ['high']}] }))
    page.route('**/model-gear', lambda route: route.fulfill(json={'axes': {}}))
    page.reload()
    page.locator('#t-manual').click()
    page.locator('#gearLever [data-act=models]').click()
    panel = page.locator('#cpModelTiers')
    row = panel.locator('form[data-endpoint="/midtier-ai"]')
    expect(row.locator('[name=model]')).to_have_value('existing')
    row.locator('[name=provider]').select_option('codex')
    expect(row.locator('[name=choice]')).to_have_value('family')
    expect(row.locator('[name=effort]')).to_have_value('high')
    row.locator('[name=choice]').select_option('version-id')
    row.locator('[name=effort]').select_option('low')
    expect(row.locator('[name=model]')).to_have_value('version-id:low')
    row.locator('[type=submit]').click()
    expect(row.get_by_role('status')).to_have_text('Temporarily unavailable')
    expect(row.locator('[name=model]')).to_have_value('version-id:low')
    fail = False
    row.locator('[type=submit]').click()
    expect(row.get_by_role('status')).to_have_text('저장했습니다.')
    assert writes == [('/midtier-ai', {'provider': 'codex', 'model': 'version-id:low', 'enabled': False})] * 2
    page.reload()
    page.locator('#t-manual').click()
    panel.locator('summary').click()
    expect(row.locator('[name=model]')).to_have_value('version-id:low')
    for endpoint in ['/system-ai', '/lightweight-ai']:
        other = panel.locator(f'form[data-endpoint="{endpoint}"]')
        expect(other.locator('[name=model]')).to_have_value('existing')
        other.locator('[name=model]').fill('custom-model')
        other.locator('[type=submit]').click()
        expect(other.get_by_role('status')).to_have_text('저장했습니다.')
        assert writes[-1][0] == endpoint
    page.set_viewport_size({'width': 320, 'height': 844})
    assert panel.evaluate('el=>el.scrollWidth<=el.clientWidth')
    assert not any(method == 'PUT' for _, method, _ in calls)
    assert not errors


def test_phone_cockpit_sets_the_phone_bodys_own_models(cockpit):
    """2026-12-09: 폰 조종실도 기어 모델 설정을 연다. 고르는 것은 폰 몸에서 실제로 도는 제공자뿐이다."""
    from playwright.sync_api import expect
    page, calls, errors, _, state = cockpit
    state['host'] = 'phone-local'
    providers = [{'id': 'deepseek_http', 'label': 'DeepSeek', 'hasKey': True, 'models': ['deepseek-flash', 'deepseek-v4-pro']},
                 {'id': 'gemini_http', 'label': 'Google Gemini', 'hasKey': False, 'models': ['gemini-3.5-flash']}]
    configs = {path: {'enabled': True, 'provider': 'deepseek_http', 'model': 'deepseek-v4-pro', 'providerModels': {}}
               for path in ['/lightweight-ai', '/midtier-ai', '/system-ai']}
    writes = []

    def tier_route(route):
        path = urlsplit(route.request.url).path
        if route.request.method == 'PUT':
            writes.append((path, route.request.post_data_json))
            configs[path].update(route.request.post_data_json)
        route.fulfill(json={'config': configs[path], 'providers': providers})

    for path in configs:
        page.route('**' + path, tier_route)
    page.route('**/model-gear', lambda route: route.fulfill(json={'axes': {'실행': {'tier': '고급'}}}))
    page.reload()
    page.locator('#t-manual').click()
    page.locator('#gearLever [data-act=models]').click()
    panel = page.locator('#cpModelTiers')
    expect(panel).to_contain_text('이 폰이 스스로 생각할 때 쓰는 모델입니다')
    expect(page.locator('#cpMembers')).to_be_hidden()
    assert not any(path.startswith('/member-pcs') for path, _, _ in calls)
    row = panel.locator('form[data-endpoint="/system-ai"]')
    expect(row.locator('[name=model]')).to_have_value('deepseek-v4-pro')
    options = row.locator('[name=provider] option')
    assert options.evaluate_all('o=>o.map(x=>[x.value,x.textContent])') == [
        ['deepseek_http', 'DeepSeek'], ['gemini_http', 'Google Gemini']]
    expect(row.get_by_role('status')).to_have_text('')
    listed = row.locator('datalist option')
    assert listed.evaluate_all('o=>o.map(x=>x.value)') == ['deepseek-flash', 'deepseek-v4-pro']
    row.locator('[name=provider]').select_option('gemini_http')
    assert listed.evaluate_all('o=>o.map(x=>x.value)') == ['gemini-3.5-flash']
    expect(row.get_by_role('status')).to_have_text('이 몸에 이 제공자의 키가 없습니다.')
    row.locator('[name=model]').fill('gemini-3.5-flash')
    row.locator('[type=submit]').click()
    expect(row.get_by_role('status')).to_have_text('저장했습니다.')
    assert writes == [('/system-ai', {'provider': 'gemini_http', 'model': 'gemini-3.5-flash', 'enabled': True})]
    expect(row.locator('[name=provider]')).to_have_value('gemini_http')
    page.set_viewport_size({'width': 320, 'height': 844})
    assert panel.evaluate('el=>el.scrollWidth<=el.clientWidth')
    assert not errors


def test_phone_cockpit_chooses_its_own_voice_model(cockpit):
    """2026-12-09: 폰 조종실에서 음성모델(OpenAI·Gemini)·모델·목소리·키를 고른다. 키 값은 되돌아오지 않는다."""
    from playwright.sync_api import expect
    page, _, errors, _, state = cockpit
    state['host'] = 'phone-local'
    saved = {'provider': 'openai', 'model': '', 'voice': '', 'providers': [
        {'id': 'openai', 'label': 'OpenAI GPT-Live', 'default_voice': 'noeul', 'key_env': 'OPENAI_API_KEY', 'has_key': False},
        {'id': 'gemini', 'label': 'Google Gemini Live', 'default_voice': 'Kore', 'key_env': 'GEMINI_API_KEY', 'has_key': True}]}
    options = {'openai': {'models': [], 'voices': [], 'error': 'API 키가 등록되어 있지 않습니다.'},
               'gemini': {'models': ['gemini-4-live', 'gemini-3.8-live'], 'error': '',
                          'voices': [{'id': 'Kore', 'label': 'Kore · 다국어 기본'},
                                     {'id': 'ko-kr-assistant-7', 'label': 'ko-kr-assistant-7 · 여성'}]}}
    writes = []

    def settings_route(route):
        if route.request.method == 'PUT':
            body = route.request.post_data_json
            writes.append(body)
            saved.update(provider=body['provider'], model=body['model'], voice=body['voice'])
        route.fulfill(json=saved)

    def options_route(route):
        provider = urlsplit(route.request.url).query.split('provider=')[1]
        route.fulfill(json={'provider': provider, **options[provider]})

    page.route('**/voice-settings', settings_route)
    page.route('**/voice-settings/options?*', options_route)
    page.reload()
    page.locator('#t-manual').click()
    panel = page.locator('#cpVoice')
    panel.locator('summary').click()
    expect(panel.locator('#cpVoicePhoneNote')).to_be_visible()
    expect(panel.locator('#cpVoiceNote')).to_be_hidden()
    status = panel.get_by_role('status')
    expect(status).to_have_text('API 키가 등록되어 있지 않습니다.')
    provider = panel.locator('[name=provider]')
    assert provider.locator('option').evaluate_all('o=>o.map(x=>x.textContent)') == [
        'OpenAI GPT-Live', 'Google Gemini Live']
    expect(panel.locator('[data-key-state]')).to_have_text('이 공급자의 키가 없습니다. 키를 넣어 주세요.')
    expect(panel.locator('[name=voice]')).to_be_visible()
    provider.select_option('gemini')
    expect(panel.locator('[name=model] option')).to_have_count(3)
    expect(panel.locator('[name=voice]')).to_be_hidden()
    expect(panel.locator('[data-key-state]')).to_have_text('등록된 키를 씁니다. 새 키를 넣으면 교체됩니다.')
    assert panel.locator('[name=voiceChoice] option').evaluate_all('o=>o.map(x=>x.value)') == ['', 'Kore', 'ko-kr-assistant-7']
    panel.locator('[name=model]').select_option('gemini-3.8-live')
    panel.locator('[name=voiceChoice]').select_option('ko-kr-assistant-7')
    panel.locator('[name=api_key]').fill('typed-key')
    panel.locator('[type=submit]').click()
    expect(status).to_have_text('저장했습니다. 다음에 여는 음성대화부터 적용됩니다.')
    assert writes == [{'provider': 'gemini', 'model': 'gemini-3.8-live', 'voice': 'ko-kr-assistant-7', 'api_key': 'typed-key'}]
    expect(panel.locator('[name=api_key]')).to_have_value('')
    expect(panel.locator('[name=voiceChoice]')).to_have_value('ko-kr-assistant-7')
    page.set_viewport_size({'width': 320, 'height': 844})
    assert panel.evaluate('el=>el.scrollWidth<=el.clientWidth')
    assert not errors


def test_newer_installed_apk_is_not_shown_as_a_downgrade(cockpit):
    from playwright.sync_api import expect
    page, _, errors, _, state = cockpit
    state['phone_update'] = {'state': 'ahead', 'current_version': 6, 'latest_version': 5,
                            'current_version_name': '0.6', 'latest_version_name': '0.5'}
    page.locator('#t-manual').click()
    page.locator('#cpLimbs > summary').click()
    panel = page.locator('#cpLimbsBody')
    expect(panel).to_contain_text('중앙 배포본보다 새 버전 설치됨')
    expect(panel).to_contain_text('설치 0.6 · 중앙 배포 0.5')
    expect(panel).not_to_contain_text('→')
    expect(panel).not_to_contain_text('APK 호환 확인 필요')
    assert not errors


def test_error_retry_and_polling_lifetime(cockpit):
    from playwright.sync_api import expect
    page, calls, errors, _, state = cockpit
    page.locator('#t-manual').click()
    expect(page.locator('#cpHealthSummary')).to_have_text('IBL 주의')
    state['fail_limbs'] = True
    page.locator('#cpLimbs > summary').click()
    expect(page.locator('#cpLimbsBody')).to_contain_text('503')
    state['fail_limbs'] = False
    page.locator('#cpLimbsBody button').click()
    expect(page.locator('#cpLimbsBody')).to_contain_text('폰에서 Android 설치 확인 필요')
    page.locator('#t-autopilot').click()
    page.evaluate('cpSync()')
    assert page.evaluate('cpTimer') is None
    before = len(calls)
    page.evaluate("cpLoad('status')")
    assert len(calls) == before
    page.locator('#t-manual').click()
    state['expired'] = True
    page.evaluate("cpLoad('status')")
    expect(page.locator('#login')).to_be_visible()
    expect(page.locator('#app')).not_to_be_visible()
    assert page.evaluate('cpTimer') is None
    assert not errors


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
