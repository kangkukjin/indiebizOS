"""
browser_session.py - 작업별 BrowserSession + 공통 유틸리티

브라우저 세션 관리, ref 매핑, locator 탐색, 출력 경로 등
모든 브라우저 도구 모듈이 공유하는 핵심 컴포넌트.

Version: 4.1.0
"""

import os
import re
import json
import asyncio
import time
from weakref import WeakKeyDictionary, WeakValueDictionary
from contextvars import ContextVar
from contextlib import contextmanager

from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Any
from urllib.parse import urlparse
from common.pkg_utils import load_singleton

from runtime_work import AdmissionClosed, scope, service_scope

BrowserEvents = load_singleton(__file__, "browser_events").BrowserEvents

_session_owner = ContextVar("browser_session_owner", default="")


@contextmanager
def owner_scope(owner):
    token = _session_owner.set(owner)
    try:
        yield
    finally:
        _session_owner.reset(token)


# ─────────────────────────────────────────────
# 상수
# ─────────────────────────────────────────────
NAVIGATE_TIMEOUT = 15000
LOCATOR_TIMEOUT = 5000
ACTION_TIMEOUT = 10000
WAIT_DEFAULT_TIMEOUT = 10000
AUTO_CLOSE_SECONDS = 180
CLOSE_STEP_TIMEOUT_SECONDS = 5
STORAGE_STATE_TIMEOUT_SECONDS = 3
MAX_CONSOLE_LOGS = 1000
MAX_NETWORK_LOGS = 500
BLOCKED_URL_SCHEMES = {"javascript:", "data:", "file:", "vbscript:"}


def normalize_url(url: str) -> str:
    """스킴 없는 주소에만 https:// 를 붙인다. 빈 페이지(about:blank)는 그대로 둔다.

    ep4214: about:blank 에 https:// 를 붙여 `https://about:blank` 로 보내 다섯 번 연속 실패했다.
    세 진입점(navigate·새 탭·Chrome 드라이버)이 각자 같은 줄을 들고 있던 것을 한 벌로 모은다."""
    stripped = (url or "").strip()
    if stripped.lower().startswith(("http://", "https://")) or stripped.lower() == "about:blank":
        return stripped
    return "https://" + stripped

# 내부 기본 세션 전용 자동 상태 파일. 작업별 세션은 이 파일을 공유하지 않는다.
# 내부 크롤러의 로그인 상태를 보존한다. 작업 세션은 cookies save/load를 명시한다.
# storage_state를 사용해 Chromium 프로필 디렉터리 잠금 충돌을 피한다.
AUTO_STATE_FILENAME = "_auto_state.json"

# Stealth User-Agent (일반 Chrome처럼 보이도록)
STEALTH_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

# 초기화는 환경 호환성만 담당한다. 동의·약관 버튼은 명시적 조작으로만 누른다.
STEALTH_INIT_SCRIPT = """
    Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
    Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
    window.chrome = { runtime: {} };
"""

# Playwright lazy import
_playwright_module = None


def _get_playwright():
    global _playwright_module
    if _playwright_module is None:
        from playwright.async_api import async_playwright
        _playwright_module = async_playwright
    return _playwright_module


