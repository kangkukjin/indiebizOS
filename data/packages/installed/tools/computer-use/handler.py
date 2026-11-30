"""
computer-use 도구 패키지 핸들러
macOS 데스크톱 자동화: 스크린샷 캡처 + 마우스/키보드 제어

좌표 시스템:
- AI는 항상 1280x800 가상 좌표로 작업
- handler가 실제 화면 해상도로 자동 변환
- Retina 디스플레이 포함 모든 해상도 대응

의존성: pyautogui, Pillow
안전: pyautogui.FAILSAFE=True (마우스를 화면 모서리로 이동하면 긴급 정지)
"""

import json
import base64
import io
import re
import time
import platform
import subprocess
import tempfile
import os
import math
import uuid
import threading

# ── 상수 ──
VIRTUAL_WIDTH = 1280
VIRTUAL_HEIGHT = 800
ACTION_PAUSE = 0.1  # 액션 간 최소 딜레이 (초)
SCREENSHOT_WAIT = 0.4  # 액션 후 스크린샷 대기 (초)

# ── Lazy import (필요할 때만 로드) ──
_pyautogui = None
_Image = None


def _get_pyautogui():
    """pyautogui lazy import + 안전 설정"""
    global _pyautogui
    if _pyautogui is None:
        import pyautogui
        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = ACTION_PAUSE
        _pyautogui = pyautogui
    return _pyautogui


def _get_pil_image():
    """Pillow Image lazy import"""
    global _Image
    if _Image is None:
        from PIL import Image
        _Image = Image
    return _Image


# ── 좌표 변환 ──

def _get_screen_size():
    """실제 화면 크기 반환"""
    pag = _get_pyautogui()
    return pag.size()


def _virtual_to_actual(x, y):
    """1280x800 가상 좌표 → 실제 화면 좌표"""
    aw, ah = _get_screen_size()
    return int(x * aw / VIRTUAL_WIDTH), int(y * ah / VIRTUAL_HEIGHT)


def _actual_to_virtual(x, y):
    """실제 화면 좌표 → 1280x800 가상 좌표"""
    aw, ah = _get_screen_size()
    return int(x * VIRTUAL_WIDTH / aw), int(y * VIRTUAL_HEIGHT / ah)


def _validate_coords(x, y):
    """좌표 범위 검증"""
    if not (0 <= x < VIRTUAL_WIDTH and 0 <= y < VIRTUAL_HEIGHT):
        raise ValueError(f"좌표 ({x},{y})가 범위를 벗어났습니다 (0~{VIRTUAL_WIDTH - 1}, 0~{VIRTUAL_HEIGHT - 1})")


# ── 스크린샷 캡처 ──

def _capture_screenshot(region=None):
    """화면 캡처 → 1280x800 리사이즈 → base64 반환

    Returns:
        dict: {"base64": str, "media_type": "image/png"}
    """
    Image = _get_pil_image()
    fd, tmp_path = tempfile.mkstemp(prefix="indiebiz_cu_", suffix=".png")
    os.close(fd)

    try:
        if platform.system() == "Darwin":
            # macOS: screencapture (Retina 대응)
            if region:
                ax, ay = _virtual_to_actual(region["x"], region["y"])
                aw = int(region["width"] * _get_screen_size()[0] / VIRTUAL_WIDTH)
                ah = int(region["height"] * _get_screen_size()[1] / VIRTUAL_HEIGHT)
                r = subprocess.run(
                    ["screencapture", "-x", "-R", f"{ax},{ay},{aw},{ah}", tmp_path],
                    capture_output=True, timeout=5
                )
            else:
                r = subprocess.run(
                    ["screencapture", "-x", tmp_path],
                    capture_output=True, timeout=5
                )

            if r.returncode != 0 or not os.path.exists(tmp_path) or os.path.getsize(tmp_path) < 100:
                raise PermissionError(
                    "스크린샷 캡처 실패. 시스템 환경설정 > 개인정보 보호 > 화면 기록에서 "
                    "Python(또는 터미널 앱)에 권한을 부여하세요."
                )
            img = Image.open(tmp_path)
        else:
            # Windows/Linux
            from PIL import ImageGrab
            img = ImageGrab.grab()
            if region:
                left = int(region["x"] * img.width / VIRTUAL_WIDTH)
                top = int(region["y"] * img.height / VIRTUAL_HEIGHT)
                right = int((region["x"] + region["width"]) * img.width / VIRTUAL_WIDTH)
                bottom = int((region["y"] + region["height"]) * img.height / VIRTUAL_HEIGHT)
                img = img.crop((left, top, right, bottom))

        # 1280x800으로 리사이즈
        img_resized = img.resize((VIRTUAL_WIDTH, VIRTUAL_HEIGHT), Image.LANCZOS)

        # base64 변환
        buffer = io.BytesIO()
        img_resized.save(buffer, format="PNG", optimize=True)
        b64_data = base64.b64encode(buffer.getvalue()).decode("utf-8")

        return {"base64": b64_data, "media_type": "image/png"}

    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)


def _make_image_result(text, img_data, extra_details=None):
    """이미지를 포함한 도구 결과 생성

    Args:
        text: AI에게 보낼 텍스트 설명
        img_data: _capture_screenshot() 반환값
        extra_details: UI용 추가 정보

    Returns:
        dict: {"content": str, "images": list, "details": dict}
    """
    details = {"resolution": f"{VIRTUAL_WIDTH}x{VIRTUAL_HEIGHT}"}
    if extra_details:
        details.update(extra_details)

    return {
        "content": text,
        "images": [img_data],
        "details": details
    }


# ── 도구 구현 ──

