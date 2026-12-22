"""
web 패키지 핸들러
웹 검색, 크롤링, 브라우저 자동화, 뉴스 검색, 즐겨찾기 사이트 관리 통합
"""

from runtime_utils import live_state_path
import os
import json
import re
import sys
import difflib
import webbrowser
import importlib.util
from runtime_utils import expand_body_path  # 경로 펼침 단일 해소점 (~workspace/·~)
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus
from pathlib import Path

# common 유틸리티 사용
_backend_dir = os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "..", "backend")
if _backend_dir not in sys.path:
    sys.path.insert(0, os.path.abspath(_backend_dir))

from common.html_utils import clean_html
from common.response_formatter import format_json

try:
    import feedparser
except ImportError:
    feedparser = None

current_dir = Path(__file__).parent

# 출력 디렉토리
OUTPUTS_DIR = 'outputs'


from common.pkg_utils import load_sibling

def load_module(module_name):
    """같은 디렉토리의 형제 모듈 로드 — 정본은 common.pkg_utils.load_sibling (감사 ⑥)"""
    return load_sibling(__file__, module_name)


def _read_feed(url):
    return load_module("web_search_io").read_feed(url, feedparser)


def _fetch_sections(jobs):
    return load_module("web_search_io").fetch_sections(jobs)


def _selection(limit, retained, **known):
    return load_module("web_search_io").selection(limit, retained, **known)


def _batch_selection(sections):
    return load_module("web_search_io").batch_selection(sections)


# 배치 섹션이 단일 호출에서 그대로 넘겨받는 키 — 요청량·상한 조정·경고(행·오류만 꺼내던 2026-10-07 이전 누락 수리)
_BATCH_KEEP_KEYS = ("clamped", "requested", "message", "warning", "total_estimate")

# days(최근 N일)를 보장할 수 있는 소스 — 통화 행에 date 를 싣는 소스만. ddg 는 게시일이 없고,
# naver 는 news(ISO8601)·blog(YYYY-MM-DD)만 날짜를 싣는다.
_DATED_SOURCES = {"gnews", "hn", "guardian"}
_NAVER_DATED_TYPES = {"news", "blog"}


def _days_window(tool_input: dict) -> int:
    raw = tool_input.get("days")
    if raw in (None, "", False):
        return 0
    try:
        d = int(raw)
    except (TypeError, ValueError):
        return 0
    return d if d > 0 else 0


def _days_unsupported(tool_input: dict, source: str):
    """days 를 보장할 수 없는 소스면 거절문을 돌려준다(실행 전). 보장 가능하면 None."""
    if not _days_window(tool_input):
        return None
    if source in _DATED_SOURCES:
        return None
    if source == "naver":
        t = load_module("tool_naver_search")._normalize_type(str(tool_input.get("type") or "webkr"))
        if t in _NAVER_DATED_TYPES:
            return None
        return (f"naver type:{t} 은 게시일을 주지 않아 days 를 보장할 수 없습니다 — "
                "type:news/blog 또는 source:gnews/hn/guardian 을 쓰세요.")
    return (f"source:{source} 는 게시일을 주지 않아 days 를 보장할 수 없습니다 — "
            "gnews/hn/guardian 또는 naver(type:news/blog)를 쓰세요.")


def _parse_row_date(value):
    """통화 행의 date → (aware datetime, date_only). 파싱 불능이면 None."""
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except (ValueError, TypeError):
        return None
    date_only = len(text) == 10
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed, date_only


def _apply_days(tool_input: dict, value: dict) -> dict:
    """[sense:search] 라우터 출구 공통 후처리 — days 를 date 열로 보장한다(2026-10-07, ep4327).

    소스별 라우팅에 심지 않고 한 곳에서: date 있는 행은 기간 밖이면 제외, date 없는 행은 보존하되
    따로 센다(기간 밖과 날짜 미상을 구별 — 모르는 날짜를 기간 안이라고 주장하지 않는다). hn 은
    서버측 필터를 이미 받지만 같은 후처리를 지나 신고 모양(days_filter)을 맞춘다. 날짜만 있는
    행(YYYY-MM-DD)은 일 단위로 비교한다. 배치 sections 건수와 count 는 남은 행으로 다시 센다."""
    days = _days_window(tool_input)
    if not days or not isinstance(value, dict) or not isinstance(value.get("items"), list):
        return value
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    stats = {"days": days, "since": cutoff.isoformat(timespec="seconds"), "kept": 0, "out_of_range": 0, "undated": 0}

    def keep(row, tally=True):
        parsed = _parse_row_date(row.get("date")) if isinstance(row, dict) else None
        if parsed is None:
            if tally:
                stats["undated"] += 1
            return True
        dt, date_only = parsed
        inside = dt.date() >= cutoff.date() if date_only else dt >= cutoff
        if tally:
            stats["out_of_range" if not inside else "kept"] += 1
        return inside

    value["items"] = [r for r in value["items"] if keep(r)]
    if isinstance(value.get("pool"), list):   # 편집장이 안 뽑은 나머지도 같은 기간으로 — 신고(days_filter)는 items 기준
        value["pool"] = [r for r in value["pool"] if keep(r, tally=False)]
    value["count"] = len(value["items"])
    if isinstance(value.get("sections"), list):
        tally = {}
        for r in value["items"]:
            if isinstance(r, dict):
                tally[r.get("query")] = tally.get(r.get("query"), 0) + 1
        for sec in value["sections"]:
            if isinstance(sec, dict) and "count" in sec:
                sec["count"] = tally.get(sec.get("query", sec.get("topic")), 0)
    value["days_filter"] = stats
    if stats["undated"]:
        note = (f"days:{days} 적용 — 기간 밖 {stats['out_of_range']}건 제외, 게시일 미상 {stats['undated']}건은 "
                "보존(기간 안이라고 보장하지 않음 — date 없는 행은 원문으로 확인).")
        value["message"] = (str(value["message"]) + " / " + note) if value.get("message") else note
    return value


def _batch_search(tool_input: dict, inner: str, source: str, project_path) -> dict:
    """[sense:search]{queries:[…]} 의 소스 공통 팬아웃 — 검색어마다 같은 소스를 병렬로 돌려 `query` 태그된 행을 한 통화로.

    계약은 gnews 배치와 같다: sections 로 검색어별 건수, 실패한 검색어는 errors 에 남기고 성공한 행은 보존한다.
    0건 검색어는 실패가 아니다(그 섹션 count 0)."""
    from types import SimpleNamespace
    raw = tool_input.get("queries")
    if isinstance(raw, str):
        raw = re.split(r"[,\n]", raw)
    queries = [str(q).strip() for q in (raw or []) if str(q).strip()]
    if not queries:
        return {"success": False, "error": "검색어(queries)가 비었습니다."}
    base = {k: v for k, v in tool_input.items() if k not in ("queries", "query")}

    def one(q):
        r = json.loads(execute({**base, "query": q}, SimpleNamespace(tool_name=inner, project_path=project_path)))
        section = {"items": [{**it, "query": q} for it in (r.get("items") or [])]}
        if not r.get("success"):
            section["error"] = r.get("error") or "검색 실패"
        # 단일 호출이 알리는 상한 조정·경고를 섹션에 그대로 싣는다(2026-10-07 — 배치가 clamped·message 를 잃었다).
        for k in _BATCH_KEEP_KEYS:
            if k in r:
                section[k] = r[k]
        if r.get("truncations"):
            section["truncations"] = r["truncations"]
        return section

    fetched = _fetch_sections([(q, (lambda qq: (lambda: one(qq)))(q)) for q in queries])
    items = [it for sec in fetched for it in sec.get("items") or []]
    sections = []
    for q, sec in zip(queries, fetched):
        row = {"query": q, "count": len(sec.get("items") or [])}
        row.update({k: sec[k] for k in _BATCH_KEEP_KEYS if k in sec})
        sections.append(row)
    resp = {"success": True, "source": source, "queries": queries, "count": len(items),
            "_display": {"group_by": "query"},
            "sections": sections,
            "items": items,
            **_batch_selection(fetched)}
    if any(sec.get("clamped") for sec in fetched):
        resp["clamped"] = True
    notes = []
    for q, sec in zip(queries, fetched):
        for k in ("message", "warning"):
            if sec.get(k) and sec[k] not in notes:
                notes.append(sec[k])
    if notes:
        resp["message"] = " / ".join(str(n) for n in notes)
    errors = [{"query": q, "error": sec["error"]} for q, sec in zip(queries, fetched) if sec.get("error")]
    if errors:
        resp.update(success=False, errors=errors, error=f"검색 {len(errors)}개 실패; 다른 검색 결과는 items에 보존")
    return resp