class BrowserSession:
    """
    작업별 브라우저 세션(내부 직접 소비자의 기본 세션 별도).

    - 180초 비활성 시 자동 종료
    - 다중 탭 관리 (tab_id → Page)
    - iframe 전환 지원
    - ref 매핑 저장 (스냅샷에서 생성된 ref → 요소 정보)
    - 콘솔 로그 수집
    - 네트워크 요청 캡처
    - Dialog(alert/confirm/prompt) 자동 처리
    - Stealth 모드 (봇 감지 우회)
    - 작업별 쿠키 격리. 공용 자동 상태 파일은 내부 기본 세션만 사용한다.
    """

    _instance = None
    _sessions = WeakValueDictionary()
    storage_state_bounded = True

    def __init__(self):
        self.owner = _session_owner.get()
        self._operation_lock = asyncio.Lock()
        self._dialog_policy = "dismiss"
        self._dialog_text = ""
        self._operation_dialogs = []
        self._playwright = None
        self._browser = None
        self._context = None
        self._last_activity = 0.0
        self._timeout_seconds = AUTO_CLOSE_SECONDS
        self._cleanup_task = None
        self._close_generation = 0
        self._headless = True
        self._ensure_lock = asyncio.Lock()
        self._storage_lock = asyncio.Lock()
        self._storage_key = None
        self._storage_outcome = None
        self._storage_saved_at = 0.0

        # 탭 관리
        self._pages: Dict[str, Any] = {}
        self._tab_counter = 0
        self._active_tab_id: str = ""

        # iframe 관리
        self._active_frame = None

        # ref 매핑
        self._ref_map: Dict[str, dict] = {}
        self._ref_counter = 0
        self._snapshot_url: Optional[str] = None

        # 콘솔 로그
        self._console_logs: deque = deque(maxlen=MAX_CONSOLE_LOGS)

        # 네트워크 요청 캡처
        self._network_logs: deque = deque(maxlen=MAX_NETWORK_LOGS)
        self._answered_requests = WeakKeyDictionary()   # 요청 → 응답 줄(뒤늦은 중단을 같은 줄에 적는다)
        self._capture_network = False

        # Dialog 기록
        self._last_dialog: Optional[dict] = None
        self.events = BrowserEvents(self)

    @classmethod
    def get_instance(cls):
        owner = _session_owner.get()
        if owner:
            session = cls._sessions.get(owner)
            if session is None:
                session = cls()
                cls._sessions[owner] = session
            return session
        if cls._instance is None:
            cls._instance = BrowserSession()
        return cls._instance

    def _reset_timer(self):
        if self._cleanup_task and not self._cleanup_task.done():
            self._cleanup_task.cancel()
        self._last_activity = time.time()
        self._close_generation += 1
        try:
            loop = asyncio.get_event_loop()
            with service_scope():
                self._cleanup_task = loop.create_task(
                    self._auto_close(self._close_generation)
                )
        except RuntimeError:
            pass

    async def _auto_close(self, generation: int):
        await asyncio.sleep(self._timeout_seconds)
        async with self._operation_lock, self._ensure_lock:
            if generation != self._close_generation:
                return
            if time.time() - self._last_activity >= self._timeout_seconds:
                print(f"[브라우저] {self._timeout_seconds}초 비활성 — 자동 종료")
                try:
                    with scope("browser-auto-close", kind="finalizer"):
                        await self._close_internal()
                except AdmissionClosed:
                    return  # 재기동 관문이 닫혔으면 새 저장/종료 작업을 시작하지 않는다.

    async def ensure_browser(self, headless=True):
        """브라우저가 실행 중인지 확인하고, 없으면 생성. Page 반환."""
        async with self._ensure_lock:
            # 크롤러의 None은 기존 headful/headless 모드를 그대로 유지한다.
            if headless is None:
                headless = self._headless if self.is_active else True
            return await self._ensure_browser_locked(headless)

    async def _ensure_browser_locked(self, headless):
        self._last_activity = time.time()
        self._close_generation += 1

        if not self._pages or self._active_tab_id not in self._pages:
            if self._context and self._browser and self._browser.is_connected() and self._headless == headless:
                await self.new_tab()
            else:
                if self._browser is not None or self._playwright is not None:
                    await self._close_internal()
                await self._start_browser(headless)
        elif not self.is_active:
            await self._close_internal()
            await self._start_browser(headless)
        elif self._headless != headless:
            print(f"[브라우저] headless 모드 변경 ({self._headless} → {headless}), 재시작")
            await self._close_internal()
            await self._start_browser(headless)
        self._reset_timer()
        return self.page

    async def _start_browser(self, headless=True):
        self._headless = headless
        self._capture_network = True
        self.events.downloads.clear()
        async_playwright = _get_playwright()

        if self._playwright is None:
            # 호출의 await는 계속 보호한다. 상주 transport/드라이버만 작업에서
            # 분리하며 프로세스 영수증은 워커 종료·크래시 때 회수하도록 남긴다.
            with service_scope(own_processes=True):
                self._playwright = await async_playwright().start()

        self._browser = await self._playwright.chromium.launch(
            headless=headless,
            args=[
                '--disable-blink-features=AutomationControlled',
                '--no-first-run',
                '--no-default-browser-check',
                '--disable-infobars',
                '--disable-extensions',
                '--disable-dev-shm-usage',
            ]
        )
        context_kwargs = dict(
            viewport={'width': 1280, 'height': 720},
            locale='ko-KR',
            timezone_id='Asia/Seoul',
            user_agent=STEALTH_UA,
        )
        # 저장된 로그인 상태(쿠키+localStorage) 자동 복원
        state_path = get_cookies_dir() / AUTO_STATE_FILENAME
        if not self.owner and state_path.exists():
            context_kwargs["storage_state"] = str(state_path)
        try:
            self._context = await self._browser.new_context(**context_kwargs)
        except Exception:
            # 상태 파일이 손상됐으면 무시하고 깨끗한 컨텍스트로
            context_kwargs.pop("storage_state", None)
            self._context = await self._browser.new_context(**context_kwargs)

        # 새 탭(팝업) 자동 감지
        self._context.on("page", self._on_new_page)
        self._context.on("response", self._on_response)
        self._context.on("requestfailed", self._on_request_failed)

        # 첫 번째 페이지 생성
        page = await self._context.new_page()
        tab_id = next((key for key, value in self._pages.items() if value is page), None)
        if tab_id is None:
            self._on_new_page(page)
        self._active_frame = None

        # 환경 호환성 초기화(자동 클릭 없음)
        await page.add_init_script(STEALTH_INIT_SCRIPT)

        # 콘솔/네트워크/Dialog 훅은 페이지 등록 시 한 번만 설치한다.
        self._console_logs = deque(maxlen=MAX_CONSOLE_LOGS)
        self._network_logs = deque(maxlen=MAX_NETWORK_LOGS)

        # ref 맵 초기화
        self._ref_map = {}
        self._ref_counter = 0

        print(f"[브라우저] 시작 (headless={headless})")

    def _setup_page_hooks(self, page):
        """페이지에 콘솔/네트워크/Dialog 훅 설정"""
        page.on("console", self._on_console_message)
        page.on("dialog", self._on_dialog)
        tab_id = next(key for key, value in self._pages.items() if value is page)
        self.events.page_hooks(page, tab_id)

    def _on_new_page(self, page):
        """새 탭/팝업 자동 감지 핸들러 — 직접 생성과 이벤트의 중복 등록을 막는다."""
        if any(existing is page for existing in self._pages.values()):
            return
        self._tab_counter += 1
        tab_id = f"{self.owner[:12]}-t{self._tab_counter}" if self.owner else f"t{self._tab_counter}"
        self._pages[tab_id] = page
        self._active_tab_id = tab_id
        self._active_frame = None
        self.clear_refs()
        self._setup_page_hooks(page)
        self.events.record("opened_tabs", tab_id=tab_id, url=page.url)
        print(f"[브라우저] 새 탭 감지: {tab_id}")

    def _on_console_message(self, msg):
        self._console_logs.append({
            "type": msg.type,
            "text": msg.text,
            "timestamp": datetime.now().isoformat(),
        })

    async def _on_dialog(self, dialog):
        """조작 한 번에 지정한 정책만 적용하고 실제 승인·취소를 반환한다."""
        self._last_dialog = {
            "type": dialog.type,
            "message": dialog.message,
            "default_value": dialog.default_value,
            "timestamp": datetime.now().isoformat(),
        }
        print(f"[브라우저] Dialog 감지 ({dialog.type}): {dialog.message[:100]}")
        record = self._last_dialog
        record["action"] = self._dialog_policy
        self._operation_dialogs.append(record)
        try:
            if self._dialog_policy == "accept":
                await dialog.accept(self._dialog_text if dialog.type == "prompt" else None)
            else:
                await dialog.dismiss()
            record["handled"] = True
        except Exception as exc:
            record.update(handled=False, error=str(exc))

    def _on_response(self, response):
        """네트워크 응답 캡처"""
        self.events.response(response)
        if not self._capture_network:
            return
        try:
            row = {
                "url": response.url,
                "status": response.status,
                "method": response.request.method,
                "resource_type": response.request.resource_type,
                "timestamp": datetime.now().isoformat(),
            }
            self._network_logs.append(row)
            self._answered_requests[response.request] = row
        except Exception:
            pass

    def _on_request_failed(self, request):
        """HTTP 응답 없는 연결/취소 실패도 요청 기록에 남긴다. 본문·헤더는 수집하지 않는다.

        응답을 받은 요청도 본문을 읽지 않은 채 화면을 떠나면 뒤늦게 실패로 통지된다. 그것은 새 요청이
        아니므로 줄을 더하지 않고 응답 줄에 끊긴 사유(`body_failure`)만 적는다."""
        answered = self._answered_requests.pop(request, None)
        if answered is not None:
            answered["body_failure"] = request.failure
            return
        if self._capture_network:
            self._network_logs.append({
                "url": request.url, "status": None, "method": request.method,
                "resource_type": request.resource_type, "failure": request.failure,
                "timestamp": datetime.now().isoformat(),
            })

    @property
    def page(self):
        """현재 활성 탭의 Page 반환 (iframe 전환 시 frame 반환)"""
        if self._active_frame:
            return self._active_frame
        return self._pages.get(self._active_tab_id)

    @property
    def raw_page(self):
        """iframe 무시, 실제 Page 객체 반환"""
        return self._pages.get(self._active_tab_id)

    @property
    def is_active(self):
        try:
            page = self._pages.get(self._active_tab_id)
            return (
                page is not None
                and not page.is_closed()
                and self._browser is not None
                and self._browser.is_connected()
            )
        except Exception:
            return False

    # ── ref 관리 ──

    def get_ref(self, ref: str) -> Optional[dict]:
        return self._ref_map.get(ref)

    def clear_refs(self):
        self._ref_map = {}
        self._ref_counter = 0
        self._snapshot_url = None

    def add_ref(self, element_info: dict) -> str:
        self._ref_counter += 1
        ref = f"e{self._ref_counter}"
        self._ref_map[ref] = element_info
        return ref

    # ── 탭 관리 ──

    @property
    def active_tab_id(self):
        return self._active_tab_id

    @property
    def tab_ids(self):
        return list(self._pages.keys())

    def get_tab_page(self, tab_id: str):
        return self._pages.get(tab_id)

    async def new_tab(self, url: str = None) -> str:
        """새 탭 생성. tab_id 반환."""
        if not self._context:
            return ""
        page = await self._context.new_page()
        tab_id = next((key for key, value in self._pages.items() if value is page), None)
        if tab_id is None:
            self._on_new_page(page)
            tab_id = self._active_tab_id
        try:
            await page.add_init_script(STEALTH_INIT_SCRIPT)
            self.clear_refs()
            if url:
                url_lower = url.lower().strip()
                for scheme in BLOCKED_URL_SCHEMES:
                    if url_lower.startswith(scheme):
                        return tab_id
                url = normalize_url(url)
                await page.goto(url, wait_until="domcontentloaded", timeout=NAVIGATE_TIMEOUT)
            return tab_id
        except BaseException:
            # 호출자가 tab_id를 받기 전에 취소·탐색 실패해도 생성한 탭을 회수한다.
            await self.close_tab(tab_id)
            raise

    def switch_tab(self, tab_id: str) -> bool:
        if tab_id not in self._pages:
            return False
        page = self._pages[tab_id]
        if page.is_closed():
            del self._pages[tab_id]
            return False
        self._active_tab_id = tab_id
        self._active_frame = None
        self.clear_refs()
        return True

    async def close_tab(self, tab_id: str = None) -> bool:
        target_id = tab_id or self._active_tab_id
        if target_id not in self._pages:
            return False

        page = self._pages[target_id]
        try:
            if not page.is_closed():
                await page.close()
        except Exception:
            pass
        if not page.is_closed():
            return False
        self.events.closed(page, target_id)

        return True

    # ── iframe 관리 ──

    def set_active_frame(self, frame):
        self._active_frame = frame
        self.clear_refs()

    def reset_frame(self):
        self._active_frame = None
        self.clear_refs()

    # ── 네트워크 캡처 제어 ──

    def start_network_capture(self):
        self._capture_network = True
        self._network_logs.clear()

    def stop_network_capture(self):
        self._capture_network = False

    def get_network_logs(self, url_pattern: str = None, limit: int = 50) -> list:
        logs = list(self._network_logs)
        if url_pattern:
            logs = [l for l in logs if url_pattern in l.get("url", "")]
        return logs[-limit:]

    # ── 로그인 상태 영속 ──

    async def save_storage_state(self):
        """기본 세션의 자동 저장을 직렬화하고 실패한 같은 상태를 종료 때 반복하지 않는다."""
        if not self._context or self.owner:
            return {'success': True, 'skipped': True}
        context, generation = self._context, self._close_generation
        async with self._storage_lock:
            key = (id(context), generation)
            if self._context is not context:
                return {'success': False, 'skipped': True, 'error': 'ContextChanged'}
            if self._storage_key == key and self._storage_outcome and (
                    not self._storage_outcome['success'] or time.monotonic() - self._storage_saved_at < 1):
                return {**self._storage_outcome, 'skipped': True}
            try:
                # 호출자마다 1초/5초로 취소하지 않는다. 경로를 넘기지 않아 취소·실패가
                # 마지막 정상 상태 파일을 훼손하지 않으며, 완료된 스냅샷만 원자 교체한다.
                state = await asyncio.wait_for(context.storage_state(), STORAGE_STATE_TIMEOUT_SECONDS)
                await asyncio.to_thread(_write_auto_state, get_cookies_dir() / AUTO_STATE_FILENAME, state)
                outcome = {'success': True}
            except Exception as exc:
                outcome = {'success': False, 'error': type(exc).__name__}
            self._storage_key, self._storage_outcome = key, outcome
            self._storage_saved_at = time.monotonic()
            return outcome

    # ── 종료 ──

    async def close(self):
        async with self._ensure_lock:
            await self._close_internal()

    async def _close_step(self, label, operation):
        try:
            result = await asyncio.wait_for(operation(), CLOSE_STEP_TIMEOUT_SECONDS)
            if isinstance(result, dict) and result.get('success') is False and not result.get('skipped'):
                print(f"[브라우저] 종료 단계 {label}: {result.get('error', '실패')}")
        except Exception as exc:
            print(f"[브라우저] 종료 단계 {label}: {type(exc).__name__}")

    async def _close_internal(self):
        cleanup = self._cleanup_task
        self._cleanup_task = None
        if cleanup and cleanup is not asyncio.current_task() and not cleanup.done():
            cleanup.cancel()
        await self.events.cancel_downloads()
        # 응답하지 않는 브라우저가 finalizer를 영구 점유하지 않도록 단계별 제한.
        # context.close가 모든 탭을 닫으므로 탭 수만큼 대기하지 않는다.
        try:
            await self._close_step("storage", self.save_storage_state)
        finally:
            try:
                try:
                    if self._context:
                        await self._close_step("context", self._context.close)
                finally:
                    try:
                        if self._browser:
                            await self._close_step("browser", self._browser.close)
                    finally:
                        if self._playwright:
                            await self._close_step("driver", self._playwright.stop)
            finally:
                self._clear_closed_state()

    def _clear_closed_state(self):
        self._pages.clear()
        self._context = None
        self._browser = None
        self._playwright = None
        self._active_tab_id = ""
        self._active_frame = None
        self._tab_counter = 0
        self._ref_map = {}
        self._ref_counter = 0
        self._snapshot_url = None
        self._console_logs = deque(maxlen=MAX_CONSOLE_LOGS)
        self._network_logs = deque(maxlen=MAX_NETWORK_LOGS)
        self._last_dialog = None
        self._capture_network = False
        self._storage_key = self._storage_outcome = None
        print("[브라우저] 종료 완료")


