"""
tool_used.py — 중고 C2C 매물 검색 어댑터 ([sense:used] 결정화)

빈도 높은 중고물건 검색을 어휘로 승격. 명명 헌법대로 소스마다 액션이 아니라
[sense:used]{source} 한 액션 + source 파라미터(직방 sense:realty{source} 선례).

통화 = items[{title, meta, summary, url, image}] (단일 통화 {items:[...]}. realty/stay와 동일).

소스별 접근(2026-07-12 실측 확정):
- bunjang : /api/search/v8/web/search → mainGrid 매물과 커서(2026-11-10 확인).
            외부·유료 광고 및 추천 목록 제외. 위치 미제공은 미확인으로 보존.
            판매 상태(2026-11-29 실측): 인자 없이 물으면 판매중만 온다. status=SOLD_OUT 은 판매중에
            판매완료를 '더해' 준다(판매완료만이 아니다) — sold 조회는 그 응답에서 판매완료 행만 남긴다.
- joongna : web.joongna.com/search RSC 스트림(self.__next_f)에 seq/title/price/url. best-effort.
- danggeun: 2단 — ①지역 해소 /kr/api/v1/regions/keyword ②검색 /kr/search/buy-sell/?in=x-{id}&q=
            를 쿠키 세션으로 따라가(301 이 search_region 쿠키로 동네를 넘긴다) SSR HTML 의
            window.__remixContext → buySellArticles. (2026-11-28 재실측: 옛 `_data=` 로더 JSON 은 403.)
- naver   : 핸들러에서 api_call cafearticle(중고나라 카페) — 이 파일 밖(키 필요).
"""

import re
import json
import time

try:
    import requests
    _HTTP = "requests"
except ImportError:
    requests = None
    import httpx
    _HTTP = "httpx"

_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")


def _get(url, params=None, timeout=12):
    """소스 독립 GET — requests 우선, 없으면 httpx. (text, status) 반환."""
    headers = {"User-Agent": _UA, "Accept-Language": "ko-KR,ko;q=0.9"}
    if _HTTP == "requests":
        r = requests.get(url, params=params, headers=headers, timeout=timeout)
        # 당근 등 HTML 응답에 charset 헤더가 없으면 requests가 ISO-8859-1로
        # 잘못 디코딩(한글 모지바케) — 한국 서비스는 전부 UTF-8이라 강제 보정.
        if not r.encoding or r.encoding.lower() in ("iso-8859-1", "latin-1"):
            r.encoding = "utf-8"
        return r.text, r.status_code
    else:
        r = httpx.get(url, params=params, headers=headers, timeout=timeout,
                      follow_redirects=True)
        if not r.charset_encoding:
            r.encoding = "utf-8"
        return r.text, r.status_code


def _man(won):
    """원 단위 정수 → '230만원' 표기(만원 미만은 원)."""
    try:
        w = int(won)
    except (ValueError, TypeError):
        return str(won)
    if w >= 10000:
        man = w / 10000
        return (f"{man:.0f}만원" if man == int(man) else f"{man:.1f}만원")
    return f"{w:,}원"


def _num_or_none(v):
    """수치 칸 병기용 — 정수 원 단위, 실패 시 None (F1 규약: 표시=meta, 수치=price)."""
    try:
        return int(float(v))
    except (ValueError, TypeError):
        return None


# ============ bunjang — 내부 API (★깨끗) ============

# 번개장터 API 에는 지역 이름 인자가 없다(응답 flags 의 "내근처"는 기기 좌표 기반) — region 은 후필터뿐이다.
# 전국 최신순 한 쪽(40행)만 보고 걸렀더니 "그 지역 매물 0건"이 사실처럼 나왔다(79회차 B79-4). region 이 있으면
# 목표 수를 채울 때까지 쪽을 넘기되 상한을 두고, 상한에 닿으면 표본이었음을 truncations 로 말한다.
BUNJANG_PAGE_SIZE = 40
BUNJANG_REGION_SCAN_PAGES = 5          # 최신순 커서 최대 쪽 수; 매물 수도 별도로 200건 제한