def _do_screenshot(tool_input):
    """computer_screenshot: 화면 캡처"""
    region = tool_input.get("region")
    if region is None and any(k in tool_input for k in ("x", "y", "width", "height")):
        region = {k: tool_input.get(k) for k in ("x", "y", "width", "height")}
    if region is not None:
        if not isinstance(region, dict) or any(
                type(region.get(k)) not in (int, float) for k in ("x", "y", "width", "height")):
            raise ValueError("영역은 x,y,width,height 숫자가 모두 필요합니다.")
        _validate_coords(region["x"], region["y"])
        if not (region["width"] > 0 and region["height"] > 0
                and region["x"] + region["width"] <= VIRTUAL_WIDTH
                and region["y"] + region["height"] <= VIRTUAL_HEIGHT):
            raise ValueError("캡처 영역이 화면을 벗어났거나 크기가 0 이하입니다.")
    img_data = _capture_screenshot(region)

    text = f"현재 화면 스크린샷입니다 ({VIRTUAL_WIDTH}x{VIRTUAL_HEIGHT}). 이미지를 분석하여 UI 요소의 위치를 파악하세요."
    return _make_image_result(text, img_data, {
        "actual_resolution": f"{_get_screen_size()[0]}x{_get_screen_size()[1]}",
        "has_region": region is not None
    })


def _click_by_ref(ref, tool_input):
    """ref 기반 클릭 — AXPress(좌표 0) → stale 재탐색 → center 좌표 폴백."""
    info = _AX_SESSION.get(ref)
    if not info:
        return json.dumps({
            "success": False,
            "error": f"알 수 없는 ref: {ref}. [limbs:screen]{{op:\"snapshot\"}}을 먼저 호출하세요.",
        }, ensure_ascii=False)

    method = None
    if _ax_press(info["el"]):
        method = "AXPress"
    else:
        el2 = _ax_refind(info.get("pid"), info.get("role"), info.get("title"))
        if el2 is not None and _ax_press(el2):
            method = "AXPress(재탐색)"

    if method:
        if tool_input.get("screenshot_after", False):
            try:
                time.sleep(SCREENSHOT_WAIT)
                return _make_image_result(
                    f"ref {ref}({info.get('title')}) {method} 완료. 클릭 후 화면:",
                    _capture_screenshot(), {"action": "click", "ref": ref, "method": method})
            except Exception:
                pass
        return json.dumps({"success": True, "action": "click", "ref": ref,
                           "title": info.get("title"), "method": method}, ensure_ascii=False)

    # 폴백: 저장된 center 좌표로 일반 클릭
    if info.get("center"):
        ti = dict(tool_input)
        ti["x"], ti["y"] = info["center"]
        ti.pop("ref", None)
        ti["_expect_pid"] = info["pid"]
        return _do_click(ti)
    return json.dumps({
        "success": False,
        "error": f"ref {ref} 클릭 실패 (AXPress 미지원 + 좌표 없음). center 있는 다른 요소나 OCR 좌표 사용.",
    }, ensure_ascii=False)


def _do_click(tool_input):
    """computer_click: 요소 ref(좌표 0) 우선, 없으면 가상좌표(x,y)."""
    _guard_input(tool_input)
    ref = (tool_input.get("ref") or "").strip()
    if ref:
        return _click_by_ref(ref, tool_input)
    pag = _get_pyautogui()
    vx, vy = tool_input["x"], tool_input["y"]
    button = tool_input.get("button", "left")
    clicks = tool_input.get("clicks", 1)
    screenshot_after = tool_input.get("screenshot_after", True)

    _validate_coords(vx, vy)
    ax, ay = _virtual_to_actual(vx, vy)
    _guard_input(tool_input)
    pag.click(ax, ay, clicks=clicks, button=button)

    action_desc = f"({vx},{vy}) {button}클릭" + (f" x{clicks}" if clicks > 1 else "")

    if screenshot_after:
        time.sleep(SCREENSHOT_WAIT)
        img_data = _capture_screenshot()
        return _make_image_result(
            f"{action_desc} 완료. 클릭 후 화면:",
            img_data,
            {"action": "click", "virtual": {"x": vx, "y": vy}}
        )

    return json.dumps({"success": True, "action": "click", "virtual": {"x": vx, "y": vy}}, ensure_ascii=False)


def _do_type(tool_input):
    """computer_type: 입력칸 ref면 AXValue 직접 설정(좌표 0), 아니면 현재 포커스에 키 입력."""
    _guard_input(tool_input)
    ref = (tool_input.get("ref") or "").strip()
    if ref:
        info = _AX_SESSION.get(ref)
        if not info:
            return json.dumps({"success": False, "error": f"알 수 없는 ref: {ref}. snapshot으로 다시 읽으세요."}, ensure_ascii=False)
        if info:
            if _ax_set_value(info["el"], tool_input.get("text", "")):
                return json.dumps({"success": True, "action": "type", "ref": ref,
                                   "method": "AXValue", "length": len(tool_input.get("text", ""))},
                                  ensure_ascii=False)
            # 폴백: 요소를 눌러 포커스 후 키 입력
            if info.get("center"):
                _do_click({"x": info["center"][0], "y": info["center"][1], "screenshot_after": False,
                           "expect_app": tool_input.get("expect_app"), "_expect_pid": info["pid"]})
                _guard_input(tool_input)
            else:
                return json.dumps({"success": False, "error": f"ref {ref} 입력 실패: 요소에 값을 쓰거나 포커스를 옮길 수 없습니다."}, ensure_ascii=False)
        tool_input = dict(tool_input)
        tool_input.pop("ref", None)
        tool_input["_expect_pid"] = info["pid"]
    pag = _get_pyautogui()
    text = tool_input["text"]
    interval = tool_input.get("interval", 0.02)
    screenshot_after = tool_input.get("screenshot_after", False)

    # macOS에서 한글/유니코드: pbcopy + Cmd+V
    if platform.system() == "Darwin" and any(ord(c) > 127 for c in text):
        subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)
        _guard_input(tool_input)
        pag.hotkey("command", "v")
    else:
        _guard_input(tool_input)
        pag.write(text, interval=interval)

    result_text = f"'{text[:50]}{'...' if len(text) > 50 else ''}' 입력 완료 ({len(text)}자)"

    if screenshot_after:
        time.sleep(SCREENSHOT_WAIT)
        img_data = _capture_screenshot()
        return _make_image_result(
            f"{result_text}. 입력 후 화면:",
            img_data,
            {"action": "type", "length": len(text)}
        )

    return json.dumps({"success": True, "action": "type", "length": len(text)}, ensure_ascii=False)