# ============== 뉴스 검색 관련 함수 ==============
# clean_html은 common.html_utils에서 임포트


def _fetch_feed(tool_input: dict) -> dict:
    """[sense:feed] — 범용 RSS/Atom 피드 읽기. 항목 구조(글별 제목/날짜/링크)를 보존해
    레코드 통화 {title, meta, summary, url} 로 반환. source 이름은 피드 자신의 제목."""
    if feedparser is None:
        return {"success": False, "error": "feedparser 미설치 — pip install feedparser", "items": []}
    url = (tool_input.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        return {"success": False, "error": "url 파라미터에 피드 주소(http/https)가 필요합니다.", "items": []}
    try:
        limit = int(tool_input.get("limit", 10))
        if limit < 0:
            raise ValueError("음수")
    except (TypeError, ValueError):
        return {"success": False, "items": [], "error": "limit은 0 이상의 정수여야 합니다."}
    try:
        feed = _read_feed(url)
        if not feed.get("version"):
            return {"success": False, "items": [], "error": "RSS/Atom 피드 형식이 아닙니다."}
        source_name = (getattr(feed, "feed", {}) or {}).get("title") or url
        if not feed.entries:
            # ★B4 (2026-08-16 상상훈련 7회차): feedparser 는 DNS 죽음·네트워크 오류에도
            # 예외 없이 빈 entries 를 준다(bozo 플래그만 셈) — 이를 "항목 없는 피드 success"로
            # 위장하면 사용자가 "그 피드에 글이 없구나"로 오독한다. 오류/빈 피드/항목 있음은
            # 다른 세 상태다. HTTP 응답조차 못 받았으면(status 부재+bozo) 정직한 실패로.
            _bozo = bool(getattr(feed, "bozo", 0))
            _status = feed.get("status") if hasattr(feed, "get") else getattr(feed, "status", None)
            if _bozo and _status is None:
                _exc = getattr(feed, "bozo_exception", None)
                return {"success": False, "items": [], "count": 0,
                        "error": f"피드를 가져오지 못했습니다({url}): "
                                 f"{type(_exc).__name__ if _exc else '네트워크 오류'}: {_exc}"}
            return {"success": True, "items": [], "count": 0,
                    "message": f"{source_name}: 피드에 항목이 없습니다 (피드 URL 인지 확인 — HTML 페이지면 crawl 사용)."}
        lines = [f"### {source_name} 최신 글 (최대 {limit}건)"]
        records = []
        for entry in feed.entries[:limit]:
            title = entry.get("title", "제목 없음")
            link = entry.get("link", "")
            pub_date = entry.get("published", entry.get("updated", ""))
            summary = re.sub(r"<[^<]+?>", "", entry.get("summary", entry.get("description", "")))
            summary = _clip(clean_html(summary).strip() if summary else "", 200)
            lines.append(f"- {title} ({pub_date})\n  {link}")
            records.append({
                "title": title,
                "meta": " · ".join(x for x in [source_name, pub_date] if x),
                "summary": summary,
                "url": link,
                # R7 칸 규약 — meta 에 접힌 값의 구조 칸(피드 이름·원문 발행 문자열)
                "source": source_name,
                "published": pub_date,
            })
        return {"success": True, "message": "\n".join(lines), "items": records, "count": len(records)}
    except Exception as e:
        return {"success": False, "error": f"피드 읽기 오류 ({url}): {e}", "items": []}


def _clip(text: str, limit: int) -> str:
    """한 값의 표시용 자르기(limit 초과 시 말줄임) — 여러 값을 합성하는 접기가 아니다."""
    return text[:limit] + "..." if len(text) > limit else text


def _text_to_blocks(title, text):
    """원문 보관과 동일한 문단 변환기."""
    return load_module("webcrawl_store").text_to_blocks(title, text)


def _rfc2822_iso(published: str) -> dict:
    """RFC 2822 발행일 → {"date": ISO8601} · 파싱 불능이면 {} (모르는 날짜 미주장).

    hn 의 date 필드(2026-08-20)와 같은 계약 — 통화 행의 date 는 ISO8601 이고,
    [table:filter]{where: "date >= …"}·value_semantics 시각 비교가 그대로 먹는다.
    """
    if not published:
        return {}
    try:
        from email.utils import parsedate_to_datetime
        return {"date": parsedate_to_datetime(published).isoformat()}
    except Exception:
        return {}


def _display_time(published: str) -> str:
    """발행 문자열(RFC 2822) → 표시용 현지 시각 `YYYY-MM-DD HH:MM`. 파싱 불능이면 원문 그대로
    (모르는 시각을 지어내지 않는다). meta 는 표시 문자열이고 구조 칸(published·date)은 그대로 둔다."""
    try:
        from email.utils import parsedate_to_datetime
        return f"{parsedate_to_datetime(published).astimezone():%Y-%m-%d %H:%M}"
    except Exception:
        return published or ""


_GNEWS_LINK = re.compile(r"<a\b[^>]*>(.*?)</a>(?:\s|&nbsp;)*(?:<font\b[^>]*>(.*?)</font>)?", re.S)


def _gnews_title(title: str, source: str) -> str:
    """구글 뉴스 제목의 꼬리 ` - 매체` 를 뗀다 — 매체는 source 칸·meta 가 이미 말한다."""
    tail = f" - {source}" if source else ""
    return title[:-len(tail)].rstrip() if tail and title.endswith(tail) else title


def _gnews_summary(raw: str, title: str, source: str) -> str:
    """구글 뉴스 RSS 의 summary 는 초록이 아니라 **같은 사건의 매체별 기사 목록**(`<a>제목</a> <font>매체</font>` 나열)이다.

    태그만 벗기면 제목·매체가 경계 없이 이어 붙어 읽을 수 없다(2026-10-06 신문 실측). 자기 기사 줄을 빼고
    다른 매체의 보도만 `제목 (매체)` 로 최대 3건 잇는다. 그 구조가 아니면(다른 피드) 종전대로 태그만 벗긴다.
    """
    import html as _html
    rows = []
    for t, s in _GNEWS_LINK.findall(raw or ""):
        t = _html.unescape(re.sub(r"<[^>]+>", "", t)).strip()
        s = _html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()
        if t:
            rows.append((_gnews_title(t, s), s))
    if not rows:
        return clean_html(raw or "")
    own = _gnews_title(title, source)
    others = [(t, s) for t, s in rows if t != own and not (s and s == source)]
    return " · ".join(f"{t} ({s})" if s else t for t, s in others[:3])


def _gnews_item(r: dict, tag: str) -> dict:
    """gnews 결과 한 건 → 통화 행(카드 shape) — **단일 생성자**.

    2026-08-28 수리: 디스패치의 세 갈래(queries 팬아웃 `_to_items`·headlines·단일 query)가
    각자 행을 재조립하며 search_gnews 의 items 를 덮었다 — 한 곳을 고쳐도 세 곳이 옛
    모양을 내는 hand-picked-sweep 부류. date(ISO8601, hn 과 같은 계약)를 포함해 여기
    한 벌로 모은다.
    """
    summary = r.get("summary") or ""
    if summary == r.get("title"):
        summary = ""
    return {
        "title": r.get("title", ""),
        "meta": " · ".join(x for x in [r.get("source"), _display_time(r.get("published") or "")] if x),
        "summary": summary,
        "url": r.get("url", ""), "link_label": "기사 보기",
        "query": tag,
        "source": r.get("source"),          # R7 — meta 에 접힌 매체 이름의 구조 칸
        "published": r.get("published"),    # 원천 발행 문자열(RFC 2822; ISO 정규화본은 date)
        **_rfc2822_iso(r.get("published", "")),
    }


def search_gnews(query: str = "", count: int = 10, language: str = "ko", region: str = None,
                 headlines: bool = False, days: int = 0) -> dict:
    """Google News RSS 검색. 정상 빈 RSS는 성공 0행, HTTP·파싱 실패는 오류다.

    Args:
        language: "ko" (한국어) 또는 "en" (영어) 등
        region: 국가 코드. None이면 language에서 자동 결정 (ko→KR, en→US)
        headlines: True면 키워드 없이 구글뉴스 톱 헤드라인 피드 — '오늘의 핫토픽' 소스.
    """
    if feedparser is None:
        return {
            "success": False,
            "error": "feedparser 모듈이 설치되지 않았습니다. pip install feedparser",
            "query": query,
            "results": []
        }

    try:
        count = min(max(1, count), 100)  # 검색 RSS는 GET 1회에 ~105개 — 100까지 공짜(같은 요청)  # clamp-ok: 구글뉴스 RSS 는 GET 1회에 ~105개가 전부 — 100 이 원천의 끝
        # region 자동 결정
        if region is None:
            region = {"ko": "KR", "en": "US", "ja": "JP", "zh": "CN"}.get(language, "US")
        if headlines:
            # 키워드 없는 톱 헤드라인 — 오늘 세상이 크게 다룬 사건. 뒤에 curate로 군집·랭킹.
            rss_url = f"https://news.google.com/rss?hl={language}&gl={region}&ceid={region}:{language}"
        else:
            encoded_query = quote_plus(query)
            rss_url = f"https://news.google.com/rss/search?q={encoded_query}&hl={language}&gl={region}&ceid={region}:{language}"

        feed = _read_feed(rss_url)
        status = feed.get("status")
        problem = None
        if isinstance(status, int) and status >= 400:
            problem = f"뉴스 RSS HTTP 오류: {status}"
        elif not feed.entries:
            if feed.get("bozo"):
                exc = feed.get("bozo_exception")
                problem = f"뉴스 RSS 수신·파싱 오류: {type(exc).__name__}: {exc}"
            elif not feed.get("version"):
                problem = "뉴스 RSS 형식을 확인할 수 없습니다"
        if problem:
            return {
                "success": False,
                "error": problem,
                "query": query,
                "results": [], "items": [], "count": 0,
            }

        # RSS는 한 번에 전체 후보를 받는다. 기간 밖 상위 행이 최신 후보를 밀어내지
        # 않도록 기간을 먼저 적용하고 그 뒤 반환/편집 후보 수를 제한한다.
        entries = feed.entries
        if days:
            dated = [{"entry": entry, **_rfc2822_iso(entry.get("published", ""))}
                     for entry in entries]
            filtered = _apply_days({"days": days}, {"items": dated})
            entries = [row["entry"] for row in filtered["items"]]
        results = []
        for entry in entries[:count]:
            _src = entry.get('source', {}).get('title', '출처 없음')
            _title = entry.get('title', '제목 없음')
            results.append({
                "title": _gnews_title(_title, _src),
                "url": entry.get('link', ''),
                "published": entry.get('published', ''),
                "source": _src,
                "summary": _gnews_summary(entry.get('summary', ''), _title, _src)
            })

        return {
            "success": True,
            "query": query,
            "count": len(results),
            # 피드는 한 번에 100건 남짓이 끝이다 — 피드가 그만큼 차 있으면 다 받아도 전부가 아니다.
            **_selection(count, len(results), cut=len(entries) > count or len(feed.entries) >= 100),
            "language": language,
            "results": results,
            # 단일 통화 items(records-관습 카드 shape) — 뉴스 목록 >> 파이프/렌더러.
            # query 필드 = 어느 검색어가 낸 항목인지 태그 → group 뷰(by:"{query}")·table:groupby 로 섹션화 가능.
            # date = 발행일 ISO8601 (hn 과 같은 계약, 2026-08-28) — RSS published(RFC 2822)가
            # meta 문자열에만 갇혀 있어 신선도 하드룰([table:filter] date 술어)을 세울 수 없던
            # 비대칭 수리. 파싱 불능이면 필드를 싣지 않는다(모르는 날짜를 주장하지 않음).
            "items": [{
                "title": r.get("title", ""),
                "meta": " · ".join(x for x in [r.get("source", ""), _display_time(r.get("published", ""))] if x),
                "summary": r.get("summary", ""),
                "url": r.get("url", ""),
                "query": query,
                "source": r.get("source", ""),  # R7 — meta 에 접힌 매체 이름의 구조 칸
                "published": r.get("published", ""),  # 원천 발행 문자열(ISO 정규화본은 date)
                **_rfc2822_iso(r.get("published", "")),
            } for r in results],
        }

    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "items": [], "count": 0,
            "query": query,
            "results": []
        }


