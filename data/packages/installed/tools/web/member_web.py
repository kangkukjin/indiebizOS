"""외부 클라이언트 공개 웹 조사. 쿠키·주인 브라우저·파일·개인 관점 캐시를 사용하지 않는다."""
import http.client
import ipaddress
import json
import re
import socket
import ssl
import time
from urllib.parse import urljoin, urlsplit, urlunsplit

MAX_BYTES = 10 * 1024 * 1024         # 공백을 줄인 뒤의 크기 — 내용이 큰 페이지만 막는다(12-10 2MB→10MB: 최악의 태그 밀집 10MB 해석 ≈12초·400MB 실측)
RAW_MAX_BYTES = 32 * 1024 * 1024     # 실제로 받는 바이트의 바깥 상한(끝없는 응답 차단)
_BLANK_RUN = re.compile(rb'[ \t\r]*\n[ \t\r\n]*')   # 빈 줄 묶음 → 줄바꿈 하나
_SPACE_RUN = re.compile(rb'[ \t]{2,}')                # 긴 공백 → 공백 하나


def squeeze(chunk: bytes) -> bytes:
    """HTML 의 연속 공백을 줄인다 — 템플릿이 빈 줄을 수 MB 쏟는 페이지(세종도시교통공사, 4.2MB 중 4.0MB 가
    공백, 2026-12-10)를 내용 크기로 세기 위해. 화면 글자는 그대로다(텍스트 추출이 어차피 공백을 접는다)."""
    return _SPACE_RUN.sub(b' ', _BLANK_RUN.sub(b'\n', chunk))


class PageRefused(ValueError):
    """서버가 페이지를 내주지 않았다. 상태와 주소는 회원에게 보여도 되는 사실이다."""
    def __init__(self, status, url):
        super().__init__(f'공개 페이지 응답: HTTP {status}')
        self.status, self.url = status, url


_UNREAD = {'login_required': '로그인 화면이 나와', 'bot_blocked': '사이트가 자동 접속을 받지 않아'}


def unread(asked, status, final, title='', text=''):
    """본문이 아닌 화면(로그인·차단·오류)이면 읽지 못했다는 결과를, 본문이면 None 을 돌려준다.

    판정은 주인 크롤과 같은 판정기다. 본문이 짧다는 것만으로는 거절하지 않는다 — 회원 길에는 더 해 볼
    수집 방법이 없으므로 짧은 페이지도 읽은 그대로 준다."""
    from common.pkg_utils import load_sibling
    reason = load_sibling(__file__, 'tool_webcrawl')._diagnose(status, final, asked, text, title)
    if reason in (None, 'insufficient_content'):
        if status == 200:
            return None
        reason = 'http_error'
    why = _UNREAD.get(reason, f'HTTP {status} 응답이라')
    return {'success': False, 'error_type': reason, 'reason': reason, 'http_status': status, 'url': asked,
            **({'title': title.strip()[:200]} if title.strip() else {}),
            'error': f'{why} 내용을 읽지 못했습니다(확인한 정보 없음). 회원은 이 주소를 자기 브라우저에서 직접 열 수 있습니다: {asked}'}


def public_address(url):
    parsed = urlsplit(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('공개 HTTP(S) 주소만 읽을 수 있습니다')
    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    if port not in (80, 443):
        raise ValueError('웹 표준 포트만 읽을 수 있습니다')
    addresses = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError('내부 네트워크 주소는 읽을 수 없습니다')
    return parsed, port, addresses[0]


def fetch_public(url):
    """검사한 IP에 직접 접속. 리다이렉트마다 재검사하며 DNS 재해석·프록시를 사용하지 않는다."""
    deadline = time.monotonic() + 45
    for _ in range(6):
        parsed, port, address = public_address(url)
        sock = socket.socket(address[0], address[1], address[2])
        connection = http.client.HTTPConnection(parsed.hostname, port, timeout=15)
        try:
            sock.settimeout(15)
            sock.connect(address[4])
            if parsed.scheme == 'https':
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=parsed.hostname)
            connection.sock = sock
            path = urlunsplit(('', '', parsed.path or '/', parsed.query, ''))
            connection.request('GET', path, headers={'User-Agent': 'IndieBiz-Client/1.0', 'Accept-Encoding': 'identity'})
            response = connection.getresponse()
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader('Location')
                if not location:
                    raise ValueError('리다이렉트 주소 없음')
                url = urljoin(url, location)
                continue
            if response.status != 200:
                raise PageRefused(response.status, url)
            mime = response.getheader('Content-Type', '')
            if not any(t in mime.lower() for t in ('text/', 'application/xhtml', 'application/json', 'application/xml')):  # vj-ok: HTTP Content-Type 프로토콜 이름 비교
                raise ValueError('공개 텍스트 페이지만 지원합니다')
            # 받으면서 공백을 줄이고, 줄인 크기로 10MB 를 센다. 공백 묶음이 조각 경계에 걸치면 다음 조각과 이어 줄인다.
            chunks, size, raw, tail = [], 0, 0, b''
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ValueError('공개 페이지 읽기 시간 제한')
                sock.settimeout(min(15, remaining))
                chunk = response.read1(65536)
                raw += len(chunk)
                if raw > RAW_MAX_BYTES:
                    raise ValueError('페이지가 32MB 제한을 초과합니다')
                block = tail + chunk
                if chunk:
                    keep = len(block.rstrip(b' \t\r\n'))
                    block, tail = block[:keep], squeeze(block[keep:])
                else:
                    tail = b''
                block = squeeze(block)
                chunks.append(block)
                size += len(block)
                if size > MAX_BYTES:
                    raise ValueError('페이지 내용이 10MB 제한을 초과합니다(공백을 줄인 뒤)')
                if not chunk:
                    break
            data = b''.join(chunks)
            return url, data, mime
        finally:
            connection.close()
            sock.close()
    raise ValueError('리다이렉트 상한 초과')