def _do_key(tool_input):
    """computer_key: 단축키/특수키"""
    _guard_input(tool_input)
    pag = _get_pyautogui()
    key_combo = tool_input["key"]
    screenshot_after = tool_input.get("screenshot_after", False)

    # 키 이름 매핑
    key_map = {
        "cmd": "command", "ctrl": "control", "alt": "option",
        "win": "command", "super": "command",
        "return": "enter", "esc": "escape", "del": "delete",
    }

    parts = [key_map.get(k.strip().lower(), k.strip().lower()) for k in key_combo.split("+")]

    _guard_input(tool_input)
    if len(parts) == 1:
        pag.press(parts[0])
    else:
        pag.hotkey(*parts)

    result_text = f"키 입력: {key_combo}"

    if screenshot_after:
        time.sleep(SCREENSHOT_WAIT)
        img_data = _capture_screenshot()
        return _make_image_result(
            f"{result_text}. 키 입력 후 화면:",
            img_data,
            {"action": "key", "key": key_combo}
        )

    return json.dumps({"success": True, "action": "key", "key": key_combo}, ensure_ascii=False)


def _do_mouse_move(tool_input):
    """computer_mouse_move: 마우스 이동"""
    _guard_input(tool_input)
    pag = _get_pyautogui()
    vx, vy = tool_input["x"], tool_input["y"]
    duration = tool_input.get("duration", 0.3)

    _validate_coords(vx, vy)
    ax, ay = _virtual_to_actual(vx, vy)
    _guard_input(tool_input)
    pag.moveTo(ax, ay, duration=duration)

    return json.dumps({"success": True, "action": "move", "virtual": {"x": vx, "y": vy}}, ensure_ascii=False)


def _do_drag(tool_input):
    """computer_drag: 마우스 드래그"""
    _guard_input(tool_input)
    pag = _get_pyautogui()
    sx, sy = tool_input["start_x"], tool_input["start_y"]
    ex, ey = tool_input["end_x"], tool_input["end_y"]
    duration = tool_input.get("duration", 0.5)
    button = tool_input.get("button", "left")
    screenshot_after = tool_input.get("screenshot_after", True)

    _validate_coords(sx, sy)
    _validate_coords(ex, ey)

    asx, asy = _virtual_to_actual(sx, sy)
    aex, aey = _virtual_to_actual(ex, ey)

    _guard_input(tool_input)
    pag.moveTo(asx, asy, duration=0.1)
    _guard_input(tool_input)
    pag.drag(aex - asx, aey - asy, duration=duration, button=button)

    action_desc = f"({sx},{sy}) → ({ex},{ey}) 드래그"

    if screenshot_after:
        time.sleep(SCREENSHOT_WAIT)
        img_data = _capture_screenshot()
        return _make_image_result(
            f"{action_desc} 완료. 드래그 후 화면:",
            img_data,
            {"action": "drag", "from": {"x": sx, "y": sy}, "to": {"x": ex, "y": ey}}
        )

    return json.dumps({"success": True, "action": "drag"}, ensure_ascii=False)


def _do_scroll(tool_input):
    """computer_scroll: 스크롤"""
    _guard_input(tool_input)
    pag = _get_pyautogui()
    direction = tool_input.get("direction", "down")
    amount = tool_input.get("amount", 3)
    screenshot_after = tool_input.get("screenshot_after", True)

    # 위치 지정이 있으면 이동
    vx = tool_input.get("x")
    vy = tool_input.get("y")
    if vx is not None and vy is not None:
        _validate_coords(vx, vy)
        ax, ay = _virtual_to_actual(vx, vy)
        _guard_input(tool_input)
        pag.moveTo(ax, ay, duration=0.1)

    # 스크롤 실행
    _guard_input(tool_input)
    if direction == "up":
        pag.scroll(amount)
    elif direction == "down":
        pag.scroll(-amount)
    elif direction == "left":
        pag.hscroll(-amount)
    elif direction == "right":
        pag.hscroll(amount)

    action_desc = f"{direction} 방향으로 {amount}칸 스크롤"

    if screenshot_after:
        time.sleep(SCREENSHOT_WAIT)
        img_data = _capture_screenshot()
        return _make_image_result(
            f"{action_desc} 완료. 스크롤 후 화면:",
            img_data,
            {"action": "scroll", "direction": direction, "amount": amount}
        )

    return json.dumps({"success": True, "action": "scroll", "direction": direction, "amount": amount}, ensure_ascii=False)


def _do_cursor_position(tool_input):
    """computer_cursor_position: 현재 커서 위치"""
    pag = _get_pyautogui()
    ax, ay = pag.position()
    vx, vy = _actual_to_virtual(ax, ay)

    return json.dumps({
        "success": True,
        "virtual": {"x": vx, "y": vy},
        "actual": {"x": ax, "y": ay}
    }, ensure_ascii=False)


