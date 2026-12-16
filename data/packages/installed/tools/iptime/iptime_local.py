"""macOS 사용자 키체인에 공유기 주소와 계정을 한 항목으로 보관한다."""
import ctypes as ct
import ipaddress
import json
import subprocess
import sys
from urllib.parse import urlsplit


class RouterError(Exception):
    """사용자에게 공개해도 되는 오류만 담는다."""


def origin(address):
    if not isinstance(address, str):
        raise RouterError("공유기 관리 주소가 필요합니다.")
    try:
        parts = urlsplit(address)
        ip = ipaddress.IPv4Address(parts.hostname)
        port = parts.port
    except (ValueError, TypeError):
        raise RouterError("관리 주소는 http(s)://사설IPv4[:포트] 형식입니다.") from None
    if (parts.scheme not in ("http", "https") or parts.username is not None
            or parts.query or parts.fragment or parts.path not in ("", "/")
            or port == 0 or not any(ip in ipaddress.ip_network(block) for block in
                                    ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))):
        raise RouterError("공유기 주소에는 사설 IPv4와 관리 포트만 허용합니다.")
    return f"{parts.scheme}://{ip}" + (f":{port}" if port else "")


_SERVICE = b"IndieBizOS.ipTIME"
_ACCOUNT = b"router"


def profile(save=None):
    """Security.framework를 직접 호출한다. 비밀번호가 argv나 환경 변수에 남지 않는다."""
    if sys.platform != "darwin":
        raise RouterError("이 패키지는 macOS 키체인이 필요합니다.")
    sec = ct.CDLL("/System/Library/Frameworks/Security.framework/Security")
    cf = ct.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    size, data, item = ct.c_uint32(), ct.c_void_p(), ct.c_void_p()
    keys = (None, len(_SERVICE), _SERVICE, len(_ACCOUNT), _ACCOUNT)
    status = sec.SecKeychainFindGenericPassword(
        *keys, ct.byref(size), ct.byref(data), ct.byref(item))
    try:
        if status not in (0, -25300):
            raise RouterError("키체인 접근이 거절됐습니다. 맥에서 접근 권한을 확인하세요.")
        if save is not None:
            raw = json.dumps(save).encode()
            if status == -25300:
                code = sec.SecKeychainAddGenericPassword(*keys, len(raw), raw, None)
            else:
                code = sec.SecKeychainItemModifyAttributesAndData(item, None, len(raw), raw)
            if code:
                raise RouterError("키체인 저장에 실패했습니다. 키체인 잠금을 확인하세요.")
            return
        if status == -25300:
            raise RouterError("공유기 미등록. 맥에서 iptime 패키지의 setup.command를 실행하세요.")
        try:
            saved = json.loads(ct.string_at(data, size.value))
            if (not isinstance(saved, dict)
                    or not all(isinstance(saved.get(k), str) and saved[k]
                               for k in ("address", "user", "password"))):
                raise ValueError
            return saved
        except (ValueError, TypeError):
            raise RouterError("키체인 항목을 다시 등록하세요.") from None
    finally:
        if data:
            sec.SecKeychainItemFreeContent(None, data)
        if item:
            cf.CFRelease(item)


def approve(address, change):
    """설정 변경은 해당 맥에서 직접 확인한다. 대화상자의 기본값은 취소."""
    script = """
on run argv
    set answer to display dialog (item 1 of argv) with title "IndieBiz OS · ipTIME" buttons {"취소", "적용"} default button "취소" cancel button "취소" giving up after 40
    if gave up of answer then return "timeout"
    return button returned of answer
end run
"""
    try:
        result = subprocess.run(
            ["/usr/bin/osascript", "-e", script, f"{address}\n\n{change}"],
            capture_output=True, text=True, timeout=45, check=False)
        if result.returncode == 0 and result.stdout.strip() == "적용":
            return
    except (OSError, subprocess.TimeoutExpired):
        pass
    raise RouterError("맥에서 변경을 승인하지 않아 실행하지 않았습니다.")