# ============== 신문 섹션 편집 (경량 AI dedup/선별) ==============

def _norm_title(t: str) -> str:
    """제목 정규화 — 매체 접미사·기호·공백 제거해 근접 중복 비교용."""
    t = (t or "").strip()
    t = re.split(r"\s[-|·]\s", t)[0]           # "제목 - 매체명" 꼬리 제거
    return re.sub(r"[^0-9A-Za-z가-힣]+", "", t).lower()


def _heuristic_dedup(items: list, threshold: float = 0.86) -> list:
    """제목 근접 유사도로 노골적 중복 제거(0토큰). 첫 등장만 남기되, 흡수한 중복 수를
    `sources` 필드에 기록 — 군집 크기('얼마나 널리 다뤄졌나')는 편집장의 hot 신호,
    군집 1('단독 보도')은 surface 후보 신호."""
    kept, seen = [], []                        # seen: (정규화 제목, kept 인덱스)
    for it in items:
        n = _norm_title(it.get("title", ""))
        if not n:
            kept.append(dict(it))
            continue
        hit = None
        for s, ki in seen:
            if n == s or difflib.SequenceMatcher(None, n, s).ratio() >= threshold:
                hit = ki
                break
        if hit is not None:
            kept[hit]["sources"] = kept[hit].get("sources", 1) + 1
            continue
        seen.append((n, len(kept)))
        kept.append(dict(it))
    return kept


def _iso_date_field(value):
    """유효한 timezone-aware ISO 게시일만 통화에 보존한다."""
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            return {"date": parsed.isoformat()}
    except (ValueError, TypeError):
        pass
    return {}


def _search_guardian(tool_input: dict) -> dict:
    """The Guardian Open Platform 검색 — [sense:search]{source:"guardian"}.
    구 study 패키지 search_guardian 을 2026-08-05 어휘 압축 (2)에서 흡수(능력·구현 동거)."""
    import html as _html
    import requests
    api_key = os.getenv("GUARDIAN_API_KEY")
    if not api_key:
        return {"success": False, "error": "GUARDIAN_API_KEY 환경 변수가 설정되지 않았습니다.", "items": []}

    query = tool_input.get("query")
    page_size = tool_input.get("limit") or tool_input.get("count") or tool_input.get("page_size") or 10
    from_date = tool_input.get("from_date")
    to_date = tool_input.get("to_date")
    days = _days_window(tool_input)
    if days:
        since = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
        from_date = max(from_date, since) if from_date else since

    url = "https://content.guardianapis.com/search"
    params = {
        "q": query,
        "api-key": api_key,
        "page-size": page_size,
        "show-fields": "trailText,headline,shortUrl"
    }
    if from_date:
        params["from-date"] = from_date
    if to_date:
        params["to-date"] = to_date

    try:
        response = requests.get(url, params=params, timeout=15)
        response.raise_for_status()
        data = response.json().get("response", {})

        results_list = data.get("results", [])
        if not results_list:
            return {"success": True, "items": [], "count": 0, "message": f"'{query}'에 대한 가디언 기사를 찾을 수 없습니다."}

        total = data.get("total", 0)
        output = [f"### The Guardian 검색 결과: '{query}' (총 {total:,}건 중 {len(results_list)}건 표시)\n"]
        records = []

        for i, article in enumerate(results_list, 1):
            fields = article.get("fields", {})
            headline = fields.get("headline", article.get("webTitle", "제목 없음"))
            trail_text = fields.get("trailText", "요약 없음")
            trail_text = re.sub('<[^<]+?>', '', trail_text)
            trail_text = _html.unescape(trail_text).strip()

            a_url = article.get("webUrl", "")
            published = article.get("webPublicationDate", "")
            date = published[:10]
            section = article.get("sectionName", "")

            output.append(
                f"[{i}] {headline}\n"
                f"날짜: {date} | 섹션: {section}\n"
                f"링크: {a_url}\n"
                f"요약: {trail_text}\n"
                "--------------------------------------"
            )
            records.append({  # 레코드 통화
                "title": headline,
                "meta": " · ".join(x for x in [date, section] if x),
                "summary": trail_text if trail_text != "요약 없음" else "",
                "url": a_url,
                "section": section,          # R7 — meta 에 접힌 섹션의 구조 칸
                "published": published,      # 원천 발행 문자열(meta 의 날짜 = 앞 10자)
                **_iso_date_field(published),
            })

        return {"success": True, "message": "\n".join(output), "items": records, "count": len(records),
                **_selection(page_size, len(records), cut=total > len(records))}

    except Exception as e:
        # requests의 HTTPError에는 api-key가 들어간 전체 URL이 포함된다.
        # 상태 코드와 예외 종류만 보존하고 인증정보·요청 URL은 반환하지 않는다.
        status = getattr(getattr(e, "response", None), "status_code", None)
        message = (f"HTTP {status}" if status is not None else type(e).__name__)
        out = {"success": False, "error": f"The Guardian API 검색 오류: {message}", "items": []}
        if status is not None:
            out["status_code"] = status
        if status in (401, 403):
            out.update(reason="authentication_failed", hint="GUARDIAN_API_KEY의 유효성과 검색 API 이용 권한을 확인하세요.")
        return out


