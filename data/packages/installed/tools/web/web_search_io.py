"""검색 수신의 시간·크기 제한과 배치의 부분 실패 보존."""
import json
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait

SOCKET_TIMEOUT = 5
REQUEST_SECONDS = 20
BATCH_SECONDS = 45
MAX_BYTES = 5 * 1024 * 1024


def query_notes(args):
    """의심스러운 site 표기만 안내한다. 원 검색어·범위·성공 상태는 바꾸지 않는다."""
    queries = args.get("queries") or [args.get("query", "")]
    if isinstance(queries, str):
        queries = re.split(r"[,\n]", queries)
    if not isinstance(queries, (list, tuple)):
        return []
    notes = []
    for query in queries:
        if not isinstance(query, str):
            continue
        match = re.match(r"^\s*(site\d*\.[a-z0-9.-]+)(?=\s|$)", query, re.I)
        if match:
            note = {"code": "POSSIBLE_SITE_OPERATOR_TYPO", "query": query,
                    "token": match[1],
                    "hint": "이 표기는 site: 도메인 제한 연산자가 아닙니다. 도메인 제한을 의도했다면 실제 주소를 확인해 site:example.org 검색어로 고치세요. 일반 검색어라면 결과를 그대로 사용하세요. 자동 수정하지 않았습니다."}
            if match[1].lower().startswith('site.'):
                note['suggested_query'] = (query[:match.start(1)] + 'site:' +
                                           match[1][5:] + query[match.end(1):])
                note['suggestion_condition'] = 'site. 뒤의 문자열이 의도한 실제 도메인일 때만 사용'
            notes.append(note)
    return notes


def selection(limit, retained, *, cut=None):
    """상한을 채운 검색은 원천의 일부를 고른 것이라고 말한다(12-23). 기본 개수도 같다.

    검색은 순위를 매겨 앞에서부터 주므로 상한에 찬 결과는 실패도 전부도 아니다. scope 가 `source` 면
    실행기가 결과를 거절하므로 `selection` 으로 적고, 명사의 `none`·`difference` 가 이것을 읽어 "없음"을 거절한다.
    cut 은 원천이 더 있는지 생산자가 아는 경우의 답이다."""
    if not retained or not (retained >= limit if cut is None else cut):
        return {}
    return {"truncations": [{"scope": "selection", "source": "search", "unit": "results",
                             "reason": "limit", "limit": limit, "retained": retained}]}


def batch_selection(sections):
    """검색어별 표식을 한 줄로 모은다. 어느 검색어가 찼는지는 sections 의 건수로 보인다."""
    cuts = [cut for section in sections for cut in section.get("truncations") or []]
    if not cuts:
        return {}
    return {"truncations": [{**cuts[0], "limit": max(cut["limit"] for cut in cuts),
                             "retained": sum(cut["retained"] for cut in cuts), "queries": len(cuts)}]}


def download(url):
    """연결/읽기 5초, 수신 경과 20초. 실패를 빈 데이터로 바꾸지 않는다."""
    started = time.monotonic()
    request = urllib.request.Request(url, headers={
        'User-Agent': 'IndieBiz/1.0', 'Accept-Encoding': 'identity'})
    with urllib.request.urlopen(request, timeout=SOCKET_TIMEOUT) as response:
        chunks, size = [], 0
        # read1은 한 번의 버퍼/소켓 읽기만 수행해, 느린 스트림도 경과 시간을 확인한다.
        while True:
            if time.monotonic() - started >= REQUEST_SECONDS:
                raise TimeoutError('검색 응답 수신 시간 초과')
            chunk = response.read1(64 * 1024)
            if time.monotonic() - started >= REQUEST_SECONDS:
                raise TimeoutError('검색 응답 수신 시간 초과')
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_BYTES:
                raise ValueError('검색 응답이 5 MiB 제한을 초과했습니다')
            chunks.append(chunk)
        return b''.join(chunks), dict(response.headers), response.geturl()


def read_feed(url, parser):
    raw, headers, final_url = download(url)
    headers = {k.lower(): v for k, v in headers.items()}
    headers['content-location'] = final_url
    return parser.parse(raw, response_headers=headers)


def read_json(url):
    raw, _, _ = download(url)
    return json.loads(raw)


def fetch_sections(jobs, timeout=None):
    """입력 순서를 보존하고 미완료·예외를 섹션별 error로 반환한다."""
    if not jobs:
        return []
    if timeout is None:
        timeout = BATCH_SECONDS
    executor = ThreadPoolExecutor(max_workers=min(8, len(jobs)))
    futures = []
    try:
        futures = [executor.submit(fetch) for _, fetch in jobs]
        done, _ = wait(futures, timeout=timeout)
        results = []
        for future in futures:
            if future not in done:
                future.cancel()
                results.append({'items': [], 'error': '검색 배치 시간 초과'})
                continue
            try:
                results.append(future.result())
            except Exception as exc:
                results.append({'items': [], 'error': f'검색 실패: {exc}'})
        return results
    finally:
        # 아직 실행 전인 요청을 회수한다. 실행 중 수신도 download의 제한으로 종료된다.
        executor.shutdown(wait=False, cancel_futures=True)