def _do_screen_info(tool_input):
    """computer_screen_info: 화면 정보 + 권한 확인"""
    aw, ah = _get_screen_size()

    info = {
        "success": True,
        "virtual_resolution": {"width": VIRTUAL_WIDTH, "height": VIRTUAL_HEIGHT},
        "actual_resolution": {"width": aw, "height": ah},
        "scale_factor": round(aw / VIRTUAL_WIDTH, 2),
        "platform": platform.system(),
        "failsafe": "마우스를 화면 모서리로 이동하면 긴급 정지됩니다"
    }

    # macOS 권한 체크
    if platform.system() == "Darwin":
        # 스크린샷 권한 테스트
        try:
            tmp = os.path.join(tempfile.gettempdir(), "indiebiz_cu_test.png")
            r = subprocess.run(["screencapture", "-x", tmp], capture_output=True, timeout=3)
            if os.path.exists(tmp):
                size = os.path.getsize(tmp)
                os.unlink(tmp)
                info["screenshot_permission"] = "OK" if size > 100 else "화면 기록 권한 필요"
            else:
                info["screenshot_permission"] = "화면 기록 권한 필요"
        except Exception:
            info["screenshot_permission"] = "확인 불가"

        # 손쉬운 사용: AXIsProcessTrusted 가 판정, 권한 주체는 책임 프로세스(Python 이 아님).
        info["ax_trusted"] = _ax_trusted()
        info["responsible_app"] = _responsible_app()
        subject = (info["responsible_app"] or {}).get("path") or "백엔드를 띄운 앱(책임 프로세스)"
        missing = []
        if info["screenshot_permission"] != "OK":
            missing.append("화면 기록")
        if info["ax_trusted"] is False:
            missing.append("손쉬운 사용")
        if missing:
            info["note"] = (f"{'·'.join(missing)} 권한이 없습니다. 권한 주체 = 백엔드를 띄운 앱 {subject} — "
                            "시스템 설정 → 개인정보 보호에서 이 앱을 켜고 백엔드를 재기동하세요(Python 이 아님). "
                            "AX 오류는 -25211 만 권한이며 -25204 는 포커스 조회 완료 불가(권한 아님).")
        elif info["ax_trusted"] is None:
            info["note"] = f"손쉬운 사용 상태 확인 불가(AXIsProcessTrusted 호출 실패). 권한 주체 = {subject}."
        else:
            info["note"] = f"화면 기록·손쉬운 사용 권한 OK. 권한 주체 = {subject}."

    # 동작별 실행 조건과 지금 문맥 — AI 가 "지금 어떤 조건에서 실행할 수 있는지"를 알고 조합하게.
    try:
        import control_conditions
        info["conditions"] = _OP_CONDITIONS
        info["screen_context"] = control_conditions.screen_context()
    except Exception:
        pass
    return json.dumps(info, ensure_ascii=False, indent=2)


# ── 화면 독해 (snapshot): AX 접근성 트리(구조) + Vision OCR(글자) ──
# 브라우저 snapshot의 데스크톱 판. 좌표는 click과 같은 1280x800 가상공간으로 통일.

_AX_ROLES = {
    "AXButton", "AXTextField", "AXTextArea", "AXCheckBox", "AXRadioButton",
    "AXMenuItem", "AXMenuButton", "AXPopUpButton", "AXLink", "AXStaticText",
    "AXTab", "AXSlider", "AXComboBox",
}

# snapshot이 부여한 ref → AX 요소 핸들 (브라우저 세션과 동형, 호출 간 유지).
# 좌표 없이 요소를 직접 누르기/입력하기 위한 저장소. snapshot마다 초기화.
_AX_SESSION = {}
_SCREEN_LOCK = threading.RLock()
_AX_GENERATION = ""


def _ax_press(el):
    """좌표 없이 요소를 누름 (AXPress). 브라우저 locator.click()의 데스크톱 판."""
    from ApplicationServices import AXUIElementPerformAction
    try:
        return AXUIElementPerformAction(el, "AXPress") == 0
    except Exception:
        return False


def _ax_set_value(el, text):
    """좌표 없이 입력칸에 값 직접 설정 (AXValue)."""
    from ApplicationServices import AXUIElementSetAttributeValue
    try:
        return AXUIElementSetAttributeValue(el, "AXValue", text) == 0
    except Exception:
        return False


def _ax_refind(pid, role, title):
    """role+title 로 AX 요소 재탐색 (핸들 stale 대응 — 브라우저 stale-ref 처리와 동일 취지)."""
    if not (pid and title):
        return None
    from ApplicationServices import AXUIElementCreateApplication, AXUIElementCopyAttributeValue
    app = AXUIElementCreateApplication(pid)
    found = [None]

    def attr(el, name):
        try:
            err, val = AXUIElementCopyAttributeValue(el, name, None)
            return val if err == 0 else None
        except Exception:
            return None

    def walk(el, depth):
        if found[0] is not None or depth > 18:
            return
        if attr(el, "AXRole") == role and (attr(el, "AXTitle") or attr(el, "AXDescription")) == title:
            found[0] = el
            return
        for k in (attr(el, "AXChildren") or []):
            walk(k, depth + 1)

    walk(app, 0)
    return found[0]


