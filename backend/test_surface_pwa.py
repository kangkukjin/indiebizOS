"""웹앱 설치는 열린 문서에 한정하고, 등록·로그인과 독립적으로 동작한다."""
import asyncio
import json
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

import boot_paths  # noqa: F401
from surface_assets import source_build


@pytest.fixture(scope="module")
def apps():
    import api_launcher_web as launcher
    import api_member_talk as member
    import api_nas as nas
    import portal_face as portal
    from member_talk_page import talk_html

    with pytest.MonkeyPatch.context() as patch, source_build():
        patch.setattr(nas, "load_config", lambda: {"enabled": True})
        patch.setattr(portal, "_check_secret", lambda secret: None)
        patch.setattr(portal, "_core", lambda: SimpleNamespace(load_state=dict, visible_tiles=lambda *a: []))
        patch.setattr(portal, "_portal_or_404", lambda *a: {"slug": a[-1], "title": "가족"})
        patch.setattr(portal, "_viewer", lambda *a: None)
        pages = {
            "/m/talk": (talk_html(), member.talk_manifest()),
            "/launcher/app": (launcher.get_launcher_webapp_html(), asyncio.run(launcher.launcher_manifest())),
            "/nas/app": (nas.serve_nas_webapp(None).body.decode(), asyncio.run(nas.finder_manifest())),
            "/h/home/": (portal.page("home", None).body.decode(), asyncio.run(portal.pwa_manifest("home"))),
        }
    return pages


def test_manifest_matches_each_entry(apps):
    for path, (html, response) in apps.items():
        manifest = json.loads(response.body)
        assert manifest["id"] == manifest["start_url"] == path
        assert path.startswith(manifest["scope"])
        assert html.count("beforeinstallprompt") == 1
        assert "@@target@@" not in html
    assert all(path not in apps["/m/talk"][0] for path in apps if path != "/m/talk")


@pytest.fixture(scope="module")
def browser(apps):
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pw:
        chromium = pw.chromium.launch()
        yield chromium
        chromium.close()


@pytest.fixture
def visit(apps, browser):
    pages = []

    def open_app(path, init="", **options):
        page = browser.new_page(viewport={"width": 360, "height": 720}, service_workers="block", **options)
        pages.append(page)
        page.set_default_timeout(5000)
        page.add_init_script("Object.defineProperty(navigator,'install',{value:undefined,configurable:true});" + init)

        def route(r):
            url = urlsplit(r.request.url).path
            if url == path:
                return r.fulfill(content_type="text/html", body=apps[path][0])
            if url == "/nas/auth/check":
                return r.fulfill(json={"enabled": True, "authenticated": False})
            if url == "/launcher/config":
                return r.fulfill(json={"has_password": True})
            if url == "/projects":
                return r.fulfill(status=401, json={})
            return r.abort()

        page.route("**/*", route)
        page.goto("https://example.test" + path)
        return page

    yield open_app
    for page in pages:
        page.close()


@pytest.mark.parametrize("path", ["/m/talk", "/launcher/app", "/nas/app", "/h/home/"])
def test_install_current_document_only_on_click(visit, path):
    page = visit(path, """
        window.requests = [];
        Object.defineProperty(navigator,'install',{value:async (...args)=>{requests.push(args)}});
    """)
    button = page.locator(".ib-install:visible")
    button.wait_for()
    assert button.inner_text() == "앱 설치"
    assert page.evaluate("requests") == []
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    button.click()
    assert page.evaluate("requests") == [[]]
    assert page.locator(".ib-install:visible").count() == 0


def test_delayed_prompt_cancel_and_retry_after_login(visit):
    page = visit("/nas/app", """
        window.calls = 0;
        window.offer = () => {
            const event = new Event('beforeinstallprompt', {cancelable:true});
            event.prompt = async () => { calls++; return {outcome:'dismissed'}; };
            return !dispatchEvent(event);
        };
    """)
    button = page.locator(".ib-install:visible")
    assert button.inner_text() == "앱 설치 방법"
    assert page.evaluate("offer()")
    button.click()
    assert page.evaluate("calls") == 1
    button.click()
    assert page.locator(".ib-install-help").is_visible()
    assert page.evaluate("calls") == 1
    # 브라우저가 뒤늦게 설치를 허용하면 안내창에서도 바로 요청한다.
    page.evaluate("offer()")
    page.locator(".ib-install-help .ready").click()
    assert page.evaluate("calls") == 2
    page.evaluate("showApp(); offer()")
    page.locator(".tab-bar .ib-install").click()
    assert page.evaluate("calls") == 3
    page.evaluate("dispatchEvent(new Event('appinstalled'))")
    assert button.count() == 0


@pytest.mark.parametrize("agent, hint", [("iPhone Safari", "홈 화면에 추가"), ("iPhone KAKAOTALK", "외부 브라우저")])
def test_apple_explains_separate_enrollment(visit, agent, hint):
    page = visit("/m/talk", user_agent=agent)
    page.fill("#enrollName", "가족")
    page.click("#gate .ib-install")
    guide = page.locator(".ib-install-help")
    assert hint in guide.inner_text() and "설치한 앱" in guide.inner_text()
    guide.locator(".close").click()
    assert page.input_value("#enrollName") == "가족"


def test_no_install_ui_in_standalone(visit):
    page = visit("/m/talk", "Object.defineProperty(navigator,'standalone',{value:true})")
    page.wait_for_selector("#enrollName")
    assert page.locator(".ib-install").count() == 0
