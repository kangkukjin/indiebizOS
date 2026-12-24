#!/usr/bin/env python3
"""야후옥션읽기 — 야후옥션에서 지금 살 수 있는 목록과 글 하나의 본문을 행으로 읽는다.

why: 매물찾기 턴이 진행 중 목록과 글 본문을 읽을 낱말이 없어 임시 스크립트(ylive.py·ydetail.py)를 날마다
     복사해 셸로 돌렸다(2026-12-22·23·24 사흘). 팔린 값은 `야후옥션낙찰`이 읽는다. 이것은 살 쪽을 읽는다.

입력: stdin 으로 JSON 객체 하나.  출력: stdout 으로 JSON 객체 하나. 동작은 op 로 고른다.
  op:"진행"  지금 올라와 있는 글의 목록. 검색어(하나) 또는 검색어들(10개까지, 일본어). 쪽수(한 쪽 50행, 기본 1, 상한 4).
             포함·제외(제목 정규식, 선택)를 주면 고른 행만 낸다.
             → items[listing_id·url·title·price·price_kind·buy_now·bids·end·start·cond·ship·free_shipping·
                     fixed·store·seller_id·seller_good·seller_city·watch·init_price·query·status·currency]
               와 검색별[검색어·전체_건수·받은_행·고른_행]
  op:"글"    번호(글 번호 목록, 20건까지 — `p1257142410`·`야후옥션:p125…`·글 주소 모두 받는다)의 본문과 조건.
             본문_글자(기본 6000)까지 본문을 싣는다.
             → items[listing_id·url·title·status·price·taxin_price·init_price·buy_now·bids·bidders·watch·
                     start·end·early_closing·auto_extension·condition·returnable·return_note·worldwide·
                     shipping_payer·seller·seller_id·seller_store·seller_good·seller_ratings·seller_location·
                     seller_list_url·category·quantity·description·description_chars·images·currency]

읽을 때 알아 둘 것:
  · 목록의 price 는 지금의 입찰가·정가이지 팔린 값이 아니다. 스토어 글은 목록의 price 가 세금을 넣은 값이고,
    글(op:"글")의 price 는 세금을 뺀 값이다. 실제로 낼 값은 taxin_price 다.
  · ship 은 목록에 적힌 배송비(엔)다. 비어 있으면 글이나 판매자 목록 쪽에서 본다(seller_list_url).
  · 번호가 z 로 시작하면 플리마켓(고정가) 글이다. 그 글은 제목·값·상태·본문·사진만 읽힌다.
  · early_closing 이 참이면 판매자가 마감 전에 끝낼 수 있고, auto_extension 이 참이면 마감 직전 입찰에 마감이 늘어난다.
  · 요청 사이에 1.2초를 쉰다. 결과의 requests 가 이번에 보낸 요청 수다. 목록은 사이트가 자동 접근을 막지 않은
    주소(`/search/search?p=…`, 쪽은 `b=`)만 쓴다. 한 쪽 행 수를 바꾸는 `n=` 은 robots.txt 가 막아 쓰지 않는다.
    쓰는 조건은 업무 기억 매물찾기의 장터/야후옥션 낱장에 있다.
"""
import html as htmllib
import json
import re
import sys
import time
import urllib.parse
import urllib.request

SEARCH = 'https://auctions.yahoo.co.jp/search/search'
UA = {'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120 Safari/537.36',
      'Accept-Language': 'ja'}
PAGE_ROWS = 50
PAUSE = 1.2
STATUS = {'open': '판매중', 'closed': '종료', 'cancelled': '취소'}
requests_made = 0


def fail(msg, **more):
    print(json.dumps({'success': False, 'error': msg, **more}, ensure_ascii=False))
    sys.exit(1)


def fetch(url):
    global requests_made
    if requests_made:
        time.sleep(PAUSE)
    requests_made += 1
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        return r.read().decode('utf-8', 'replace')


def next_data(page):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    if not m:
        raise ValueError('페이지에서 __NEXT_DATA__ 를 찾지 못했다. 화면 구조가 바뀌었거나 차단 화면이다')
    return json.loads(m.group(1))