# AX 오류 코드 — 권한은 -25211 하나뿐이다. -25204 는 "조회가 완료되지 않음"이며 권한과 무관
# (10-20 입회 측정: 신뢰된 터미널 아래서도 system-wide 포커스 조회는 -25204, 앱 단위 조회는 0).
_AX_ERR_CANNOT_COMPLETE = -25204   # kAXErrorCannotComplete
_AX_ERR_API_DISABLED = -25211      # kAXErrorAPIDisabled = 손쉬운 사용 권한 없음


def _ax_trusted():
    """AXIsProcessTrusted — 이 프로세스(의 책임 프로세스)가 손쉬운 사용에 켜져 있는가. 확인 불가=None."""
    try:
        from ApplicationServices import AXIsProcessTrusted
        return bool(AXIsProcessTrusted())
    except Exception:
        return None


def _responsible_app():
    """TCC 권한 주체 = 백엔드를 띄운 책임 프로세스(responsibility_get_pid_responsible_for_pid).

    Python 이 아니라 그 조상 앱(예: IndieBiz 시작.app)이 손쉬운 사용 목록의 주체다.
    {"pid","path","name"} 또는 확인 불가=None.
    """
    try:
        import ctypes
        libc = ctypes.CDLL(None)
        fn = libc.responsibility_get_pid_responsible_for_pid
        fn.restype, fn.argtypes = ctypes.c_int, [ctypes.c_int]
        rpid = int(fn(os.getpid()))
        if rpid <= 0:
            return None
        path = None
        try:
            from AppKit import NSRunningApplication
            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(rpid)
            url = app.bundleURL() if app is not None else None
            if url is not None:
                path = str(url.path())
        except Exception:
            pass
        if not path:
            buf = ctypes.create_string_buffer(4096)
            libc.proc_pidpath.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
            if libc.proc_pidpath(rpid, buf, 4096) > 0:
                path = buf.value.decode(errors="replace")
        name = os.path.basename(path.rstrip("/")) if path else None
        return {"pid": rpid, "path": path, "name": name}
    except Exception:
        return None


def _permission_hint():
    """손쉬운 사용 안내 한 문장 — 권한 주체(책임 프로세스)를 실어서."""
    resp = _responsible_app() or {}
    subject = resp.get("path") or resp.get("name") or "백엔드를 띄운 앱(책임 프로세스)"
    return (f"손쉬운 사용 권한이 없습니다. 권한 주체 = 백엔드를 띄운 앱 {subject} — "
            "시스템 설정 → 개인정보 보호 → 손쉬운 사용에서 이 앱을 켜고 백엔드를 재기동하세요(Python 이 아님).")


def _ax_error_message(err, what):
    """AX 오류 코드별 문장. -25211 만 권한, -25204 는 완료 불가(권한 아님), 나머지는 코드만."""
    if err == _AX_ERR_API_DISABLED:
        return f"{what} (AX {err} kAXErrorAPIDisabled): {_permission_hint()}"
    if err == _AX_ERR_CANNOT_COMPLETE:
        return f"{what} (AX {err} kAXErrorCannotComplete): 포커스 조회 완료 불가(권한 아님)."
    return f"{what} (AX {err})"


def _frontmost_app():
    """이벤트 루프가 없는 worker에서 현재 앞 앱을 조회한다.

    1차 = system-wide AXFocusedApplication(AX 서버의 현재 포커스). 이 환경에서는 신뢰 여부와
    무관하게 -25204(완료 불가)가 나므로 그때는 NSWorkspace.frontmostApplication 으로 폴백해
    pid 를 얻고, 앱 단위 AXUIElementCreateApplication(pid) 조회를 이어 신뢰 여부를 판정한다
    (-25211 이면 권한 없음 — 책임 프로세스 경로를 문장에 싣는다). NSWorkspace 값은 daemon 에서
    활성 변경 알림이 처리되지 않으면 오래될 수 있어 system-wide 가 되는 환경에선 그쪽을 우선한다.
    """
    from ApplicationServices import (
        AXUIElementCreateSystemWide, AXUIElementCopyAttributeValue, AXUIElementGetPid,
    )
    from AppKit import NSRunningApplication
    err, focused = AXUIElementCopyAttributeValue(
        AXUIElementCreateSystemWide(), "AXFocusedApplication", None)
    if not err and focused is not None:
        err, pid = AXUIElementGetPid(focused, None)
        if err or not pid:
            raise RuntimeError(_ax_error_message(err, "현재 앱 PID 조회 실패"))
    elif err == _AX_ERR_CANNOT_COMPLETE or (not err and focused is None):
        from AppKit import NSWorkspace
        from ApplicationServices import AXUIElementCreateApplication
        front = NSWorkspace.sharedWorkspace().frontmostApplication()
        if front is None:
            raise RuntimeError(_ax_error_message(_AX_ERR_CANNOT_COMPLETE, "현재 앱 조회 실패"))
        pid = int(front.processIdentifier())
        # 앱 단위 조회 — 신뢰 판정. -25211 만 권한 오류, 그 밖의 코드(창 없음·앱 무응답)는 통과.
        app_err, _ = AXUIElementCopyAttributeValue(AXUIElementCreateApplication(pid), "AXWindows", None)
        if app_err == _AX_ERR_API_DISABLED:
            raise RuntimeError(_ax_error_message(app_err, "앱 단위 AX 조회 실패"))
    else:
        raise RuntimeError(_ax_error_message(err, "현재 앱 조회 실패"))
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if app is None:
        raise RuntimeError("현재 앱이 종료되었습니다. snapshot으로 다시 확인하세요.")
    return {"name": str(app.localizedName()), "pid": int(pid),
            "bundle_id": str(app.bundleIdentifier() or "")}