def _bunjang_page(query, cursor, n, sold=False):
    url = "https://api.bunjang.co.kr/api/search/v8/web/search"
    params = {"q": query, "policyKey": "pw.product.keyword", "sort": "latest", "size": n}
    if sold:
        params["status"] = "SOLD_OUT"      # 판매중+판매완료가 섞여 온다 — 거르는 일은 search_bunjang 이 한다
    if cursor is not None:
        params["cursor"] = cursor
    text, code = _get(url, params=params)
    if code != 200:
        raise RuntimeError(f"번개장터 API HTTP {code}")
    try:
        grid = json.loads(text)["data"]["responses"]["mainGrid"]["searchResponse"]
        rows = grid["data"]
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError("invalid rows")
        cursor = grid.get("cursor")
        if cursor is not None and not isinstance(cursor, str):
            raise ValueError("invalid cursor")
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("번개장터 mainGrid 매물 구조를 확인할 수 없습니다(원천 구조 변경)") from exc
    return {"list": rows, "num_found": grid.get("totalCount"), "cursor": cursor or None}


def _listing_id(market, number):
    """`장터:글번호` — 원천이 준 번호만 쓴다. 없으면 None(주소나 제목으로 지어내지 않는다)."""
    return f"{market}:{number}" if number not in (None, "") else None


def _bunjang_record(it, loc):
    pid = it.get("pid")
    status = {"SELLING": "판매중", "RESERVED": "예약중", "SOLD_OUT": "판매완료"}.get(it.get("status"))
    meta_bits = [_man(it.get("price"))]
    if loc:
        meta_bits.append(loc)
    if status in {"판매완료", "예약중"}:
        meta_bits.append(status)
    return {
        "title": (it.get("name") or "").strip(),
        "meta": " · ".join(meta_bits),
        "summary": "",
        "url": f"https://m.bunjang.co.kr/products/{pid}" if pid else "",
        "image": (it.get("productImage") or "").replace("{res}", "320"),
        # 수치 칸 병기 (F1, 2026-08-16 상상훈련): 가격이 meta 텍스트("80만원")에만 있으면
        # sort/filter/비교 파이프가 원리적으로 막힌다 — 표시용 meta 와 별개로 수치를 나른다.
        "price": _num_or_none(it.get("price")),
        # R7 — meta 에 접힌 거래 지역·거래완료 여부의 구조 칸
        "location": loc or None,
        "sold": status == "판매완료" if status else None,
        "status": status,
        "listing_id": _listing_id("번개장터", pid),
        "currency": "KRW",
        # 글이 마지막으로 바뀐 시각(원천 표기 그대로). 판매완료 행에서는 팔린 때의 근사다 — 한 달에 몇 건
        # 팔렸는지를 읽으려면 이 칸이 있어야 한다(2026-11-29).
        "updated_at": it.get("updatedAt") or None,
    }