def identity(number, flea=False):
    """글의 신원 `장터:번호`와 주소 — `야후옥션낙찰`과 같은 표기다."""
    if flea or str(number).startswith('z'):
        return {'listing_id': f'야후플리마켓:{number}', 'url': f'https://paypayfleamarket.yahoo.co.jp/item/{number}'}
    return {'listing_id': f'야후옥션:{number}', 'url': f'https://auctions.yahoo.co.jp/jp/auction/{number}'}


def listing(a):
    queries = a.get('검색어들') or ([a['검색어']] if a.get('검색어') else [])
    if isinstance(queries, str):
        queries = [queries]
    if not queries:
        fail('검색어 또는 검색어들이 있어야 한다')
    if len(queries) > 10:
        fail('검색어들은 10개까지다. 나눠서 부른다', 받은_수=len(queries))
    pages = max(1, min(int(a.get('쪽수') or 1), 4))
    inc = re.compile(a['포함']) if a.get('포함') else None
    exc = re.compile(a['제외']) if a.get('제외') else None
    items, per_query, errors, seen = [], [], [], set()
    for q in queries:
        total, got, picked = None, 0, 0
        for page in range(pages):
            params = {'p': q, **({'b': page * PAGE_ROWS + 1} if page else {})}
            url = f'{SEARCH}?{urllib.parse.urlencode(params)}'
            try:
                found = next_data(fetch(url))['props']['pageProps']['initialState']['search']['items']['listing']
            except Exception as e:  # noqa: BLE001 — 막힘·시간 초과·구조 변화를 검색어별로 알린다
                errors.append({'검색어': q, '쪽': page + 1, 'error': str(e), '주소': url})
                break
            total = found.get('totalResultsAvailable')
            rows = found.get('items') or []
            got += len(rows)
            for i in rows:
                number, title = i.get('auctionId'), i.get('title') or ''
                if not number or (q, number) in seen:
                    continue
                seen.add((q, number))
                if (inc and not inc.search(title)) or (exc and exc.search(title)):
                    continue
                seller = i.get('seller') or {}
                picked += 1
                items.append({**identity(number, i.get('isFleamarketItem')), 'title': title, 'price': i.get('price'),
                              'price_kind': '정가' if i.get('isFixedPrice') or i.get('isFleamarketItem') else '현재가',
                              'buy_now': i.get('buyNowPrice'), 'bids': i.get('bidCount'), 'end': i.get('endTime'),
                              'start': i.get('startTime'), 'cond': i.get('itemCondition'),
                              'ship': i.get('currentPriceShippingFee'), 'free_shipping': i.get('isFreeShipping'),
                              'fixed': bool(i.get('isFixedPrice') or i.get('isFleamarketItem')),
                              'store': seller.get('isStore'), 'seller_id': seller.get('userId'),
                              'seller_good': seller.get('goodRating'), 'seller_city': seller.get('city'),
                              'watch': i.get('watchCount'), 'init_price': i.get('initPriceNoTax'),
                              'query': q, 'status': '판매중', 'currency': 'JPY'})
            if len(rows) < PAGE_ROWS or (total is not None and got >= total):
                break
        per_query.append({'검색어': q, '전체_건수': total, '받은_행': got, '고른_행': picked})
    out = {'items': items, '검색별': per_query,
           '주의': '값은 지금의 입찰가·정가이지 팔린 값이 아니다. 스토어 글의 price 는 세금을 넣은 값이다. 팔린 값은 야후옥션낙찰로 읽는다.'}
    if errors:
        out.update(errors=errors, error_count=len(errors), partial=True)
    return out


def text_of(markup):
    return re.sub(r'\s+', ' ', htmllib.unescape(re.sub(r'<[^>]+>', ' ', markup or ''))).strip()


