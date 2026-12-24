"""웹보내기 — 본문을 실어 보내는 HTTP 요청(POST) 한 번.

[sense:http]는 읽기(HEAD·GET)만 한다. 본문을 실어야 답하는 API(검색·GraphQL·로그인 폼)와
바깥에 쓰는 요청은 이것으로 보낸다. 바깥을 바꾸는 요청이면 주인의 승인 범위부터 본다.

args(JSON stdin):
  url      필수. http/https
  json | form | text   본문 하나. json=값(JSON 으로 싣는다), form=이름→값 레코드(폼), text=글 그대로
                       (Content-Type 은 headers 로). 없으면 빈 본문.
  headers  추가 머리말 레코드
  cookies  실어 보낼 쿠키 이름→값 레코드(앞 응답의 .cookies 를 그대로 넘기면 세션이 이어진다)
  timeout  초(기본 20, 1~120)
  max_chars  돌려줄 응답 글의 상한(기본 20000)

결과: status · ok(2xx) · final_url · content_type · headers(소문자 이름, 같은 이름은 줄바꿈으로 이음)
  · cookies(응답이 준 쿠키) · bytes · text(앞 max_chars 자) · text_chars(전체 글자 수) · truncated
  · data(응답이 JSON 이면 그 값, 아니면 null). 4xx·5xx 도 결과로 돌려준다(ok:false) — 연결 실패만 실패다.
"""
import http.cookies
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

from script_text_input import InputError, run

try:
    from runtime_utils import sendable_url
except Exception:  # noqa: BLE001 — 몸 밖에서 단독으로 돌 때
    def sendable_url(url):
        return url

MAX_BYTES = 5_000_000
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"


def _record(args, key):
    value = args.get(key) or {}
    if not isinstance(value, dict):
        raise InputError(f'{key} 는 {{"이름": "값"}} 같은 레코드입니다.')
    return {str(k): str(v) for k, v in value.items()}


def _body(args, headers):
    given = [k for k in ("json", "form", "text") if k in args]
    if len(given) > 1:
        raise InputError("본문은 json·form·text 중 하나만 줍니다.")
    if not given:
        return b""
    kind, value = given[0], args[given[0]]
    lower = {k.lower() for k in headers}
    if kind == "json":
        if "content-type" not in lower:
            headers["Content-Type"] = "application/json"
        return json.dumps(value, ensure_ascii=False).encode("utf-8")
    if kind == "form":
        if not isinstance(value, dict):
            raise InputError('form 은 {"이름": "값"} 같은 레코드입니다. 값이 목록이면 같은 이름으로 여러 번 싣습니다.')
        if "content-type" not in lower:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        return urllib.parse.urlencode(value, doseq=True).encode("utf-8")
    if not isinstance(value, str):
        raise InputError("text 는 글입니다. 값을 실으려면 json 으로 주세요.")
    return value.encode("utf-8")


def _headers(message):
    out = {}
    for name, value in message.items():
        out.setdefault(name.lower(), []).append(value)
    return {name: "\n".join(values) for name, values in out.items()}


def _cookies(message):
    jar = {}
    for line in message.get_all("Set-Cookie") or []:
        parsed = http.cookies.SimpleCookie()
        try:
            parsed.load(line)
        except http.cookies.CookieError:
            continue
        jar.update({name: morsel.value for name, morsel in parsed.items()})
    return jar


def work(args):
    url = args.get("url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise InputError("url 은 http:// 또는 https:// 주소입니다.")
    timeout = args.get("timeout", 20)
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not 1 <= timeout <= 120:
        raise InputError("timeout 은 1~120 초입니다.")
    max_chars = args.get("max_chars", 20000)
    if not isinstance(max_chars, int) or isinstance(max_chars, bool) or max_chars < 0:
        raise InputError("max_chars 는 0 이상의 정수입니다.")
    headers = {"User-Agent": UA, **_record(args, "headers")}
    cookies = _record(args, "cookies")
    if cookies:
        headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    request = urllib.request.Request(sendable_url(url), data=_body(args, headers), headers=headers, method="POST")
    try:
        response = urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as e:
        response = e                                   # 4xx·5xx 는 관측이다
    except (urllib.error.URLError, OSError) as e:
        raise InputError(f"연결 실패: {getattr(e, 'reason', e)}") from None
    with response:
        raw = response.read(MAX_BYTES + 1)
        status, message, final_url = response.status, response.headers, response.geturl()
    over = len(raw) > MAX_BYTES
    raw = raw[:MAX_BYTES]
    text = raw.decode(message.get_content_charset() or "utf-8", errors="replace")
    data = None
    if not over and ("json" in (message.get_content_type() or "") or text[:1] in "{["):
        try:
            data = json.loads(text)
        except ValueError:
            data = None
    return {"status": status, "ok": 200 <= status < 300, "final_url": final_url,
            "content_type": message.get_content_type(), "headers": _headers(message), "cookies": _cookies(message),
            "bytes": len(raw), "text": text[:max_chars], "text_chars": len(text),
            "truncated": over or len(text) > max_chars, "data": data}


if __name__ == "__main__":
    sys.exit(run(work))