def search_bunjang(query, limit=20, region=None, sold=False):
    """최신순 매물 커서 조회. 최대 5쪽·200매물, region은 위치 후필터이며 미표기는 제외한다.

    sold=True 면 판매완료 매물만 남긴다. 원천은 판매중과 섞어 주므로 훑은 행(scanned)이 남긴 행보다 많다.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        return {"success": False, "source": "bunjang", "error": "limit은 양의 정수여야 합니다", "items": []}
    n, pages = BUNJANG_PAGE_SIZE, BUNJANG_REGION_SCAN_PAGES
    scan_limit = n * pages
    records, scanned, unlocated, num_found, exhausted, cut = [], 0, 0, None, False, False
    cursor, cursors, product_ids = None, set(), set()
    try:
        for _ in range(pages):
            data = _bunjang_page(query, cursor, n, sold=sold)
            rows = data["list"]
            if num_found is None and isinstance(data.get("num_found"), int):
                num_found = data["num_found"]
            for at, it in enumerate(rows):
                if it.get("type") == "EXT_AD":
                    continue
                if it.get("type") != "PRODUCT":
                    raise ValueError("번개장터 매물 type을 확인할 수 없습니다(원천 구조 변경)")
                if it.get("ad"):
                    continue
                pid = it.get("pid")
                if not pid or not isinstance(it.get("name"), str) or not it["name"].strip():
                    raise ValueError("번개장터 매물의 pid/name이 없습니다(원천 구조 변경)")
                if pid in product_ids:
                    continue
                if scanned >= scan_limit:
                    break
                product_ids.add(pid)
                scanned += 1
                if sold and it.get("status") != "SOLD_OUT":
                    continue
                loc = (it.get("location") or "").strip()
                if region:
                    if not loc:
                        unlocated += 1
                        continue
                    if region not in loc:
                        continue
                records.append(_bunjang_record(it, loc))
                if len(records) >= limit:
                    # 채워서 멈췄다 — 이 행이 원천의 마지막이 아니면 뒤에 더 있다.
                    cut = at + 1 < len(rows) or bool(data["cursor"])
                    break
            else:
                # A response can exceed size or mix ads. Only its cursor proves
                # exhaustion; a short page/totalCount must not skip the next page.
                if not data["cursor"]:
                    exhausted = True
            if len(records) >= limit or exhausted or scanned >= scan_limit:
                break
            cursor = data["cursor"]
            if cursor in cursors:
                raise ValueError("번개장터 페이지 커서가 반복됩니다")
            cursors.add(cursor)
    except Exception as e:
        if not records:
            return {"success": False, "source": "bunjang", "error": f"번개장터 조회 실패: {e}", "items": []}
        # 앞 쪽에서 모은 행은 보존하고 나머지 쪽의 실패를 원천 절단으로 신고한다.
        return {"source": "bunjang", "total": len(records), "items": records,
                **({"sold_only": True} if sold else {}),
                # truncation-scope: source — 뒤 쪽 조회 실패로 훑기가 끊겼다
                "scanned": scanned, "unlocated": unlocated, "truncated": True,
                "truncations": [{"scope": "source", "reason": "fetch_error", "scanned": scanned,
                                 "retained": len(records), "error": str(e)[:200]}]}

    from common.currency import bounded_selection
    # 개수를 채워 멈춘 것도 "이것이 전부"라는 근거는 아니므로 말한다. 못 채운 채 멈춘 것은 아래 scan_limit 이 신고한다.
    # truncation-scope: selection — 개수(적지 않으면 선언한 기본값)를 채워 멈춘 것은 실패가 아니라 선택이다
    res = {"source": "bunjang", "total": len(records), "items": records, **({"truncated": True} if cut else {}),
           **bounded_selection(limit, limit, len(records), cut)}
    if sold:
        res["sold_only"] = True
    elif num_found is not None:
        # sold 조회의 totalCount 는 판매중+판매완료 합이라 판매완료 모집단이 아니다 — 싣지 않는다.
        res["total_estimate"] = num_found          # 원천이 말한 검색 모집단(전국, 추정치)
    if region or sold or (len(records) < limit and not exhausted):
        if region:
            res["region"] = region
        res["scanned"] = scanned                  # 훑은 원천 행 수(전국 최신순)
        res["unlocated"] = unlocated              # 위치 미표기라 region 판정 불가로 뺀 행
        if len(records) < limit and not exhausted:
            # truncation-scope: source — 지역 인자가 없는 원천을 상한 쪽수까지만 훑은 표본
            res["truncated"] = True
            res["truncations"] = [{"scope": "source", "reason": "scan_limit",
                                   "limit": scan_limit, "scanned": scanned,
                                   "retained": len(records), "unlocated": unlocated}]
            res["note"] = f"최대 {pages}쪽·{scan_limit}매물 조회 상한에 닿아 나머지는 확인하지 못했습니다."
        if region:
            res["note"] = (res.get("note", "") + f" 전국 최신 {scanned}건 중 위치에 '{region}' 이 든 매물만 "
                           f"남겼습니다(위치 미표기 {unlocated}건은 판정 불가로 제외). "
                           "0건으로 지역 매물 부재를 단정할 수 없습니다. 동네 검색은 source=danggeun을 쓰세요.").strip()
        if sold:
            res["note"] = (res.get("note", "") + f" 판매중과 섞여 온 최신 {scanned}건에서 판매완료 매물만 남겼습니다. "
                           "가격은 판매자가 마지막에 적은 표시가라 실제 결제액과 다를 수 있고, 판매완료로 바꾸지 않은 "
                           "거래는 보이지 않습니다. updated_at 은 글이 마지막으로 바뀐 시각입니다(팔린 때의 근사).").strip()
    return res


# ============ joongna — RSC 스트림 파싱 (best-effort) ============

JOONGNA_PAGE_SIZE = 50        # 검색 첫 화면이 싣는 글 수(2026-12-22 실측). 다음 화면은 읽지 않는다


def search_joongna(query, limit=20):
    """중고나라 web 검색. Next.js RSC 스트림에서 상품 필드 추출(best-effort)."""
    url = f"https://web.joongna.com/search/{query}"
    try:
        text, code = _get(url)
        if code != 200:
            return {"success": False, "error": f"중고나라 HTTP {code}", "items": []}
    except Exception as e:
        return {"success": False, "error": f"중고나라 조회 실패: {e}", "items": []}

    # RSC 스트림은 키가 이스케이프돼 있다(\\"seq\\"). 언이스케이프 후 근접 파싱.
    text = text.replace('\\"', '"')
    # 상품 객체 조각을 seq 기준으로 근접 필드와 함께 추출(best-effort).
    records = []
    seen = set()
    # seq 와 그 주변(±600자) 창에서 title/price 를 찾는다.
    for m in re.finditer(r'"seq"\s*:\s*(\d{6,})', text):
        seq = m.group(1)
        if seq in seen:
            continue
        seen.add(seq)
        if len(records) >= limit:
            continue                # 남은 글은 세기만 한다 — 더 있다는 것을 말하려면 알아야 한다
        win = text[m.start(): m.start() + 700]
        tm = re.search(r'"title"\s*:\s*"((?:[^"\\]|\\.)*)"', win)
        pm = re.search(r'"price"\s*:\s*"?(\d+)"?', win)
        title = tm.group(1) if tm else ""
        try:
            title = json.loads('"' + title + '"')  # 이스케이프 해제
        except Exception:
            pass
        records.append({
            "title": title.strip(),
            "meta": _man(pm.group(1)) if pm else "",
            "summary": "",
            "url": f"https://web.joongna.com/product/{seq}",
            "image": "",
            "price": _num_or_none(pm.group(1)) if pm else None,
            "listing_id": _listing_id("중고나라", seq),
            "currency": "KRW",
        })
    from common.currency import bounded_selection
    cut = len(seen) > len(records) or len(seen) >= JOONGNA_PAGE_SIZE
    reason = "limit" if len(records) >= limit else "first_page_only"
    # truncation-scope: bounded — 개수를 채웠으면 선택, 첫 화면이 가득 찼는데 개수를 못 채웠으면 원천 절단
    return {"source": "joongna", "total": len(records), "items": records, **({"truncated": True} if cut else {}),
            **bounded_selection(limit, limit, len(records), cut, reason=reason),
            "note": "RSC 파싱(best-effort) — 제목/가격 일부 누락 가능"}


# ============ danggeun — 검색 페이지 SSR (2026-11-28 복구) ============
#
# 2026-11 당근 웹이 바뀌었다(실측 2026-11-28):
#  - 로더 경로가 `routes/kr.search.buy-sell._index` → `routes/_buy-sell-shell.kr.search.buy-sell._index` 로
#    이름이 바뀌었다. 옛 `_data=` 요청은 HTTP 403(x-remix-error, "Unexpected Server Error")이 되고, 새 이름으로
#    `_data=` 를 보내도 singleFetch 판이라 400 이다. 11-25~27 보고서의 "당근 403" 이 이것이다(차단이 아니다).
#  - `?in=` 동네 인자는 이제 URL 에 남지 않는다. 서버가 `search_region` 쿠키(30분)를 심고 `in` 을 뺀 주소로
#    301 한다. 쿠키 없이 따라가면 접속 IP 의 동네가 조용히 쓰인다 → 쿠키를 지니는 세션으로 리다이렉트를 따라간다.
#  - 대신 SSR HTML 의 window.__remixContext 로더 데이터에 buySellArticles 가 채워져 온다(옛 판은 비어 왔다).
#    그래서 페이지 HTML 을 받아 __remixContext 의 loaderData 에서 buySellArticles 를 가진 칸을 읽는다
#    (라우트 이름이 또 바뀌어도 칸 이름으로 찾는다). currentFilters.regionId 로 동네 일치를 검증한다.
# ★함정 1: in= 슬러그의 한글 이름은 장식이고 숫자 ID만 유효 — 반드시 regions/keyword 로 해소할 것.
# ★함정 2(2026-09-29 실측): 같은 요청이 간헐적으로 빈 목록을 준 적이 있다(원인 미상, 원천 쪽).
#   구조는 멀쩡하므로 source_changed 가 아니지만 "매물 없음"으로 단정할 수도 없다 → 0건이면 간격을 두고
#   몇 번 다시 묻고, 그래도 0건이면 empty_notes 로 미확인임을 말한다(0행=성공 계약은 지키되 해석을 싣는다).
DANGGEUN_SEARCH_URL = "https://www.daangn.com/kr/search/buy-sell/"
DANGGEUN_EMPTY_RETRIES = 3        # 0건일 때 더 묻는 횟수(원천 간헐 빈 목록 대응 — 호출 상한)
DANGGEUN_RETRY_GAP_S = 1.0
DANGGEUN_STATUS = {"Ongoing": "판매중", "Reserved": "예약중", "Closed": "거래완료", "Completed": "거래완료"}


def _resolve_danggeun_region(region):
    """지역 이름 → 당근 지역 ID. (id, 전체이름) 또는 (None, 에러문자열)."""
    url = "https://www.daangn.com/kr/api/v1/regions/keyword"
    try:
        text, code = _get(url, params={"keyword": region})
        if code != 200:
            return None, f"당근 지역 검색 HTTP {code}"
        locs = json.loads(text).get("locations", [])
    except Exception as e:
        return None, f"당근 지역 검색 실패: {e}"
    if not locs:
        return None, f"당근에서 지역 '{region}'을 찾지 못함 — 동/읍/면 이름으로 시도(예 \"죽백동\")"
    loc = locs[0]
    full = " ".join(p for p in (loc.get("name1"), loc.get("name2"), loc.get("name3")) if p)
    return loc.get("id"), full


def _danggeun_fetch(url, params, timeout=20):
    """쿠키를 지니고 리다이렉트를 따라가는 GET — (text, status). 당근은 동네를 301 의 search_region 쿠키로 넘긴다."""
    headers = {"User-Agent": _UA, "Accept-Language": "ko-KR,ko;q=0.9"}
    if _HTTP == "requests":
        with requests.Session() as s:
            r = s.get(url, params=params, headers=headers, timeout=timeout, allow_redirects=True)
            if not r.encoding or r.encoding.lower() in ("iso-8859-1", "latin-1"):
                r.encoding = "utf-8"
            return r.text, r.status_code
    with httpx.Client(follow_redirects=True, headers=headers, timeout=timeout) as c:
        r = c.get(url, params=params)
        if not r.charset_encoding:
            r.encoding = "utf-8"
        return r.text, r.status_code


def _find_articles_holder(node, depth=0):
    """loaderData 안에서 buySellArticles 목록을 가진 dict 를 찾는다(라우트 이름 무관)."""
    if depth > 4:
        return None
    if isinstance(node, dict):
        if isinstance(node.get("buySellArticles"), list):
            return node
        for v in node.values():
            got = _find_articles_holder(v, depth + 1)
            if got is not None:
                return got
    return None


def _danggeun_extract(text):
    """검색 응답 본문 → buySellArticles 를 가진 dict 또는 None. SSR HTML(__remixContext)과 로더 JSON 둘 다 읽는다."""
    try:
        data = json.loads(text)
        if isinstance(data, dict) and isinstance(data.get("buySellArticles"), list):
            return data
    except ValueError:
        pass
    m = re.search(r"window\.__remixContext\s*=\s*", text or "")
    if not m:
        return None
    try:
        ctx, _ = json.JSONDecoder().raw_decode(text, m.end())
    except ValueError:
        return None
    loader = ((ctx.get("state") or {}).get("loaderData")) if isinstance(ctx, dict) else None
    return _find_articles_holder(loader) if isinstance(loader, dict) else None


def _danggeun_loader(query, region_id):
    """검색 페이지 한 번. (data, None) 또는 (None, 실패 봉투)."""
    params = {"in": f"x-{region_id}", "q": query}  # 이름 부분은 장식 — ID만 유효
    try:
        text, code = _danggeun_fetch(DANGGEUN_SEARCH_URL, params)
    except Exception as e:
        return None, {"success": False, "source": "danggeun", "error": f"당근 검색 실패: {e}", "items": []}
    if code != 200:
        return None, {"success": False, "source": "danggeun", "error": f"당근 검색 HTTP {code}", "items": []}
    data = _danggeun_extract(text)
    if data is None:
        return None, {"success": False, "source": "danggeun", "error_type": "source_changed",
                      "error": "당근 검색 구조를 확인할 수 없습니다(검색 페이지 __remixContext 의 buySellArticles 미발견). "
                               "매물 0건으로 해석하지 마세요.",
                      "items": []}
    return data, None


def _danggeun_price(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def search_danggeun(query, limit=20, region=None, requested_limit=None):
    """당근 web 검색. region(동 이름) = 그 동네+인근 동 스코프(당근의 '내동네'). region 은 필수다."""
    if not region:
        # 지역 없는 요청은 당근이 접속 IP 로 동네를 추정해 조용히 스코프한다(실측: 분평동) — 사용자가
        # 고르지 않은 동네의 결과를 '전체'처럼 줄 수 없다.
        return {"success": False, "source": "danggeun", "error_type": "missing_param",
                "error": "당근 검색은 동네 단위입니다 — region 에 동/읍/면 이름(예 \"역삼동\")을 주세요.",
                "items": []}
    region_id, resolved = _resolve_danggeun_region(region)
    if region_id is None:
        return {"success": False, "source": "danggeun", "error": resolved, "items": []}
    region_full = resolved

    data, fail = _danggeun_loader(query, region_id)
    if fail:
        return fail
    retried = 0
    while not data["buySellArticles"] and retried < DANGGEUN_EMPTY_RETRIES:
        retried += 1
        time.sleep(DANGGEUN_RETRY_GAP_S)
        data2, fail2 = _danggeun_loader(query, region_id)
        if fail2:
            return fail2
        data = data2
    got_region = str(((data.get("currentFilters") or {}).get("regionId")) or "")
    if got_region and got_region != str(region_id):
        return {"success": False, "source": "danggeun", "error_type": "source_changed",
                "error": f"당근이 요청한 동네(ID {region_id})가 아닌 동네(ID {got_region})로 검색했습니다.",
                "items": []}

    articles = [a for a in data["buySellArticles"] if isinstance(a, dict)]
    # 2026-11-28 실측: 웹 검색 결과는 동네와 무관한 전국 목록이다(가경동·역삼동이 같은 271건·같은 순서).
    # 페이지가 주는 nearbyRegions(고른 동 인근 동 이름들)로 매물의 동을 대조해 nearby 를 표시하고 앞에 둔다.
    # 동 이름만 비교하므로 다른 시의 같은 이름 동이 섞일 수 있다(note 에 명시).
    near_names = {(r.get("name") or "").strip() for r in (data.get("nearbyRegions") or []) if isinstance(r, dict)}
    sr = data.get("searchRegion") or {}
    near_names |= {(sr.get("name") or "").strip(), (sr.get("depth3Name") or "").strip()}
    near_names.discard("")

    def _is_near(a):
        return bool(near_names) and (((a.get("region") or {}).get("name")) or "").strip() in near_names

    articles = sorted(articles, key=lambda a: 0 if _is_near(a) else 1)   # 안정 정렬 — 원래 순서 보존
    nearby_total = sum(1 for a in articles if _is_near(a))
    records = []
    for it in articles[:limit]:
        price = _danggeun_price(it.get("price"))
        status = DANGGEUN_STATUS.get(it.get("status"), it.get("status") or "")
        sold = status == "거래완료"
        art_region = ((it.get("region") or {}).get("name")) or None
        meta_bits = [_man(price) if price is not None else ""]
        if art_region:
            meta_bits.append(art_region)
        if status and status != "판매중":
            meta_bits.append(status)
        href = it.get("href") or it.get("id") or ""
        # 주소는 `/kr/buy-sell/<제목>-<번호>/` — 제목은 판매자가 고치면 바뀌므로 끝의 번호만 글의 신원이다.
        number = re.search(r"/buy-sell/(?:[^/?#]*-)?([a-z0-9]{8,})/?(?:[?#].*)?$", str(href))
        records.append({
            "title": (it.get("title") or "").strip(),
            "meta": " · ".join(b for b in meta_bits if b),
            "summary": (it.get("content") or "").strip()[:200],
            "url": ("https://www.daangn.com" + href) if href.startswith("/") else href,
            "image": it.get("thumbnail") or "",
            "price": price,
            # R7 — meta 에 접힌 매물 동네·상태의 구조 칸. region 은 이제 매물의 실제 동(옛 판은 검색 동네)
            "region": art_region,
            "search_region": region_full,
            "status": status or None,
            "sold": sold,
            "listing_id": _listing_id("당근", number and number.group(1)),
            "currency": "KRW",
            "created_at": it.get("createdAt"),
            "nearby": _is_near(it),
        })

    truncated = len(articles) > len(records)
    from common.currency import bounded_selection
    res = {"source": "danggeun", "total": len(articles), "items": records,
           "region": region_full,
           "scope": "nationwide",
           "nearby_total": nearby_total,
           "nearby_regions": sorted(near_names),
           "note": ("당근 웹 검색은 동네와 무관한 전국 최신 목록이다(2026-11 변경). 행의 region 이 매물의 동이고, "
                    "nearby=true 는 그 동이 검색 동네의 인근 동 목록(nearby_regions)에 든다는 뜻이다(동 이름 대조라 "
                    "다른 시의 같은 이름 동이 섞일 수 있다). 인근 매물을 앞에 두었다. nearby_total=0 은 이 표본에 "
                    "인근 매물이 없다는 뜻이지 그 동네에 매물이 없다는 뜻이 아니다."),
           # truncation-scope: bounded — 적은 limit 이나 선언한 기본 개수를 채운 것은 selection, 깎인 요청·미충족은 source
           **({"truncated": True} if truncated else {}),
           **bounded_selection(requested_limit, limit, len(records), truncated, declared_default=True)}
    if not articles:
        res["empty_notes"] = [
            f"당근 검색이 0건을 돌려줬습니다(재시도 {retried}회 포함). 당근 검색이 같은 요청에 간헐적으로 빈 목록을 "
            "주는 현상이 실측돼 '매물 없음'으로 단정할 수 없습니다 — 잠시 뒤 다시 확인하세요."]
    elif retried:
        res["retried"] = retried
    return res