def _guard_input(tool_input):
    """입력 직전 앱 이름/번들 ID와 ref 소유 PID 확인; 모르면 입력하지 않는다."""
    expected = tool_input.get("expect_app")
    ref = tool_input.get("ref")
    expected_pid = tool_input.get("_expect_pid")
    if expected is None and not ref and expected_pid is None:
        raise ValueError("APP_GUARD_REQUIRED: 입력에는 expect_app(앱 이름·bundle ID) 또는 "
                         "현재 snapshot의 ref가 필요합니다. snapshot으로 대상을 확인하세요.")
    if expected is not None and (not isinstance(expected, str) or not expected.strip()):
        raise ValueError("expect_app은 비어 있지 않은 앱 이름 또는 bundle ID여야 합니다.")
    current = _frontmost_app()
    if expected is not None and expected not in (current["name"], current.get("bundle_id")):
        raise ValueError(f"APP_MISMATCH: 기대 앱 {expected}, 현재 앱 {current['name']}. 입력을 보내지 않았습니다.")
    if expected_pid is not None and expected_pid != current["pid"]:
        raise ValueError("APP_MISMATCH: 입력 대상 PID가 바뀌었습니다.")
    if ref:
        info = _AX_SESSION.get(ref)
        if not info or info.get("pid") != current["pid"]:
            raise ValueError("STALE_REF: 현재 앱과 ref 소유 앱이 다르거나 만료된 ref입니다. snapshot으로 다시 읽으세요.")


def _idle_seconds():
    import Quartz
    return Quartz.CGEventSourceSecondsSinceLastEventType(
        Quartz.kCGEventSourceStateCombinedSessionState, Quartz.kCGAnyInputEventType)


def _do_wait(tool_input):
    """앱 포커스(선택: 입력 유휴 시간)를 기다린다. 앱 실행·활성화는 하지 않는다."""
    expected = tool_input.get("expect_app")
    if not isinstance(expected, str) or not expected.strip():
        raise ValueError("wait는 expect_app이 필요합니다.")
    timeout = tool_input.get("timeout", 5000)
    idle = tool_input.get("idle_seconds", 0)
    for name, value, maximum in (("timeout", timeout, 60000), ("idle_seconds", idle, 60)):
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= maximum:
            raise ValueError(f"{name}은 0~{maximum}의 유한한 숫자여야 합니다.")
    start = time.monotonic()
    while True:
        app = _frontmost_app()
        if expected in (app["name"], app.get("bundle_id")) and (not idle or _idle_seconds() >= idle):
            return json.dumps({"success": True, "app": app["name"], "pid": app["pid"],
                               "bundle_id": app.get("bundle_id"), "waited_ms": round((time.monotonic()-start)*1000)})
        remaining = timeout / 1000 - (time.monotonic() - start)
        if remaining <= 0:
            return json.dumps({"success": False, "error_code": "WAIT_TIMEOUT",
                               "error": f"앱 대기 시간 초과: {expected}", "app": app["name"]}, ensure_ascii=False)
        time.sleep(min(0.1, remaining))


def _ax_elements(pid, max_elems=80, max_depth=18):
    """활성 앱의 AX 접근성 트리 → [{role,title,value,center(가상좌표)}]."""
    from ApplicationServices import (
        AXUIElementCreateApplication, AXUIElementCopyAttributeValue, AXValueGetValue,
    )
    out = []
    app = AXUIElementCreateApplication(pid)

    def attr(el, name):
        try:
            err, val = AXUIElementCopyAttributeValue(el, name, None)
            return val if err == 0 else None
        except Exception:
            return None

    def pt(axval, is_size=False):
        """AXValue(CGPoint/CGSize) → (a,b). AXValueGetValue 우선, 실패 시 repr 파싱 폴백."""
        if axval is None:
            return None
        try:
            ok, s = AXValueGetValue(axval, 2 if is_size else 1, None)
            if ok:
                return (float(s.width), float(s.height)) if is_size else (float(s.x), float(s.y))
        except Exception:
            pass
        # 폴백: "<AXValue ... {value = x:100.0 y:200.0 ...}>" / "w:.. h:.." 파싱
        m = re.search(r'w:(-?[\d.]+)\s+h:(-?[\d.]+)' if is_size
                      else r'x:(-?[\d.]+)\s+y:(-?[\d.]+)', str(axval))
        return (float(m.group(1)), float(m.group(2))) if m else None

    def walk(el, depth):
        if len(out) >= max_elems or depth > max_depth:
            return
        role = attr(el, "AXRole")
        title = attr(el, "AXTitle") or attr(el, "AXDescription")
        value = attr(el, "AXValue")
        if isinstance(value, str) and len(value) > 80:
            value = value[:80] + "…"
        if role in _AX_ROLES and (title or (isinstance(value, str) and value)):
            pos = pt(attr(el, "AXPosition"), False)
            sz = pt(attr(el, "AXSize"), True)
            center = None
            if pos and sz:
                center = list(_actual_to_virtual(pos[0] + sz[0] / 2, pos[1] + sz[1] / 2))
            t = title if isinstance(title, str) else None
            ref = f"{_AX_GENERATION}:e{len(_AX_SESSION)}"
            _AX_SESSION[ref] = {"el": el, "pid": pid, "role": role, "title": t, "center": center}
            out.append({
                "ref": ref,
                "role": role,
                "title": t,
                "value": value if isinstance(value, str) else None,
                "center": center,
            })
        for k in (attr(el, "AXChildren") or []):
            walk(k, depth + 1)

    walk(app, 0)
    return out


