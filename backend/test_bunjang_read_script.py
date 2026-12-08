"""번개장터읽기 — 목록·글·회전의 계수 관습과 등록 계약 (2026-12-08). 사이트에 나가지 않는다."""
import boot_paths  # noqa: F401
import datetime as dt
import importlib.util
from pathlib import Path

import pytest
import yaml

from ibl_callable_contract import checked_values
from ibl_v2_types import guard

ROOT = Path(__file__).resolve().parents[1]
NAME = '번개장터읽기'


def row(pid, status, price, days_ago, name='물건', ad=False):
    when = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days_ago)
    return {'pid': pid, 'name': name, 'price': str(price), 'status': status, 'ad': ad, 'type': 'PRODUCT',
            'updatedAt': when.strftime('%Y-%m-%dT%H:%M:%SZ'), 'shop': {'uid': 7}}


def grid(rows, cursor=None, total=None):
    return {'data': {'responses': {'mainGrid': {'searchResponse': {
        'data': rows, 'cursor': cursor, 'totalCount': len(rows) if total is None else total}}}}}


@pytest.fixture
def script(monkeypatch):
    spec = importlib.util.spec_from_file_location('bunjang_read_test', ROOT / 'data/scripts' / f'{NAME}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    calls = []

    def serve(pages):
        def fetch(url, params=None):
            calls.append((url, dict(params or {})))
            module.sent += 1
            return pages(url, dict(params or {}))
        monkeypatch.setattr(module, 'fetch', fetch)
    module.serve, module.calls = serve, calls
    return module


def contract():
    entry = yaml.safe_load((ROOT / 'data/scripts/registry.yaml').read_text(encoding='utf-8'))[NAME]
    return entry['callable_contract']


def test_listing_keeps_observation_terms_and_marks_chosen_pages(script):
    script.serve(lambda url, p: grid([row(1, 'SELLING', 1000, 0), row(2, 'SOLD_OUT', 2000, 1), row(3, 'SELLING', 3000, 2, ad=True)],
                                     cursor='next', total=900))
    args = {'op': '목록', '분류': '930200'}
    _, values = checked_values(contract(), args)
    out = {'success': True, **script.listing(values), 'requests': script.sent}
    assert [i['pid'] for i in out['items']] == [1, 3] and out['items'][1]['ad'] is True
    assert out['관측']['분류'] == '930200' and out['관측']['scanned'] == 3 and out['total_count'] == 900
    assert out['truncations'][0]['scope'] == 'selection' and not out['reached_end']
    assert script.calls[0][1]['policyKey'] == 'pw.product.category' and 'status' not in script.calls[0][1]
    assert guard(out, contract()['result'], NAME) == out


def test_sold_listing_filters_mixed_rows(script):
    script.serve(lambda url, p: grid([row(1, 'SELLING', 1000, 0), row(2, 'SOLD_OUT', 2000, 1)]))
    out = script.listing({'op': '목록', '검색어': '레고', '상태': '판매완료'})
    assert [i['pid'] for i in out['items']] == [2] and out['reached_end']
    assert script.calls[0][1]['status'] == 'SOLD_OUT' and 'truncated' not in out


def test_turnover_counts_to_now_and_drops_wanted_posts(script):
    sold = [row(1, 'SOLD_OUT', 10000, 2), row(2, 'SOLD_OUT', 30000, 29), row(3, 'SOLD_OUT', 99, 5, name='레고 삽니다'),
            row(4, 'SELLING', 5000, 0)]
    script.serve(lambda url, p: grid(sold) if p.get('status') else grid([], total=12))
    out = script.turnover({'op': '회전', '검색어들': ['레고']})
    item = out['items'][0]
    assert (item['sold'], item['selling_total'], item['span_days'], item['per30']) == (2, 12, 30, 2.0)
    assert item['median'] == 20000 and item['reached_end'] and [r['pid'] for r in item['rows']] == [1, 2]


def test_article_expands_images_and_keeps_failures_apart(script):
    def pages(url, p):
        if url.endswith('/9'):
            raise script.Failure('번개장터 HTTP 400')
        return {'data': {'product': {'pid': 5, 'name': '게임기', 'price': '70000', 'saleStatus': 'SOLD_OUT',
                                     'description': '본문', 'imageUrl': 'https://m/5_{cnt}_w{res}.jpg', 'imageCount': 2,
                                     'categories': [{'name': '디지털'}, {'name': '게임'}],
                                     'describedAt': '2026-12-01T00:00:00Z', 'updatedAt': '2026-12-03T00:00:00Z'},
                         'shop': {'uid': 3}}}
    script.serve(pages)
    out = script.article({'op': '글', '번호': [5, 9]})
    assert out['items'][0]['images'] == ['https://m/5_1_w800.jpg', 'https://m/5_2_w800.jpg']
    assert out['items'][0]['status'] == '판매완료' and out['items'][0]['category'] == '디지털 > 게임'
    assert out['partial'] and out['errors'] == [{'pid': '9', 'error': '번개장터 HTTP 400'}]


@pytest.mark.parametrize('args', [{'op': '목록'}, {'op': '목록', '검색어': 'a', '분류': '1'},
                                  {'op': '목록', '검색어': 'a', '쪽수': 11}, {'op': '글', '번호': []}])
def test_bad_requests_fail_before_any_request(script, args):
    script.serve(lambda url, p: pytest.fail('요청이 나갔다'))
    with pytest.raises(script.Failure):
        script.OPS[args['op']](args)


if __name__ == '__main__':
    import sys
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
