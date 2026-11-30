#!/usr/bin/env python3
"""공매노트낙찰 — 공매노트(auction.minmins.kr)가 온비드 공개 자료로 모아 둔 동산 낙찰기록을 행으로 읽는다.

입력: stdin 으로 JSON 객체 하나.  출력: stdout 으로 JSON 객체 하나.
  분류      동산 분류. computers(컴퓨터·주변기기) · farm-machinery(농기계) · furniture(가구) · kitchen(주방·급식)
            · machinery(기계) · recycling(재활용). 기본 computers
  검색어    물건명에 든 낱말(선택). 예: 파산재단
  시작일 · 종료일   개찰일 범위 YYYY-MM-DD(선택)
  쪽수      읽을 목록 쪽 수. 기본 1(한 쪽 12건), 상한 10
  물건번호  물건관리번호 목록(선택). 주면 목록 대신 그 물건들의 상세를 읽는다 — 회차별 최저입찰가,
            개찰 결과·낙찰가·낙찰가율·유효입찰자 수. 한 번에 10건까지

낙찰가는 사이트 표기(만 원 단위)를 원으로 바꾼 값이다. 원문 물건명에 구성·대수가 없는 건이 많고,
대수는 온비드 원 공고의 첨부에 있다. 요청 사이에 1초를 쉰다. 사이트의 robots.txt 는 전부 허용이다(2026-11-30 확인).
"""
import html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://auction.minmins.kr"
CATEGORIES = ("computers", "farm-machinery", "furniture", "kitchen", "machinery", "recycling")
PAGES_MAX = 10          # 목록 쪽 수 상한
DETAILS_MAX = 10        # 한 번에 읽는 상세 건수 상한
GAP_S = 1.0
UA = "Mozilla/5.0 (indiebizOS resale survey)"