# 주인 경로를 그대로 쓰는 검색 원천(2026-12-10 회원 낱말 개방) — API 키나 공개 주소로 원격만 읽는다.
# google 은 주인의 내장 브라우저의 임시 탭에서 검색 결과 쪽만 읽는다(2026-12-10 주인 결정 — 회원에게 연다. 격리된
# 브라우저는 Google 의 자동 검색 확인에 막힌다). curate 는 주인의 관점 노트를 읽으므로 회원에게 열지 않는다.
OWNER_SEARCH = {'naver': 'naver_search', 'google': 'google_search', 'gnews': 'search_gnews', 'hn': 'search_hn',
                'guardian': 'search_guardian'}


def owner_path(name, args):
    """회원 호출이 주인 구현으로 가도 되는가 — 위 검색 원천이고 curate 가 없을 때만."""
    if args.get('curate'):
        return False
    if name == 'search':
        return str(args.get('source') or 'ddg').strip().lower() in OWNER_SEARCH
    return name in OWNER_SEARCH.values()


def execute(name, args):
    try:
        if name == 'search':
            if args.get('curate'):
                raise ValueError('외부사용자 검색은 curate 를 지원하지 않습니다')
            if str(args.get('source') or 'ddg').strip().lower() != 'ddg':
                raise ValueError('외부사용자 검색 원천은 ddg·naver·google·gnews·hn·guardian 입니다')
            if args.get('queries'):
                raise ValueError('source:ddg 는 한 번에 질의 하나입니다 — 여러 질의는 source:naver 로 queries 를 쓰세요')
            query = str(args.get('query') or '').strip()
            if not query or len(query) > 1000:
                raise ValueError('검색어는 1~1000자여야 합니다')
            requested = int(args.get('limit', args.get('count', 5)) or 5)
            if not 1 <= requested <= 10:
                raise ValueError('검색 건수는 1~10이어야 합니다')
            from ddgs import DDGS
            from contextvars import copy_context
            # 라이브러리의 전역 분산 캐시를 사용하지 않고 내부 검색 워커에도 회원 문맥을 보존한다.
            class PrivateSearch(DDGS):
                def _get_network_client(self):
                    return None

                def _get_engines(self, *a, **kw):
                    engines = super()._get_engines(*a, **kw)
                    for engine in engines:
                        original, context = engine.search, copy_context()
                        engine.search = lambda *a, _f=original, _c=context, **kw: _c.copy().run(_f, *a, **kw)
                    return engines
            search = PrivateSearch(timeout=15)
            search._proxy = None
            rows = search.text(query, max_results=requested, safesearch='moderate')
            # 열 수 없는 상대 주소(브레이브의 '/go/v1/…' 추적 링크)로 온 결과는 넘기지 않는다(2026-12-10).
            items = [{'title': str(r.get('title', '')), 'url': str(r.get('href', '')),
                      'summary': str(r.get('body', ''))} for r in rows
                     if str(r.get('href', '')).startswith(('http://', 'https://'))]
            if not items:
                raise ValueError('검색 결과에 열 수 있는 주소가 없습니다')
            from common.pkg_utils import load_sibling
            cut = load_sibling(__file__, 'web_search_io').selection(
                requested, len(items), cut=len(rows) >= requested or requested == 10)
            return {'success': True, 'items': items, 'query': query, **cut,
                    'message': '검색 요약입니다. 사실 확인에는 sense:crawl로 원문을 읽으세요.'}
        if name == 'crawl_website':
            limit = args.get('max_length', 60000)
            if type(limit) is not int or limit < 1:
                raise ValueError('max_length는 양의 정수(모델 표시량)여야 합니다.')
            asked = str(args.get('url') or '')
            try:
                url, data, mime = fetch_public(asked)
            except PageRefused as exc:
                return unread(asked, exc.status, exc.url)
            from bs4 import BeautifulSoup
            page = BeautifulSoup(data, 'html.parser')
            for element in page(['script', 'style', 'nav', 'footer', 'noscript']):
                element.decompose()
            content = page.get_text('\n', strip=True)
            title = page.title.get_text() if page.title else ''
            refused = unread(asked, 200, url, title, content)
            if refused:
                return refused
            return {'success': True, 'url': url, 'title': title,
                    # 원문은 회원 실행의 결과 저장/참조에 보존하고 표시만 줄인다.
                    'text': content,
                    'items': [{'type': 'paragraph', 'text': content}],
                    'total_chars': len(content),
                    '_display': {'max_chars': limit, 'limit_rows': False, 'mirror_fields': ['text']}}
        raise ValueError('외부사용자용 웹 기능이 아닙니다')
    except Exception as exc:
        # 원문·세션·시스템 경로가 섞일 수 있는 예외를 반환하거나 기록하지 않는다.
        return {'success': False, 'error_type': type(exc).__name__,
                'error': str(exc) if isinstance(exc, ValueError) else '공개 웹 조사에 실패했습니다'}