def _write_auto_state(path, state):
    """완료된 상태만 0600 임시 파일을 거쳐 게시한다."""
    import tempfile
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix='.auto-state-', delete=False) as stream:
            temporary = Path(stream.name)
            os.chmod(temporary, 0o600)
            json.dump(state, stream, ensure_ascii=False)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


# ─────────────────────────────────────────────
# 유틸리티 함수
# ─────────────────────────────────────────────

def ensure_active():
    """브라우저 활성 확인. 비활성이면 에러 dict 반환."""
    session = BrowserSession.get_instance()
    if not session.is_active:
        return {"success": False,
                "error": ("브라우저가 열려있지 않습니다(아직 시작 전이거나, 창이 닫혔거나, "
                          f"{AUTO_CLOSE_SECONDS}초 비활성으로 자동 종료). "
                          '[limbs:browser]{op: "navigate", url: "…"} 로 먼저 여세요.')}
    session._reset_timer()
    return None


def check_stale_ref(session, ref: str) -> Optional[dict]:
    """ref 유효성 검증."""
    element_info = session.get_ref(ref)
    if not element_info:
        return {"success": False, "error": f"ref '{ref}'를 찾을 수 없습니다. browser_snapshot을 다시 호출하세요."}

    if session._snapshot_url and session.page:
        try:
            current_url = session.page.url
            if current_url != session._snapshot_url:
                element_info["_stale_warning"] = (
                    f"주의: 스냅샷 이후 URL이 변경되었습니다 "
                    f"({session._snapshot_url} → {current_url}). "
                    f"ref가 유효하지 않을 수 있습니다."
                )
        except Exception:
            pass

    return None


