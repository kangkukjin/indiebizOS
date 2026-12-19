"""원격런처의 조종실 글자 설정을 실제 HTML과 합성 데이터로 검사한다."""
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        instance = pw.chromium.launch()
        yield instance
        instance.close()


@pytest.fixture(scope="module", params=["lite", "app"])
def launcher(request):
    code = """
import boot_paths
import sys
from surface_assets import source_build
from launcher_lite import lite_html
from launcher_surface_remote import launcher_html
with source_build():
    print(lite_html() if sys.argv[1] == 'lite' else launcher_html())
"""
    html = subprocess.check_output(
        [sys.executable, "-c", code, request.param],
        cwd=Path(__file__).resolve().parents[2] / "backend", encoding="utf8",
    )
    return request.param, html


@pytest.mark.parametrize("width,height", [(768, 1024), (1024, 768), (375, 667)])
def test_remote_font_size(browser, launcher, width, height):
    name, html = launcher
    lite = name == "lite"
    page = browser.new_page(viewport={"width": width, "height": height},
                            is_mobile=True, has_touch=True, service_workers="block")
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    path = "/launcher/" + name
    fixtures = {
        "/launcher/config": {"has_password": False},
        "/chat-sessions": {"sessions": [{"id": "a", "title": "대화 제목" * 10}]},
        "/chat-sessions/a": {"id": "a", "has_older": True, "messages": [
            {"id": 1, "role": "assistant", "content": "대화 본문입니다. " * 15}]},
        "/portal/warehouse-admin/list": {"files": [{"name": "긴파일명" * 20 + ".txt", "bytes": 5}]},
    }

    def serve(route):
        target = urlsplit(route.request.url).path
        if target == path and route.request.resource_type == "document":
            route.fulfill(content_type="text/html", body=html)
        elif route.request.resource_type in ("stylesheet", "script"):
            route.abort()
        else:
            route.fulfill(json=fixtures.get(target, {}))

    def size(selector):
        return page.locator(selector).first.evaluate("e=>parseFloat(getComputedStyle(e).fontSize)")

    def open_chat():
        if not lite:
            page.locator("#apBrowse .ap-card").first.click()
        expect(page.locator(".bub").first).to_be_visible()

    def check_width():
        assert page.evaluate("""() => document.documentElement.scrollWidth <= innerWidth &&
            Array.from(document.querySelectorAll('button')).every(b => {
              const r = b.getBoundingClientRect();
              return !r.width || (r.left >= -1 && r.right <= innerWidth+1 && b.scrollWidth <= b.clientWidth+2);
            })""")

    page.route("**/*", serve)
    manual = "#tabCp" if lite else "#t-manual"
    warehouse = "#tabWh" if lite else "#t-warehouse"
    field = "#cmsg" if lite else "#apInput"
    controls = [".bub", field, "#chatNew" if lite else "#apSessionNew", "#csend" if lite else "#apSend"]
    file = "#whBody a" if lite else "#whList .nm"
    try:
        page.goto("http://launcher.test" + path)
        open_chat()
        assert size(".bub") == (16 if lite else 14)
        before = [size(s) for s in controls]
        page.click(warehouse)
        file_size = size(file)
        page.click(manual)
        expect(page.locator("#cockpit > #cpFont:last-child" if lite else
                            "#p-manual > #cpFont:last-child")).to_be_visible()
        for px in (14, 16, 18, 20, 22, 24):
            page.click(f'#cpFont button[value="{px}"]')
            expect(page.locator('#cpFont [aria-pressed=true]')).to_have_attribute("value", str(px))
            assert size(field) == pytest.approx(px)
        check_width()
        page.click("#tabChat" if lite else "#t-autopilot")
        page.fill(field, "입력 확인")
        page.locator(controls[-1]).click(trial=True)
        assert all(size(s) > old for s, old in zip(controls, before))
        check_width()
        page.click(warehouse)
        assert size(file) > file_size
        check_width()
        page.click(manual)
        page.click('#cpFont button[value="22"]')
        page.reload()
        open_chat()
        assert size(".bub") == size(field) == 22
        assert not errors
    finally:
        page.close()