def _guardian_items(query: str, count: int = 30, *, days=0, errors=None) -> list:
    """가디언 기사 → 신문 items 통화(_search_guardian 의 신문용 투영).
    실패는 errors에 남기며 확보한 다른 원천의 행은 보존한다."""
    try:
        res = _search_guardian({"query": query, "count": min(count, 50), "days": days})  # clamp-ok: Guardian Open Platform page-size 상한 50
        if res.get("success") is False and errors is not None:
            errors.append({"source": "guardian", "query": query,
                           "error": res.get("error", "Guardian 검색 실패")})
        if isinstance(res, dict) and res.get("items"):
            # meta 는 원천 행의 표시 문자열을 다시 접지 않고 구조 칸(published·section)에서 조립한다
            # — 표시 결과는 옛 "The Guardian · {날짜} · {섹션}" 그대로(R7 칸 규약).
            return [{
                "title": r.get("title", ""),
                "meta": " · ".join(x for x in ["The Guardian", (r.get("published") or "")[:10],
                                               r.get("section", "")] if x),
                "summary": r.get("summary", ""),
                "url": r.get("url", ""), "link_label": "기사 보기",
                "source": "The Guardian",
                "section": r.get("section", ""),
                "published": r.get("published", ""),
                **_iso_date_field(r.get("date")),
            } for r in res["items"]]
    except Exception as e:
        if errors is not None:
            errors.append({"source": "guardian", "query": query,
                           "error": f"Guardian 결과 처리 실패: {type(e).__name__}"})
    return []


def _hn_items(query: str = "", count: int = 30, front_page: bool = False, days: int = 0) -> list:
    """Hacker News(Algolia API) → 신문 items 통화. 키 불요. points=주목도(편집장 hot 신호).
    front_page=현재 프론트페이지(핫토픽 analog), 아니면 story 키워드 검색. 수신 실패는 예외로 전달.
    url=외부 기사 우선(없으면 HN 토론), hn_url=HN 토론(댓글)은 항상 보존.
    date=게시일(ISO8601) — Algolia 가 주는 created_at 을 그대로 통과시킨다. 2026-08-20 신설:
    이 필드가 없어서 HN 결과에 신선도 하드룰을 적용할 방법이 아예 없었다(AI 동향 보고서
    2026-08-20 호가 15건을 통째로 버린 원인). days>0 이면 최근 N일로 서버측 제한."""
    import urllib.parse as _p
    try:
        n = min(max(count, 1), 50)  # clamp-ok: Guardian Open Platform page-size 상한 50
        # days>0 → Algolia created_at_i 필터. 미지정(0)=옛 동작 그대로(전체 기간 인기순).
        _since = ""
        try:
            _d = int(days or 0)
        except (TypeError, ValueError):
            _d = 0
        if _d > 0:
            import time as _t
            _since = f"created_at_i>{int(_t.time()) - _d * 86400}"
        if front_page:
            url = f"https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage={n}"
            if _since:
                url += "&numericFilters=" + _p.quote(_since)
        else:
            _nf = _p.quote(_since + ",points>5" if _since else "points>5")
            url = (f"https://hn.algolia.com/api/v1/search?query={_p.quote(query or '')}"
                   f"&tags=story&hitsPerPage={n}&numericFilters={_nf}")
        data = load_module("web_search_io").read_json(url)
        hits = data["hits"]
        if not isinstance(hits, list) or any(not isinstance(hit, dict) for hit in hits):
            raise ValueError("HN 응답 hits 형식 오류")
    except Exception as e:
        raise RuntimeError(f"HN 검색 실패: {e}") from e
    items = []
    for h in hits:
        oid = h.get("objectID", "")
        ext = h.get("url") or ""
        disc = f"https://news.ycombinator.com/item?id={oid}"
        pts, nc = h.get("points") or 0, h.get("num_comments") or 0
        _ca = h.get("created_at") or ""   # ISO8601 — 신선도 판정의 유일한 근거
        _dt = _ca[:10]
        dom = ""
        if ext:
            try:
                dom = _p.urlparse(ext).netloc.replace("www.", "")
            except Exception:
                dom = ""
        items.append({
            "title": h.get("title") or h.get("story_title") or "(제목 없음)",
            "meta": " · ".join(x for x in [f"▲{pts}", f"💬{nc}", dom or "news.ycombinator.com", _dt] if x),
            "summary": "",
            "date": _ca,             # 게시일 — 신선도 하드룰이 읽는 필드
            "url": ext or disc,      # 외부 기사 우선, 없으면 HN 토론
            "hn_url": disc,          # HN 토론(댓글) 항상 보존
            "link_label": "기사 보기",
            "points": pts,           # 편집장 hot 신호(gnews 의 ×N매체 대응)
            "comments": nc,          # R7 — meta 의 💬 댓글 수 구조 칸
            "domain": dom or "news.ycombinator.com",  # R7 — meta 의 기사 도메인 구조 칸
        })
    return items


def _hn_section(query="", count=30, front_page=False, days=0):
    try:
        items = _hn_items(query, count, front_page=front_page, days=days)
        return {"items": items, **_selection(min(max(count, 1), 50), len(items))}  # clamp-ok: _hn_items 가 원천에 건 상한 50 을 그대로 신고
    except Exception as exc:
        return {"items": [], "error": str(exc)}


_PERSPECTIVE_CACHE: dict = {}


def _load_perspective_core() -> str:
    """관점 코어(블로그 12년치의 증류, vault/위키/관점 코어.md) — 편집장의 개인 기준선.
    mtime 캐시. 없으면 빈 문자열 → 뉴스가치-only 폴백(신문은 항상 나옴).
    경로는 PERSPECTIVE_CORE_PATH 환경변수로 재지정 가능(이식성)."""
    global _PERSPECTIVE_CACHE
    path = os.environ.get("PERSPECTIVE_CORE_PATH") or expand_body_path(
        "~/Documents/iRepublic-Vault/위키/관점 코어.md")
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return ""
    if _PERSPECTIVE_CACHE.get("path") == path and _PERSPECTIVE_CACHE.get("mtime") == mtime:
        return _PERSPECTIVE_CACHE.get("text", "")
    try:
        text = Path(path).read_text(encoding="utf-8")
        text = re.sub(r"^---[\s\S]*?---\s*", "", text, count=1)   # frontmatter 제거
        _PERSPECTIVE_CACHE = {"path": path, "mtime": mtime, "text": text}
        return text
    except OSError:
        return ""


