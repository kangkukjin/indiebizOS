"""Provider failures preserve actionable evidence without rewriting the query."""
from types import SimpleNamespace

import boot_paths  # noqa: F401
import pytest
from test_ibl_rank41_50_repairs import load


@pytest.mark.parametrize('data,body,expected', [
    ({'error': 'invalid_search', 'message': 'Search cannot contain wildcard'}, '', 'Search cannot contain wildcard'),
    ({'error': 'bad filter'}, '', 'bad filter'),
    (None, 'Bad request body', 'Bad request body'),
    ({}, '', '원천 사유 미제공'),
])
def test_openalex_bad_request_preserves_reason_without_retry(monkeypatch, data, body, expected):
    mod = load('study')
    calls = []
    def response_json():
        if data is None:
            raise ValueError('not JSON')
        return data
    response = SimpleNamespace(status_code=400, text=body, json=response_json,
                               raise_for_status=lambda: pytest.fail('lost server error detail'))
    monkeypatch.setattr(mod, '_polite_get', lambda *a, **kw: calls.append(kw) or response)
    result = mod._search_openalex({'query': 'Who is AI replacing?'})
    assert result['success'] is False and result['items'] == []
    assert result['status_code'] == 400 and expected in result['error']
    assert len(calls) == 1 and calls[0]['params']['search'] == 'Who is AI replacing?'


@pytest.mark.parametrize("key", ["", "test-only-openalex-key"])
def test_openalex_uses_optional_bearer_header(monkeypatch, key):
    mod = load("study")
    monkeypatch.setenv("OPENALEX_API_KEY", key)
    sent = []
    def get(url, **kwargs):
        sent.append((url, kwargs))
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None,
                               json=lambda: {"results": [], "meta": {"count": 0}})
    monkeypatch.setattr(mod.requests, "get", get)
    assert mod._search_openalex({"query": "biology"})["items"] == []
    url, request = sent.pop()
    assert url == "https://api.openalex.org/works"
    assert "api_key" not in request["params"]
    assert request["headers"].get("Authorization") == (f"Bearer {key}" if key else None)
    mod._polite_get("https://example.test/other")
    assert "Authorization" not in sent[0][1]["headers"]


def test_openalex_error_detail_is_bounded(monkeypatch):
    mod = load('study')
    monkeypatch.setattr(mod, '_polite_get', lambda *a, **kw: SimpleNamespace(
        status_code=400, json=lambda: {'message': 'bad ' * 10000}, text=''))
    result = mod._search_openalex({'query': 'test'})
    assert len(result['error']) < 700


def test_arxiv_parallel_requests_and_retry_share_one_gate(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import time
    handlers = [load("study"), load("study")]
    # 같은 프로세스에서 별도로 로드한 handler들도 같은 gate를 가져야 한다.
    shared = [h.load_singleton(h.__file__, "study_arxiv_gate") for h in handlers]
    assert shared[0] is shared[1]
    gate = shared[0]
    assert gate.INTERVAL == 3
    monkeypatch.setattr(gate, "INTERVAL", 0.05)
    monkeypatch.setattr(gate, "_next_start", 0)
    starts = []

    def get(*args, **kwargs):
        starts.append(time.monotonic())
        return SimpleNamespace(status_code=429 if len(starts) == 1 else 200,
                               headers={"Retry-After": "0"})

    monkeypatch.setattr(handlers[0].requests, "get", get)
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda h: h._arxiv_get("https://example.test"), handlers))
    assert all(r.status_code == 200 for r in responses)
    assert len(starts) == 3 and all(b-a >= 0.049 for a, b in zip(starts, starts[1:]))


def test_arxiv_rejects_overflow_and_expired_queue_without_sending():
    import threading
    import time
    from requests.exceptions import Timeout
    gate = load("study", "study_arxiv_gate")
    def unsent(*args, **kwargs):
        pytest.fail("대기 한도를 넘긴 요청 전송")
    gate._slots = threading.BoundedSemaphore(1)
    with gate._slots, pytest.raises(Timeout, match="로컬"):
        gate.request(unsent, "url", time.monotonic() + 45, timeout=20)
    gate._next_start = time.monotonic() + 3
    with pytest.raises(Timeout, match="로컬"):
        gate.request(unsent, "url", time.monotonic() + 0.1, timeout=20)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))