async def find_locator(page, element_info: dict, input_mode: bool = False, retry: bool = True):
    """
    공통 locator 찾기 로직 (v4.0).

    탐색 우선순위:
    1. CSS selector (가장 정확)
    2. XPath
    3. role + name (접근성 트리)
    4. text 매칭
    5. label/placeholder (입력 필드)
    6. 이름·selector가 원래 없을 때만 유일한 role 후보

    retry=True이면 첫 시도 실패 시 0.5초 대기 후 한 번 더 시도.
    """
    locator = await _find_locator_once(page, element_info, input_mode)
    if locator:
        return locator

    # 재시도: 동적 페이지에서 요소가 아직 렌더링되지 않았을 수 있음
    if retry:
        await asyncio.sleep(0.5)
        locator = await _find_locator_once(page, element_info, input_mode)
        if locator:
            return locator

    return None


async def _find_locator_once(page, element_info: dict, input_mode: bool = False):
    """원래 신원을 유지하는 유일 후보만 선택한다. 부재·중복은 새 snapshot이 필요하다."""
    role = element_info.get("role", "")
    name = element_info.get("name", "")
    selector = element_info.get("selector", "")
    xpath = element_info.get("xpath", "")
    candidates = []
    # 이름/역할을 알면 CSS 후보도 같은 접근성 신원으로 교차 검증한다.
    named = _identity_locator(page, role, name) if role and name else None
    if selector:
        loc = page.locator(selector)
        candidates.append(loc.and_(named) if named is not None else loc)
    if xpath:
        loc = page.locator(f"xpath={xpath}")
        candidates.append(loc.and_(named) if named is not None else loc)
    if named is not None:
        candidates.append(named)
    elif name:
        candidates.append(page.get_by_text(name, exact=True))
    if input_mode and name:
        candidates.extend([page.get_by_label(name, exact=True),
                           page.get_by_placeholder(name, exact=True)])
    # 원래 이름도 selector도 없던 요소에만 역할 자체가 신원이다.
    if role and not (name or selector or xpath):
        candidates.append(_identity_locator(page, role, name))
    for locator in candidates:
        try:
            if await locator.count() != 1:
                continue
            await locator.wait_for(state="visible", timeout=LOCATOR_TIMEOUT)
            return locator
        except Exception:
            continue
    return None