def _curate_sections_batch(secs: list, keep: int) -> list:
    """여러 섹션을 경량 AI '편집장' **1회 호출**로 선별. secs=[{topic, items}] →
    같은 순서의 [{"picks": 선별(role/why 부착), "rest": 나머지 풀(편집신문 대체 후보)}].

    편성(2026-07-11 관점 큐레이션): keep개를 세 슬롯으로 —
      hot     여러 매체가 다룬 사건(dedup 군집 ×N) = 세상과의 접점 유지
      delta   관점 코어(블로그 증류) 기준 *새 정보* — 입장 위반·확장/열린 질문/구체 단독.
              '이미 믿는 것' 재확인 금지 = 기준선 뺄셈(반버블)
      surface 섹션 지배 프레임과 결이 다른 이질 1건 의무(forager surface — 필터버블 반대힘)
    관점 코어 없으면 뉴스가치+surface 폴백. AI 실패 시 휴리스틱 pool[:keep] — 절대 빈 신문 없음."""
    if keep < 1:
        keep = 1
    pools = [_heuristic_dedup(s.get("items") or []) for s in secs]
    need_ai = [i for i, p in enumerate(pools) if len(p) > keep]

    def _fallback():
        return [{"picks": p[:keep], "rest": p[keep:]} for p in pools]

    if not need_ai:
        return _fallback()

    try:
        from consciousness_agent import oneshot_ai_call
        core = _load_perspective_core()
        blocks = []
        for i in need_ai:
            lines = []
            for j, it in enumerate(pools[i], 1):
                src = (it.get("meta") or "").split(" · ")[0].strip()
                line = f"{j}. {it.get('title', '')}"
                if src:
                    line += f" [{src}]"
                if it.get("sources", 1) > 1:
                    line += f" (×{it['sources']}매체)"      # gnews: 몇 매체가 다뤘나
                elif it.get("points"):
                    line += f" (▲{it['points']})"          # HN: 포인트 = 주목도
                lines.append(line)
            blocks.append(f"[섹션 {i}] 주제: {secs[i].get('topic', '')}\n" + "\n".join(lines))

        persp = ""
        delta_rule = ""
        if core:
            persp = (
                "\n독자의 관점 코어(그의 블로그 12년치의 증류 — 이미 믿는 것, 배격하는 프레임, 열린 질문):\n"
                "<관점>\n" + core + "\n</관점>\n"
            )
            delta_rule = (
                "- delta: 독자의 관점에 *가장 신선한 소수*. 그의 입장을 위반·확장하거나, 열린 질문에 닿거나,\n"
                "  추적 실타래의 실제 진전, 구체적 단독 사례. '이미 믿는 것'(끝난 일반론) 재확인은 금지.\n"
            )
        sys_prompt = (
            "너는 개인 신문의 편집장이다. 여러 섹션의 기사 제목 목록을 한 번에 받는다.\n"
            + persp +
            "★핵심: 역할은 *절대 문턱*이 아니라 *분포(곡선)*다. 섹션의 기사를 서로 비교해 상대적으로 등급을 매겨라 —\n"
            "'많은 기사가 관점에 관련 있다'가 아니라 '이 섹션에서 가장 신선한 게 무엇인가'를 가려라.\n"
            "목표 수(N)를 대략 이렇게 나눠라 (N=7 기준):\n"
            "- hot: 가장 널리 주목받은 중요 사건(여러 매체 ×N, 또는 HN 이면 ▲포인트 높음) 2~3개. **세상과의 접점이라 반드시 남긴다**(0개 금지).\n"
            + delta_rule +
            "  delta 는 2~3개까지만 — 실타래에 속한다고 다 delta 가 아니다. 널리 다뤄졌으면 hot 으로.\n"
            "- surface: 섹션의 지배적 흐름·프레임과 결이 다른 이질 기사 딱 1개(작게 다뤄졌어도). 의무.\n"
            "같은 사건의 중복 기사는 하나만. 기사를 새로 쓰거나 제목을 바꾸지 말고 번호로만 골라라.\n"
            '출력은 JSON 객체 하나만: {"0": [{"n": 3, "r": "hot", "w": "이유"}, ...], "2": [...]} '
            "— 키=섹션 번호, n=기사 번호, r=hot|delta|surface, w=고른 이유(25자 이내). 다른 말 금지."
        )
        prompt = f"섹션당 목표 기사 수: {keep}\n\n" + "\n\n".join(blocks)
        resp = oneshot_ai_call(prompt, system_prompt=sys_prompt, role="classify")
        m = re.search(r"\{[\s\S]*\}", resp or "")
        if not m:
            return _fallback()
        sel = json.loads(m.group(0))
        out = []
        for i, p in enumerate(pools):
            if i not in need_ai:
                out.append({"picks": p[:keep], "rest": p[keep:]})
                continue
            picked, used = [], set()
            for e in (sel.get(str(i)) or []):
                if isinstance(e, dict):
                    n, r, w = e.get("n"), e.get("r"), e.get("w")
                elif isinstance(e, int):            # 번호-만 응답도 수용(강건성)
                    n, r, w = e, None, None
                else:
                    continue
                if isinstance(n, int) and 1 <= n <= len(p) and n not in used:
                    used.add(n)
                    it = dict(p[n - 1])
                    if r in ("hot", "delta", "surface"):
                        it["role"] = r
                    if w:
                        it["why"] = str(w)[:60]
                    picked.append(it)
                if len(picked) >= keep:
                    break
            if not picked:
                out.append({"picks": p[:keep], "rest": p[keep:]})
            else:
                rest = [it for j, it in enumerate(p, 1) if j not in used]
                out.append({"picks": picked, "rest": rest})
        return out
    except Exception as e:
        print(f"[_curate_sections_batch] 경량 AI 편집 실패, 휴리스틱 폴백: {e}", file=sys.stderr)
        return _fallback()


def _parse_curate(tool_input: dict):
    """curate 파라미터 → 양의 정수 또는 None."""
    v = tool_input.get("curate")
    if v in (None, "", False):
        return None
    try:
        v = int(v)
        return v if v >= 1 else None
    except (TypeError, ValueError):
        return None


# ============== 사이트 런처 관련 함수 ==============

# 공개 기본 즐겨찾기 — sites.json(개인, .gitignore) 부재 시 첫 화면 시드. 개인정보 없음.
_DEFAULT_SITES = [
    {"name": "Hacker News", "url": "https://news.ycombinator.com/"},
    {"name": "Stratechery", "url": "https://stratechery.com/"},
    {"name": "Aeon", "url": "https://aeon.co/"},
    {"name": "Reddit r/LocalLLaMA", "url": "https://www.reddit.com/r/LocalLLaMA/"},
    {"name": "Lex Fridman (YouTube)", "url": "https://www.youtube.com/@lexfridman"},
    {"name": "GeekNews", "url": "https://news.hada.io/"},
    {"name": "GitHub", "url": "https://github.com/"},
    {"name": "Gemini", "url": "https://gemini.google.com/app"},
]


