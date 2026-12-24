"""
tool_webcrawl.py - 웹사이트 크롤링 도구

에스컬레이션 사다리 (도구가 자동으로 오름 — 모델 지능에 의존하지 않음):
  1. curl_cffi 정적 크롤 — TLS 지문까지 크롬으로 위장. UA만 바꾼 requests가 못 뚫는
     Akamai/Cloudflare급 봇차단(테슬라 등) 통과. 미설치 시 requests 폴백.
  2. 내장 브라우저 — 소유자·연결된 데스크톱·본문 수집일 때 기존 로그인 세션으로 수집.
     선택한 내장 브라우저의 실패는 다른 세션으로 숨기지 않고 반환한다.
  3. Chrome MCP — 내장 수집 미지원/미연결이면 이미 연결된 실제 크롬 사용.
  4. Playwright — 자체 Chromium. data/browser_cookies/_auto_state.json의 로그인 상태를
     자동 복원하고, 본문이 iframe에 있는 사이트(네이버 카페/블로그)는 전 프레임 텍스트 수집.
  5. 전부 실패 시 reason(bot_blocked/login_required/...)을 명시 — 모델이 "정보가 없다"가
     아니라 "왜 못 가져왔는지"를 정확히 보고하고 우회할 수 있게 한다.

정적 HTTP 404·410은 보관본 안내와 함께 종료한다. 그 밖의 HTTP 오류·짧은 본문·로그인 벽/봇차단 페이지 시그니처,
iframe 전용 호스트(정적 텍스트가 본문이 아닌 사이트)도 감지한다.
"""

import os
import re
import sys
import json
import asyncio
import tempfile
import importlib.util
from urllib.parse import parse_qs, unquote, urljoin, urlparse

# common 유틸리티 사용
_backend_dir = os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "..", "backend")
if _backend_dir not in sys.path:
    sys.path.insert(0, os.path.abspath(_backend_dir))

import requests
from bs4 import BeautifulSoup, Comment, NavigableString

# TLS 지문 위장 단일 소스 (감사 ⑥) — 미설치 환경이면 requests 로 폴백.
from common.http_fetch import CHROME_UA, chrome_get, has_curl_cffi
from common.pkg_utils import load_sibling


def _structure():
    return load_sibling(__file__, "webcrawl_structure")

# User-Agent 설정 (requests 폴백용 — curl_cffi는 impersonate가 헤더 일체를 관리)
HEADERS = {
    'User-Agent': CHROME_UA,
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7',
    'Accept-Encoding': 'gzip, deflate, br',
}

# 폴백 판단 기준 (이 글자수 미만이면 콘텐츠 부족으로 간주)
_MIN_CONTENT_LENGTH = 200
# 이 미만 + 로그인 흔적이면 "메뉴만 나온" 로그인 벽으로 의심 (성공 반환 기준과 별개)
_SUSPICIOUS_CONTENT_LENGTH = 600
# 이미 읽은 본문을 부수적인 세션 저장·탭 정리가 붙잡지 않게 한다.
_STORAGE_TIMEOUT_SECONDS = 1
_CLEANUP_TIMEOUT_SECONDS = 2

# 본문이 iframe/JS 렌더링에 있어 정적 텍스트가 본문이 아닌 호스트 — 항상 브라우저로 에스컬레이션
_RENDER_REQUIRED_HOSTS = {
    'cafe.naver.com', 'm.cafe.naver.com',
    'blog.naver.com', 'm.blog.naver.com',
    'post.naver.com', 'm.post.naver.com',
}

# 로그인 벽/봇차단 시그니처
_LOGIN_URL_RE = re.compile(
    r'nid\.naver\.com|accounts\.google\.com|logins?\.daum\.net|/(login|signin|sign-in|member/login)\b',
    re.I)
_LOGIN_TEXT_SIGNS = [
    '로그인이 필요', '로그인 후 이용', '로그인해 주세요', '로그인 해주세요', '로그인하셔야',
    '회원만 이용', '멤버 가입', 'sign in to continue', 'log in to continue',
    'please sign in', 'please log in',
]
_BLOCK_TEXT_SIGNS = [
    'access denied', 'request blocked', 'are you a robot', 'are you human',
    'unusual traffic', 'captcha', 'attention required', 'pardon our interruption',
    'verify you are', 'checking your browser',
    '비정상적인 접근', '자동 입력 방지', '자동입력 방지', '잠시 후 다시 시도',
    # Cloudflare 챌린지 (2026-08-10, ep1008): Playwright 로 열어도 이 페이지가 나오면
    # 본문 부족이 아니라 봇차단 — insufficient_content 오진이 모델에게 "빈 페이지"로 읽혔다.
    'verifying you are', 'needs to review the security',
    'enable javascript and cookies', '사람인지 확인',
    '연결의 보안을 검토', '보안을 확인해야',
]

# 챌린지 페이지 제목 시그니처 — 본문이 0자여도 제목으로 판정 (hpcwire·anl.gov 실측:
# CF 챌린지는 본문을 전부 script 에 두어 _parse_html 후 text='' 가 된다)
_CHALLENGE_TITLE_SIGNS = [
    'just a moment', '잠시만 기다리', 'attention required', 'access denied',
    'security check', 'checking your browser',
]


def _needs_render(url: str) -> bool:
    """정적 크롤로는 본문을 얻을 수 없는(iframe/SPA) 호스트인지."""
    try:
        return urlparse(url).netloc.lower() in _RENDER_REQUIRED_HOSTS
    except Exception:
        return False


