"""
네이버 검색 API 도구

단일 도구로 네이버의 검색 도메인을 호출합니다. (웹 문서/뉴스/블로그/카페/지식인/백과)
NAVER_HUB_CLIENT_ID/SECRET이 있으면 API HUB, 없으면 기존 NAVER_CLIENT_ID/SECRET을 사용합니다.
한국어 검색에서 DuckDuckGo/Google보다 압도적으로 강합니다.
★book/doc/shop 도메인은 2026-08 네이버가 은퇴시킴(_RETIRED_TYPES 참조).
"""
import os
import sys

# common 유틸리티 사용 (handler.py와 동일한 경로 설정)
_backend_dir = os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "..", "backend")
if _backend_dir not in sys.path:
    sys.path.insert(0, os.path.abspath(_backend_dir))

from common.api_client import api_call, api_call_raw
from common.auth_manager import check_api_key
from common.html_utils import clean_html
from common.pkg_utils import load_sibling


# 지원하는 검색 도메인 → 네이버 API endpoint
_TYPE_ENDPOINTS = {
    "webkr": "/v1/search/webkr.json",         # 일반 웹 문서
    "news": "/v1/search/news.json",           # 뉴스
    "blog": "/v1/search/blog.json",           # 블로그
    "cafe": "/v1/search/cafearticle.json",    # 카페 글
    "kin": "/v1/search/kin.json",             # 지식인
    "encyc": "/v1/search/encyc.json",         # 백과사전
}

# ★2026-08-04 실측: 네이버가 book/doc/shop 검색 API 를 은퇴시킴 — 404 SE05
# "존재하지 않는 검색 api". 같은 키로 나머지 6개 도메인은 정상(전수 실측).
# 별칭("책"/"쇼핑" 등)은 그대로 두어 여기로 흘러와 명확한 대체 안내를 받게 한다.
_RETIRED_TYPES = {
    "book": "네이버 책 검색 API는 은퇴했습니다(2026-08 실측, SE05). "
            "국내 도서·대출은 [sense:book](도서관정보나루), 서지·표지는 [sense:book]{source: \"google\"}(Google Books) 사용.",
    "doc": "네이버 전문자료 검색 API는 은퇴했습니다(2026-08 실측, SE05). 논문·학술자료는 [sense:paper] 사용.",
    "shop": "네이버 쇼핑 검색 API는 은퇴했습니다(2026-08 실측, SE05). "
            "상품 검색은 [sense:search_shopping](다나와·에누리 가격비교), 중고는 [sense:used] 사용.",
}

# 자연어 별칭 — 사용자/AI가 자주 쓰는 표현을 정식 type으로 정규화
_TYPE_ALIASES = {
    "web": "webkr",
    "웹": "webkr",
    "웹검색": "webkr",
    "웹문서": "webkr",
    "뉴스": "news",
    "블로그": "blog",
    "카페": "cafe",
    "cafearticle": "cafe",
    "지식인": "kin",
    "지식IN": "kin",
    "책": "book",
    "도서": "book",
    "백과": "encyc",
    "백과사전": "encyc",
    "전문자료": "doc",
    "쇼핑": "shop",
}


def _normalize_type(type_: str) -> str:
    """type 파라미터를 정식 키로 정규화"""
    if not type_:
        return "webkr"
    return _TYPE_ALIASES.get(type_, type_)


def _item_date_iso(it: dict) -> dict:
    """news pub_date(RFC 2822)·blog post_date(YYYYMMDD) → {"date": ISO8601} · 불능이면 {}.

    gnews·hn 의 date 필드와 같은 계약 — 모르는 날짜는 싣지 않는다(미주장).
    """
    pub = it.get("pub_date", "")
    if pub:
        try:
            from email.utils import parsedate_to_datetime
            return {"date": parsedate_to_datetime(pub).isoformat()}
        except Exception:
            return {}
    post = it.get("post_date", "")
    if post and len(post) == 8 and post.isdigit():
        return {"date": f"{post[:4]}-{post[4:6]}-{post[6:]}"}
    return {}


def _format_item(item: dict, type_: str) -> dict:
    """도메인별 응답 item을 통일된 형식으로 변환"""
    base = {
        "title": clean_html(item.get("title", "")),
        "link": item.get("link", ""),
        "snippet": clean_html(item.get("description", "")),
        "site": "naver",
        "type": type_,
    }

    # 도메인별 추가 메타데이터
    if type_ == "news":
        base["pub_date"] = item.get("pubDate", "")
        base["original_link"] = item.get("originallink", "")
    elif type_ == "blog":
        base["blogger"] = item.get("bloggername", "")
        base["blogger_link"] = item.get("bloggerlink", "")
        base["post_date"] = item.get("postdate", "")
    elif type_ == "cafe":
        base["cafe_name"] = item.get("cafename", "")
        base["cafe_url"] = item.get("cafeurl", "")
    elif type_ == "encyc":
        base["thumbnail"] = item.get("thumbnail", "")

    return base



def _empty_query_note(query: str, items) -> dict:
    """0건의 말하는 빈손 (2026-09-06, ep2890): 낱말 5개 질의("충주 개발 호암지구 서충주신도시 2026")가 0건 —
    네이버는 질의 낱말을 전부 포함한 문서만 돌려주므로 낱말이 늘수록 급감한다(같은 날 실측: 4낱말 72건·
    2낱말 3,194건). 봉투가 count 0 만 말하면 모델은 파라미터 이름(count vs limit)을 의심한다 — 뿌리를 말한다."""
    if items:
        return {}
    words = [w for w in str(query or "").split() if w]
    if len(words) < 3:
        return {}
    return {"note": (f"0건 — 네이버는 질의 낱말 {len(words)}개를 전부 포함한 문서만 돌려줍니다. "
                     "핵심 낱말 2~3개로 줄이거나 질의를 나눠(&) 다시 검색하세요.")}


