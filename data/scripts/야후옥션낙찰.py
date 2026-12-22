#!/usr/bin/env python3
"""야후옥션낙찰 — 야후옥션 종료(낙찰) 목록을 행으로 읽는다. 2026-11-29 해당 업무 집사가 짠 것을 얼렸다.

입력: stdin 으로 JSON 객체 하나.  출력: stdout 으로 JSON 객체 하나.
  검색어        일본어 검색어 (저장된_페이지 를 주면 없어도 된다)
  개수          한 번에 받을 행 수, 기본 100
  저장된_페이지  이미 받아 둔 HTML 파일 경로. 주면 사이트를 열지 않는다
  페이지_저장    받은 HTML 을 남길 경로(선택). 같은 조회를 되풀이하지 않게 남긴다
  포함 · 제외    제목에 거는 정규식(선택). 주면 고른 행의 건수·중앙값·사분위를 함께 낸다
  값_상한       이 값을 넘는 행은 고른 것에서 뺀다(선택)

행마다 글 번호 listing_id(`야후옥션:g123…`, 플리마켓은 `야후플리마켓:z123…`)와 주소 url 이 온다.
sold_id 는 종료 목록의 글에만 있다. 진행 중 목록을 저장한 페이지를 주면 status 가 판매중이고 sold_id 는 비어 있다.

경로 인자는 절대 경로 또는 저장소 기준 상대 경로다. 이 조회 경로는 사이트의 robots.txt 가
자동 접근을 막아 둔 곳이고, 운영자가 2026-11-29에 해당 업무 조사에 써도 된다고 정했다. 필요한 만큼만 연다.
"""
import json
import os
import re
import statistics as st
import sys
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
URL = 'https://auctions.yahoo.co.jp/closedsearch/closedsearch'
UA = {'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120 Safari/537.36',
      'Accept-Language': 'ja'}


def fail(msg, **more):
    print(json.dumps({'success': False, 'error': msg, **more}, ensure_ascii=False))
    sys.exit(1)


def identity(i):
    """글의 신원 `장터:번호`와 주소 — 원문의 auctionId 만 쓴다. 번호가 없으면 비운다."""
    number = i.get('auctionId')
    if not number:
        return {'listing_id': None, 'url': None}
    if i.get('isFleamarketItem') or str(number).startswith('z'):
        return {'listing_id': f'야후플리마켓:{number}', 'url': f'https://paypayfleamarket.yahoo.co.jp/item/{number}'}
    return {'listing_id': f'야후옥션:{number}', 'url': f'https://auctions.yahoo.co.jp/jp/auction/{number}'}


def resolve(p):
    p = str(p)
    # `~workspace/…` 는 몸의 기준 경로(저장소 루트)다 — 파일 낱말과 같은 표기를 그대로 받는다.
    if p == '~workspace' or p.startswith(('~workspace/', '~workspace\\')):
        p = p[len('~workspace'):].lstrip('/\\')
    p = os.path.expanduser(p)
    return p if os.path.isabs(p) else os.path.join(ROOT, p)


def dist(values):
    if not values:
        return {'건수': 0}
    out = {'건수': len(values), '중앙값': st.median(values), '최저': min(values), '최고': max(values)}
    if len(values) > 3:
        q = st.quantiles(values, n=4)
        out['사분위'] = [q[0], q[2]]
    return out


def main():
    a = json.loads(sys.stdin.read() or '{}')
    if a.get('저장된_페이지'):
        html = open(resolve(a['저장된_페이지']), encoding='utf-8').read()
        source = a['저장된_페이지']
    elif a.get('검색어'):
        q = urllib.parse.urlencode({'p': a['검색어'], 'n': int(a.get('개수', 100))})
        source = f'{URL}?{q}'
        try:
            with urllib.request.urlopen(urllib.request.Request(source, headers=UA), timeout=30) as r:
                html = r.read().decode('utf-8', 'replace')
        except Exception as e:  # noqa: BLE001 — 막힘·시간 초과를 그대로 알린다
            fail(f'페이지를 받지 못했다: {e}', 주소=source)
        if a.get('페이지_저장'):
            os.makedirs(os.path.dirname(resolve(a['페이지_저장'])), exist_ok=True)
            open(resolve(a['페이지_저장']), 'w', encoding='utf-8').write(html)
    else:
        fail('검색어 또는 저장된_페이지 가 있어야 한다')

    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        fail('페이지에서 __NEXT_DATA__ 를 찾지 못했다. 화면 구조가 바뀌었거나 차단 화면이다', 주소=source, 앞부분=html[:200])
    try:
        page = json.loads(m.group(1))
        listing = page['props']['pageProps']['initialState']['search']['items']['listing']
    except (KeyError, ValueError) as e:
        fail(f'행이 있던 자리가 달라졌다: {e}. 장터/야후옥션.md 의 읽는 법을 고친다', 주소=source)
    rows = [{'title': i.get('title'), 'price': i.get('price'), 'end': (i.get('endTime') or '')[:10], 'bids': i.get('bidCount'),
             'cond': i.get('itemCondition'), 'ship': i.get('currentPriceShippingFee'),
             **identity(i), 'currency': 'JPY'} for i in listing.get('items', [])]
    # 저장된 페이지는 진행 중 목록일 수도 있다. 그 값은 지금의 입찰가·정가이지 팔린 값이 아니다.
    closed = str(page.get('page') or '').startswith('/closedsearch')
    for row in rows:
        row.update(price_kind='낙찰가' if closed else '현재가', status='판매완료' if closed else '판매중',
                   sold_id=row['listing_id'] if closed else None)
    head = re.search(r'約([\d,]+)件の落札価格は平均([\d,]+)', html)
    ends = sorted(r['end'] for r in rows if r['end'])
    out = {'success': True, '주소': source, 'items': rows, '행_수': len(rows),
           '머리말': {'전체_건수': int(head.group(1).replace(',', '')), '전체_평균_엔': int(head.group(2).replace(',', ''))} if head else None,
           '행의_기간': {'처음': ends[0], '끝': ends[-1]} if ends else None,
           '종료_목록': closed,
           '주의': ('' if closed else '종료(낙찰) 목록이 아니라 진행 중 목록이다. 값은 팔린 값이 아니다. ') + '머리말의 평균은 정크·묶음·개조품이 섞인 값이다. 제목으로 가른 뒤 중앙값을 쓴다. 행은 최근 것부터 개수만큼만 온다.'}
    if a.get('포함') or a.get('제외') or a.get('값_상한'):
        inc = re.compile(a['포함']) if a.get('포함') else None
        exc = re.compile(a['제외']) if a.get('제외') else None
        cap = a.get('값_상한')
        sel = [r for r in rows if r['price'] is not None and (not inc or inc.search(r['title'] or ''))
               and not (exc and exc.search(r['title'] or '')) and (not cap or r['price'] < cap)]
        out['고른_것'] = {**dist([r['price'] for r in sel]), '값들': sorted(r['price'] for r in sel)}
    print(json.dumps(out, ensure_ascii=False))


if __name__ == '__main__':
    main()