def _diagnose(status: int, final_url: str, requested_url: str, text: str,
              title: str = ""):
    """크롤 결과가 '진짜 본문'인지 판정. 문제면 사유 문자열, 정상이면 None.

    사유: bot_blocked / login_required / insufficient_content
    (모양이 아니라 사유를 반환 — 최종 실패 시 모델에게 그대로 전달돼 정확한 보고·우회를 돕는다)
    title: 챌린지 페이지는 본문이 script 뿐이라 파싱 후 text='' — 제목이 유일한 단서.
    """
    text = text or ''
    low = text[:4000].lower()
    title_low = (title or '').lower()
    # 제목이 일반 사이트명이어도 본문 자체가 짧은 사람 확인 화면이면 차단이다.
    if (len(text) < _SUSPICIOUS_CONTENT_LENGTH
            and low.strip().startswith('prove your humanity')
            and 'complete the challenge' in low and 'real person' in low):
        return "bot_blocked"
    # HTTP 200으로 오는 클라이언트 챌린지. 주제를 설명하는 정상 기사는 제외한다.
    if (title_low.strip() == 'client challenge'
            and (not text.strip() or (len(text) < _SUSPICIOUS_CONTENT_LENGTH
                 and 'a required part of this site' in low
                 and ('couldn’t load' in low or "couldn't load" in low)))):
        return "bot_blocked"
    if title_low and any(s in title_low for s in _CHALLENGE_TITLE_SIGNS):
        return "bot_blocked"
    if status in (403, 429, 503):
        return "bot_blocked"
    if status == 401:
        return "login_required"
    if isinstance(status, int) and status >= 400:
        return "http_error"
    # 로그인 페이지로 리다이렉트됨 (요청 자체가 로그인 URL이었던 경우 제외)
    if final_url and _LOGIN_URL_RE.search(final_url) and not _LOGIN_URL_RE.search(requested_url or ''):
        return "login_required"
    # ★문구 매칭은 '본문이 사실상 그 문구뿐'일 때만 신뢰한다 (2026-08-17 수리).
    #   진짜 챌린지·로그인 벽은 본문이 거의 없다(위 docstring 대로 script 뿐). 반면 정상
    #   페이지는 그 문구를 *언급*할 수 있다 — 실측: 자기 홈페이지 본문 11,841자의 1,807자
    #   지점에 "그래서 CAPTCHA도 없습니다"가 있어 bot_blocked 로 거부됐다. CAPTCHA 가
    #   없다고 자랑하는 페이지를 CAPTCHA 챌린지로 판정한 것 = 언급을 존재로 착각.
    #   대가는 셋이었다: 오진 후 불필요한 렌더로 30초 · 거짓 사유("가져오지 못했습니다"인데
    #   실은 200·254KB 정상 수신) · 멀쩡한 페이지를 영구히 못 읽음.
    #   ※본문이 긴 차단 페이지는 상태코드(403/429/503)와 제목 신호가 잡는다 — 그 둘은
    #     위에서 길이 조건 없이 검사하므로 커버리지가 남는다. 여기에 "앞 N자" 같은 조건을
    #     더하지 않는 이유 = CAPTCHA 를 *주제로* 다루는 글이 첫 문단부터 그 단어를 쓴다.
    if len(text) < _SUSPICIOUS_CONTENT_LENGTH:
        if any(s in low for s in _BLOCK_TEXT_SIGNS):
            return "bot_blocked"
        if any(s in low for s in _LOGIN_TEXT_SIGNS):
            return "login_required"
    if len(text) < _MIN_CONTENT_LENGTH:
        return "insufficient_content"
    # 본문이 짧은데 로그인 유도가 있으면 "메뉴만 나온" 로그인 벽 의심
    if len(text) < _SUSPICIOUS_CONTENT_LENGTH and ('로그인' in text or 'login' in low):
        return "login_required"
    return None


def _parse_html(html: str, url: str, *, narrow: bool = True) -> tuple[str, str]:
    """HTML에서 제목과 본문 텍스트를 추출한다. narrow=False 는 호출자가 이미 고른 영역
    (selector) — UI 잡음만 걷고 그 안의 선언 영역으로 다시 좁히지 않는다."""
    soup = BeautifulSoup(html, 'html.parser')
    title = soup.title.string.strip() if soup.title and soup.title.string else ""

    # Text and optional image reading use the same declared body regions.
    body_regions = load_sibling(__file__, "webcrawl_body")
    if narrow:
        container = body_regions.reading_container(soup)
    else:
        body_regions.clean(soup)
        container = soup
    block_tags = {'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'li', 'blockquote',
                  'pre', 'td', 'th', 'dt', 'dd', 'div', 'section', 'article',
                  'main', 'ul', 'ol', 'dl', 'table', 'tr', 'figure', 'figcaption',
                  'header', 'hr'}
    paragraphs, pending = [], []

    def flush():
        text = re.sub(r'\s+', ' ', ''.join(pending)).strip()
        pending.clear()
        if text:
            paragraphs.append(text)

    # 여닫는 경계를 순회해 부모의 직접 텍스트와 자식 블록을 순서대로 한 번씩 읽는다.
    # 명시적 스택이라 깊은 HTML에서도 Python 재귀 상한에 의존하지 않는다.
    stack = [(container, False)]
    while stack:
        node, closing = stack.pop()
        if isinstance(node, Comment):
            continue
        if isinstance(node, NavigableString):
            pending.append(str(node))
            continue
        if closing:
            flush()
            continue
        if node.name in block_tags or node.name == 'br':
            flush()
        if node.name == 'pre':
            text = node.get_text().strip('\n')
            if text:
                paragraphs.append(text)
            continue
        if node.name in block_tags:
            stack.append((node, True))
        stack.extend((child, False) for child in reversed(list(node.children)))
    flush()
    return title, '\n\n'.join(paragraphs)


def _truncate(text: str, max_length: int | None) -> tuple[str, int, bool]:
    """내부 추출 보조. 공개 크롤은 None으로 전문을 받아 저장한다."""
    original_length = len(text)
    truncated = max_length is not None and original_length > max_length
    if truncated:
        text = text[:max_length] + "\n\n... (내용 생략됨)"
    return text, original_length, truncated


# ─── 1단계: 정적 크롤링 (curl_cffi 우선, requests 폴백) ───

# ─── 인코딩 판별 (일본·중국·옛 한국 사이트 모지바케 방지) ───
# 함정: Content-Type 헤더에 charset 이 없고 <meta charset> 에만 선언한 사이트가 많다
#   (예: kakaku.com = Shift_JIS). curl_cffi 는 그럴 때 encoding 을 'utf-8' 로 단정하고
#   apparent_encoding 속성 자체가 없어서, 옛 가드(None|ISO-8859-1 → apparent_encoding)는
#   *발동도 안 하고* 발동해도 AttributeError 로 삼켜졌다 → 본문 전체 모지바케(에피소드 881).
_META_CHARSET_RE = re.compile(
    rb'<meta[^>]{0,200}?charset\s*=\s*["\']?\s*([a-zA-Z0-9_\-:.]+)', re.I)
