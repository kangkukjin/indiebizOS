#!/usr/bin/env python3
"""번개장터읽기 — 번개장터의 분류·목록·글·회전을 행으로 읽는다.

why: 매물찾기 가이드는 분류별 최신 목록을 훑고, 글 하나의 본문·사진을 열고, 판매완료를 깊게 훑어
     회전을 보라고 하는데 그 셋을 읽는 낱말이 없어 실행마다 임시 코드를 새로 짰다
     (2026-12-03·12-06 다섯 벌). `[sense:used]`는 검색어 한 번·판매완료 200매물까지다.

입력: stdin 으로 JSON 객체 하나.  출력: stdout 으로 JSON 객체 하나. 동작은 op 로 고른다.
  op:"분류"   분류 나무를 읽는다. 상위(분류 id, 생략=맨 위)의 바로 아래 분류, 또는 이름(부분일치)으로 찾기.
              → items[id·title·count(매물 수)·parent·path]
  op:"목록"   최신순 목록. 검색어 또는 분류(id) 중 하나, 상태("판매중" 기본 | "판매완료"), 쪽수(한 쪽 60건 안팎 — 원천이 정한다, 기본 1, 상한 10).
              → items[pid·title·price·status·updated_at·ad·url·shop_uid·favorites·talks] 와
                관측{observed_at·정렬·검색어·분류·상태·쪽수·scanned}, total_count
  op:"글"     번호(상품번호 목록, 20건까지)의 본문·사진·상태.
              → items[pid·title·price·status·condition·description·images·image_count·category·
                posted_at·updated_at·location·views·favorites·talks·free_shipping·url]
  op:"회전"   검색어들(10개까지)마다 판매완료를 쪽수(기본 3, 상한 10)만큼 훑어 건수·기간·30일 환산·표시가 분포,
              그리고 판매중 글 수를 낸다. 제외(제목에 들면 빼는 낱말 목록, 기본 삽니다·구합니다·매입)는 바꿀 수 있다.
              → items[query·sold·selling_total·span_days·per30·median·p25·p75·oldest·newest·scanned·reached_end]

읽을 때 알아 둘 것:
  · 판매완료 값은 판매자가 마지막에 적은 표시가다. 흥정 뒤 실제 결제액이 아니다.
  · updated_at 은 글이 마지막으로 바뀐 때다. 판매완료 글에서는 팔린 때의 근사이고, 판매중 글에서는
    끌어올린 때일 수 있다. 처음 올린 때는 op:"글"의 posted_at 이다.
  · 분류 목록에는 광고 글(ad:true)이 섞여 온다. 최신 글이 아니므로 표본에서 가려 읽는다.
  · 회전의 per30 은 훑은 판매완료 글 가운데 가장 오래된 때부터 **지금까지**를 30일로 환산한 값이다
    (span_days 가 그 기간). 끝까지 읽지 못했으면(reached_end:false) 그 기간은 훑은 쪽수가 닿은 데까지다.
    판매완료로 바꾸지 않은 거래는 보이지 않으므로 하한이다.
  · api.bunjang.co.kr 는 robots.txt 로 자동 접근을 막는다. 쓰는 것은 운영자 결정이다(업무 기억
    매물찾기의 장터/번개장터 '막힌 곳과 허락'). 결과의 requests 가 이번에 보낸 요청 수다.
    요청 사이에 0.4초를 쉰다.
"""
import datetime as dt
import json
import statistics
import sys
import time

import requests

SEARCH = "https://api.bunjang.co.kr/api/search/v8/web/search"
DETAIL = "https://api.bunjang.co.kr/api/pms/v3/products-detail/{pid}"
CATEGORIES = "https://api.bunjang.co.kr/api/1/categories/list.json"
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept-Language": "ko-KR,ko;q=0.9"}
PAGE = 100
PAGES_MAX = 10
DETAILS_MAX = 20
QUERIES_MAX = 10
GAP_S = 0.4
STATUS = {"SELLING": "판매중", "RESERVED": "예약중", "SOLD_OUT": "판매완료"}
EXCLUDE = ["삽니다", "구합니다", "매입"]
sent = 0


class Failure(Exception):
    pass


def fetch(url, params=None):
    global sent
    if sent:
        time.sleep(GAP_S)
    sent += 1
    try:
        response = requests.get(url, params=params, headers=HEADERS, timeout=20)
    except requests.RequestException as exc:
        raise Failure(f"번개장터 요청 실패: {exc}") from exc
    if response.status_code != 200:
        raise Failure(f"번개장터 HTTP {response.status_code}")
    try:
        return response.json()
    except ValueError as exc:
        raise Failure("번개장터 응답이 JSON 이 아닙니다(원천 구조 변경)") from exc


