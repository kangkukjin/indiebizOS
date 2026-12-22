"""
tool_ddgs_search.py - 웹 검색 도구
AI 에이전트가 웹에서 정보를 검색할 수 있음 (키가 필요 없는 DDGS 메타검색 사용)
검색 결과를 직접 반환합니다 (파일 저장 없음).
"""

import os
import sys

# common 유틸리티 사용
_backend_dir = os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "..", "backend")
if _backend_dir not in sys.path:
    sys.path.insert(0, os.path.abspath(_backend_dir))

try:
    from ddgs import DDGS
    from ddgs.exceptions import DDGSException
except ImportError:
    # ddgs 는 네이티브 HTTP 클라이언트(primp)에 매여 있어 폰(Chaquopy)에 설치되지 않는다.
    # 그런 몸에선 DuckDuckGo 의 HTML 검색 페이지를 requests+bs4 로 직접 읽는다(2026-12-09).
    DDGS = None

    class DDGSException(Exception):
        pass
from common.pkg_utils import load_sibling
from common.response_formatter import format_json

_HTML_ENDPOINT = "https://html.duckduckgo.com/html/"
_HTML_UA = "IndieBizOS/1.0 (DuckDuckGo HTML search; python-requests)"


class DDGBlocked(DDGSException):
    """DuckDuckGo 가 이 요청을 봇 확인(202)으로 돌려보냈거나 결과 페이지가 아니다 — 우회하지 않는다."""


def _html_results(query, count, country):
    """ddgs 가 없는 몸의 DuckDuckGo 검색 — HTML 결과 페이지 한 장(최대 10건)."""
    import requests
    from bs4 import BeautifulSoup
    from urllib.parse import parse_qs, urlparse
    response = requests.post(_HTML_ENDPOINT, data={"q": query, "kl": country or "kr-kr"},
                             headers={"User-Agent": _HTML_UA}, timeout=15)
    if response.status_code != 200:
        raise DDGBlocked(f"DuckDuckGo 가 요청을 받지 않았습니다(HTTP {response.status_code} — 봇 확인 응답)")
    soup = BeautifulSoup(response.text, "html.parser")
    rows = []
    for block in soup.select("div.result"):
        if "result--ad" in (block.get("class") or []):
            continue
        link = block.select_one("a.result__a")
        if not link or not link.get("href"):
            continue
        href = link["href"]
        if "duckduckgo.com/l/" in href:   # 리디렉트 링크면 원래 주소를 꺼낸다
            href = (parse_qs(urlparse(href).query).get("uddg") or [href])[0]
        snippet = block.select_one(".result__snippet")
        rows.append({"title": link.get_text(" ", strip=True), "href": href,
                     "body": snippet.get_text(" ", strip=True) if snippet else ""})
        if len(rows) >= count:
            break
    if not rows:
        if soup.select_one("div.no-results") or "No results" in response.text:
            raise DDGSException("No results found.")
        raise DDGBlocked("DuckDuckGo HTML 결과를 읽지 못했습니다(페이지 구조 변경 또는 차단)")
    return rows

# ddgs rate limit 방어선. 숫자를 올리는 건 트레이드오프 판단이라 그대로 두고,
# "깎였다는 사실을 알리지 않던 것"만 고쳤다(2026-08-18).
SEARCH_COUNT_MAX = 10


def _opened(rows):
    """열 수 있는 주소(http·https 절대 주소)의 결과만 — (남은 것, 버린 수).
    브레이브 엔진은 한국 지역(kr-kr)에서 링크를 '/go/v1/…' 추적 상대 주소로 준다(2026-12-10 실측).
    그 주소는 브레이브 밖에서 열 수 없어 결과로 넘기면 모델이 깨진 주소를 인용·크롤링한다."""
    kept = [r for r in rows if str(r.get("href", "")).startswith(("http://", "https://"))]
    return kept, len(rows) - len(kept)