# 서버가 명시해도 CJK 페이지에선 못 믿는 값 — HTTP 기본값이라 "미선언"과 사실상 같다.
_WEAK_CHARSETS = {"iso-8859-1", "latin-1", "latin1", "ascii", "us-ascii"}
def _unescape_u(text: str) -> str:
    """`\\uXXXX` 이스케이프를 글자로 편다. 두 칸짜리 글자(서로게이트 쌍)는 한 글자로 합친다.

    코드 단위마다 글자로 바꾸기만 하면 쌍이 반쪽 둘로 남아, 그 글자가 든 주소는 UTF-8 로 바꿀 수 없다
    (HWP 읽기가 같은 꼴로 실패했다, 2026-11-17). 짝 없는 반쪽은 대체 문자가 된다.
    """
    flat = re.sub(r'\\{1,2}u([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), text)
    return flat.encode('utf-16', 'surrogatepass').decode('utf-16', 'replace')


_BOMS = ((b'\xef\xbb\xbf', 'utf-8-sig'), (b'\xff\xfe', 'utf-16'), (b'\xfe\xff', 'utf-16'))


def _try_decode(raw: bytes, enc: str):
    """strict 디코드 성공 시 문자열, 실패하면 None."""
    if not enc:
        return None
    try:
        return raw.decode(enc, errors="strict")
    except (UnicodeDecodeError, LookupError, TypeError):
        return None


def _header_charset(response) -> str:
    try:
        headers = getattr(response, "headers", {}) or {}
        ctype = headers.get("Content-Type") or headers.get("content-type") or ""
    except Exception:
        return ""
    m = re.search(r'charset\s*=\s*["\']?([a-zA-Z0-9_\-:.]+)', str(ctype), re.I)
    return m.group(1).strip() if m else ""


def _decode_body(response) -> str:
    """응답 바이트를 옳은 인코딩으로 디코드. 브라우저와 같은 우선순위:
    BOM → HTTP 헤더 charset → <meta charset> → 자동감지 → utf-8(대체문자).
    """
    try:
        raw = response.content or b""
    except Exception:
        raw = b""
    if not raw:
        return getattr(response, "text", "") or ""

    # 1) BOM 이 있으면 그게 결정적
    for bom, enc in _BOMS:
        if raw.startswith(bom):
            dec = _try_decode(raw, enc)
            if dec is not None:
                return dec

    # 2) HTTP 헤더가 *구체적으로* 선언했으면 신뢰
    declared = _header_charset(response)
    if declared and declared.lower() not in _WEAK_CHARSETS:
        dec = _try_decode(raw, declared)
        if dec is not None:
            return dec

    # 3) HTML <meta charset> — 헤더에 없을 때 브라우저가 쓰는 선언
    m = _META_CHARSET_RE.search(raw[:4096])
    if m:
        try:
            meta_enc = m.group(1).decode("ascii", errors="ignore").strip()
        except Exception:
            meta_enc = ""
        dec = _try_decode(raw, meta_enc)
        if dec is not None:
            return dec

    # 4) 선언이 없거나 틀렸다 → 자동감지(charset_normalizer 는 requests 의존성이라 사실상 상주)
    for detector in ("charset_normalizer", "chardet"):
        try:
            mod = __import__(detector)
        except ImportError:
            continue
        try:
            if detector == "charset_normalizer":
                best = mod.from_bytes(raw).best()
                guess = best.encoding if best else None
            else:
                guess = (mod.detect(raw) or {}).get("encoding")
        except Exception:
            guess = None
        dec = _try_decode(raw, guess)
        if dec is not None:
            return dec

    # 5) 최후 — 깨진 바이트는 버리되 본문은 살린다(진단이라도 하게)
    return raw.decode("utf-8", errors="replace")


def _http_get(url: str):
    """정적 HTML과 그 안의 PDF가 같은 HTTP 신원을 쓰게 하는 단일 다운로드 경로."""
    if has_curl_cffi():
        return chrome_get(
            url, timeout=15, allow_redirects=True,
            headers={'Accept-Language': HEADERS['Accept-Language']},
        )
    return requests.get(url, headers=HEADERS, timeout=15)


def _is_pdf_response(response) -> bool:
    """Content-Type이 부정확한 관공서 서버까지 PDF 매직 바이트로 확인한다."""
    try:
        headers = getattr(response, "headers", {}) or {}
        ctype = headers.get("Content-Type") or headers.get("content-type") or ""
        raw = response.content or b""
    except Exception:
        return False
    return "application/pdf" in str(ctype).lower() or raw[:5] == b"%PDF-"


def _pdf_target_from_viewer(html: str, base_url: str):
    """얇은 PDF 뷰어의 iframe/embed/object가 가리키는 실제 PDF와 제목을 찾는다."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all(("iframe", "embed", "object")):
        raw = tag.get("src") or tag.get("data") or ""
        if not raw:
            continue
        candidate = urljoin(base_url, unquote(raw))
        parsed = urlparse(candidate)
        query = parse_qs(parsed.query)
        nested = (query.get("file") or [None])[0]
        if nested:
            nested_url = urljoin(candidate, unquote(nested))
            if urlparse(nested_url).path.lower().endswith(".pdf"):
                return nested_url, (tag.get("title") or "").strip()
        if parsed.path.lower().endswith(".pdf"):
            return candidate, (tag.get("title") or "").strip()
    return None, ""


_pdf_reader = None


def _extract_pdf_response(response, requested_url: str, pdf_url: str,
                          max_length: int, method: str, viewer_title: str = "") -> dict:
    """받은 PDF를 self:read의 PyMuPDF 구현으로 읽어 crawl 통화 모양으로 바꾼다."""
    global _pdf_reader
    tmp_path = ""
    try:
        if _pdf_reader is None:
            office_path = os.path.join(
                os.path.dirname(__file__), "..", "system_essentials", "office_ops.py")
            spec = importlib.util.spec_from_file_location("webcrawl_office_ops", office_path)
            if spec is None or spec.loader is None:
                raise ImportError("self:read PDF 구현을 불러오지 못했습니다.")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _pdf_reader = mod.read_pdf

        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(response.content or b"")
            tmp_path = tmp.name
        payload = json.loads(_pdf_reader({"path": tmp_path}, os.path.dirname(tmp_path)))
        if not payload.get("success"):
            raise ValueError(payload.get("error") or "PDF 텍스트 추출 실패")

        text = payload.get("text") or ""
        metadata = payload.get("metadata") or {}
        # 링크·메타정보는 HTML 과 같은 관측 행으로(op:links/metadata). 제목은 뷰어 제목 → 내장
        # 제목 → 첫 쪽 최대 글꼴 줄 순이며, 어느 것도 없으면 빈 문자열이다 — 파일명은 관측이
        # 아니라 주소의 일부라서 제목으로 내지 않는다(2026-10-04, EADV 보도자료 사건).
        structure = _structure().extract_pdf(tmp_path, pdf_url, metadata)
        title = viewer_title or structure.pop("title", "")
        reason = _diagnose(200, pdf_url, requested_url, text, title)
        text, original_length, truncated = _truncate(text, max_length)
        result = {
            "success": True,
            "url": requested_url,
            "resolved_url": pdf_url,
            "title": title,
            "text": text,
            "length": original_length,
            "truncated": truncated,  # truncation-scope: source — 공개 크롤은 전문 저장; 내부 max_length로 자른 원문은 불완전
            "method": method + "_pdf",
            "total_pages": payload.get("total_pages"),
            "_page_structure": structure,
        }
        if reason:
            result["reason"] = reason
        return result
    except Exception as e:
        return {
            "success": False,
            "url": requested_url,
            "resolved_url": pdf_url,
            "method": method + "_pdf",
            "reason": "insufficient_content",
            "error": f"PDF 텍스트 추출 실패: {e}",
        }
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _crawl_static(url: str, max_length: int, *, op="content") -> dict:
    """정적 크롤링. curl_cffi(TLS 크롬 위장)가 있으면 그것으로, 없으면 requests."""
    try:
        response = _http_get(url)
        method = "curl_cffi" if has_curl_cffi() else "requests"
        status = response.status_code
        final_url = str(getattr(response, 'url', '') or url)

        if status in (404, 410):
            return {"success": False, "url": url, "resolved_url": final_url,
                    "http_status": status, "method": method, "reason": "http_error",
                    "error": f"HTTP {status}"}

        # 직접 PDF 응답 — HTML 파서에 바이너리를 먹이지 않고 self:read의 추출기로 보낸다.
        if status < 400 and _is_pdf_response(response):
            return _extract_pdf_response(
                response, url, final_url, max_length, method)

        html = _decode_body(response)

        # 얇은 전자책 뷰어 — iframe/embed/object의 실제 PDF를 한 번 해소한다.
        pdf_url, viewer_title = _pdf_target_from_viewer(html, final_url)
        if status < 400 and pdf_url and op == "content":
            pdf_response = _http_get(pdf_url)
            if pdf_response.status_code < 400 and _is_pdf_response(pdf_response):
                resolved_pdf = str(getattr(pdf_response, "url", "") or pdf_url)
                return _extract_pdf_response(
                    pdf_response, url, resolved_pdf, max_length, method, viewer_title)

        # 에러 페이지도 파싱한다 — 봇차단/로그인 벽 진단에 본문이 필요
        title, text = _parse_html(html, url)
        reason = _diagnose(status, final_url, url, text, title)
        if op != "content" and reason == "insufficient_content":
            reason = None  # 짧은 링크 목록/메타정보만 있는 HTML도 정상 수집이다.
        if reason is None and _needs_render(url):
            reason = "insufficient_content"  # iframe 전용 호스트 — 정적 텍스트는 본문이 아님

        text, original_length, truncated = _truncate(text, max_length)
        result = {
            "success": status < 400,
            "url": url,
            "resolved_url": final_url,
            "http_status": status,
            "title": title,
            "text": text,
            "length": original_length,
            "truncated": truncated,  # truncation-scope: source — 공개 크롤은 전문 저장; 내부 max_length로 자른 원문은 불완전
            "method": method,
            "_page_structure": _structure().extract(html, final_url),
        }
        if status >= 400:
            result["error"] = f"HTTP 에러: {status}"
        if reason:
            result["reason"] = reason
        return result
    except Exception as e:
        # curl_cffi/requests 예외 공통 처리 (클래스 이름으로 분류)
        name = type(e).__name__
        if 'Timeout' in name:
            msg = "요청 시간 초과 (15초)"
        elif 'Connect' in name:
            msg = "연결 실패 - URL을 확인하세요"
        else:
            msg = str(e)
        return {"success": False, "error": msg, "url": url, "method": "curl_cffi" if has_curl_cffi() else "requests"}


# ─── 2단계: Chrome MCP 폴백 ───

def _get_chrome_driver():
    """browser-action 패키지의 ChromeMCPDriver 싱글톤을 가져온다. 실패 시 None."""
    loaded = sys.modules.get("browser_chrome")
    if loaded is not None and hasattr(loaded, "ChromeMCPDriver"):
        driver = loaded.ChromeMCPDriver.get_instance()
        if driver.is_connected():
            return driver
    try:
        chrome_path = os.path.join(
            os.path.dirname(__file__), "..", "browser-action", "browser_chrome.py"
        )
        spec = importlib.util.spec_from_file_location("browser_chrome", chrome_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        driver = mod.ChromeMCPDriver.get_instance()
        if driver.is_connected():
            return driver
    except Exception:
        pass
    return None


# ─── 3단계: Playwright 폴백 (자체 Chromium, 외부 서버 불필요) ───

_browser_session = None  # crawl 전용 BrowserSession 싱글턴 캐시


def _get_browser_session():
    """browser-action 패키지의 Playwright BrowserSession을 가져온다.

    browser-action 핸들러가 이미 로드한 정본 싱글턴(sys.modules["browser_session"])이
    있으면 그것을 재사용 — 같은 브라우저·로그인 세션 공유(사람이 headful로 로그인해 둔
    창 포함). 없으면 crawl 전용 사본을 1회 로드해 캐싱. 어느 쪽이든 `_run_async`
    (system_tools 루프)에서 일관되게 구동되어 루프 충돌이 없다.
    """
    global _browser_session
    mod = sys.modules.get("browser_session")
    if mod is not None and hasattr(mod, "BrowserSession"):
        mod_file = str(getattr(mod, "__file__", "") or "")
        if mod_file.endswith(os.path.join("browser-action", "browser_session.py")):
            return mod.BrowserSession.get_instance()
    if _browser_session is not None:
        return _browser_session
    try:
        bs_path = os.path.join(
            os.path.dirname(__file__), "..", "browser-action", "browser_session.py"
        )
        from common.pkg_utils import load_singleton
        # handler가 tool_webcrawl을 재로드해도 전용 브라우저는 프로세스에서 한 번만 생성한다.
        mod = load_singleton(bs_path, "browser_session", module_key="webcrawl_browser_session")
        _browser_session = mod.BrowserSession.get_instance()
        return _browser_session
    except Exception:
        return None


async def _crawl_playwright_async(session, url: str, max_length: int, *, op="content") -> dict:
    """Playwright(Chromium)로 JS 렌더링 후 본문 텍스트 추출.

    - 이미 떠 있는 브라우저(로그인 세션·headful 창 포함)가 있으면 새 탭으로 재사용 —
      기존 화면을 죽이거나 방해하지 않는다.
    - 본문이 iframe에 있는 사이트(네이버 카페/블로그)를 위해 모든 프레임의 텍스트 수집.
    - 크롤 후 로그인 상태를 자동 저장(storage_state). 세션의 한도·중복 저장 억제를
      따르며 저장 실패는 maintenance_errors로 분리하고 확보한 본문은 보존한다.
    """
    opened_tab = None
    status = None
    maintenance_errors = []
    try:
        # 초기화는 세션 잠금으로 직렬화하고, 읽기는 요청별 독립 탭에서 진행한다.
        await session.ensure_browser(headless=None)
        opened_tab = await session.new_tab()
        page = session.get_tab_page(opened_tab)
        if page is None:
            return {"success": False, "error": "Playwright 페이지 생성 실패", "url": url, "method": "playwright"}

        resp = await page.goto(url, wait_until="domcontentloaded", timeout=20000)
        if resp is not None:
            status = resp.status
        if status is None or status >= 400:
            reason = _diagnose(status, page.url, url, "", "") if status else "http_status_unverified"
            return {"success": False, "error": f"Playwright HTTP 상태: {status}",
                    "url": url, "resolved_url": page.url, "http_status": status,
                    "reason": reason, "method": "playwright"}

        # 동적 콘텐츠 대기 (SPA 렌더링) — networkidle 우선, 실패해도 진행
        try:
            await page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            await asyncio.sleep(2)

        # Read the rendered DOM with the same semantic body/code rules as static HTML.
        texts, structures, structure_errors, content_errors, selections = [], [], [], [], []
        for frame in page.frames:
            frame_url = getattr(frame, "url", page.url)
            try:
                html = await frame.content()
                _, t = _parse_html(html, frame_url)
                structure = _structure().extract(html, frame_url)
                structures.append(structure)
                selections.extend(structure.get("content_selections", []))
            except Exception as exc:
                structure_errors.append({"source_url": frame_url, "error": str(exc)})
                try:
                    t = await frame.inner_text("body")
                    selections.append({"url": frame_url, "selector": "body", "regions": 1,
                        "scope": "rendered_body_fallback",
                        "note": "DOM 구조를 읽지 못해 표시된 body 텍스트를 사용했습니다. 본문 영역 선택 미확인."})
                except Exception as text_exc:
                    content_errors.append({"source_url": frame_url, "error": str(text_exc)})
                    continue
            if t and t.strip():
                texts.append(t)
        text = "\n\n".join(texts)
        title = await page.title()
        final_url = page.url

        # 로그인 상태 자동 저장 (구버전 browser_session 모듈이면 스킵)
        if hasattr(session, "save_storage_state"):
            try:
                if getattr(session, 'storage_state_bounded', False):
                    saved = await session.save_storage_state()
                else:
                    saved = await asyncio.wait_for(session.save_storage_state(), _STORAGE_TIMEOUT_SECONDS)
                if isinstance(saved, dict) and saved.get('success') is False:
                    maintenance_errors.append({'stage': 'storage', 'error': saved.get('error', 'StorageFailed'),
                                               'skipped': bool(saved.get('skipped'))})
            except Exception as exc:
                maintenance_errors.append({"stage": "storage", "error": type(exc).__name__})

        if op == "content" and (not text or len(text) < _MIN_CONTENT_LENGTH):
            result = {"success": False, "error": "Playwright에서도 콘텐츠 부족", "url": url, "method": "playwright"}
            reason = _diagnose(status, final_url, url, text, title)
            if reason:
                result["reason"] = reason
            return result

        # Keep preformatted indentation and blank lines; the HTML parser owns normalization.
        text = text.strip("\n")
        reason = _diagnose(status, final_url, url, text, title)
        if op != "content" and reason == "insufficient_content":
            reason = None
        text, original_length, truncated = _truncate(text, max_length)
        result = {
            "success": True,
            "url": url,
            "title": title,
            "text": text,
            "length": original_length,
            "truncated": truncated,  # truncation-scope: source — 공개 크롤은 전문 저장; 내부 max_length로 자른 원문은 불완전
            "method": "playwright",
            "http_status": status,
            "resolved_url": final_url,
            "_page_structure": _structure().combine(structures, structure_errors),
            "_content_selection": selections,
            "maintenance_errors": maintenance_errors,
        }
        if content_errors:
            result.update(source_complete=False, partial=True, errors=content_errors)
            reason = reason or "incomplete_content"
        if reason:
            result["reason"] = reason
        return result
    except Exception as e:
        return {"success": False, "error": f"Playwright 크롤링 실패: {e}", "url": url, "method": "playwright"}
    finally:
        if opened_tab:
            try:
                closed = await asyncio.wait_for(session.close_tab(opened_tab), _CLEANUP_TIMEOUT_SECONDS)
                if closed is False:
                    maintenance_errors.append({"stage": "cleanup", "tab_id": opened_tab,
                                               "error": "tab_not_closed"})
            except Exception as exc:
                maintenance_errors.append({"stage": "cleanup", "tab_id": opened_tab,
                                           "error": type(exc).__name__})


async def _crawl_chrome_async(driver, url: str, max_length: int, *, op="content") -> dict:
    """Chrome MCP도 요청별 탭·최종 URL·실제 HTTP 상태를 확인한다."""
    tab_id = None
    try:
        created = await driver.call_tool("tabs_create_mcp", {})
        tab_id = created.get("tabId") or created.get("id")
        if tab_id is None:
            raise RuntimeError("Chrome 수집 탭을 생성하지 못했습니다")
        await driver.call_tool("navigate", {"url": url, "tabId": tab_id})
        await asyncio.sleep(2)
        # Navigation Timing의 responseStatus를 지원하지 않는 Chrome이면 상태 미확인으로
        # Playwright에 넘긴다. 200이라고 추측해 오류 페이지를 원문 캐시에 넣지 않는다.
        metadata = await driver.call_tool("javascript_tool", {
            "action": "javascript_exec",
            "text": 'JSON.stringify({title:document.title,url:location.href,'
                    'status:performance.getEntriesByType("navigation")[0]?.responseStatus})',
            "tabId": tab_id,
        })
        if isinstance(metadata, dict) and "url" not in metadata:
            metadata = metadata.get("result", metadata.get("text", {}))
        if isinstance(metadata, str):
            try:
                metadata = json.loads(metadata)
            except ValueError:
                metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        status = metadata.get("status")
        final_url = metadata.get("url") or ""
        title = metadata.get("title") or ""
        if not isinstance(status, int) or isinstance(status, bool) or status < 100 or not final_url:
            return {"success": False, "url": url, "method": "chrome_mcp",
                    "reason": "http_status_unverified", "error": "Chrome HTTP 상태·최종 URL 확인 불가"}
        if status >= 400:
            return {"success": False, "url": url, "resolved_url": final_url,
                    "method": "chrome_mcp", "http_status": status,
                    "reason": _diagnose(status, final_url, url, "", title),
                    "error": f"Chrome HTTP 에러: {status}"}
        text = ""
        selections, content_errors = [], []
        structures, structure_errors = [], []
        try:
            html_result = await driver.call_tool("javascript_tool", {
                "action": "javascript_exec", "tabId": tab_id,
                "text": 'JSON.stringify({html:document.documentElement.outerHTML,frames:document.querySelectorAll("iframe").length})',
            })
            if isinstance(html_result, dict) and "html" not in html_result:
                html_result = html_result.get("result", html_result.get("text"))
            if isinstance(html_result, str):
                html_result = json.loads(html_result)
            if not isinstance(html_result, dict) or not isinstance(html_result.get("html"), str):
                raise ValueError("Chrome DOM 구조를 읽지 못했습니다")
            _, text = _parse_html(html_result["html"], final_url)
            structure = _structure().extract(html_result["html"], final_url)
            structures.append(structure)
            selections.extend(structure.get("content_selections", []))
            if html_result.get("frames"):
                missing = {"source_url": final_url,
                           "error": "Chrome은 메인 문서만 수집했습니다. iframe 본문·구조 미수집.",
                           "frames": html_result["frames"]}
                structure_errors.append(missing)
                content_errors.append(missing)
        except Exception as exc:
            structure_errors.append({"source_url": final_url, "error": str(exc)})
            content = await driver.call_tool("get_page_text", {"tabId": tab_id})
            text = content.get("text", "") if isinstance(content, dict) else ""
            selections.append({"url": final_url, "selector": "body", "regions": 1,
                "scope": "rendered_body_fallback",
                "note": "DOM 구조를 읽지 못해 표시된 body 텍스트를 사용했습니다. 본문 영역 선택 미확인."})
        reason = _diagnose(status, final_url, url, text, title)
        if op == "content" and (not text or len(text) < _MIN_CONTENT_LENGTH):
            return {"success": False, "url": url, "method": "chrome_mcp",
                    "reason": reason, "error": "Chrome MCP에서도 콘텐츠를 추출하지 못함"}
        if op != "content" and not structures:
            return {"success": False, "url": url, "reason": "structure_unavailable",
                    "error": "Chrome DOM 구조 수집 실패", "method": "chrome_mcp"}
        if op != "content" and reason == "insufficient_content":
            reason = None
        text = text.strip("\n")
        text, original_length, truncated = _truncate(text, max_length)
        result = {"success": True, "url": url, "resolved_url": final_url,
                  "http_status": status, "title": title, "text": text,
                  "length": original_length, "truncated": truncated, "method": "chrome_mcp",  # truncation-scope: source — 공개 크롤은 전문 저장; 내부 max_length로 자른 원문은 불완전
                  "_page_structure": _structure().combine(structures, structure_errors),
                  "_content_selection": selections}
        if content_errors:
            result.update(source_complete=False, partial=True, errors=content_errors)
            reason = reason or "incomplete_content"
        if reason:
            result["reason"] = reason
        return result
    except Exception as e:
        return {"success": False, "error": f"Chrome MCP 크롤링 실패: {e}", "url": url, "method": "chrome_mcp"}
    finally:
        if tab_id is not None:
            try:
                await driver.call_tool("tabs_close_mcp", {"tabId": tab_id})
            except Exception:
                pass


def _run_async(coro):
    """기존 system_tools의 async 루프를 재사용하거나, 없으면 새로 실행."""
    try:
        from system_tools import _get_async_loop
        loop = _get_async_loop()
        future = asyncio.run_coroutine_threadsafe(coro, loop)
        try:
            return future.result(timeout=30)
        except TimeoutError:
            future.cancel()
            raise
    except ImportError:
        # system_tools를 임포트할 수 없으면 직접 실행
        return asyncio.run(asyncio.wait_for(coro, timeout=30))


# ─── Google News 리다이렉트 래퍼 해소 (2026-08-10, ep1008) ───
# [sense:search]{source:"gnews"} 가 주는 링크는 news.google.com/rss/articles/<id> 래퍼다.
# 정적 크롤은 578KB 스텁(본문 없음)을 받고, 헤드리스 브라우저는 구글이 막는다 —
# 그래서 gnews 발 크롤이 부류째 죽어 있었다(04시 동향보고서·신문의 일상 경로).
# 해소법: 스텁 페이지의 c-wiz 서명(data-n-a-ts/sg)으로 batchexecute 를 불러
# 실제 기사 URL 을 얻고, 그 URL 을 정상 사다리로 크롤한다. (googlenewsdecoder 와 동일 기법)

_GNEWS_ARTICLE_RE = re.compile(
    r'https?://news\.google\.com/(?:rss/)?articles/([^?/&#]+)', re.I)


def _resolve_google_news(url: str) -> str | None:
    """news.google.com 기사 래퍼 → 실제 기사 URL. 실패 시 None (원 URL로 계속)."""
    m = _GNEWS_ARTICLE_RE.match(url or '')
    if not m:
        return None
    art_id = m.group(1)
    try:
        stub = requests.get(url, timeout=10, headers={'User-Agent': CHROME_UA})
        ts = re.search(r'data-n-a-ts="([^"]+)"', stub.text)
        sg = re.search(r'data-n-a-sg="([^"]+)"', stub.text)
        if not (ts and sg):
            return None
        payload = (
            '[[["Fbv4je","[\\"garturlreq\\",[[\\"X\\",\\"X\\",[\\"X\\",\\"X\\"],'
            'null,null,1,1,\\"KR:ko\\",null,180,null,null,null,null,null,0,null,'
            'null,[1,8]],\\"X\\",\\"X\\",1,[1,1,1],1,1,null,0,0,null,0],'
            f'\\"{art_id}\\",{ts.group(1)},\\"{sg.group(1)}\\"]",null,"generic"]]]'
        )
        r = requests.post(
            "https://news.google.com/_/DotsSplashUi/data/batchexecute",
            headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
            data={"f.req": payload}, timeout=10)
        if r.status_code != 200:
            return None
        # 응답은 JSON-in-JSON 이고 URL 안의 = & 등이 \\u003d 꼴로 이스케이프돼 있다 —
        # 풀지 않으면 정규식이 백슬래시에서 끊겨 `?idxno` 까지만 남는다
        # (2026-08-21 ep1339·1258 등 7일간 gnews 발 크롤 17건 전멸의 실체).
        body = _unescape_u(r.text)
        # 정밀 패턴 우선, 실패 시 비-구글 URL 스캔 폴백
        m2 = re.search(r'garturlres\\",\\"(https?://[^\\"]+)', body)
        if m2:
            return m2.group(1)
        for line in body.split('\n'):
            hits = re.findall(r'https?://[^\\"\s]+', line)
            real = [h for h in hits
                    if 'news.google' not in h and 'gstatic' not in h
                    and 'google.com' not in h]
            if real:
                return real[0]
    except Exception:
        pass
    return None


# ─── 메인 함수 ───

# 최종 실패 시 모델에게 전달할 사유별 안내 (정확한 보고 + 다음 행동 힌트)
_REASON_HINTS = {
    "not_found": "Wayback 보관본에서 원래 주소와 관심 시각의 스냅샷을 확인하세요.",
    "http_error": "서버가 HTTP 오류를 반환했습니다.",
    "http_status_unverified": "브라우저에서 HTTP 상태를 확인하지 못했습니다.",
    "login_required": (
        '로그인이 필요한 페이지입니다. limbs:browser의 driver:"embedded", op:"navigate"로 대상 URL을 '
        '열고 snapshot/auth status로 확인하세요. 저장 계정은 auth login으로 채우고 관측한 submit_ref로 '
        '제출합니다. 추가 인증만 사용자에게 맡기고 같은 탭의 content로 읽으세요. '
        '내장 로그인 세션을 일반 크롤러에 복사하지 않습니다. 내장 브라우저가 없으면 다른 소스를 사용하세요.'
    ),
    # ★"모두 시도" 같은 말을 고정 문구에 박지 않는다 — 실제로 무엇이 돌았는지는
    # 호출마다 다르고, 하지 않은 일을 했다고 말하면 읽는 쪽이 다음 수를 잃는다.
    # 실제 단계 내역은 결과의 stages 가 나른다 (2026-08-22).
    "bot_blocked": (
        "봇 차단으로 본문을 가져오지 못했습니다. "
        "내장 브라우저(driver:embedded)의 navigate→snapshot→content로 확인하거나 다른 원천과 시각이 표시된 보관본을 확인하세요."
    ),
    "insufficient_content": "본문을 충분히 추출하지 못했습니다.",
    "browser_timeout": "브라우저 수집을 시작했지만 제한 시간 안에 완료하지 못했습니다. 단계 내역을 확인하고 다른 원천 또는 사용 가능한 브라우저에서 확인하세요.",
    "browser_failed": "브라우저 수집 중 오류가 발생했습니다. 단계 내역의 원인을 해결한 뒤 다시 시도하세요.",
}


def crawl_website(url: str, max_length: int = 60000, *, refresh: bool = False,
                  project_path: str = None, op: str = "content", selector=None,
                  include_images=False, image_offset=0, image_limit=4) -> dict:
    """원문은 전문 보관·통화로 반환하고 max_length는 모델 표시 예산만 선언한다.

    동일 URL의 읽기는 캐시를 재사용한다. 새 내용 확인은 refresh=True로 명시한다.
    원문 파일(source_ref)은 표시량·갱신 호출과 독립된 스냅샷이다.
    """
    view = load_sibling(__file__, "webcrawl_view")
    error = view.validate(selector, include_images, image_offset, image_limit, op)
    if error:
        return {"success": False, "items": [], "error": error}
    if op not in ("content", "links", "metadata"):
        return {"success": False, "items": [], "error": "op은 content/links/metadata 중 하나여야 합니다."}
    if not isinstance(max_length, int) or isinstance(max_length, bool) or max_length < 1:
        return {"success": False, "error": "max_length는 양의 정수(모델 표시량)여야 합니다."}
    if not isinstance(refresh, bool):
        return {"success": False, "error": "refresh는 true/false여야 합니다."}
    if not isinstance(url, str) or not url.strip():
        return {"success": False, "error": "URL이 필요합니다."}
    url = url.strip()
    if not url.startswith(('http://', 'https://')):
        url = 'https://' + url
    from common.pkg_utils import load_singleton
    store = load_singleton(__file__, "webcrawl_store", module_key="webcrawl_store:" + os.path.realpath(__file__))
    try:
        # Image-only notices are valid HTML even when the textual body is short.
        fetch_op = "links" if include_images or selector else op
        fetch = (lambda: _crawl_website_impl(url, None)) if fetch_op == "content" else (
            lambda: _crawl_website_impl(url, None, op=fetch_op))
        result = store.fetch_once(url, fetch, refresh=refresh, project_path=project_path, op=fetch_op)
    except OSError as exc:
        return {"success": False, "url": url, "error": f"원문 보관 실패: {exc}",
                "reason": "source_storage_failed"}
    if selector or include_images:
        result = view.project(result, selector=selector, include_images=include_images,
                              image_offset=image_offset, image_limit=image_limit, parse_html=_parse_html)
    else:
        if op == "content":
            # 그 사이트의 여러 주소에 똑같이 실리는 구간은 모델에게 가기 전에 여기서 뺀다. 스냅샷은 전체 그대로다.
            # 새로 가져온 쪽만 장부에 익힌다 — 캐시에서 읽은 쪽은 가져올 때 이미 익혔다.
            repeats = load_singleton(__file__, "webcrawl_repeats",
                                     module_key="webcrawl_repeats:" + os.path.realpath(__file__))
            result = repeats.trim(result, learn=not (result.get("cache") or {}).get("hit", True))
        result = _structure().project(result, op)
    if result.get("success"):
        result["_display"] = {"max_chars": max_length, "mirror_fields": ["text"],
                              "limit_rows": False}
    return result


def _crawl_website_impl(url: str, max_length: int | None = None, *, op="content") -> dict:
    """
    웹사이트를 크롤링하여 텍스트 내용을 추출한다.
    1단계: curl_cffi 정적 (TLS 크롬 위장, ~1초)
    2단계: 실패·로그인 벽·봇차단·콘텐츠 부족 시 Chrome MCP → Playwright로 자동 에스컬레이션
    3단계: 전부 실패하면 reason(bot_blocked/login_required/...)을 명시해 반환
    """
    if not url:
        return {"success": False, "error": "URL이 필요합니다.", "url": ""}

    if not url.startswith(('http://', 'https://')):
        url = 'https://' + url

    # gnews 래퍼면 실제 기사 URL 로 해소 후 정상 사다리 (해소 실패 시 원 URL 로 진행)
    resolved = _resolve_google_news(url)
    if resolved and not _GNEWS_ARTICLE_RE.match(resolved):  # 재귀 루프 가드
        result = _crawl_website_impl(resolved, max_length, op=op)  # 수집만 재귀 — 보관·표시는 바깥 경계 한 번
        result["resolved_from"] = url
        return result

    attempts = []
    # 단계 내역 — 무엇이 돌았고 무엇이 왜 안 돌았는지. 실패 신고가 이걸 나른다.
    # (2026-08-22: 옛 신고는 "정적·브라우저 렌더링 모두 시도"를 고정 문구로 말했는데,
    #  브라우저 단계가 아예 안 돈 호출에서도 같은 말이 나가 읽는 쪽이 "이 페이지는
    #  못 읽는다"로 잘못 닫았다. 실제로는 "나중에 다시" 또는 [limbs:browser] 가 답이었다.)
    stages = []

    def _note(stage, ran, detail):
        stages.append({"stage": stage, "ran": ran, "detail": detail})

    # 1단계: 정적 크롤링 — 깨끗하면 바로 반환
    options = {} if op == "content" else {"op": op}
    static = _crawl_static(url, max_length, **options)
    attempts.append(static)
    _note("정적(curl_cffi)", True,
          static.get("error") or static.get("reason") or f"본문 {static.get('length', 0)}자")
    static_status = static.get("http_status")
    if static_status is not None:
        stages[-1]["http_status"] = static_status

    def finish(result):
        result["stages"] = stages
        if static_status is not None:
            result["static_http_status"] = static_status
        return result

    if static_status in (404, 410):
        return finish({"success": False, "url": url, "resolved_url": static.get("resolved_url") or url,
                       "http_status": static_status, "reason": "http_error", "error_type": "not_found",
                       "error": f"HTTP {static_status}: {_REASON_HINTS['not_found']}",
                       "methods_tried": [static["method"]]})
    if static.get("success") and not static.get("reason"):
        return static

    # 내장 DOM은 본문만 제공한다. CSS/이미지/구조 수집(fetch_op != content)은
    # 기존 HTML 경로로 남겨 지원하지 않는 선택·메타데이터를 주장하지 않는다.
    if op == "content":
        embedded = load_sibling(__file__, "webcrawl_embedded")
        call = embedded.prepare()
        if call is not None:
            try:
                result = _run_async(embedded.collect(call, url, _diagnose))
            except Exception as exc:
                result = {"success": False, "url": url, "method": "embedded",
                          "reason": "embedded_failed",
                          "error": f"내장 브라우저 수집 실패: {type(exc).__name__}"}
            if result.pop("fallback_safe", False):
                _note("내장 브라우저", False, "건너뜀 — 탭 생성 전 연결 불가")
            else:
                _note("내장 브라우저", True, result.get("error") or f"본문 {result.get('length', 0)}자")
                result["methods_tried"] = [static.get("method"), "embedded"]
                return finish(result)

    # 2단계: Chrome MCP가 "이미 연결돼 있으면" 우선 사용 (실제 크롬 로그인 세션·쿠키 활용).
    #        연결돼 있지 않으면 외부 서버(12306)가 필요하므로 건너뛴다 — 자동 연결하지 않음.
    driver = _get_chrome_driver()
    if driver is None:
        _note("Chrome MCP", False, "건너뜀 — 크롬이 연결돼 있지 않음(자동 연결하지 않는다)")
    else:
        try:
            chrome_result = _run_async(_crawl_chrome_async(driver, url, max_length, **options))
            attempts.append(chrome_result)
            _note("Chrome MCP", True,
                  chrome_result.get("error") or chrome_result.get("reason")
                  or f"본문 {chrome_result.get('length', 0)}자")
            if chrome_result.get("success") and not chrome_result.get("reason"):
                return finish(chrome_result)
        except Exception as e:
            attempts.append({"success": False, "method": "chrome_mcp",
                             "reason": "browser_timeout" if isinstance(e, TimeoutError) else "browser_failed"})
            _note("Chrome MCP", True, f"실행 중 실패: {type(e).__name__}: {e}")

    # 3단계: Playwright — 자동 복원된 로그인 세션 + 전 프레임 수집
    session = _get_browser_session()
    if session is None:
        _note("Playwright", False, "건너뜀 — 브라우저 세션을 얻지 못함")
    else:
        try:
            pw_result = _run_async(_crawl_playwright_async(session, url, max_length, **options))
            attempts.append(pw_result)
            _note("Playwright", True,
                  pw_result.get("error") or pw_result.get("reason")
                  or f"본문 {pw_result.get('length', 0)}자")
            if pw_result.get("success") and not pw_result.get("reason"):
                return finish(pw_result)
        except Exception as e:
            # ★예전엔 pass — 단계가 죽은 이유가 사라지고 methods_tried 에서도 빠져서
            # "브라우저도 시도했는데 안 됐다"는 거짓 신고가 됐다.
            attempts.append({"success": False, "method": "playwright",
                             "reason": "browser_timeout" if isinstance(e, TimeoutError) else "browser_failed"})
            _note("Playwright", True, f"실행 중 실패: {type(e).__name__}: {e}")

    # ── 전 단계가 흠 있음 — 사유 확정 (가장 능력 있는 마지막 단계의 진단이 진실에 가장 가까움) ──
    reason = None
    for a in reversed(attempts):
        if a.get("reason"):
            reason = a["reason"]
            break

    # 로그인/봇차단이 아니면, 그나마 가장 긴 본문을 사유 딸려 반환
    # (짧은 페이지는 정상일 수 있음 — example.com 같은 초소형 정상 페이지를 실패 처리하지 않는다)
    if reason not in ("login_required", "bot_blocked"):
        best = None
        for a in attempts:
            if a.get("success") and a.get("text", "").strip():
                if best is None or a.get("length", 0) > best.get("length", 0):
                    best = a
        if best is not None:
            # Choosing a longer earlier body cannot erase a later observed frame failure.
            incomplete = [a for a in attempts if a.get("source_complete") is False]
            if incomplete:
                best.update(source_complete=False, partial=True,
                            errors=[e for a in incomplete for e in a.get("errors", [])])
            if reason:
                best["reason"] = reason
                best["note"] = "본문이 짧거나 완전하지 않을 수 있습니다 (JS 렌더링/iframe 폴백이 더 나은 결과를 얻지 못함)."
                best["methods_tried"] = [a["method"] for a in attempts if a.get("method")]
            return finish(best)

    reason = reason or "insufficient_content"
    hint = _REASON_HINTS.get(reason, "크롤 실패")
    # 브라우저 렌더링 단계가 하나도 못 돈 호출은 "이 페이지는 못 읽는다"가 아니라
    # "아직 제대로 시도하지 못했다" — 읽는 쪽이 다음 수를 고를 수 있게 구별해 말한다.
    browser_ran = any(st["ran"] for st in stages if st["stage"] != "정적(curl_cffi)")
    if not browser_ran:
        skipped = "; ".join(f"{st['stage']}: {st['detail']}"
                            for st in stages if st["stage"] != "정적(curl_cffi)")
        hint = (
            f"{hint} 정적 단계만 돌았습니다 — 브라우저 렌더링 단계가 실행되지 못했습니다"
            f"({skipped}). JS 로 그리는 페이지라면 정적 단계만으로는 원래 비어 있습니다. "
            f"잠시 후 재시도하거나 [limbs:browser] 로 직접 열어 보세요."
        )
    result = {
        "success": False,
        "url": url,
        "reason": reason,
        "error": hint,
        "methods_tried": [a.get("method") for a in attempts if a.get("method")],
    }
    observed = next((a for a in reversed(attempts)
                     if a.get("reason") == reason and a.get("http_status") is not None), None)
    if observed:
        result["http_status"] = observed["http_status"]
        result["resolved_url"] = observed.get("resolved_url", url)
        if observed["http_status"] >= 400:
            result["error"] = f"HTTP {observed['http_status']}: {hint}"
            if observed["http_status"] in (404, 410):
                result["error_type"] = "not_found"
                result["error"] += " " + _REASON_HINTS["not_found"]
    if static.get("error"):
        result["detail"] = static["error"]
    return finish(result)


def use_tool(tool_input: dict) -> dict:
    """도구 인터페이스"""
    url = tool_input.get('url', '')
    max_length = tool_input.get('max_length', 60000)
    return crawl_website(url, max_length, refresh=tool_input.get('refresh', False),
                         op=tool_input.get('op', 'content'), selector=tool_input.get('selector'),
                         include_images=tool_input.get('include_images', False),
                         image_offset=tool_input.get('image_offset', 0),
                         image_limit=tool_input.get('image_limit', 4))
