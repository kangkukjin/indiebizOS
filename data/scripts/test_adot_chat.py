"""에이닷올·이음큐브의 등록·입력·웹 대화 계약. 외부 요청 없이 Chromium으로 DOM 전이를 재현한다."""
import re
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: E402,F401
from adot_chat import SITE as ADOT
from eeum_chat import SITE as EEUM
import web_ai_chat as chat  # noqa: E402


@pytest.mark.parametrize("site,filename", [(ADOT, "adot_chat.md"), (EEUM, "eeum_chat.md")])
def test_discovery_and_guide(site, filename):
    from guide_registry import callable_control_briefs, surface_control_guide
    from ibl_v2_adapters import load_registry
    from ibl_v2_compile import compile_program
    from ibl_v2_store import definitions

    guide = surface_control_guide("site", site.surface.split(":")[1])
    assert guide["control_guide"] == filename
    assert [guide["control_brief"]] == callable_control_briefs([site.contact])
    text = (ROOT / "data/guides" / filename).read_text(encoding="utf-8")
    blocks = re.findall(r"```ibl\n(.*?)```", text, re.S)
    assert len(blocks) == (3 if site == EEUM else 2)
    for block in blocks:
        plan = compile_program(block, load_registry(), definitions=definitions(), inputs={})
        assert not plan.issues, plan.report()


@pytest.mark.parametrize("args", [
    {}, {"prompt": 5}, {"prompt": "  "}, {"prompt": "a", "followups": "b"},
    {"prompt": "a", "followups": ["b", ""]}, {"prompt": "a", "url": "https://example.org"},
])
def test_reject_before_launch(args):
    result = chat.run(ADOT, args)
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
def page(chromium):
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

    tab.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
    yield tab
    tab.context.close()


TEST_SITE = replace(ADOT, home="https://all.adot.ai/modu/home")


def test_followup_waits_for_own_complete_response(page):
    prompts = chat.questions({"prompt": "다음\r\n질문", "followups": ["다음\n질문"]})
    result = chat.converse(TEST_SITE, page, prompts, time.monotonic() + 6)
    assert result["success"] and result["verified"]
    assert result["items"] == [
        {"turn": i, "answer": f"답 {i}\n오후 3:10\n\n끝"} for i in (1, 2)]
    assert result["answer"] == result["items"][1]["answer"]


def test_validate_all_before_first_send(page):
    result = chat.converse(TEST_SITE, page, ["첫 질문", "🌸" * 9], time.monotonic() + 5)
    assert result["error_code"] == "TOO_LONG" and not result["submission_unknown"]
    assert page.locator(".modu-user-bubble").count() == 0


@pytest.mark.parametrize("prompt,code", [
    ("wait", "TIMEOUT"), ("mismatch", "TIMEOUT"), ("card", "NO_TEXT"), ("blocked", "BLOCKED"),
])
def test_partial_turn_never_retried(page, prompt, code):
    result = chat.converse(TEST_SITE, page, ["첫 질문", prompt, "금지"], time.monotonic() + 2)
    assert not result["success"] and result["error_code"] == code
    assert result["submission_unknown"] and result["failed_turn"] == 2
    assert len(result["items"]) == 1 and "answer" not in result
    assert page.locator(".modu-user-bubble").count() == 2


def test_wrong_path_never_sent(page):
    wrong = replace(ADOT, home="https://all.adot.ai/other")
    result = chat.converse(wrong, page, ["보내지 마"], time.monotonic() + 5)
    assert result["error_code"] == "UNEXPECTED_PAGE" and not result["submission_unknown"]
    assert page.locator("textarea").input_value() == ""


def test_eeum_shadow_answers(chromium):
    page = chromium.new_page()
    html = """
    <!doctype html><meta charset="utf-8">
    <main></main><textarea aria-label="질문 입력" maxlength="5000"></textarea>
    <button aria-label="전송">보내기</button>
    <script>
    const main = document.querySelector('main'), box = document.querySelector('textarea');
    document.querySelector('button').onclick = () => {
        main.insertAdjacentHTML('beforeend',
            '<div role="article" aria-label="내 질문"><dds-chat-bubble></dds-chat-bubble></div>' +
            '<div role="article" aria-label="AI 답변" aria-busy="true"><aurora-ui></aurora-ui></div>');
        const ai = main.lastElementChild;
        ai.previousElementSibling.firstElementChild.textContent = box.value;
        const root = ai.firstElementChild.attachShadow({mode: 'open'});
        root.innerHTML = '<aurora-text>미완료</aurora-text>';
        setTimeout(() => {
            root.innerHTML = '<aurora-text>정답 ' + main.children.length/2 + '</aurora-text>' +
                '<aurora-column><aurora-text>끝</aurora-text></aurora-column>' +
                '<aurora-button><aurora-text>추천 질문</aurora-text></aurora-button>';
            ai.setAttribute('aria-busy', 'false');
        }, 100);
    };
    </script>"""
    page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
    try:
        result = chat.converse(EEUM, page, ["첫째", "두\n번째"], time.monotonic() + 6)
        assert result["verified"] and result["answer"] == "정답 2\n끝"
        assert result["items"][0] == {"turn": 1, "answer": "정답 1\n끝"}
    finally:
        page.context.close()


def test_eeum_code_only_and_mixed_answers(chromium):
    page = chromium.new_page()
    try:
        page.set_content("""
        <div role="article" aria-label="내 질문"><dds-chat-bubble>JSON</dds-chat-bubble></div>
        <div role="article" aria-label="AI 답변" aria-busy="false"><aurora-ui></aurora-ui></div>
        <script>
        const root = document.querySelector('aurora-ui').attachShadow({mode: 'open'});
        root.innerHTML = '<aurora-code><span>JSON</span><button>복사</button>' +
            '<pre><code>{"total":42}</code></pre></aurora-code>' +
            '<aurora-button><aurora-text>다시 해볼까요?</aurora-text></aurora-button>';
        </script>""")
        args = dict(turn=1, prompt="JSON")
        assert page.evaluate(EEUM.read_turn, args) == {"answer": '{"total":42}'}
        page.evaluate("""document.querySelector('aurora-ui').shadowRoot.firstElementChild
                      .insertAdjacentHTML('beforebegin','<aurora-text>결과</aurora-text>')""")
        assert page.evaluate(EEUM.read_turn, args) == {"answer": '결과\n{"total":42}'}
    finally:
        page.context.close()


def test_eeum_reads_ranking_without_prompt(chromium):
    from eeum_chat import trends
    page = chromium.new_page()
    html = """
    <!doctype html><meta charset="utf-8">
    <button>실시간 트렌드 전체 보기</button>
    <section class="aio-chat-trend-sheet__panel">
      <time class="aio-chat-trend-sheet__update">오늘 13:30 기준</time>
      <ul class="aio-chat-trend-sheet__list">
        <li><span class="aio-chat-trend__rank">1<span>위</span></span>
            <span class="aio-chat-trend__keyword">합성 시험</span>
            <svg role="img" aria-label="순위 상승"></svg></li>
      </ul>
    </section>"""
    page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
    try:
        result = trends(EEUM, page)
        assert result["items"] == [{"rank": 1, "keyword": "합성 시험", "change": "순위 상승"}]
        assert result["as_of"] == "오늘 13:30 기준"
        assert not chat.run(EEUM, {"prompt": "전송 금지"}, reader=trends)["success"]
    finally:
        page.context.close()
