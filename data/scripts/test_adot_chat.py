"""에이닷올의 등록·입력·웹 대화 계약. 외부 요청 없이 Chromium으로 DOM 전이를 재현한다."""
import re
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: E402,F401
import adot_chat as chat  # noqa: E402


def test_discovery_and_guide():
    from guide_registry import callable_control_briefs, surface_control_guide
    from ibl_v2_adapters import load_registry
    from ibl_v2_compile import compile_program
    from ibl_v2_store import definitions

    guide = surface_control_guide("site", "all.adot.ai")
    assert guide["control_guide"] == "adot_chat.md"
    assert [guide["control_brief"]] == callable_control_briefs(["script:에이닷올"])
    text = (ROOT / "data/guides/adot_chat.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```ibl\n(.*?)```", text, re.S)
    assert len(blocks) == 2
    for block in blocks:
        plan = compile_program(block, load_registry(), definitions=definitions(), inputs={})
        assert not plan.issues, plan.report()


@pytest.mark.parametrize("args", [
    {}, {"prompt": 5}, {"prompt": "  "}, {"prompt": "a", "followups": "b"},
    {"prompt": "a", "followups": ["b", ""]}, {"prompt": "a", "url": "https://example.org"},
])
def test_reject_before_launch(args):
    result = chat.run(args)
    assert result["error_code"] == "INVALID_INPUT"
    assert not result["success"] and not result["submission_unknown"]


@pytest.fixture(scope="module")
def chromium():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture
def page(chromium, monkeypatch):
    # 이전 턴의 완료 안내는 계속 보인다. 마지막 본문은 완료 시각 전까지 바뀐다.
    html = """
    <!doctype html><meta charset="utf-8">
    <span>응답이 도착했어요</span><main class="modu-chat__body"></main>
    <textarea aria-label="메시지 입력창" maxlength="16"></textarea>
    <button aria-label="전송 버튼">보내기</button>
    <script>
    const main = document.querySelector('main'), box = document.querySelector('textarea');
    document.querySelector('button').onclick = () => {
        const q = box.value;
        box.value = '';
        const bubble = document.createElement('div');
        bubble.className = 'modu-user-bubble';
        bubble.innerHTML = '<p class="modu-user-bubble__text"></p>';
        bubble.firstChild.textContent = q === 'mismatch' ? '다른 질문' : q;
        main.appendChild(bubble);
        const flow = document.createElement('div');
        flow.className = 'modu-message-list__flow';
        main.appendChild(flow);
        flow.innerHTML = '<div class="modu-md">생성 중인 글</div>';
        if (q === 'wait') return;
        if (q === 'blocked') {
            main.insertAdjacentHTML('afterend', '<div role="dialog" aria-modal="true">로그인</div>');
            return;
        }
        setTimeout(() => {
            flow.innerHTML = q === 'card' ? '예약 버튼' :
                '<div class="modu-md">답 ' + main.querySelectorAll('.modu-user-bubble').length +
                '<br>오후 3:10</div><div class="modu-md">끝</div>';
            main.insertAdjacentHTML('beforeend','<p class="modu-message-list__time">오후 3:12</p>');
        }, 80);
    };
    </script>"""
    tab = chromium.new_page()

    # 302 뒤의 실제 요청은 route를 거치지 않으므로 이동 없이 응답한다.
    monkeypatch.setattr(chat, "HOME", "https://all.adot.ai/modu/home")
    tab.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
    yield tab
    tab.context.close()


def test_followup_waits_for_own_complete_response(page):
    prompts = chat.questions({"prompt": "다음\r\n질문", "followups": ["다음\n질문"]})
    result = chat.converse(page, prompts, time.monotonic() + 6)
    assert result["success"] and result["verified"]
    assert result["items"] == [
        {"turn": i, "answer": f"답 {i}\n오후 3:10\n\n끝"} for i in (1, 2)]
    assert result["answer"] == result["items"][1]["answer"]


def test_validate_all_before_first_send(page):
    result = chat.converse(page, ["첫 질문", "🌸" * 9], time.monotonic() + 5)
    assert result["error_code"] == "TOO_LONG" and not result["submission_unknown"]
    assert page.locator(".modu-user-bubble").count() == 0


@pytest.mark.parametrize("prompt,code", [
    ("wait", "TIMEOUT"), ("mismatch", "TIMEOUT"), ("card", "NO_TEXT"), ("blocked", "BLOCKED"),
])
def test_partial_turn_never_retried(page, prompt, code):
    result = chat.converse(page, ["첫 질문", prompt, "금지"], time.monotonic() + 2)
    assert not result["success"] and result["error_code"] == code
    assert result["submission_unknown"] and result["failed_turn"] == 2
    assert len(result["items"]) == 1 and "answer" not in result
    assert page.locator(".modu-user-bubble").count() == 2


def test_wrong_origin_never_sent(page, monkeypatch):
    monkeypatch.setattr(chat, "HOME", "https://example.org/modu/home")
    result = chat.converse(page, ["보내지 마"], time.monotonic() + 5)
    assert result["error_code"] == "UNEXPECTED_PAGE" and not result["submission_unknown"]
    assert page.locator("textarea").input_value() == ""
