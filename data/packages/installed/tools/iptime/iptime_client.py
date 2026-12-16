"""ipTIME iUX3 로컬 세션. 요청마다 연결을 닫고 쿠키는 한 작업에만 쓴다."""
import http.client
import json
import re
from http.cookies import CookieError, SimpleCookie
from urllib.parse import urlsplit

from iptime_local import RouterError, origin


class Rejected(RouterError):
    """공유기가 명시적으로 거절한 요청."""


class Router:
    def __init__(self, profile):
        self.address = origin(profile["address"])
        self._login = {"id": profile["user"], "pw": profile["password"]}
        self._cookie = ""

    def __enter__(self):
        try:
            result = self.call("session/login", self._login)
            if result is False or (isinstance(result, dict) and result.get("success") is False):
                raise Rejected("공유기가 로그인을 거부했습니다.")
        finally:
            self._login.clear()
        if not self._cookie:
            raise RouterError("iUX3 세션이 발급되지 않았습니다. 펌웨어와 로그인 방식을 확인하세요.")
        return self

    def __exit__(self, *exc):
        try:
            if self._cookie:
                self.call("session/logout")
        except RouterError:
            pass
        finally:
            self._cookie = ""

    def call(self, method, params=None):
        payload = {"method": method}
        if params is not None:
            payload["params"] = params
        parts = urlsplit(self.address)
        cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        conn = cls(parts.hostname, parts.port, timeout=5)
        headers = {"Origin": self.address, "Referer": self.address + "/ui/",
                   "Cache-Control": "no-store", "Content-Type": "application/json; charset=utf-8"}
        if self._cookie:
            headers["Cookie"] = self._cookie
        try:
            conn.request("POST", "/cgi/service.cgi", json.dumps(payload).encode(), headers)
            response = conn.getresponse()
            if response.status != 200:
                raise RouterError(f"관리 API HTTP {response.status}. 주소와 접근 권한을 확인하세요.")
            for line in response.headers.get_all("Set-Cookie", []):
                cookies = SimpleCookie(line)
                token = cookies.get("efm_session_id")
                if token and re.fullmatch(r"[A-Za-z0-9._~-]{8,512}", token.value):
                    self._cookie = token.OutputString(attrs=[])
            body = response.read(1024 * 1024 + 1)
            if len(body) > 1024 * 1024:
                raise RouterError("응답이 1 MiB를 초과했습니다.")
            result = json.loads(body)
        except (OSError, http.client.HTTPException):
            raise RouterError("공유기 통신 실패. 내부망 연결·관리 주소·HTTPS 인증서를 확인하세요.") from None
        except (ValueError, RecursionError, CookieError):
            raise RouterError("iUX3 JSON 응답이 아닙니다. 펌웨어와 관리 주소를 확인하세요.") from None
        finally:
            conn.close()
        if not isinstance(result, dict) or not ("result" in result or result.get("error")):
            raise RouterError("알 수 없는 iUX3 응답 형식입니다.")
        if result.get("error"):
            error = result["error"]
            code = str(error.get("code")) if isinstance(error, dict) else ""
            raise Rejected({
                "-31997": "보안문자가 필요합니다. 자동 로그인을 중단했습니다.",
                "-31996": "인증 실패. .env의 공유기 계정 또는 맥 키체인 등록을 확인하세요.",
                "-31998": "로그인이 필요하거나 세션이 만료됐습니다.",
            }.get(code, f"공유기가 {method} 요청을 거부했습니다. 기능 지원 여부를 확인하세요."))
        return result["result"]

    def supports(self, method):
        try:
            value = self.call("api/has", method)
        except Rejected:
            return None
        if isinstance(value, dict):
            value = value.get("has", value.get("result"))
        if isinstance(value, (str, int, bool)):
            answer = str(value).lower()
            if answer in ("1", "true", "yes"):
                return True
            if answer in ("0", "false", "no"):
                return False
        return None