def _identity_locator(page, role: str, name: str):
    """CDP 역할을 같은 신원의 Playwright locator로 연결한다.

    Chromium의 DisclosureTriangle은 ARIA button이 아니다. 네이티브 summary만
    후보로 삼고, 명시 접근성 이름과 본문 이름을 구별한다. 선택자 교차 검증과
    유일성 검사는 호출자가 일반 요소와 동일하게 적용한다.
    """
    if role != "disclosuretriangle":
        return page.get_by_role(role, name=name, exact=True) if name else page.get_by_role(role)
    summaries = page.locator('details > summary:first-of-type:not([role])')
    if not name:
        return summaries
    labelled = summaries.and_(page.get_by_label(name, exact=True))
    # aria-label/labelledby가 있으면 보이는 글자가 예전 이름과 같아도 대체하지 않는다.
    unlabelled = page.locator(
        'details > summary:first-of-type:not([role]):not([aria-label]):not([aria-labelledby])'
    ).filter(has_text=re.compile(r"^\s*" + r"\s+".join(map(re.escape, name.split())) + r"\s*$"))
    return labelled.or_(unlabelled)


async def find_by_selector(page, selector: str, timeout: int = LOCATOR_TIMEOUT):
    """CSS selector 또는 XPath로 직접 요소 찾기 (ref 없이)"""
    try:
        if selector.startswith("//") or selector.startswith("xpath="):
            sel = selector if selector.startswith("xpath=") else f"xpath={selector}"
            locator = page.locator(sel).first
        else:
            locator = page.locator(selector).first
        await locator.wait_for(state="visible", timeout=timeout)
        return locator
    except Exception:
        return None