def search_naver(
    query: str,
    type: str = "webkr",
    display: int = 5,
    sort: str = "sim",
) -> dict:
    """네이버 검색 API 통합 호출

    Args:
        query: 검색어 (한국어/영어 모두 가능)
        type: 검색 도메인 (webkr/news/blog/cafe/kin/encyc). 자연어 별칭("웹"/"뉴스" 등)도 허용.
              book/doc/shop 은 네이버가 은퇴시킴(2026-08) — 명확한 대체 안내 반환
        display: 결과 수 (1~100, 기본 5)
        sort: 정렬 — "sim"(정확도, 기본) 또는 "date"(최신순)

    Returns:
        {
          "success": bool,
          "type": 정규화된 type,
          "total_estimate": 네이버가 보고한 전체 결과 수(추정치 — 모집단이 아니므로 total 이 아니다),
          "items": [...],
          "source": "네이버 검색 API"
        }
    """
    if not query:
        return {"success": False, "error": "검색어(query)가 필요합니다."}

    normalized_type = _normalize_type(type)
    if normalized_type in _RETIRED_TYPES:
        return {"success": False, "error": _RETIRED_TYPES[normalized_type], "items": []}
    endpoint = _TYPE_ENDPOINTS.get(normalized_type)
    if not endpoint:
        return {
            "success": False,
            "error": f"지원하지 않는 type입니다: '{type}'. "
                     f"지원 type: {', '.join(_TYPE_ENDPOINTS.keys())}",
        }

    # HUB 키는 기존 개발자센터 키와 호환되지 않는다. 하나라도 설정했으면
    # HUB 설정을 검증하며, 인증 실패 때 옛 키로 조용히 돌아가지 않는다.
    hub_id = os.getenv("NAVER_HUB_CLIENT_ID")
    hub_secret = os.getenv("NAVER_HUB_CLIENT_SECRET")
    use_hub = bool(hub_id or hub_secret)
    if use_hub:
        if not (hub_id and hub_secret):
            return {"success": False, "items": [],
                    "error": "NAVER_HUB_CLIENT_ID와 NAVER_HUB_CLIENT_SECRET을 함께 설정하세요."}
    else:
        ok, err = check_api_key("naver")
        if not ok:
            return {"success": False, "error": err}

    # display는 네이버 API 제한(1~100, shop은 1~100, 그 외 1~100) 적용
    display = max(1, min(int(display) if display else 5, 100))  # clamp-ok: 네이버 검색 API 스펙 상한(display 100)

    params = {
        "query": query,
        "display": display,
        "sort": sort if sort in ("sim", "date") else "sim",
    }

    if use_hub:
        # 공식 이관 계약: /v1/search/news.json -> /search/v1/news.
        domain = endpoint.rsplit("/", 1)[-1].removesuffix(".json")
        data = api_call_raw(
            f"https://naverapihub.apigw.ntruss.com/search/v1/{domain}",
            params={**params, "format": "json"},
            headers={"X-NCP-APIGW-API-KEY-ID": hub_id,
                     "X-NCP-APIGW-API-KEY": hub_secret})
    else:
        data = api_call("naver", endpoint, params=params)

    if isinstance(data, dict) and "error" in data:
        return {"success": False, "error": data["error"], "type": normalized_type}

    raw_items = data.get("items", []) if isinstance(data, dict) else []
    if sys.platform == 'darwin':
        from component_runtime import call
        try:
            cards = call('web.naver_response', {'response': data, 'type': normalized_type})
        except (ValueError, RuntimeError, OSError) as exc:
            return {'success': False, 'error': str(exc), 'type': normalized_type,
                    'error_type': 'response_transform'}
    else:
        # 미지원 OS에서는 기존 신뢰된 구현 유지. 수정 후보를 무제한 실행하지 않는다.
        items = [_format_item(item, normalized_type) for item in raw_items]
        cards = [{'title': it.get('title', ''), 'meta': '',
                  'summary': it.get('snippet', ''), 'url': it.get('link', ''),
                  **_item_date_iso(it)} for it in items]

    return {
        "success": True,
        "type": normalized_type,
        # 네이버의 total(예: 18,804,311)은 우리가 뽑은 모집단이 아니라 제공자 추정치 — `total` 로
        # 내면 봉투 규모 불변식(total>items ⇒ truncated)이 하류 table 낱말마다 거짓 절단 경고를
        # 단다(2026-09-04 ep2814). 추정치의 이름은 total_estimate.
        "total_estimate": data.get("total", 0) if isinstance(data, dict) else 0,
        # 단일 통화 items(records-관습 카드 shape) — 과적 legacy items 제거(§7.5 함정), 카드 shape만.
        # date = 발행일 ISO8601 (gnews·hn 과 같은 계약, 2026-08-28) — news 의 pubDate(RFC 2822)·
        # blog 의 postdate(YYYYMMDD)가 통화 밖에 갇혀 신선도 술어를 못 세우던 비대칭 수리.
        "items": cards,
        "source": "네이버 검색 API",
        "api_backend": "naver_api_hub" if use_hub else "naver_developers",
        **_empty_query_note(query, cards),
        **load_sibling(__file__, "web_search_io").selection(display, len(cards)),
    }
