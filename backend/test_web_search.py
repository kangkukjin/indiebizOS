"""Search batches retain source estimates without confusing them with row counts."""
import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import boot_paths  # noqa: F401


@pytest.fixture
def web():
    path = Path(__file__).resolve().parents[1] / 'data/packages/installed/tools/web/handler.py'
    spec = importlib.util.spec_from_file_location('web_search_audit', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_partial_batch_still_filters_dates_and_recounts(web, monkeypatch):
    monkeypatch.setattr(web, '_execute', lambda args, ctx: {
        'success': False, 'items': [{'query': 'ok', 'date': '2020-01-01T00:00:00Z'}],
        'sections': [{'query': 'ok', 'count': 1}, {'query': 'bad', 'count': 0}],
        'errors': [{'query': 'bad', 'error': 'offline'}]})
    out = web.execute({'source': 'gnews', 'queries': ['ok', 'bad'], 'days': 7},
                      SimpleNamespace(tool_name='search'))
    assert out['success'] is False and out['items'] == []
    assert out['errors'] == [{'query': 'bad', 'error': 'offline'}]
    assert out['sections'][0]['count'] == 0


@pytest.mark.parametrize('batch', [False, True])
def test_news_filters_full_feed_before_limit(web, monkeypatch, batch):
    class Feed(dict):
        @property
        def entries(self):
            return self['entries']

    now = datetime.now(timezone.utc)
    def entry(title, age):
        return {'title': title, 'link': f'https://example.test/{title}',
                'published': (now - timedelta(days=age)).strftime('%a, %d %b %Y %H:%M:%S +0000')}
    monkeypatch.setattr(web, '_read_feed', lambda url: Feed(
        version='rss20', entries=[entry('old', 60), entry('new', 1)]))
    args = {'source': 'gnews', 'limit': 1, 'days': 7,
            **({'queries': ['fixture']} if batch else {'query': 'fixture'})}
    out = json.loads(web.execute(args, SimpleNamespace(tool_name='search', project_path='.')))
    assert out['success'] and [row['title'] for row in out['items']] == ['new']
    assert out['count'] == 1


def test_guardian_auth_error_does_not_return_secret(web, monkeypatch):
    import requests
    key = 'fixture-secret-do-not-return'
    monkeypatch.setenv('GUARDIAN_API_KEY', key)
    response = requests.Response()
    response.status_code = 401
    response.url = f'https://content.guardianapis.com/search?api-key={key}'
    monkeypatch.setattr(requests, 'get', lambda *a, **kw: response)
    out = web._search_guardian({'query': 'climate'})
    assert out['success'] is False and out['status_code'] == 401
    assert out['reason'] == 'authentication_failed'
    assert key not in json.dumps(out) and 'api-key=' not in json.dumps(out)


@pytest.mark.parametrize('batch', [False, True])
def test_guardian_failure_survives_news_merge(web, monkeypatch, batch):
    monkeypatch.setattr(web, 'search_gnews', lambda **kw: {
        'success': True, 'results': [{'title': 'kept', 'url': 'https://example.test'}]})
    monkeypatch.setattr(web, '_search_guardian', lambda args: {
        'success': False, 'items': [], 'error': 'HTTP 401'})
    monkeypatch.setattr(web, '_curate_sections_batch', lambda secs, keep: [
        {'picks': sec['items'], 'rest': []} for sec in secs])
    monkeypatch.setattr(web, '_load_perspective_core', lambda: '')
    args = {'source': 'gnews', 'curate': 1,
            **({'queries': ['climate']} if batch else {'query': 'climate'})}
    out = json.loads(web.execute(args, SimpleNamespace(tool_name='search', project_path='.')))
    assert out['success'] is False and out['errors']
    assert [row['title'] for row in out['items']] == ['kept']


def test_batch_preserves_zero_estimate_missing_estimate_and_failure(monkeypatch):
    path = Path(__file__).resolve().parents[1] / 'data/packages/installed/tools/web/handler.py'
    spec = importlib.util.spec_from_file_location('web_search_contract', path)
    handler = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(handler)
    responses = {'many': {'success': True, 'items': [{'title': 'a'}], 'total_estimate': 59515},
                 'zero': {'success': True, 'items': [], 'total_estimate': 0},
                 'unknown': {'success': True, 'items': []},
                 'failed': {'success': False, 'error': 'offline', 'items': []}}
    monkeypatch.setattr(handler, 'execute', lambda args, ctx: json.dumps(responses[args['query']]))
    monkeypatch.setattr(handler, '_fetch_sections', lambda jobs: [job() for _, job in jobs])
    out = handler._batch_search({'queries': list(responses)}, 'naver_search', 'naver', '.')
    assert [s['count'] for s in out['sections']] == [1, 0, 0, 0]
    assert out['sections'][0]['total_estimate'] == 59515
    assert out['sections'][1]['total_estimate'] == 0
    assert all('total_estimate' not in s for s in out['sections'][2:])
    assert out['count'] == 1 and out['errors']


if __name__ == "__main__":
    import sys
    import pytest
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))