def whole(value, name, default, upper):
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise Failure(f"{name}은 1 이상의 정수여야 합니다.")
    if value > upper:
        raise Failure(f"{name}의 상한은 {upper}입니다.")
    return value


def texts(value, name, upper):
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        value = [value]
    if not isinstance(value, list) or not value or any(isinstance(v, bool) or not isinstance(v, (str, int))
                                                        or not str(v).strip() for v in value):
        raise Failure(f"{name}에는 비어 있지 않은 값의 목록이 필요합니다.")
    if len(value) > upper:
        raise Failure(f"{name}은 한 번에 {upper}개까지입니다.")
    return [str(v).strip() for v in value]


def price_of(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def row_of(item):
    pid = item.get("pid")
    return {"pid": pid, "title": item.get("name") or "", "price": price_of(item.get("price")),
            "status": STATUS.get(item.get("status"), item.get("status")),
            "updated_at": item.get("updatedAt"), "ad": bool(item.get("ad")),
            "url": f"https://m.bunjang.co.kr/products/{pid}" if pid else "",
            "shop_uid": (item.get("shop") or {}).get("uid"),
            "favorites": item.get("favoriteCount"), "talks": item.get("buntalkCount")}


def pages(query, category, sold, count):
    """최신순으로 count 쪽까지. → (원천 행, 총수, 끝까지 읽었는가)"""
    params = {"sort": "latest", "size": PAGE}
    if category:
        params.update(categoryId=category, policyKey="pw.product.category")
    else:
        params.update(q=query, policyKey="pw.product.keyword")
    if sold:
        params["status"] = "SOLD_OUT"       # 판매중에 판매완료를 더해 준다. 거르는 일은 부르는 쪽이 한다.
    rows, total, cursor = [], None, None
    for _ in range(count):
        if cursor:
            params["cursor"] = cursor
        try:
            grid = fetch(SEARCH, params)["data"]["responses"]["mainGrid"]["searchResponse"]
            batch = grid["data"]
        except (KeyError, TypeError) as exc:
            raise Failure("번개장터 목록 구조를 확인할 수 없습니다(원천 구조 변경)") from exc
        if not isinstance(batch, list):
            raise Failure("번개장터 목록 구조를 확인할 수 없습니다(원천 구조 변경)")
        rows += [r for r in batch if isinstance(r, dict) and r.get("type", "PRODUCT") == "PRODUCT"]
        total = grid.get("totalCount", total)
        cursor = grid.get("cursor")
        if not cursor or not batch:
            return rows, total, True
    return rows, total, False


def categories(args):
    try:
        tree = fetch(CATEGORIES)["categories"]
    except (KeyError, TypeError) as exc:
        raise Failure("번개장터 분류 구조를 확인할 수 없습니다(원천 구조 변경)") from exc
    flat = []

    def walk(nodes, parent, path):
        for node in nodes or []:
            here = path + [node.get("title") or ""]
            flat.append({"id": str(node.get("id")), "title": node.get("title") or "", "count": node.get("count"),
                         "parent": parent, "path": " > ".join(here)})
            walk(node.get("categories"), str(node.get("id")), here)
    walk(tree, None, [])
    name = args.get("이름")
    parent = str(args["상위"]) if args.get("상위") not in (None, "") else None
    if name:
        items = [c for c in flat if str(name) in c["title"]]
    else:
        items = [c for c in flat if c["parent"] == parent]
        if parent and not items and not any(c["id"] == parent for c in flat):
            raise Failure(f"분류 id 를 찾지 못했습니다: {parent}")
    return {"items": items, "total": len(items), "all_categories": len(flat)}


def listing(args):
    query, category = args.get("검색어"), args.get("분류")
    if bool(query) == bool(category):
        raise Failure("검색어와 분류 중 하나만 주세요.")
    state = args.get("상태") or "판매중"
    if state not in ("판매중", "판매완료"):
        raise Failure("상태는 판매중 또는 판매완료입니다.")
    count = whole(args.get("쪽수"), "쪽수", 1, PAGES_MAX)
    rows, total, ended = pages(query, str(category) if category else None, state == "판매완료", count)
    kept = [row_of(r) for r in rows if (r.get("status") == "SOLD_OUT") == (state == "판매완료")]
    out = {"items": kept, "total": len(kept), "total_count": total, "reached_end": ended,
           "관측": {"observed_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                  "정렬": "latest", "검색어": query, "분류": str(category) if category else None,
                  "상태": state, "쪽수": count, "scanned": len(rows)}}
    if not ended:
        # 부른 쪽이 고른 쪽수까지만 읽었다. 원천이 잘린 것과 구별한다.
        out.update(truncated=True, truncations=[{"scope": "selection", "source": "번개장터읽기.쪽수",
                                                  "unit": "pages", "retained": count}])
    return out


def article(args):
    numbers = texts(args.get("번호"), "번호", DETAILS_MAX)
    items, errors = [], []
    for pid in numbers:
        try:
            data = fetch(DETAIL.format(pid=pid), {"viewerUid": -1})["data"]
            p = data["product"]
        except Failure as exc:
            errors.append({"pid": pid, "error": str(exc)})
            continue
        except (KeyError, TypeError):
            errors.append({"pid": pid, "error": "글 구조를 확인할 수 없습니다(삭제됐거나 원천 구조 변경)"})
            continue
        pattern, n = p.get("imageUrl") or "", p.get("imageCount") or 0
        metrics = p.get("metrics") or {}
        items.append({
            "pid": p.get("pid"), "title": p.get("name") or "", "price": price_of(p.get("price")),
            "status": STATUS.get(p.get("saleStatus"), p.get("saleStatus")), "condition": p.get("condition"),
            "description": p.get("description") or "",
            "images": [pattern.replace("{cnt}", str(i)).replace("{res}", "800") for i in range(1, n + 1)] if pattern else [],
            "image_count": n,
            "category": " > ".join(c.get("name") or "" for c in p.get("categories") or []),
            "category_id": (p.get("category") or {}).get("id"),
            "posted_at": p.get("describedAt"), "updated_at": p.get("updatedAt"),
            "location": p.get("geoLabel"), "views": metrics.get("viewCount"),
            "favorites": metrics.get("favoriteCount"), "talks": metrics.get("buntalkCount"),
            "free_shipping": (p.get("trade") or {}).get("freeShipping"),
            "shop_uid": (data.get("shop") or {}).get("uid"),
            "url": f"https://m.bunjang.co.kr/products/{p.get('pid')}"})
    out = {"items": items, "total": len(items), "rows_requested": len(numbers)}
    if errors:
        out.update(errors=errors, error_count=len(errors), partial=True)
    return out


def moment(value):
    try:
        return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def turnover(args):
    queries = texts(args.get("검색어들"), "검색어들", QUERIES_MAX)
    count = whole(args.get("쪽수"), "쪽수", 3, PAGES_MAX)
    exclude = EXCLUDE if args.get("제외") is None else [str(w) for w in args["제외"]]
    items = []
    now = dt.datetime.now(dt.timezone.utc)
    for query in queries:
        rows, _, ended = pages(query, None, True, count)
        selling_total = fetch(SEARCH, {"q": query, "policyKey": "pw.product.keyword", "sort": "latest", "size": 1})
        try:
            selling_total = selling_total["data"]["responses"]["mainGrid"]["searchResponse"].get("totalCount")
        except (KeyError, TypeError, AttributeError):
            selling_total = None
        sold = [r for r in rows if r.get("status") == "SOLD_OUT"
                and not any(word in (r.get("name") or "") for word in exclude)]
        times = sorted(t for t in (moment(r.get("updatedAt")) for r in sold) if t)
        prices = sorted(p for p in (price_of(r.get("price")) for r in sold) if p and p > 0)
        span = (now - times[0]).days + 1 if times else None
        items.append({
            "query": query, "sold": len(sold), "selling_total": selling_total,
            "span_days": span, "per30": round(len(sold) * 30 / span, 1) if span else None,
            "median": statistics.median(prices) if prices else None,
            "p25": prices[len(prices) // 4] if prices else None,
            "p75": prices[(len(prices) * 3) // 4] if prices else None,
            "oldest": times[0].isoformat() if times else None, "newest": times[-1].isoformat() if times else None,
            "scanned": len(rows), "reached_end": ended,
            "rows": [{"pid": r.get("pid"), "title": r.get("name") or "", "price": price_of(r.get("price")),
                      "updated_at": r.get("updatedAt")} for r in sold]})
    out = {"items": items, "total": len(items), "제외": exclude, "쪽수": count,
           "observed_at": dt.datetime.now().astimezone().isoformat(timespec="seconds")}
    if any(not row["reached_end"] for row in items):
        out.update(truncated=True, truncations=[{"scope": "selection", "source": "번개장터읽기.쪽수",
                                                  "unit": "pages", "retained": count}])
    return out


OPS = {"분류": categories, "목록": listing, "글": article, "회전": turnover}


def main():
    try:
        args = json.load(sys.stdin)
        if not isinstance(args, dict) or args.get("op") not in OPS:
            raise Failure("op 는 분류 · 목록 · 글 · 회전 중 하나입니다.")
        out = {"success": True, "source": "bunjang", "op": args["op"], **OPS[args["op"]](args)}
    except Failure as exc:
        out = {"success": False, "error": str(exc), "items": []}
    except ValueError:
        out = {"success": False, "error": "입력은 JSON 객체 하나여야 합니다.", "items": []}
    out["requests"] = sent
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