def launch_sites(action: str = "open_ui", name: str = None, url: str = None, project_path: str = ".") -> dict:
    """자주 가는 사이트 런처 및 관리"""
    sites_path = live_state_path(current_dir / "sites.json")

    # sites.json = 런타임 사용자 상태(개인 북마크, .gitignore — 개인 목록은 추적 밖).
    # 파일이 없으면 공개 기본값(_DEFAULT_SITES)으로 시작하고, 쓰기(add/remove)는 항상
    # sites.json 으로 영속한다 → 개인 즐겨찾기가 저장소로 새지 않는다.
    try:
        if sites_path.exists():
            with open(sites_path, "r", encoding="utf-8") as f:
                sites = json.load(f)
        else:
            sites = [dict(s) for s in _DEFAULT_SITES]
    except Exception as e:
        return {"success": False, "error": f"사이트 목록을 읽는 중 오류 발생: {e}"}

    if action == "list":
        # 구조화 반환 — 앱 계기(즐겨찾기)가 items[] 를 직접 렌더. message 는 에이전트/사람용.
        # 단일 통화: native 사이트 dict(name/url)를 그대로 items로.
        if not sites:
            return {"success": True, "items": [], "count": 0, "message": "등록된 사이트가 없습니다."}
        list_str = "\n".join([f"- {s['name']}: {s['url']}" for s in sites])
        return {"success": True, "items": sites, "count": len(sites),
                "message": f"현재 등록된 사이트 목록입니다:\n{list_str}"}

    elif action == "add":
        if not name or not url:
            return {"success": False, "error": "사이트 이름(name)과 URL(url)이 필요합니다."}
        sites.append({"name": name, "url": url})
        try:
            with open(sites_path, "w", encoding="utf-8") as f:
                json.dump(sites, f, ensure_ascii=False, indent=2)
            return {"success": True, "message": f"사이트가 추가되었습니다: {name} ({url})"}
        except Exception as e:
            return {"success": False, "error": f"저장 중 오류 발생: {e}"}

    elif action == "remove":
        if not name:
            return {"success": False, "error": "삭제할 사이트 이름(name)이 필요합니다."}
        new_sites = [s for s in sites if s["name"] != name]
        if len(new_sites) == len(sites):
            return {"success": False, "error": f"'{name}' 이름의 사이트를 찾을 수 없습니다."}
        try:
            with open(sites_path, "w", encoding="utf-8") as f:
                json.dump(new_sites, f, ensure_ascii=False, indent=2)
            return {"success": True, "message": f"사이트가 삭제되었습니다: {name}"}
        except Exception as e:
            return {"success": False, "error": f"저장 중 오류 발생: {e}"}

    elif action == "open_ui":
        if not sites:
            return {"success": False, "error": "등록된 사이트가 없습니다. 먼저 사이트를 추가해 주세요."}

        buttons_html = ""
        for site in sites:
            buttons_html += f"""
            <a href="{site['url']}" class="site-card" target="_blank">
                <div class="site-name">{site['name']}</div>
                <div class="site-url">{site['url']}</div>
            </a>"""

        html_content = f"""<!DOCTYPE html>
<html lang="ko">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>IndieBiz Launchpad</title>
    <style>
        body {{
            font-family: -apple-system, sans-serif;
            background-color: #f8f9fa;
            padding: 40px 20px;
            display: flex;
            flex-direction: column;
            align-items: center;
        }}
        h1 {{ color: #3d5a80; margin-bottom: 30px; }}
        .grid {{
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
            gap: 20px;
            width: 100%;
            max-width: 1000px;
        }}
        .site-card {{
            background: white;
            border-radius: 12px;
            padding: 20px;
            text-decoration: none;
            color: inherit;
            box-shadow: 0 4px 6px rgba(0,0,0,0.05);
            transition: all 0.2s ease;
            border: 1px solid rgba(0,0,0,0.05);
        }}
        .site-card:hover {{
            transform: translateY(-5px);
            box-shadow: 0 8px 15px rgba(0,0,0,0.1);
            border-color: #3d5a80;
        }}
        .site-name {{ font-size: 1.25rem; font-weight: 600; color: #3d5a80; margin-bottom: 8px; }}
        .site-url {{ font-size: 0.85rem; color: #6c757d; }}
    </style>
</head>
<body>
    <h1>IndieBiz Launchpad</h1>
    <div class="grid">{buttons_html}</div>
</body>
</html>"""

        out_dir = os.path.join(project_path, OUTPUTS_DIR)
        os.makedirs(out_dir, exist_ok=True)
        ui_path = os.path.join(out_dir, "launchpad.html")

        with open(ui_path, "w", encoding="utf-8") as f:
            f.write(html_content)

        webbrowser.open(f"file://{os.path.abspath(ui_path)}")
        return {"success": True, "message": f"런치패드 UI를 생성하고 브라우저에서 열었습니다: {os.path.abspath(ui_path)}"}

    return {"success": False, "error": f"알 수 없는 작업입니다: {action} (list/add/remove/open_ui)"}


# ============== 메인 핸들러 ==============

# [sense:http] op 디스패처 — 빌드 --check 가 ops.values 와 AST 로 대조한다(2026-09-05). 구현=tool_http.probe
def _http_head(tool_input):
    return load_module("tool_http").probe({**tool_input, "op": "head"})


def _http_body(tool_input):
    return load_module("tool_http").probe({**tool_input, "op": "body"})


def _crawl_content(tool_input, context):
    return _crawl_mode(tool_input, context, "content")


def _crawl_links(tool_input, context):
    return _crawl_mode(tool_input, context, "links")


def _crawl_metadata(tool_input, context):
    return _crawl_mode(tool_input, context, "metadata")


def _crawl_mode(tool_input, context, op):
    url = tool_input.get("url")
    if not url:
        return {"success": False, "items": [], "error": "URL이 제공되지 않았습니다."}
    result = load_module("tool_webcrawl").crawl_website(
        url, tool_input.get("max_length", 60000), op=op,
        refresh=tool_input.get("refresh", False), project_path=context.project_path,
        selector=tool_input.get("selector"), include_images=tool_input.get("include_images", False),
        image_offset=tool_input.get("image_offset", 0), image_limit=tool_input.get("image_limit", 4))
    if op == "content" and result.get("success") and result.get("text") and "items" not in result:
        result["items"] = _text_to_blocks(result.get("title"), result.get("text"))
    return result


_OP_DISPATCHERS = {"http_probe": {"head": _http_head, "body": _http_body},
                   "crawl_website": {"content": _crawl_content, "links": _crawl_links,
                                     "metadata": _crawl_metadata}}
_OP_DEFAULTS = {"http_probe": "head", "crawl_website": "content"}


def _naver_when_ddg_blocked(tool_input, out, project_path):
    """DuckDuckGo 가 이 기기를 봇 확인으로 막으면(폰의 HTML 경로) 같은 검색어를 네이버로 찾는다.
    포기하지도, 차단을 우회하지도 않는다 — 원천이 바뀐 사실은 결과에 그대로 적는다(2026-12-09)."""
    try:
        parsed = json.loads(out) if isinstance(out, str) else out
    except (TypeError, ValueError):
        return out
    if not isinstance(parsed, dict) or parsed.get("code") != "SOURCE_BLOCKED":
        return out
    from types import SimpleNamespace
    naver = execute({k: v for k, v in tool_input.items() if k not in ("source", "country")},
                    SimpleNamespace(tool_name="naver_search", project_path=project_path))
    try:
        result = json.loads(naver) if isinstance(naver, str) else naver
    except (TypeError, ValueError):
        return out
    if not isinstance(result, dict) or not result.get("success"):
        return out
    result["source_fallback"] = {"requested": "ddg", "used": "naver", "reason": parsed.get("error", "")}
    result["message"] = "DuckDuckGo 가 이 기기의 요청을 받지 않아 네이버로 검색했습니다."
    return format_json(result)


