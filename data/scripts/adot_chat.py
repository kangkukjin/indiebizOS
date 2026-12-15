"""에이닷올 공개 웹 채팅. 호출마다 새 브라우저에서 대화 하나만 실행한다."""
import json
import re
import sys
import time
from urllib.parse import urlsplit

HOME = "https://all.adot.ai/"
SURFACE = "site:all.adot.ai"
# 등록 실행의 제한보다 먼저 끝내 전송 여부와 앞선 턴의 결과를 남긴다.
BUDGET_SECONDS = 110

# 전역 '응답이 도착했어요' 표시는 다음 턴 도중에도 남는다. 이번 사용자 말풍선
# 뒤에 새로 붙은 답변과 완료 시각을 같은 DOM 판본에서 읽는다.
_READ_TURN = r"""
({turn, prompt}) => {
    if (document.querySelector('[role="dialog"][aria-modal="true"]')) return {blocked: true};
    const main = document.querySelector('main.modu-chat__body');
    if (!main) return false;
    const questions = main.querySelectorAll(':scope > .modu-user-bubble');
    if (questions.length !== turn) return false;
    const last = questions[turn - 1];
    const text = last.querySelector('.modu-user-bubble__text')?.textContent;
    if (text?.trim() !== prompt.trim()) return false;
    const parts = [];
    for (let el = last.nextElementSibling; el; el = el.nextElementSibling) {
        if (el.matches('.modu-message-list__time')) {
            if (!el.innerText.trim()) return false;
            const answer = parts.join('\n\n').trim();
            return answer ? {answer} : {unsupported: true};
        }
        if (el.matches('.modu-message-list__flow')) {
            for (const md of el.querySelectorAll('.modu-md')) {
                if (md.innerText.trim()) parts.push(md.innerText.trim());
            }
        }
    }
    return false;
}
"""


class ChatError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def questions(args):
    if not isinstance(args, dict) or set(args) - {"prompt", "followups"}:
        raise ChatError("INVALID_INPUT", "prompt와 선택 인자 followups만 받습니다.")
    followups = args.get("followups", [])
    if not isinstance(followups, list):
        raise ChatError("INVALID_INPUT", "followups는 후속 질문 목록이어야 합니다.")
    prompts = [args.get("prompt"), *followups]
    if any(not isinstance(q, str) or not q.strip() for q in prompts):
        raise ChatError("INVALID_INPUT", "각 질문에 비어 있지 않은 문자열을 넣으세요.")
    return [q.replace("\r\n", "\n").replace("\r", "\n") for q in prompts]


def check_site(page):
    url = urlsplit(page.url)
    if url.scheme != "https" or url.netloc != "all.adot.ai" or not url.path.startswith("/modu/"):
        raise ChatError("UNEXPECTED_PAGE", "에이닷올 채팅 화면이 아닙니다. 로그인 여부를 확인하세요.")


def converse(page, prompts, deadline):
    from playwright.sync_api import Error, TimeoutError

    items = []
    sending = False

    def remaining():
        ms = int((deadline - time.monotonic()) * 1000)
        if ms <= 0:
            raise ChatError("TIMEOUT", "대화 제한 시간이 지났습니다.")
        return ms

    try:
        response = page.goto(HOME, wait_until="domcontentloaded", timeout=min(20000, remaining()))
        if response and not response.ok:
            raise ChatError("HTTP_ERROR", f"에이닷올 접속 실패 (HTTP {response.status}).")
        box = page.get_by_role("textbox", name=re.compile("^메시지 입력창"))
        send = page.get_by_role("button", name="전송 버튼", exact=True)
        box.wait_for(timeout=min(12000, remaining()))
        check_site(page)
        limit = box.evaluate("el => el.maxLength")
        # 브라우저의 maxlength는 UTF-16 단위다. 잘린 질문이나 잘못된 후속 질문은 보내지 않는다.
        for turn, prompt in enumerate(prompts, 1):
            if limit >= 0 and len(prompt.encode("utf-16-le")) // 2 > limit:
                raise ChatError("TOO_LONG", f"{turn}번째 질문이 입력창 한도({limit})를 넘습니다.")

        for turn, prompt in enumerate(prompts, 1):
            check_site(page)
            box.fill(prompt, timeout=min(10000, remaining()))
            if box.input_value(timeout=remaining()) != prompt:
                raise ChatError("INPUT_CHANGED", "입력 내용이 달라 전송을 중단했습니다.")
            check_site(page)
            click_timeout = min(8000, remaining())
            sending = True
            send.click(timeout=click_timeout)
            handle = page.wait_for_function(
                _READ_TURN, arg={"turn": turn, "prompt": prompt},
                polling=200, timeout=remaining())
            reply = handle.json_value()
            handle.dispose()
            check_site(page)
            if reply.get("blocked"):
                raise ChatError("BLOCKED", "채팅에 확인창이 떴습니다. 공식 웹에서 확인하세요.")
            if not reply.get("answer"):
                raise ChatError("NO_TEXT", "완료된 응답에서 텍스트를 찾지 못했습니다.")
            items.append({"turn": turn, "answer": reply["answer"]})
            sending = False
    except (ChatError, Error) as exc:
        if isinstance(exc, ChatError):
            code, message = exc.code, str(exc)
        elif isinstance(exc, TimeoutError):
            code, message = "TIMEOUT", "입력창 또는 이번 답변의 완료를 확인하지 못했습니다."
        else:
            code, message = "BROWSER_ERROR", "브라우저 연결 또는 채팅 화면을 확인할 수 없습니다."
        return failure(code, message, items, sending)
    return {"success": True, "verified": True, "surface": SURFACE,
            "answer": items[-1]["answer"], "items": items}


def failure(code, message, items, sending):
    if sending:
        message += " 전송됐을 수 있으므로 자동 재전송하지 마세요."
    if items:
        message += f" 앞선 {len(items)}개 질문은 완료됐습니다. 전체 대화를 다시 보내지 마세요."
    return {"success": False, "verified": False, "surface": SURFACE,
            "error": message, "error_code": code, "items": items,
            "failed_turn": len(items) + 1 if sending or items else None,
            "submission_unknown": sending}


def run(args):
    try:
        prompts = questions(args)
    except ChatError as exc:
        return failure(exc.code, str(exc), [], False)
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        return failure("NO_PLAYWRIGHT", "Playwright 설치를 확인하세요.", [], False)
    result = None
    deadline = time.monotonic() + BUDGET_SECONDS
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(timeout=15000)
            try:
                page = browser.new_page(locale="ko-KR", timezone_id="Asia/Seoul")
                result = converse(page, prompts, deadline)
            finally:
                browser.close()
    except Error:
        if result is None:
            return failure("BROWSER_ERROR", "Playwright Chromium 실행 환경을 확인하세요.", [], False)
        # 종료 오류로 이미 관측한 응답이나 부분 전송 사실을 지우지 않는다.
        result["cleanup_warning"] = "브라우저 종료를 확인하지 못했습니다."
    return result


if __name__ == "__main__":
    print(json.dumps(run(json.load(sys.stdin)), ensure_ascii=False))
