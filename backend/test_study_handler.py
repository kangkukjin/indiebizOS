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