def search_web(query: str, count: int = 5, country: str = "kr-kr") -> str:
    """
    DDGS의 자동 엔진 선택으로 웹 검색하고 결과를 직접 반환

    Args:
        query: 검색 키워드
        count: 최대 결과 수 (1-10). 상한 초과 시 clamped/requested 로 신고
        country: 검색 지역

    Returns:
        JSON 문자열 (results 포함)
    """
    try:
        # 최대 결과 수 제한 (Rate limit 방지). 깎였으면 조용히 넘기지 말고 신고한다
        # — 사용자는 "10건뿐"으로 읽는다(2026-08-18 침묵 클램프 부류, check_silent_clamp).
        requested = max(1, int(count or 5))
        count = min(requested, SEARCH_COUNT_MAX)

        # DDGS 메타검색: 엔진 선택을 명시하고 결과에도 실행 정책을 남긴다
        dropped = 0
        if DDGS is None:
            results, backend = _html_results(query, count, country), "html"
        else:
            results, backend = DDGS().text(
                query,
                region=country,
                max_results=count,
                safesearch='moderate',
                backend='auto'
            ), "auto"
            results, dropped = _opened(results)
            if dropped and len(results) < count:
                # 지역을 빼고 한 번 더 — 지역 없는 검색에서는 엔진들이 원래 주소를 준다. 같은 주소는 한 번만.
                try:
                    more, _ = _opened(DDGS().text(query, region="wt-wt", max_results=count,
                                                  safesearch='moderate', backend='auto'))
                except DDGSException:
                    more = []
                seen = {r["href"] for r in results}
                results += [r for r in more if r["href"] not in seen and not seen.add(r["href"])]
                results = results[:count]
                backend = "auto+wt-wt"
            if not results:
                raise DDGSException("No results found.")

        # 결과 정리
        formatted_results = []
        for r in results:
            formatted_results.append({
                "title": r.get("title", "제목 없음"),
                "url": r.get("href", ""),
                "snippet": r.get("body", "설명 없음")
            })

        out = {
            "success": True,
            "query": query,
            "provider": "ddgs" if DDGS is not None else "duckduckgo_html", "backend": backend,
            "count": len(formatted_results),
            "results": formatted_results,
            # 단일 통화 items(records-관습 카드 shape) — >> 파이프.
            "items": [{"title": r["title"], "meta": "", "summary": r.get("snippet", ""),
                         "url": r.get("url", "")} for r in formatted_results],
            "_note": "검색 결과는 제목과 요약(snippet)만 포함합니다. 기사/페이지 본문이 필요하면 [sense:crawl]{url: \"...\"}로 URL을 크롤링하세요."
        }
        # 최대치로 물었으면 첫 쪽이 다 차지 않아도 더 있을 수 있다 — 한 쪽만 읽는 원천이다.
        out.update(load_sibling(__file__, "web_search_io").selection(
            count, len(formatted_results), cut=len(formatted_results) + dropped >= count or count == SEARCH_COUNT_MAX))
        if dropped:
            out["dropped_unopenable"] = dropped   # 열 수 없는 추적 주소로 온 결과 — 버리고 지역 없이 다시 채웠다
        if requested != count:
            out["clamped"] = True
            out["requested"] = requested
            out["message"] = (f"요청 {requested}건 → 상한 {SEARCH_COUNT_MAX}건으로 "
                              f"조정되어 검색했습니다.")
        return format_json(out)

    except DDGBlocked as e:
        return format_json({"success": False, "query": query, "code": "SOURCE_BLOCKED", "error": f"검색 실패: {e}"})
    except DDGSException as e:
        # 0건은 실패가 아니다 — 성공한 0행 통화(뉴스 검색과 같은 계약, 2026-09-12). ddgs 는 엔진 오류가 있으면 그 오류문을,
        # 정말 결과가 없을 때만 "No results found." 를 던진다. ep3854: 0건 검색이 실행 실패로 세어지고 파이프를 끊었다.
        if "No results found" in str(e):
            return format_json({
                "success": True, "query": query, "count": 0, "results": [], "items": [],
                "message": "검색 결과 0건 — 따옴표·site: 제한을 풀거나 검색어를 넓혀 다시 검색하세요.",
            })
        return format_json({"success": False, "query": query, "error": f"검색 실패: {str(e)}"})
    except Exception as e:
        return format_json({
            "success": False,
            "query": query,
            "error": f"검색 실패: {str(e)}"
        })


def use_tool(tool_input: dict) -> str:
    """도구 실행"""
    query = tool_input.get('query', '')
    count = tool_input.get('limit', tool_input.get('count', 5))
    country = tool_input.get('country', 'kr-kr')

    if not query:
        return format_json({
            "success": False,
            "error": "query 파라미터가 필요합니다"
        })

    return search_web(query, count, country)