def _ocr_lines(png_path, langs=("ko-KR", "en-US"), limit=120):
    """Vision OCR → [{text,center(가상좌표),conf}]. 정규화 bbox를 1280x800으로 직접 매핑."""
    import Quartz
    import Vision
    from Cocoa import NSURL
    src = Quartz.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(png_path), None)
    cg = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLanguages_(list(langs))
    req.setRecognitionLevel_(0)          # 0=accurate
    req.setUsesLanguageCorrection_(True)
    h = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(cg, {})
    h.performRequests_error_([req], None)
    out = []
    for obs in (req.results() or [])[:limit]:
        cand = obs.topCandidates_(1)
        if not cand:
            continue
        bb = obs.boundingBox()           # 정규화, 좌하단 원점
        vx = (bb.origin.x + bb.size.width / 2) * VIRTUAL_WIDTH
        vy = (1 - bb.origin.y - bb.size.height / 2) * VIRTUAL_HEIGHT
        out.append({
            "text": cand[0].string(),
            "center": [round(vx), round(vy)],
            "conf": round(float(cand[0].confidence()), 2),
        })
    return out


def _capture_png():
    p = os.path.join(tempfile.gettempdir(), "indiebiz_cu_snapshot.png")
    subprocess.run(["screencapture", "-x", p], capture_output=True, timeout=8)
    if not os.path.exists(p) or os.path.getsize(p) < 100:
        raise PermissionError("화면 기록 권한 필요 (시스템 설정 > 개인정보 보호 > 화면 기록)")
    return p


def _do_snapshot(tool_input):
    """computer_snapshot: 화면 독해 — AX 구조 + OCR 글자. 요소엔 ref(좌표 없이 누르기용)."""
    global _AX_GENERATION
    _AX_SESSION.clear()  # 이전 snapshot의 ref 무효화
    _AX_GENERATION = uuid.uuid4().hex[:12]
    app = None
    result = {
        "app": None, "elements": [], "elements_note": None,
        "ocr_lines": [], "ocr_note": None,
        "resolution": f"{VIRTUAL_WIDTH}x{VIRTUAL_HEIGHT}",
        "hint": "요소는 ref로 [limbs:screen]{op:click, ref:\"e3\"} — 좌표 없이 누름(강건). "
                "OCR 글자는 ref가 없으니 expect_app과 center 좌표로 클릭한다.",
    }
    try:
        app = _frontmost_app()
        result.update(app=app["name"], pid=app["pid"], bundle_id=app.get("bundle_id"))
        if notice := _driver_notice(app.get("bundle_id")):
            if notice.get("control_guide"):
                result["control_guide"] = notice["control_guide"]
            result["driver"] = notice
        try:
            els = _ax_elements(app["pid"])
            result["elements"] = els
            if not els:
                result["elements_note"] = "AX 0개 — 앱이 a11y 를 노출하지 않음(권한은 앞 앱 조회에서 확인됨). OCR 폴백."
        except Exception as e:
            result["elements_note"] = f"AX 실패: {e}"
    except Exception as e:
        result["elements_note"] = f"활성 앱 조회 실패: {e}"

    png = None
    try:
        png = _capture_png()
        result["ocr_lines"] = _ocr_lines(png)
    except Exception as e:
        result["ocr_note"] = str(e)
    finally:
        if png and os.path.exists(png):
            try:
                os.unlink(png)
            except Exception:
                pass
    if app:
        try:
            current = _frontmost_app()
            if current["pid"] != app["pid"]:
                raise RuntimeError("화면을 읽는 동안 앱이 바뀌었습니다. snapshot으로 다시 읽으세요.")
        except Exception as exc:
            _AX_SESSION.clear()
            result.update(success=False, error_code="FOCUS_CHANGED", error=str(exc), elements=[], ocr_lines=[])
    else:
        result.update(success=False, error=result["elements_note"])
    return json.dumps(result, ensure_ascii=False, indent=2)


# ── 동작별 실행 조건 (CONTROL_DRIVER_DESIGN_2026_10_20 §6) ──
# 화면 조작은 드라이버가 없는 면의 정당한 탐색 도구다. 다만 사용자의 손과 눈이 보는 상태를
# 건드리는 동작(needs_front)은 화면을 쓸 수 없는 문맥(정기·배경 실행)에서 **실행 직전 경계**가
# 거절한다 — 가이드가 아니라 여기가 보장의 주체다. 51회차 무인 밤일의 화면 찍기(L51-1)가 이 자리.
_OP_CONDITIONS = {
    "snapshot":        {"needs_front": True,  "shared_state": False, "isolated_resources": []},
    "wait":            {"needs_front": True,  "shared_state": False, "isolated_resources": []},
    "screenshot":      {"needs_front": True,  "shared_state": False, "isolated_resources": []},
    "click":           {"needs_front": True,  "shared_state": True,  "isolated_resources": []},
    "type":            {"needs_front": True,  "shared_state": True,  "isolated_resources": []},
    "key":             {"needs_front": True,  "shared_state": True,  "isolated_resources": []},
    "mouse_move":      {"needs_front": True,  "shared_state": True,  "isolated_resources": []},
    "drag":            {"needs_front": True,  "shared_state": True,  "isolated_resources": []},
    "scroll":          {"needs_front": True,  "shared_state": True,  "isolated_resources": []},
    "cursor_position": {"needs_front": False, "shared_state": False, "isolated_resources": []},
    "screen_info":     {"needs_front": False, "shared_state": False, "isolated_resources": []},
}


def _precheck(op):
    """실행 전 검사 — 거절이면 결과 dict, 아니면 None. 모델 호출·OS 조회 없음."""
    import control_conditions
    return control_conditions.refusal(op, _OP_CONDITIONS.get(op, {}), control_conditions.screen_context(),
                                      surface="[limbs:screen]")