def test_batch_partial_crosses_ibl_and_failed_query_can_be_retried(web, monkeypatch, tmp_path):
    import ibl_engine
    from ibl_v2_adapters import load_registry
    from ibl_v2_compile import compile_program
    from ibl_v2_runtime import Runtime
    from ibl_v2_ir import unpack
    calls = []
    def query(args, context):
        q = args['query']
        calls.append(q)
        if q == 'bad' and calls.count(q) == 1:
            return json.dumps({'success': False, 'error': 'fixture timeout', 'items': []})
        return json.dumps({'success': True, 'items': [{'title': q}]})
    monkeypatch.setattr(web, 'execute', query)
    monkeypatch.setattr(web, '_fetch_sections', lambda jobs: [fn() for _, fn in jobs])
    raw = web._batch_search({'queries': ['ok', 'bad']}, 'ddgs_search', 'ddg', None)
    monkeypatch.setattr(ibl_engine, 'execute_ibl', lambda *a, **kw: raw)
    registry = load_registry(str(tmp_path))
    source = '[sense:search]{source:"ddg",queries:["ok","bad"]}'
    rt = Runtime(compile_program(source, registry))
    out = rt.run()
    assert not out['success'] and out['diagnostic']['has_partial'], out
    partial = out['diagnostic']['partial']
    assert partial['items'] == [{'title': 'ok', 'query': 'ok'}]
    assert partial['errors'] == [{'query': 'bad', 'error': 'fixture timeout'}]
    assert unpack(rt.recordings[0]['partial']) == partial  # durable receipt payload
    caught = Runtime(compile_program('[try]{' + source + '}[catch]{return $error.partial}', registry)).run()
    assert caught['value'] == partial
    retry = web._batch_search({'queries': [e['query'] for e in partial['errors']]}, 'ddgs_search', 'ddg', None)
    assert [r['title'] for r in partial['items'] + retry['items']] == ['ok', 'bad']
    assert calls == ['ok', 'bad', 'bad']




def test_ddg_search_reads_the_html_page_on_a_body_without_ddgs(monkeypatch):
    """폰(Chaquopy)엔 ddgs(네이티브 primp 의존)가 없다 — 그 몸에선 DuckDuckGo HTML 페이지를 직접 읽는다(2026-12-09)."""
    import requests
    path = Path(__file__).resolve().parents[1] / 'data/packages/installed/tools/web/tool_ddgs_search.py'
    spec = importlib.util.spec_from_file_location('ddg_without_lib', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'DDGS', None)
    page = ('<div class="result results_links result--ad"><a class="result__a" href="https://ad.test">광고</a></div>'
            '<div class="result results_links"><a class="result__a" '
            'href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fa.test%2Fx&rut=1">가 제목</a>'
            '<a class="result__snippet">가 요약</a></div>'
            '<div class="result results_links"><a class="result__a" href="https://b.test">나 제목</a></div>')
    sent = []
    monkeypatch.setattr(requests, 'post', lambda url, **kw: sent.append((url, kw['data'])) or
                        SimpleNamespace(status_code=200, text=page))
    out = json.loads(module.search_web('오송 KTX', 5, 'kr-kr'))
    assert sent == [('https://html.duckduckgo.com/html/', {'q': '오송 KTX', 'kl': 'kr-kr'})]
    assert out['success'] is True and out['provider'] == 'duckduckgo_html' and out['backend'] == 'html'
    assert out['items'] == [{'title': '가 제목', 'meta': '', 'summary': '가 요약', 'url': 'https://a.test/x'},
                            {'title': '나 제목', 'meta': '', 'summary': '', 'url': 'https://b.test'}]
    monkeypatch.setattr(requests, 'post', lambda url, **kw: SimpleNamespace(status_code=200, text='<html></html>'))
    blocked = json.loads(module.search_web('x', 5, 'kr-kr'))
    assert blocked['success'] is False and blocked['code'] == 'SOURCE_BLOCKED'


def test_ddg_drops_unopenable_tracking_links_and_refills_without_region(monkeypatch):
    """브레이브는 kr-kr 에서 링크를 '/go/v1/…' 추적 상대 주소로 준다(2026-12-10) — 버리고 지역 없이 다시 채운다."""
    path = Path(__file__).resolve().parents[1] / 'data/packages/installed/tools/web/tool_ddgs_search.py'
    spec = importlib.util.spec_from_file_location('ddg_tracking', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    calls = []

    class Fake:
        def text(self, query, region, **kw):
            calls.append(region)
            if region == 'kr-kr':
                return [{'title': '깨짐', 'href': '/go/v1/AT8A', 'body': ''},
                        {'title': '가', 'href': 'https://a.test', 'body': '가 요약'}]
            return [{'title': '가', 'href': 'https://a.test', 'body': ''},
                    {'title': '나', 'href': 'https://b.test', 'body': '나 요약'}]
    monkeypatch.setattr(module, 'DDGS', Fake)
    out = json.loads(module.search_web('세종 BRT', 3, 'kr-kr'))
    assert calls == ['kr-kr', 'wt-wt'] and out['dropped_unopenable'] == 1 and out['backend'] == 'auto+wt-wt'
    assert [i['url'] for i in out['items']] == ['https://a.test', 'https://b.test']


def test_blocked_ddg_search_is_answered_by_naver_and_says_so(web, monkeypatch):
    """DuckDuckGo 가 폰을 봇 확인(202)으로 돌려보내면 포기하지 않고 네이버로 찾되, 바뀐 원천을 결과에 적는다."""
    calls = []

    def inner(tool_input, ctx):
        calls.append((ctx.tool_name, tool_input))
        if ctx.tool_name == 'ddgs_search':
            return json.dumps({'success': False, 'code': 'SOURCE_BLOCKED', 'error': '검색 실패: HTTP 202'})
        return json.dumps({'success': True, 'items': [{'title': '네이버 결과'}]})
    monkeypatch.setattr(web, 'execute', inner)
    out = json.loads(web._execute({'query': '오송 KTX', 'limit': 3}, SimpleNamespace(tool_name='search', project_path='.')))
    assert [c[0] for c in calls] == ['ddgs_search', 'naver_search']
    assert calls[1][1] == {'query': '오송 KTX', 'limit': 3}
    assert out['items'] == [{'title': '네이버 결과'}]
    assert out['source_fallback']['used'] == 'naver' and '네이버' in out['message']