def get_output_dir(project_path: str, subdir: str = "") -> Path:
    """출력 디렉토리 경로 반환"""
    base_dir = Path(project_path)
    out_dir = base_dir / "outputs"
    if subdir:
        out_dir = out_dir / subdir

    if not base_dir.exists() or str(base_dir) == ".":
        pkg_dir = Path(__file__).parent
        for parent in pkg_dir.parents:
            candidate = parent / "outputs"
            if parent.name == "indiebizOS" or candidate.exists():
                out_dir = candidate / subdir if subdir else candidate
                break

    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def get_cookies_dir() -> Path:
    """쿠키 저장 디렉토리 경로 반환"""
    pkg_dir = Path(__file__).parent
    for parent in pkg_dir.parents:
        if parent.name == "indiebizOS":
            cookies_dir = parent / "data" / "browser_cookies"
            cookies_dir.mkdir(parents=True, exist_ok=True)
            return cookies_dir
    cookies_dir = pkg_dir / "cookies"
    cookies_dir.mkdir(parents=True, exist_ok=True)
    return cookies_dir


def format_snapshot_text(elements: List[dict]) -> str:
    """스냅샷을 텍스트 형태로 포맷"""
    lines = []
    for el in elements:
        ref = el.get("ref", "")
        role = el.get("role", "")
        name = el.get("name", "")
        value = el.get("value", "")

        parts = [f"[{ref}]", role]
        if name:
            parts.append(f'"{name}"')
        if value:
            parts.append(f"value={value}")
        if el.get("focused"):
            parts.append("(focused)")
        if el.get("disabled"):
            parts.append("(disabled)")
        if el.get("checked"):
            parts.append("(checked)")

        lines.append(" ".join(parts))

    return "\n".join(lines)


def select_request(params):
    """공통 select 입력: 표시명 label 또는 기존 value/values (value·표시명 매칭)."""
    keys = [key for key in ("value", "values", "label") if params.get(key) is not None]
    if len(keys) != 1:
        raise ValueError("select는 value, values, label 중 하나만 지정하세요.")
    key = keys[0]
    value = params[key]
    if key == "values":
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValueError("values는 문자열 목록이어야 합니다 (빈 목록은 선택 해제).")
        return key, value
    if not isinstance(value, str):
        raise ValueError(f"{key}는 문자열이어야 합니다.")
    return key, [value]