def _execute(tool_input: dict, context):
    """IndieBiz OS에서 도구를 호출할 때 실행되는 메인 핸들러 (ToolContext 기반 신규 시그니처)."""
    tool_name = context.tool_name
    project_path = context.project_path

    import principal
    if principal.current().kind == principal.KIND_MEMBER:
        member_web = load_module("member_web")
        if not member_web.owner_path(tool_name, tool_input):
            return format_json(member_web.execute(tool_name, tool_input))

    # 통합 검색 [sense:search]{source} — 2026-08-05 어휘 압축 (2): 검색 5액션(search_ddg/
    # search_naver/search_gnews/search_hn/search_guardian) → source 축 하나. 아래 소스별
    # 갈래(ddgs_search 등)는 내부 구현 — tool.json 에는 search 하나만 노출된다.
    if tool_name == "search":
        _SOURCE_TOOLS = {"ddg": "ddgs_search", "naver": "naver_search", "google": "google_search",
                         "gnews": "search_gnews", "hn": "search_hn",
                         "guardian": "search_guardian"}
        source = str(tool_input.get("source") or "ddg").strip().lower()
        inner = _SOURCE_TOOLS.get(source)
        if not inner:
            return format_json({"success": False,
                                "error": f"알 수 없는 source: {source} (가능: ddg/naver/google/gnews/hn/guardian)"})
        from types import SimpleNamespace
        # days 는 date 를 싣는 소스에서만 보장된다 — 묵살하지 말고 실행 전에 거절(2026-10-07, ep4327: gnews days:2 가 2022년 기사를 냈다).
        unsupported = _days_unsupported(tool_input, source)
        if unsupported:
            return format_json({"success": False, "items": [], "error": unsupported})
        # 배치 팬아웃은 소스 공통이다(2026-09-18, ep3854: naver·ddg 검색 26건을 한 건씩 호출 — queries 가 뉴스 소스에만 있었다).
        # gnews·hn 은 자기 배치가 헤드라인·편집장을 겸하므로 그대로 두고, 나머지 소스는 여기서 같은 계약으로 편다.
        if tool_input.get("queries") and source not in ("gnews", "hn", "google"):
            return format_json(_batch_search(tool_input, inner, source, project_path))
        out = execute(tool_input, SimpleNamespace(tool_name=inner, project_path=project_path))
        if source == "ddg":
            out = _naver_when_ddg_blocked(tool_input, out, project_path)
        return out

    # Google은 검색용 격리 세션에서 배치를 순차 실행한다(탭 경합·주체 문맥 손실 방지).
    elif tool_name == "google_search":
        return format_json(load_module("tool_google_search").search(tool_input, project_path))

    # DuckDuckGo 웹 검색 (search source:ddg 내부 갈래)
    elif tool_name == "ddgs_search":
        tool_ddgs = load_module("tool_ddgs_search")
        query = tool_input.get("query")
        count = tool_input.get("limit", tool_input.get("count", 5))
        country = tool_input.get("country", "kr-kr")
        return tool_ddgs.search_web(query, count, country)

    # 네이버 검색 (search source:naver 내부 갈래 — 구 web-kr 패키지 흡수)
    elif tool_name == "naver_search":
        tool_naver = load_module("tool_naver_search")
        result = tool_naver.search_naver(
            query=tool_input.get("query", ""),
            type=tool_input.get("type", "webkr"),
            display=tool_input.get("limit") or tool_input.get("count") or tool_input.get("display") or 5,
            sort=tool_input.get("sort", "sim"),
        )
        return format_json(result)

    # 가디언 아카이브 (search source:guardian 내부 갈래 — 구 study search_guardian 흡수)
    elif tool_name == "search_guardian":
        return format_json(_search_guardian(tool_input))

    # 웹페이지 크롤링
    elif tool_name == "crawl_website":
        op = tool_input.get("op", _OP_DEFAULTS["crawl_website"])
        if not isinstance(op, str) or op not in _OP_DISPATCHERS["crawl_website"]:
            return format_json({"success": False, "items": [], "error": "op은 content/links/metadata 중 하나여야 합니다."})
        try:
            return format_json(_OP_DISPATCHERS["crawl_website"][op](tool_input, context))
        except Exception as e:
            return format_json({"success": False, "error": str(e)})

    # RSS/Atom 피드 읽기 — [sense:feed]{url}. 구 sense:pew_research(URL 하드코딩 복합어)의
    # 일반화(2026-08-15) — 어떤 사이트의 피드든 항목 구조를 보존해 레코드 통화로.
    elif tool_name == "fetch_feed":
        return format_json(_fetch_feed(tool_input))

    # HTTP 탐침 — [sense:http]{op: head|get, url} (2026-09-05, curl 우회 41회를 문장으로). 구현=tool_http.py
    elif tool_name == "http_probe":
        op = str(tool_input.get("op") or _OP_DEFAULTS["http_probe"]).strip().lower()
        fn = _OP_DISPATCHERS["http_probe"].get(op)
        if fn is None:
            return format_json({"success": False, "items": [], "error": f"알 수 없는 op: {op} (가능: head/body)"})
        try:
            return format_json(fn(tool_input))
        except Exception as e:
            return format_json({"success": False, "items": [], "error": f"http 탐침 오류: {e}"})

    # Google News 검색 (search source:gnews 내부 갈래)
    elif tool_name == "search_gnews":
        def _news(**kwargs):
            days = _days_window(tool_input)
            if days:
                kwargs["days"] = days
            return search_gnews(**kwargs)

        # 배치 팬아웃(queries: 리스트/콤마·개행) — 각 검색어를 돌려 query 태그된 항목을 한 목록으로.
        # group 뷰(신문 섹션)·table:groupby 에 바로 먹인다. N-way 팬아웃을 액션 하나로(신문 계기용).
        _queries = tool_input.get("queries")
        if _queries:
            if isinstance(_queries, str):
                _queries = re.split(r"[,\n]", _queries)
            _queries = [str(q).strip() for q in _queries if str(q).strip()]
            if not _queries:
                return format_json({"success": False, "error": "검색어(queries)가 비었습니다."})
            _count = tool_input.get("limit", tool_input.get("count", 10))
            _lang = tool_input.get("language", "auto")
            _curate = _parse_curate(tool_input)
            # curate 시 오버페치(약 3배)해 섹션별 dedup 후 빈 자리 자동 채움
            _fetch = 100 if _curate else _count   # 편집장은 넓게 보고 좁게 뽑는다 — GET 1회라 공짜

            def _dl(q):
                if _lang != "auto":
                    return _lang
                kc = sum(1 for c in q if '가' <= c <= '힣' or 'ㄱ' <= c <= 'ㆎ')
                return "ko" if kc > len(q) * 0.2 else "en"

            # RSS 병렬 페치(키워드당 GET 1회) + 경량 AI 일괄 편집(전 섹션 1회 호출) —
            # 직렬 (RSS+AI)×N 루프가 신문 조립을 느리게 하던 것을 해소(2026-07-11).
            def _to_items(res, tag):
                # 행 조립은 단일 생성자 _gnews_item 한 벌 (date 포함, 2026-08-28)
                section = {"items": [_gnews_item(r, tag) for r in (res.get("results") or [])],
                           "truncations": res.get("truncations")}
                if not res.get("success"):
                    section["error"] = res.get("error") or "뉴스 검색 실패"
                return section

            _sources = str(tool_input.get("sources") or "gnews,guardian")

            def _fetch_section_items(q):
                lang = _dl(q)
                section = _to_items(_news(query=q, count=_fetch, language=lang), q)
                # 가디언 합류: curate(신문 편성) + 영어 키워드일 때만 — 한국어 질의는 가디언 코퍼스에 없음
                if _curate and "guardian" in _sources and lang == "en":
                    failures = []
                    section["items"] += [{**g, "query": q} for g in _guardian_items(
                        q, 30, days=_days_window(tool_input), errors=failures)]
                    if failures:
                        section["source_errors"] = failures
                        section["error"] = " / ".join(filter(None, [section.get("error"), failures[0]["error"]]))
                return section

            jobs = []  # (섹션명, items thunk) — 오늘의 핫토픽은 맨 앞 섹션(원격/폰 신문 파리티)
            if tool_input.get("headlines") in (True, "true", "True", 1, "1"):
                jobs.append(("오늘의 핫토픽", lambda: _to_items(_news(
                    count=_fetch, language=(_lang if _lang != "auto" else "ko"), headlines=True), "오늘의 핫토픽")))
            for q in _queries:
                jobs.append((q, (lambda qq: (lambda: _fetch_section_items(qq)))(q)))
            fetched = _fetch_sections(jobs)
            secs = [{"topic": jobs[i][0], **fetched[i]} for i in range(len(jobs))]
            curated = _curate_sections_batch(secs, _curate) if _curate else None

            all_items, pool_rest, sections = [], [], []
            for i in range(len(secs)):
                items = curated[i]["picks"] if curated else secs[i]["items"]
                if curated:
                    pool_rest.extend(curated[i]["rest"])
                all_items.extend(items)
                sections.append({"query": jobs[i][0], "count": len(items)})
            resp = {"success": True, "queries": _queries, "count": len(all_items),
                    "sections": sections, "items": all_items, "_display": {"group_by": "query"}, **_batch_selection(secs)}
            errors = [{"query": sec["topic"], "error": sec["error"],
                       **({"source_errors": sec["source_errors"]} if sec.get("source_errors") else {})}
                      for sec in secs if sec.get("error")]
            if errors:
                resp.update(success=False, errors=errors, error=f"뉴스 검색 {len(errors)}개 실패; 다른 검색 결과는 items에 보존")
            if curated:
                resp["pool"] = pool_rest   # 편집장이 안 뽑은 나머지(query 태그로 섹션 구분) — 편집신문 대체 후보
                resp["perspective"] = bool(_load_perspective_core())  # 관점 코어 반영 여부 — silent 폴백을 UI에 노출
            return format_json(resp)

        # 오늘의 핫토픽 — 키워드 없는 톱 헤드라인을 curate가 군집·랭킹(중복 많이 다뤄진=핫)
        if tool_input.get("headlines") in (True, "true", "True", 1, "1"):
            language = tool_input.get("language", "ko")
            if language == "auto":
                language = "ko"
            _curate = _parse_curate(tool_input)
            _fetch = 100 if _curate else tool_input.get("limit", tool_input.get("count", 12))   # 헤드라인 피드는 실제 최대 ~34
            result = _news(count=_fetch, language=language, headlines=True)
            if isinstance(result, dict) and isinstance(result.get("results"), list):
                result["items"] = [_gnews_item(r, "오늘의 핫토픽") for r in result["results"]]
                if _curate:
                    cr = _curate_sections_batch([{"topic": "오늘의 핫토픽", "items": result["items"]}], _curate)[0]
                    result["items"], result["pool"] = cr["picks"], cr["rest"]
                    result["count"] = len(result["items"])
                    result["perspective"] = bool(_load_perspective_core())
            return format_json(result)

        query = tool_input.get("query", "")
        if not query:
            return format_json({"success": False, "error": "검색어(query 또는 queries)가 필요합니다."})

        # 언어 자동 감지: 명시적 지정이 없으면 쿼리에서 판단
        language = tool_input.get("language", "auto")
        if language == "auto":
            korean_chars = sum(1 for c in query if '\uac00' <= c <= '\ud7a3' or '\u3131' <= c <= '\u318e')
            language = "ko" if korean_chars > len(query) * 0.2 else "en"

        _curate = _parse_curate(tool_input)
        _fetch = 100 if _curate else tool_input.get("limit", tool_input.get("count", 10))   # 편집장은 넓게 보고 좁게 뽑는다
        result = _news(
            query=query,
            count=_fetch,
            language=language
        )
        if isinstance(result, dict) and isinstance(result.get("results"), list):
            # 단일 통화 items — 행 조립은 _gnews_item 한 벌 (date 포함, 2026-08-28)
            result["items"] = [_gnews_item(r, query) for r in result["results"]]
            if _curate:
                # 가디언 합류(영어 키워드): 실패와 확보한 gnews 행을 함께 보존
                if "guardian" in str(tool_input.get("sources") or "gnews,guardian") and language == "en":
                    failures = []
                    result["items"] += [{**g, "query": query} for g in _guardian_items(
                        query, 30, days=_days_window(tool_input), errors=failures)]
                    if failures:
                        result.update(success=False, errors=failures,
                                      error="Guardian 검색 실패; 확보한 뉴스는 items에 보존")
                cr = _curate_sections_batch([{"topic": query, "items": result["items"]}], _curate)[0]
                result["items"], result["pool"] = cr["picks"], cr["rest"]
                result["count"] = len(result["items"])
                result["perspective"] = bool(_load_perspective_core())
        return format_json(result)

    # Hacker News (search source:hn 내부 갈래) — gnews 와 형제. HN 전용 신문 판용. 편집장·관점 필터 공유.
    elif tool_name == "search_hn":
        _curate = _parse_curate(tool_input)
        _fetch = 100 if _curate else tool_input.get("limit", tool_input.get("count", 15))
        _days = tool_input.get("days") or 0   # 최근 N일 제한(미지정=전체 기간 인기순)
        _front = tool_input.get("headlines") in (True, "true", "True", 1, "1") or \
                 tool_input.get("front_page") in (True, "true", "True", 1, "1")

        _queries = tool_input.get("queries")
        if _queries:
            if isinstance(_queries, str):
                _queries = re.split(r"[,\n]", _queries)
            _queries = [str(q).strip() for q in _queries if str(q).strip()]
            if not _queries:
                return format_json({"success": False, "error": "검색어(queries)가 비었습니다."})
            jobs = []  # (섹션명, fetch thunk) — front_page 는 맨 앞(핫토픽 analog)
            if _front:
                jobs.append(("HN 프론트페이지", lambda: _hn_section(count=_fetch, front_page=True, days=_days)))
            for q in _queries:
                jobs.append((q, (lambda qq: (lambda: _hn_section(qq, _fetch, days=_days)))(q)))
            fetched = _fetch_sections(jobs)
            secs = [{"topic": jobs[i][0],
                     **fetched[i],
                     "items": [{**it, "query": jobs[i][0]} for it in fetched[i]["items"]]} for i in range(len(jobs))]
            curated = _curate_sections_batch(secs, _curate) if _curate else None
            all_items, pool_rest, sections = [], [], []
            for i in range(len(secs)):
                items = curated[i]["picks"] if curated else secs[i]["items"]
                if curated:
                    pool_rest.extend(curated[i]["rest"])
                all_items.extend(items)
                sections.append({"query": jobs[i][0], "count": len(items)})
            resp = {"success": True, "queries": _queries, "count": len(all_items),
                    "sections": sections, "items": all_items, "_display": {"group_by": "query"}, **_batch_selection(secs)}
            errors = [{"query": sec["topic"], "error": sec["error"]}
                      for sec in secs if sec.get("error")]
            if errors:
                resp.update(success=False, errors=errors,
                            error=f"HN 검색 {len(errors)}개 실패; 다른 검색 결과는 items에 보존")
            if curated:
                resp["pool"] = pool_rest
                resp["perspective"] = bool(_load_perspective_core())
            return format_json(resp)

        topic = "HN 프론트페이지" if _front else tool_input.get("query", "")
        if not _front and not topic:
            return format_json({"success": False, "error": "검색어(query/queries) 또는 headlines 가 필요합니다."})
        section = _hn_section("" if _front else topic, _fetch, front_page=_front, days=_days)
        if section.get("error"):
            return format_json({"success": False, "query": topic, "count": 0,
                                "items": [], "error": section["error"]})
        items = [{**it, "query": topic} for it in section["items"]]
        resp = {"success": True, "query": topic, "count": len(items), "items": items,
                **{k: section[k] for k in ("truncations",) if k in section}}
        if _curate:
            cr = _curate_sections_batch([{"topic": topic, "items": items}], _curate)[0]
            resp["items"], resp["pool"] = cr["picks"], cr["rest"]
            resp["count"] = len(resp["items"])
            resp["perspective"] = bool(_load_perspective_core())
        return format_json(resp)

    # 사이트 런처
    elif tool_name == "launch_sites":
        action = tool_input.get("op") or tool_input.get("action", "open_ui")   # ⑩ 주 키 op(옛 action 은 별칭)
        name = tool_input.get("name")
        url = tool_input.get("url")
        return launch_sites(action, name, url, project_path)

    else:
        return format_json({
            "success": False,
            "error": f"Unknown tool: {tool_name}"
        })