def _openalex_reply(monkeypatch, mod, works, total):
    calls = []
    def get(url, **kw):
        calls.append(kw['params'])
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None,
                               json=lambda: {'results': works, 'meta': {'count': total}})
    monkeypatch.setattr(mod, '_polite_get', get)
    return calls


def test_openalex_rows_carry_identities_of_every_author(monkeypatch):
    mod = load('study')
    names = [{'author': {'id': f'https://openalex.org/A{n}', 'display_name': '김민수', 'orcid': None}} for n in range(12)]
    _openalex_reply(monkeypatch, mod, [{'id': 'https://openalex.org/W1', 'title': 't', 'authorships': names,
                                        'doi': 'https://doi.org/10.1000/ABC', 'publication_date': '2026-12-01'}], 1)
    row = mod._search_openalex({'query': 'x'})['items'][0]
    # 이름이 같은 열두 사람이 번호로 갈린다. 표시용 authors 처럼 앞의 셋만 남기지 않는다.
    assert [a['id'] for a in row['author_refs']] == [f'A{n}' for n in range(12)]
    assert (row['paper_id'], row['published']) == ('10.1000/abc', '2026-12-01')


def test_one_paper_has_one_id_across_sources():
    mod = load('study')
    assert (mod._paper_key('https://doi.org/10.48550/arXiv.1706.03762') == mod._paper_key(arxiv_id='1706.03762v5')
            == '10.48550/arxiv.1706.03762')
    assert mod._paper_key() is None


def test_lookup_by_identity_admits_when_it_did_not_get_everything(monkeypatch):
    mod = load('study')
    by = lambda *ids: [{'author': {'id': f'https://openalex.org/{i}', 'display_name': i}} for i in ids]
    calls = _openalex_reply(monkeypatch, mod, [{'id': 'https://openalex.org/W1', 'title': 't', 'authorships': by('A1', 'A2')}], 412)
    out = mod._search_openalex({'author_id': ['A1', 'https://openalex.org/A2']})
    assert len(calls) == 1                  # 결과에 나온 저자는 있는지 되묻지 않는다
    assert calls[0]['filter'] == 'author.id:A1|A2' and 'search' not in calls[0]
    assert out['total'] == 412 and out['truncations'][0]['scope'] == 'source'
    mod._search_openalex({'paper_id': ['10.1/x', '1706.03762v2']})
    assert calls[1]['filter'] == 'doi:10.1/x|10.48550/arxiv.1706.03762'


@pytest.mark.parametrize('params', [{'author_id': '김철수'}, {'paper_id': '제목'}, {'paper_id': 'W1|W2'}, {}])
def test_lookup_refuses_what_is_not_an_identity(monkeypatch, params):
    mod = load('study')
    monkeypatch.setattr(mod, '_polite_get', lambda *a, **k: pytest.fail('원천을 부르지 않아야 한다'))
    assert mod._search_openalex(params)['success'] is False


def test_identity_lookup_reads_every_page_and_every_kind_of_id(monkeypatch):
    mod = load('study')
    calls = []
    def get(url, **kw):
        q = kw['params']; calls.append((q['filter'], q.get('page', 1)))
        start = (q.get('page', 1) - 1) * 200
        rows = [{'id': f'https://openalex.org/W{n}', 'title': 't', 'authorships': [{'author': {'id': 'https://openalex.org/A1'}}]} for n in range(start, min(start + 200, 412))]
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: {'results': rows, 'meta': {'count': 412}})
    monkeypatch.setattr(mod, '_polite_get', get)
    out = mod._search_openalex({'author_id': 'A1', 'limit': 1000})
    assert out['count'] == 412 and 'truncations' not in out and sorted(p for _, p in calls) == [1, 2, 3]
    assert mod._openalex_id_filter({'paper_id': ['W12', '10.1/x'], 'author_id': 'A1'}) == [
        'openalex:W12,author.id:A1', 'doi:10.1/x,author.id:A1']
    assert len(mod._openalex_id_filter({'paper_id': [f'W{n}' for n in range(120)]})) == 3