def _driver_notice(bundle_id):
    """탐색 도중 드라이버가 있음을 알린다(§5.2 발견 (a)). 매핑은 guide_db 데이터, 코드엔 앱 이름 없음."""
    try:
        from guide_registry import TASK_MEMORY_REF, surface_control_guide, surface_memory_leaf
        found = surface_control_guide("app", bundle_id)
        surface = "app:" + str(bundle_id).strip().lower()
        # 이 앱을 움직이며 알게 된 사실의 낱장(기억 트리, 2026-11-30). 드라이버는 부르는 법, 낱장은 이 앱의 사실이다.
        leaf = surface_memory_leaf("app", str(bundle_id))
        if not found and not leaf:
            return None
        notice = {**(found or {}), "surface": surface}
        if leaf:
            notice["memory"] = f"{TASK_MEMORY_REF}/{leaf}"
        notice["note"] = (
            "control_brief 범위는 바로 호출하고 검증·실패 복구를 유지하세요. 나머지만 control_guide를 읽으세요. " if notice.get("control_brief") else
            "control_guide 의 실행 부품을 우선 쓰세요. " if found else
            "이 앱의 실행 드라이버 등록은 없습니다. "
        ) + ("이 앱을 움직이며 알게 된 사실은 memory 의 낱장에 있습니다 — 조작 전에 읽고, 새로 알게 된 것은 그 낱장에 적으세요. " if leaf else '')
        notice["note"] += '통신 실패 뒤 변경을 재전송하지 않습니다.'
        return notice
    except Exception:
        return None


# ── 라우팅 테이블 ──

_TOOLS = {
    "computer_snapshot": _do_snapshot,
    "computer_wait": _do_wait,
    "computer_screenshot": _do_screenshot,
    "computer_click": _do_click,
    "computer_type": _do_type,
    "computer_key": _do_key,
    "computer_mouse_move": _do_mouse_move,
    "computer_drag": _do_drag,
    "computer_scroll": _do_scroll,
    "computer_cursor_position": _do_cursor_position,
    "computer_screen_info": _do_screen_info,
}

# 2026-05-27 단일 액션 통합: [limbs:screen]{op} → 내부 op 분기
# 2026-05-28 dispatcher 표준화: browser-action 패턴(_OP_DISPATCHERS 두 단계 dict).
_OP_DISPATCHERS = {
    "computer_op": {
        "snapshot": "computer_snapshot",
        "wait": "computer_wait",
        "screenshot": "computer_screenshot",
        "click": "computer_click",
        "type": "computer_type",
        "key": "computer_key",
        "mouse_move": "computer_mouse_move",
        "drag": "computer_drag",
        "scroll": "computer_scroll",
        "cursor_position": "computer_cursor_position",
        "screen_info": "computer_screen_info",
    },
}
# computer_op은 op 필수 — _OP_DEFAULTS에 항목 없음.


def _do_op(tool_input: dict):
    """단일 액션 통합 디스패처. op 파라미터로 화면 동작 함수에 위임."""
    op = (tool_input.get("op") or "").strip()
    mapping = _OP_DISPATCHERS["computer_op"]
    if not op:
        return json.dumps({
            "success": False,
            "error": f"op 파라미터 필요. 사용 가능: {sorted(mapping.keys())}"
        }, ensure_ascii=False)
    tool = mapping.get(op)
    if not tool:
        return json.dumps({
            "success": False,
            "error": f"알 수 없는 op: '{op}'. 사용 가능: {sorted(mapping.keys())}"
        }, ensure_ascii=False)
    refused = _precheck(op)
    if refused:
        return json.dumps(refused, ensure_ascii=False)
    return _TOOLS[tool](tool_input)


_TOOLS["computer_op"] = _do_op


def execute(tool_input: dict, context) -> str | dict:
    """도구 실행 엔트리포인트 (ToolContext 기반 신규 시그니처).

    Returns:
        str (JSON): 텍스트 전용 결과
        dict: 이미지를 포함한 결과 {"content", "images", "details"}
    """
    tool_name = context.tool_name
    handler = _TOOLS.get(tool_name)
    if not handler:
        return json.dumps({"success": False, "error": f"알 수 없는 도구: {tool_name}"}, ensure_ascii=False)

    try:
        screenshot = tool_name == "computer_screenshot" or (tool_name == "computer_op" and tool_input.get("op") == "screenshot")
        destination = None
        if screenshot and tool_input.get("path"):
            from pathlib import Path
            destination = context.resolve_output_path(str(Path(tool_input["path"]).with_suffix(".png")))
            if destination.get("error"):
                return json.dumps({"success": False, "error": destination["error"]}, ensure_ascii=False)
        with _SCREEN_LOCK:
            result = handler(tool_input)
        if destination and isinstance(result, dict) and result.get("images"):
            image = result["images"][0]
            data = base64.b64decode(image["base64"], validate=True)
            fd, temporary = tempfile.mkstemp(dir=os.path.dirname(destination["path"]), suffix=".png")
            try:
                with os.fdopen(fd, "wb") as output:
                    output.write(data)
                os.replace(temporary, destination["path"])
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            return {"success": True, "path": destination["path"], "file_path": destination["path"],
                    "media_type": image["media_type"], "bytes": len(data), "details": result["details"]}
        return result
    except Exception as e:
        error_type = type(e).__name__
        if "FailSafe" in error_type:
            return json.dumps({
                "success": False,
                "error": "긴급 정지! 마우스가 화면 모서리에 도달했습니다. 자동화가 중단되었습니다."
            }, ensure_ascii=False)
        return json.dumps({
            "success": False,
            "error": f"{error_type}: {str(e)}"
        }, ensure_ascii=False)