def execute(tool_input: dict, context):
    result = _execute(tool_input, context)
    if context.tool_name == "search":
        if _parse_curate(tool_input):
            value = json.loads(result) if isinstance(result, str) else result
            if isinstance(value, dict) and value.get("pool"):
                # 편집장이 고른 행만 items 에 있다 — 안 뽑은 나머지는 pool.
                value["truncations"] = [*(value.get("truncations") or []), {
                    "scope": "selection", "source": "search", "unit": "results", "reason": "curate",
                    "retained": len(value.get("items") or []), "total": len(value.get("items") or []) + len(value["pool"])}]
                result = format_json(value) if isinstance(result, str) else value
        if _days_window(tool_input):
            value = json.loads(result) if isinstance(result, str) else result
            if isinstance(value, dict):
                value = _apply_days(tool_input, value)
                result = format_json(value) if isinstance(result, str) else value
        notes = load_module("web_search_io").query_notes(tool_input)
        if notes:
            value = json.loads(result) if isinstance(result, str) else result
            if isinstance(value, dict):
                # 긴 검색 결과 뒤에 묻히지 않게 짧은 경고·수정 후보부터 표시한다.
                # 경고는 검색 실패가 아니며 원 질의·결과·기존 원천 경고를 보존한다.
                warning = (f"검색어 {len(notes)}개에 site:가 아닌 표기가 있습니다. "
                           "도메인 제한을 의도했다면 query_notes의 수정 후보와 실제 주소를 확인하세요.")
                if value.get('warning'):
                    warning += ' ' + str(value['warning'])
                value = {"warning": warning, "query_notes": notes,
                         **{k: v for k, v in value.items() if k not in {'warning', 'query_notes'}}}
                return format_json(value) if isinstance(result, str) else value
    return result
