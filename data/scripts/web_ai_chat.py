"""공개 웹 대화의 입력 검증, 비로그인 세션과 턴별 전송·회수."""
import re
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

BUDGET_SECONDS = 110


@dataclass(frozen=True)
class Site:
    name: str
    home: str
    path: str
    textbox: str
    send: str
    read_turn: str

    @property
    def surface(self):
        return "site:" + urlsplit(self.home).netloc

    @property
    def contact(self):
        return "script:" + self.name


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


def check_site(site, page):
    url = urlsplit(page.url)
    if url.scheme != "https" or url.netloc != urlsplit(site.home).netloc or not (
            url.path == site.path or url.path.startswith(site.path + "/")):
        raise ChatError("UNEXPECTED_PAGE", f"{site.name} 채팅 화면이 아닙니다. 로그인 여부를 확인하세요.")


def converse(site, page, prompts, deadline):
    from playwright.sync_api import Error, TimeoutError

    items = []
    sending = False

    def remaining():
        ms = int((deadline - time.monotonic()) * 1000)
        if ms <= 0:
            raise ChatError("TIMEOUT", "대화 제한 시간이 지났습니다.")
        return ms

    try:
        response = page.goto(site.home, wait_until="domcontentloaded", timeout=min(20000, remaining()))
        if response and not response.ok:
            raise ChatError("HTTP_ERROR", f"{site.name} 접속 실패 (HTTP {response.status}).")
        box = page.get_by_role("textbox", name=re.compile("^" + re.escape(site.textbox)))
        send = page.get_by_role("button", name=site.send, exact=True)
        box.wait_for(timeout=min(12000, remaining()))
        check_site(site, page)
        limit = box.evaluate("el => el.maxLength", timeout=remaining())
        # 브라우저의 maxlength는 UTF-16 단위다. 잘린 질문이나 잘못된 후속 질문은 보내지 않는다.
        for turn, prompt in enumerate(prompts, 1):
            if limit >= 0 and len(prompt.encode("utf-16-le")) // 2 > limit:
                raise ChatError("TOO_LONG", f"{turn}번째 질문이 입력창 한도({limit})를 넘습니다.")

        for turn, prompt in enumerate(prompts, 1):
            check_site(site, page)
            box.fill(prompt, timeout=min(10000, remaining()))
            if box.input_value(timeout=remaining()) != prompt:
                raise ChatError("INPUT_CHANGED", "입력 내용이 달라 전송을 중단했습니다.")
            check_site(site, page)
            click_timeout = min(8000, remaining())
            sending = True
            send.click(timeout=click_timeout)
            handle = page.wait_for_function(
                site.read_turn, arg={"turn": turn, "prompt": prompt},
                polling=200, timeout=remaining())
            reply = handle.json_value()
            handle.dispose()
            check_site(site, page)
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
        return failure(site, code, message, items, sending)
    return {"success": True, "verified": True, "surface": site.surface,
            "answer": items[-1]["answer"], "items": items}


def failure(site, code, message, items, sending):
    if sending:
        message += " 전송됐을 수 있으므로 자동 재전송하지 마세요."
    if items:
        message += f" 앞선 {len(items)}개 질문은 완료됐습니다. 전체 대화를 다시 보내지 마세요."
    return {"success": False, "verified": False, "surface": site.surface,
            "error": message, "error_code": code, "items": items,
            "failed_turn": len(items) + 1 if sending or items else None,
            "submission_unknown": sending}


def run(site, args, *, reader=None):
    try:
        if reader is not None:
            if args:
                raise ChatError("INVALID_INPUT", "조회에는 질문이나 추가 인자를 받지 않습니다.")
        else:
            prompts = questions(args)
    except ChatError as exc:
        return failure(site, exc.code, str(exc), [], False)
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        return failure(site, "NO_PLAYWRIGHT", "Playwright 설치를 확인하세요.", [], False)
    result = None
    deadline = time.monotonic() + BUDGET_SECONDS
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(timeout=15000)
            try:
                page = browser.new_page(locale="ko-KR", timezone_id="Asia/Seoul")
                result = reader(site, page) if reader else converse(site, page, prompts, deadline)
            finally:
                browser.close()
    except ChatError as exc:
        return failure(site, exc.code, str(exc), [], False)
    except Error:
        if reader and result is None:
            return failure(site, "READ_ERROR", "브라우저에서 요청한 표를 읽지 못했습니다.", [], False)
        if result is None:
            return failure(site, "BROWSER_ERROR", "Playwright Chromium 실행 환경을 확인하세요.", [], False)
        # 종료 오류로 이미 관측한 응답이나 부분 전송 사실을 지우지 않는다.
        result["cleanup_warning"] = "브라우저 종료를 확인하지 못했습니다."
    return result