def fail(message, **more):
    print(json.dumps({"success": False, "error": message, "items": [], **more}, ensure_ascii=False))
    sys.exit(0)


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def text_of(fragment):
    fragment = re.sub(r"<(script|style|svg).*?</\1>", "", fragment, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def won(label):
    """'1억 2,300만 원' · '48.9만 원' · '9,000원' → 원. 읽지 못하면 None."""
    if not label:
        return None
    s = label.replace(",", "").replace(" ", "")
    total, hit = 0.0, False
    for unit, scale in (("억", 100_000_000), ("만", 10_000)):
        m = re.search(r"([\d.]+)" + unit, s)
        if m:
            total += float(m.group(1)) * scale
            s = s.replace(m.group(0), "", 1)
            hit = True
    m = re.search(r"([\d.]+)원", s)
    if m:
        total += float(m.group(1))
        hit = True
    return int(round(total)) if hit else None


def first(pattern, fragment):
    m = re.search(pattern, fragment, flags=re.S)
    return text_of(m.group(1)) if m else None


def parse_list(page):
    total = first(r"낙찰기록\s*<strong>([\d,]+)</strong>", page)
    rows = []
    for card in page.split('<article class="item-card">')[1:]:
        item_id = re.search(r'href="/item/([^"/]+)/"', card)
        if not item_id:
            continue
        price_label = first(r'<div class="item-price">.*?<strong>(.*?)</strong>', card)
        rate = first(r'<span class="discount">(.*?)</span>', card)
        rate_num = re.search(r"([\d.]+)%", rate or "")
        rows.append({
            "id": item_id.group(1),
            "title": first(r"<h3>\s*<a[^>]*>(.*?)</a>", card),
            "type": first(r'<span class="item-type">(.*?)</span>', card),
            "result": first(r'<span class="badge[^"]*">(.*?)</span>', card),
            "location": first(r'<p class="item-location">(.*?)</p>', card),
            "price": won(price_label),
            "price_text": price_label,
            "price_rate_pct": float(rate_num.group(1)) if rate_num else None,   # 낙찰가율(감정가 대비). 없는 건이 많다
            "opened": (re.search(r"개찰\s*([\d.]+)", text_of(card)) or [None, None])[1],
            "url": f"{BASE}/item/{item_id.group(1)}/",
        })
    return (int(total.replace(",", "")) if total else None), rows


def tables(page):
    out = []
    for block in re.findall(r"<table.*?</table>", page, flags=re.S):
        head = [text_of(c) for c in re.findall(r"<th[^>]*>(.*?)</th>", block, flags=re.S)]
        body = []
        for tr in re.findall(r"<tr>(.*?)</tr>", block, flags=re.S):
            cells = [text_of(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S)]
            if cells:
                body.append(cells)
        out.append((head, body))
    return out


def parse_detail(item_id, page):
    pairs = {text_of(k): text_of(v) for k, v in re.findall(r"<dt>(.*?)</dt>\s*<dd>(.*?)</dd>", page, flags=re.S)}
    agency = re.search(r"공고기관은\s*(.*?)입니다", text_of(page))
    row = {
        "id": item_id,
        "title": first(r"<h1[^>]*>(.*?)</h1>", page),
        "name": pairs.get("원문 물건명"),
        "asset_type": pairs.get("재산유형"),
        "use": pairs.get("용도"),
        "location": pairs.get("소재지"),
        "agency": agency.group(1).strip() if agency else None,
        "rounds": [],      # 회차별 최저입찰가
        "results": [],     # 개찰 결과
        "url": f"{BASE}/item/{item_id}/",
    }
    for head, body in tables(page):
        if head[:2] == ["회차", "마감일"]:
            row["rounds"] = [{"round": c[0], "closes": c[1], "min_bid": won(c[2]), "min_bid_text": c[2], "state": c[3]}
                             for c in body if len(c) >= 4]
        elif head[:2] == ["개찰일", "결과"]:
            for c in body:
                if len(c) < 5:
                    continue
                bidders = re.search(r"(\d+)", c[4])
                rate = re.search(r"([\d.]+)%", c[3])
                row["results"].append({"opened": c[0], "result": c[1], "price": won(c[2]),
                                       "price_text": None if c[2] in ("—", "-") else c[2],
                                       "price_rate_pct": float(rate.group(1)) if rate else None,
                                       "bidders": int(bidders.group(1)) if bidders else None})
    return row


def main():
    try:
        args = json.load(sys.stdin)
    except ValueError:
        fail("입력은 JSON 객체 하나여야 합니다")
    if not isinstance(args, dict):
        fail("입력은 JSON 객체 하나여야 합니다")

    ids = args.get("물건번호") or []
    if isinstance(ids, str):
        ids = [ids]
    if ids:
        clipped = len(ids) > DETAILS_MAX
        rows = []
        for n, item_id in enumerate(ids[:DETAILS_MAX]):
            if not re.fullmatch(r"[\w-]+", str(item_id)):
                fail(f"물건번호 꼴이 아닙니다: {item_id}")
            if n:
                time.sleep(GAP_S)
            try:
                rows.append(parse_detail(str(item_id), fetch(f"{BASE}/item/{item_id}/")))
            except urllib.error.HTTPError as e:
                rows.append({"id": str(item_id), "error": f"HTTP {e.code}", "url": f"{BASE}/item/{item_id}/"})
        out = {"success": True, "source": "공매노트", "mode": "detail", "items": rows}
        if clipped:
            out.update(clamped=True, requested=len(ids), limit=DETAILS_MAX)
        print(json.dumps(out, ensure_ascii=False))
        return

    category = str(args.get("분류") or "computers")
    if category not in CATEGORIES:
        fail(f"분류는 {' · '.join(CATEGORIES)} 가운데 하나입니다", given=category)
    pages = args.get("쪽수", 1)
    if isinstance(pages, bool) or not isinstance(pages, int) or pages < 1:
        fail("쪽수는 양의 정수여야 합니다")
    asked, pages = pages, min(pages, PAGES_MAX)
    query = {k: v for k, v in (("q", args.get("검색어")), ("from", args.get("시작일")), ("to", args.get("종료일"))) if v}

    rows, total, read = [], None, 0
    for page_no in range(1, pages + 1):
        if page_no > 1:
            time.sleep(GAP_S)
        params = dict(query, **({"page": page_no} if page_no > 1 else {}))
        url = f"{BASE}/results/movable/{category}/" + ("?" + urllib.parse.urlencode(params) if params else "")
        try:
            page_total, page_rows = parse_list(fetch(url))
        except urllib.error.HTTPError as e:
            fail(f"목록을 읽지 못했습니다: HTTP {e.code}", url=url, items_so_far=len(rows))
        total = page_total if total is None else total
        read += 1
        if not page_rows:
            break
        rows.extend(page_rows)
        if total is not None and len(rows) >= total:
            break

    out = {"success": True, "source": "공매노트", "mode": "list", "category": category,
           "total": total,                       # 조건에 맞는 낙찰기록 수(사이트가 말한 수)
           "pages_read": read, "items": rows}
    if query:
        out["query"] = query
    if asked > PAGES_MAX:
        out.update(clamped=True, requested=asked, limit=PAGES_MAX)
    if total is None and not rows:
        out["note"] = "낙찰기록 수도 행도 읽지 못했다. 사이트의 화면 꼴이 바뀌었을 수 있다 — 0건으로 읽지 않는다."
    elif total is not None and len(rows) < total:
        out["note"] = f"조건에 맞는 {total}건 가운데 앞의 {len(rows)}건만 읽었다. 더 보려면 쪽수를 늘리거나 검색어·날짜로 좁힌다."
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