def auction(number, limit):
    d = next_data(fetch(identity(number)['url']))['props']['pageProps']['initialState']['item']['detail']['item']
    seller, rating = d.get('seller') or {}, (d.get('seller') or {}).get('rating') or {}
    body = text_of(d.get('descriptionHtml') or ' '.join(x for x in d.get('description') or [] if isinstance(x, str)))
    back = d.get('itemReturnable') or {}
    return {**identity(number), 'title': d.get('title'), 'status': STATUS.get(d.get('status'), d.get('status')),
            'price': d.get('price'), 'taxin_price': d.get('taxinPrice'), 'init_price': d.get('initPrice'),
            'buy_now': d.get('bidOrBuy') or d.get('taxinBidOrBuy'), 'bids': d.get('bids'), 'bidders': d.get('biddersNum'),
            'watch': d.get('watchListNum'), 'start': d.get('startTime'), 'end': d.get('endTime'),
            'early_closing': d.get('isEarlyClosing'), 'auto_extension': d.get('isAutomaticExtension'),
            'condition': d.get('conditionName'), 'returnable': back.get('allowed'), 'return_note': back.get('comment'),
            'worldwide': d.get('isWorldwideDelivery'), 'shipping_payer': d.get('chargeForShipping'),
            'seller': seller.get('displayName'), 'seller_id': seller.get('aucUserId'), 'seller_store': seller.get('isStore'),
            'seller_good': rating.get('goodRating'), 'seller_ratings': rating.get('summary'),
            'seller_location': (seller.get('location') or {}).get('prefecture'), 'seller_list_url': seller.get('listUrl'),
            'category': ' > '.join(c.get('name') or '' for c in (d.get('category') or {}).get('path') or []),
            'quantity': d.get('quantity'), 'description': body[:limit], 'description_chars': len(body),
            'images': [x.get('image') for x in d.get('img') or [] if isinstance(x, dict) and x.get('image')],
            'currency': 'JPY'}


def flea(number, limit):
    """플리마켓 글 — 페이지의 schema.org 상품 블록과 설명 메타에서 읽는다."""
    page = fetch(identity(number)['url'])
    product = None
    for m in re.finditer(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S):
        try:
            block = json.loads(m.group(1))
        except ValueError:
            continue
        if isinstance(block, dict) and block.get('@type') == 'Product':
            product = block
    if not product:
        raise ValueError('플리마켓 글에서 상품 블록을 찾지 못했다. 화면 구조가 바뀌었거나 지워진 글이다')
    offer = product.get('offers') or {}
    offer = offer[0] if isinstance(offer, list) and offer else offer
    meta = re.search(r'<meta name="description" content="([^"]*)"', page)
    body = text_of(meta.group(1) if meta else product.get('description') or '')
    images = product.get('image') or []
    stock = str(offer.get('availability') or '')
    return {**identity(number), 'title': product.get('name'),
            'status': '판매중' if stock.endswith('InStock') else '판매완료' if stock else None,
            'price': offer.get('price'), 'taxin_price': offer.get('price'),
            'condition': str(offer.get('itemCondition') or '').rsplit('/', 1)[-1] or None,
            'description': body[:limit], 'description_chars': len(body),
            'images': images if isinstance(images, list) else [images], 'currency': 'JPY'}


def posts(a):
    numbers = a.get('번호') or []
    if isinstance(numbers, (str, int)):
        numbers = [numbers]
    numbers = [re.sub(r'^.*[/:]', '', str(n).split('?')[0].rstrip('/')) for n in numbers]
    numbers = list(dict.fromkeys(n for n in numbers if n))
    if not numbers:
        fail('번호(글 번호 목록)가 있어야 한다')
    if len(numbers) > 20:
        fail('번호는 20건까지다. 나눠서 부른다', 받은_수=len(numbers))
    limit = max(200, int(a.get('본문_글자') or 6000))
    items, errors = [], []
    for n in numbers:
        try:
            items.append(flea(n, limit) if n.startswith('z') else auction(n, limit))
        except Exception as e:  # noqa: BLE001 — 지워진 글·막힘을 글별로 알린다
            errors.append({'번호': n, 'error': str(e), **identity(n)})
    out = {'items': items, 'rows_requested': len(numbers)}
    if errors:
        out.update(errors=errors, error_count=len(errors), partial=True)
    return out


def main():
    a = json.loads(sys.stdin.read() or '{}')
    op = a.get('op')
    if op not in ('진행', '글'):
        fail('op 는 "진행"(지금 살 수 있는 목록) 또는 "글"(글 번호의 본문과 조건)이다', 받은_op=op)
    out = listing(a) if op == '진행' else posts(a)
    if not out['items'] and out.get('errors'):
        fail('하나도 읽지 못했다', errors=out['errors'], requests=requests_made)
    print(json.dumps({'success': True, **out, 'requests': requests_made}, ensure_ascii=False))


if __name__ == '__main__':
    main()
