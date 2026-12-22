import itertools
from concurrent.futures import ThreadPoolExecutor
import os
from common.currency import bounded_selection
from common.pkg_utils import load_singleton
import time
import threading
import json
import requests
import feedparser
import xml.etree.ElementTree as ET
import html
import re
from typing import Optional

# 2026-06-03 학술 논문 어휘 통합 — search_openalex/arxiv/pubmed/semantic + download_arxiv/pubmed
# → [sense:paper]{op: search|download, source}. op 키만 _OP_DISPATCHERS(소스는 파라미터).
# 2026-06-22 국회도서관 국가학술정보(nanet) — paper source:nanet(학위논문·국내학술) + researcher(연구자·공저자)
# 개체 식별·세계은행 통계는 독립 묶음으로 이관(2026-09-13).
# op 분기 = 파일 끝 _OP_DISPATCHERS 진짜 함수 테이블 (--check 가 AST 로 키 정확 비교).
_OP_DEFAULTS = {"paper_op": "search", "researcher_op": "find"}

# arXiv 예의(politeness) 규약 — export API 는 과부하·과속 요청에 **503** 을 돌려준다.
# 우리는 그동안 UA 도 안 밝히고(기본 python-requests) 재시도도 없이 단발 호출 후
# raise_for_status() 로 즉사했다 → 503 한 번이면 그 호의 논문 채널이 통째로 죽고,
# 보고서엔 "arXiv 장애, 우리 쪽 문제 아님"으로 적혔다(2026-08-12 호). 근거가 없던 단정이다.
# 연락처(공손한 UA 규약)는 몸의 명사가 아니다 — INDIEBIZ_CONTACT_EMAIL 이 있을 때만 붙인다.
# OpenAlex 인증은 선택 사항이다. study 패키지 전체의 필수 키(needs_key)와 구분한다.
_OPTIONAL_OPENALEX_KEY_ENV = "OPENALEX_API_KEY"
_CONTACT = os.environ.get("INDIEBIZ_CONTACT_EMAIL", "").strip()
_ARXIV_UA = "indiebizOS/1.0 (personal research agent" + (f"; mailto:{_CONTACT}" if _CONTACT else "") + ")"


def _polite_get(url: str, params: Optional[dict] = None, timeout: int = 20, tries: int = 3,
                max_wait: float = 10.0, get=None, deadline=None, headers=None):
    """공개 학술 API 요청 — 설명형 UA + 429/5xx 백오프 재시도. 마지막 응답을 그대로 돌려준다.
    대기 = Retry-After(초) 가 있으면 그것, 없으면 3s·6s·9s…, 어느 쪽이든 max_wait 상한
    (호출자 타임아웃 안에 끝나야 한다 — 골든 파이프 1호 45s)."""
    get = get or requests.get
    headers = {"User-Agent": _ARXIV_UA, **(headers or {})}
    last = None
    for attempt in range(tries):
        last = get(url, params=params, headers=headers, timeout=timeout)
        if getattr(last, "status_code", 200) not in (429, 500, 502, 503, 504):
            return last
        if attempt < tries - 1:
            wait = 3.0 * (attempt + 1)
            try:
                wait = float(last.headers.get("Retry-After", wait))
            except (TypeError, ValueError, AttributeError):
                pass
            wait = max(0.0, min(wait, max_wait))
            if deadline is not None and time.monotonic() + wait >= deadline:
                break
            time.sleep(wait)
    return last


# NCBI E-utilities 는 열쇠 없이 초당 3회까지다. PubMed 검색 한 번이 세 번 부르므로(esearch·
# esummary·elink) 검색 둘만 겹쳐도 429 가 났다(긴문장 55회차: 함께 부른 10건 중 7건 실패).
# 프로세스 전체에서 호출 사이를 띄우고, 그래도 429/5xx 면 _polite_get 이 물러났다 다시 부른다.
_EUTILS_INTERVAL = 0.34
_EUTILS_LOCK = threading.Lock()
_EUTILS_NEXT = [0.0]


def _eutils_get(url: str, params=None, timeout: int = 15):
    with _EUTILS_LOCK:
        wait = _EUTILS_NEXT[0] - time.monotonic()
        _EUTILS_NEXT[0] = max(_EUTILS_NEXT[0], time.monotonic()) + _EUTILS_INTERVAL
    if wait > 0:
        time.sleep(wait)
    return _polite_get(url, params=params, timeout=timeout)


def _arxiv_get(url: str, timeout: int = 20, tries: int = 3):
    """검색·다운로드 메타 조회·재시도 모두 같은 프로세스의 API 간격을 쓴다."""
    gate = load_singleton(__file__, "study_arxiv_gate")
    deadline = time.monotonic() + 45.0

    def get(url, **kwargs):
        return gate.request(requests.get, url, deadline, **kwargs)

    return _polite_get(url, timeout=timeout, tries=tries, get=get, deadline=deadline)


# arXiv 는 all:AND 결합에서 불용어(the·of·in…)와 구두점 붙은 낱말을 0건으로 돌린다 — 제목을 그대로 넣으면
# 전부 0건 success(63회차 L63-2 실측: 제목 9건 전부 0, 불용어 제거 뒤 20건). 질의 문법을 쓴 입력은 손대지 않는다.
_ARXIV_STOPWORDS = frozenset(
    "a an the of in on at to for and or vs versus is are be with by from as how what which your our this that "
    "into than more its it do does can".split())


def _arxiv_search_expression(query: str) -> str:
    query = (query or "").strip()
    if re.search(r"\b(?:ti|au|abs|co|jr|cat|rn|id|all):|\b(?:AND|OR|ANDNOT)\b", query):
        return f"({query})"
    terms = []
    for term in re.findall(r'"[^"\n]+"|\S+', query):
        if term.startswith('"'):
            terms.append(term)
            continue
        word = re.sub(r"[^\w\-]", "", term)
        if word and word.lower() not in _ARXIV_STOPWORDS:
            terms.append(word)
    if not terms:
        terms = [t for t in re.findall(r'"[^"\n]+"|\S+', query)]
    return " AND ".join(f"all:{term}" for term in terms)


def _search_arxiv(tool_input: dict) -> str:
    """arXiv 프리프린트 검색 — arxiv 라이브러리 대신 Atom API(https) 직접 호출.
    arxiv 4.x 는 lxml(네이티브)→Chaquopy 불가, 1.4.x 는 http→301 실패. requests+feedparser(폰·맥 공통,
    순수파이썬)로 직접 호출해 라이브러리 의존 제거 + 양쪽 몸에서 동일 작동(이식 가능)."""
    import urllib.parse
    query = tool_input.get("query", "")
    max_results = tool_input.get("limit", tool_input.get("max_results", 5))
    # 연도 범위 = 제출일 범위 질의, 최신순 = submittedDate 정렬(77회차 B77-1 — 예전엔 둘 다 조용히 버렸다).
    # open_access 는 arXiv 전부가 공개라 거를 것이 없다.
    lo, hi = _year_range(tool_input)
    search = _arxiv_search_expression(query)
    if lo is not None or hi is not None:
        search += f" AND submittedDate:[{lo or 1991}01010000 TO {hi or 9999}12312359]"
    sort = "submittedDate" if tool_input.get("sort_by") == "recent" else "relevance"
    url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode({
        "search_query": search, "start": 0, "max_results": max_results,
        "sortBy": sort, "sortOrder": "descending"})
    r = _arxiv_get(url)
    r.raise_for_status()
    feed = feedparser.parse(r.text)
    if feed.get("bozo") or not feed.get("version"):
        return {"success": False, "items": [], "error": "arXiv 피드 파싱 실패"}
    errors = [e for e in feed.entries if "/api/errors" in e.get("id", "")]
    if errors:
        return {"success": False, "items": [],
                "error": "arXiv 검색 오류: " + str(errors[0].get("summary", "잘못된 검색 요청"))}
    lines, items = [], []
    for e in feed.entries:
        aid = (e.get("id", "") or "").split("/")[-1]
        title = (e.get("title", "") or "").strip()
        authors = ", ".join(a.get("name", "") for a in e.get("authors", []))
        published = (e.get("published", "") or "")[:10]
        summary = (e.get("summary", "") or "").strip().replace("\n", " ")[:200]
        lines.append(
            f"Title: {title}\nArXiv ID: {aid}\nAuthors: {authors}\n"
            f"Published: {published}\nSummary: {summary}...\n"
            "--------------------------------------"
        )
        items.append({  # 레코드 통화 — message(사람용 문자열)와 함께 반환
            "title": title,
            "meta": " · ".join(x for x in [authors, published] if x),
            "summary": summary,
            "url": f"https://arxiv.org/abs/{aid}",
            "link_label": "논문 보기",
            # 표시 칸에 접은 값의 구조 칸(R7, 77회차 F77-1) — 연도순·저자 필터가 meta 쪼개기가 되지 않게
            "authors": authors, "published": published or None,
            "year": int(published[:4]) if published[:4].isdigit() else None,
            "arxiv_id": aid or None, "paper_id": _paper_key(arxiv_id=aid),
            # arXiv 는 저자 식별자를 주지 않는다 — 이름을 식별자로 대신 쓰지 않는다.
            "author_refs": [{"id": None, "name": a.get("name", ""), "order": n}
                            for n, a in enumerate(e.get("authors", []), 1)],
        })
    if not items:
        return {"items": [], "message": "No papers found for the given query."}
    # ★string-반환 변형: 포맷 문자열은 message로, 구조는 records 통화로 둘 다 노출(비파괴 + 조합 가능).
    return {"success": True, "message": "\n".join(lines), "items": items, "count": len(items)}


def _plain_filename(filename):
    """내려받을 파일 이름 — 받는 폴더 안의 이름만 받는다(경로·상위 폴더 표기는 거절)."""
    name = str(filename)
    if not name or name in (".", "..") or name != os.path.basename(name) or "\\" in name or "\x00" in name:
        raise ValueError(f"filename 은 폴더 없이 파일 이름만 적습니다: {filename!r}")
    return name


def _download_arxiv_pdf(tool_input: dict, context) -> str:
    """arXiv 논문 PDF 다운로드 — Atom API 로 메타 조회 후 pdf URL 을 requests 로 받음(폰·맥 공통)."""
    import urllib.parse
    arxiv_id = tool_input.get("arxiv_id") or tool_input.get("id")
    if not arxiv_id:
        return {"success": False, "error": "arxiv_id가 필요합니다."}
    filename = tool_input.get("filename")
    if filename:
        try:
            filename = _plain_filename(filename)
        except ValueError as exc:
            return {"success": False, "error": str(exc)}
    download_dir = context.resolve_path("papers")
    os.makedirs(download_dir, exist_ok=True)
    meta_url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode({"id_list": arxiv_id, "max_results": 1})
    r = _arxiv_get(meta_url)
    r.raise_for_status()
    feed = feedparser.parse(r.text)
    if not feed.entries:
        return {"success": False, "error": f"Could not find paper with ID: {arxiv_id}"}
    entry = feed.entries[0]
    title = (entry.get("title", arxiv_id) or arxiv_id).strip()
    pdf_url = None
    for link in entry.get("links", []):
        if link.get("type") == "application/pdf" or link.get("title") == "pdf":
            pdf_url = link.get("href")
            break
    if not pdf_url:
        pdf_url = f"https://arxiv.org/pdf/{arxiv_id}"
    if not filename:
        filename = "".join([c if c.isalnum() else "_" for c in title]) + ".pdf"
    path = os.path.join(download_dir, filename)
    pr = requests.get(pdf_url, timeout=60)
    pr.raise_for_status()
    with open(path, "wb") as f:
        f.write(pr.content)
    return {"success": True, "message": f"Paper '{title}' downloaded successfully to: {path}", "path": path}


def _param_support() -> dict:
    """[sense:paper] 원천별 선택 인자 표 — ibl_actions.yaml `param_support` 한 벌.

    같은 표를 판본 2 계약 생성기가 조건부 계약(금지 인자·허용 값)으로 투영하므로 check 와 실행이
    한 판정을 쓴다(상상훈련 77회차 B77-1 — 핸들러 안 사본 표는 check 가 몰라 침묵했다)."""
    import yaml
    from pathlib import Path
    data = yaml.safe_load((Path(__file__).with_name("ibl_actions.yaml")).read_text(encoding="utf-8"))
    return data["actions"]["paper"]["param_support"]


def _paper_key(doi=None, arxiv_id=None, openalex_id=None, pmid=None):
    """논문 하나의 식별자 — 원천이 달라도 같은 논문이면 같은 글자(DOI 우선). 없으면 None: 제목으로 대신하지 않는다."""
    doi = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", str(doi or "").strip(), flags=re.IGNORECASE).lower()
    if doi:
        return doi
    if arxiv_id:    # arXiv 는 모든 논문에 이 DOI 를 등록한다. 판(v2)은 같은 논문이다.
        return "10.48550/arxiv." + re.sub(r"v\d+$", "", str(arxiv_id).strip().lower())
    if openalex_id:
        return str(openalex_id).rstrip("/").rsplit("/", 1)[-1]
    return f"pmid:{pmid}" if pmid else None


def _id_list(value, key, limit=5000):
    """paper_id·author_id 인자 — 하나 또는 목록. OpenAlex 는 한 필터에 50개까지를 | 로 받는다(넘으면 나눠 묻는다)."""
    values = value if isinstance(value, (list, tuple)) else [value]
    out = list(dict.fromkeys(str(v).strip() for v in values if v not in (None, "") and str(v).strip()))
    if any("|" in v or "," in v for v in out):
        raise ValueError(f"{key} 에 여러 개를 넘길 때는 목록으로 쓰세요: {key}:[\"…\",\"…\"]")
    if len(out) > limit:
        raise ValueError(f"{key} 는 한 번에 {limit}개까지입니다(받은 {len(out)}개). 나누어 부르세요.")
    return out


def _asked_paper(p):
    """물은 글자 → (OpenAlex 필터 이름, 그 값). 같은 논문을 부르는 여러 꼴을 원천이 아는 꼴로."""
    if p.startswith("pmid:"):
        return "pmid", p[5:]
    if re.fullmatch(r"(https?://openalex\.org/)?W\d+", p):
        return "openalex", p.rsplit("/", 1)[-1]
    if "10." in p:
        return "doi", _paper_key(doi=p)
    if re.fullmatch(r"(\d{4}\.\d{4,5}|[a-z\-.]+/\d{7})(v\d+)?", p, re.IGNORECASE):
        return "doi", _paper_key(arxiv_id=p)
    raise ValueError("paper_id 는 DOI(10.…), arXiv 번호(2301.07041), OpenAlex 논문 번호(W…) 입니다.")


def _paper_filters(asked):
    """[(필터 이름, 값)] → 한 필터에 50개까지 담은 요청들."""
    out = []
    for name in ("openalex", "doi", "pmid"):
        ids = list(dict.fromkeys(v for n, v in asked if n == name))
        out += [f"{name}:" + "|".join(ids[i:i + 50]) for i in range(0, len(ids), 50)]
    return out


def _work_names(work):
    """OpenAlex 논문 하나 → (원천이 아는 이름들, 이 도구의 paper_id)."""
    ident = str(work.get("id") or "").rsplit("/", 1)[-1]
    doi, pmid = _paper_key(doi=work.get("doi")), str((work.get("ids") or {}).get("pmid") or "").rstrip("/").rsplit("/", 1)[-1]
    return {("openalex", ident), ("doi", doi), ("pmid", pmid)}, _paper_key(doi, openalex_id=ident)


def _openalex_identified(tool_input, works, whole, fetch):
    """물은 번호를 원천이 알아보았는가 — {인자: {물은 글자: 결과에 쓰는 식별자 | null}}. null = 그런 것이 없다.

    물은 그대로 결과에 나온 것은 적지 않는다. 다른 조건(연도·저자 등) 때문에 안 나온 것과 원천에 없는 것은
    다르므로 그때는 번호만으로 다시 묻는다. 그래도 모르면 적지 않는다 — 0건을 "없다"로 말하지 않기 위해서다.
    """
    out = {}
    papers, authors = _id_list(tool_input.get("paper_id"), "paper_id"), _id_list(tool_input.get("author_id"), "author_id")
    others = any(tool_input.get(k) not in (None, "", False) for k in ("query", "year", "year_from", "year_to", "open_access"))
    if papers:
        asked, table = {p: _asked_paper(p) for p in papers}, {}
        learn = lambda found: table.update({n: key for w in found for names, key in [_work_names(w)] for n in names})
        learn(works)
        if len(papers) == len(works) == 1:      # 합쳐진 옛 번호로 물으면 원천은 새 번호로 답한다.
            table.setdefault(asked[papers[0]], _work_names(works[0])[1])
        sure = whole and not others and not authors
        left = [a for a in dict.fromkeys(asked.values()) if a not in table]
        if left and not sure:
            pages = [fetch("https://api.openalex.org/works", {"filter": part, "select": "id,doi,ids", "per-page": 200})
                     for part in _paper_filters(left[:200])]
            learn(w for data, _ in pages if data for w in data["results"])
            sure = len(left) <= 200 and not any(failure for _, failure in pages)
        shown = {_work_names(w)[1] for w in works}
        out["paper_id"] = {p: table.get(a) for p, a in asked.items() if (a in table or sure) and not (table.get(a) == p and p in shown)}
    if authors:
        refs = {str((a.get("author") or {}).get("id") or "").rsplit("/", 1)[-1] for w in works for a in w.get("authorships") or []}
        short = {a: a.rsplit("/", 1)[-1] for a in authors if not a.startswith("s2:")}
        left = [s for s in dict.fromkeys(short.values()) if s not in refs]
        known, sure = set(refs), whole and not others and not papers and not works
        if left and not sure and len(left) <= 50:       # 많으면 묻지 않는다 — 몸이 지난 관측에서 찾는다.
            data, failure = fetch("https://api.openalex.org/authors", {"filter": "openalex:" + "|".join(left), "select": "id", "per-page": 200})
            known |= {str(a.get("id") or "").rsplit("/", 1)[-1] for a in (data or {}).get("results", [])}
            sure = not failure
        out["author_id"] = {a: s if s in known else None for a, s in short.items()
                            if (s in known or sure) and not (a == s and s in refs)}
    return {k: v for k, v in out.items() if v}


def _openalex_id_filter(tool_input):
    """식별자 조회의 필터들 — 하나가 요청 하나다."""
    groups = []
    papers = _id_list(tool_input.get("paper_id"), "paper_id")
    parts = lambda name, ids: [name + "|".join(ids[i:i + 50]) for i in range(0, len(ids), 50)]
    if papers:
        groups.append(_paper_filters([_asked_paper(p) for p in papers]))
    authors = _id_list(tool_input.get("author_id"), "author_id")
    # 같은 사람으로 확인된 다른 원천의 번호는 이 원천이 모르는 말이다 — 아는 번호가 하나라도 있으면 그것으로 묻는다.
    authors = [a for a in authors if not a.startswith("s2:")] or authors
    if authors:
        short = [a.rsplit("/", 1)[-1] for a in authors]
        if any(not re.fullmatch(r"A\d+", a) for a in short):
            raise ValueError("author_id 는 author_refs[].id 의 OpenAlex 저자 번호(A…)입니다. 이름은 query 로 찾으세요.")
        groups.append(parts("author.id:", short))
    return [",".join(one) for one in itertools.product(*groups)] if groups else []


def _year_range(tool_input: dict):
    """year(정확)·year_from·year_to → (하한, 상한) 정수. 없으면 None. 숫자가 아니면 ValueError."""
    def as_year(key):
        v = tool_input.get(key)
        if v in (None, ""):
            return None
        if isinstance(v, bool) or not str(v).strip().isdigit():
            raise ValueError(f"{key} 는 연도 정수입니다: {v!r}")
        return int(str(v).strip())
    exact, lo, hi = as_year("year"), as_year("year_from"), as_year("year_to")
    if exact is not None:
        lo, hi = max(lo or exact, exact), min(hi or exact, exact)
    if lo is not None and hi is not None and lo > hi:
        raise ValueError(f"연도 범위가 비었습니다: {lo} > {hi}")
    return lo, hi


def _paper_search(tool_input: dict, context) -> str:
    """[sense:paper]{op:search, source} — 학술 논문 검색."""
    support = _param_support()
    source = str(tool_input.get("source") or support["default"]).strip().lower()
    canon = (support.get("aliases") or {}).get(source, source)
    accepted = (support.get("values") or {}).get(canon)
    if accepted is None:
        names = sorted(set(support["values"]) | set(support.get("aliases") or {}))
        return {"success": False, "items": [], "error_type": "unsupported_parameter",
                "error": f"지원하지 않는 논문 source: {source}. 사용 가능: {', '.join(names)}"}
    given = [k for k in support["params"] if tool_input.get(k) not in (None, "")]
    ignored = [k for k in given if k not in accepted]
    bad_values = [f"{k}={tool_input[k]!r}(허용 {', '.join(v)})" for k, v in accepted.items()
                  if isinstance(v, list) and k in given and str(tool_input[k]) not in v]
    if ignored or bad_values:
        return {"success": False, "error_type": "unsupported_parameter", "items": [],
                "error": f"{source}에서 지원하지 않는 인자·값: {', '.join(ignored + bad_values)}. "
                         f"지원 필터: {', '.join(sorted(accepted)) or '없음'}"}
    try:
        _year_range(tool_input)
    except ValueError as e:
        return {"success": False, "items": [], "error_type": "unsupported_parameter", "error": str(e)}
    if canon == "arxiv":
        return _search_arxiv(tool_input)
    if canon == "pubmed":
        return _search_pubmed(tool_input)
    if canon == "semantic":
        return _search_semantic_scholar(tool_input)
    if canon == "nanet":
        return _search_nanet(tool_input)  # 국내 학술논문·학위논문(국회도서관)
    return _search_openalex(tool_input)


def _paper_download(tool_input: dict, context) -> str:
    """[sense:paper]{op:download, source} — 논문 PDF 다운로드."""
    source = (tool_input.get("source") or "openalex").strip().lower()
    if source in ("pubmed", "pmc"):
        return _download_pubmed_pdf(tool_input, context)
    if source == "arxiv":
        return _download_arxiv_pdf(tool_input, context)
    return {"success": False, "error": "download op은 source=arxiv 또는 pubmed가 필요합니다."}


# ─── 국회도서관 국가학술정보(LOSI) OpenAPI ──────────────────────────────
# losi-api.nanet.go.kr — 연구자(authorView)·공저자(coAuthor)·통합검색(searchTotal).
# 인증키는 .env NANET_API_KEY(auth_manager 'nanet' 레지스트리). POST + authKey.
# ★실측(2026-08-04): 통합검색 엔드포인트는 searchTotal(researchTotal 은 별개 미승인 API).
#   [300] 에러는 "키 만료"뿐 아니라 "해당 API 권한 없음"에도 같은 코드(미존재 엔드포인트=HTTP 404).
_NANET_BASE = "http://losi-api.nanet.go.kr"


def _nanet_call(endpoint: str, params: dict) -> dict:
    """LOSI OpenAPI 호출. authKey 주입(.env) 후 POST. 빈 값 파라미터는 제거."""
    try:
        from common.auth_manager import get_auth_query_params
        auth = get_auth_query_params("nanet")  # {"authKey": key} | None
    except Exception:
        auth = None
    if not auth:
        return {"_err": "NANET_API_KEY 미설정 — losi-open.nanet.go.kr에서 발급한 국가학술정보 인증키를 .env에 넣으세요."}
    data = {**auth}
    for k, v in params.items():
        if v not in (None, ""):
            data[k] = v
    try:
        r = requests.post(f"{_NANET_BASE}/{endpoint}", data=data, timeout=20)
        return r.json()
    except ValueError:
        return {"_err": "국가학술정보 응답 파싱 실패(비JSON). 인증키 활성/엔드포인트 확인 필요."}
    except requests.RequestException as e:
        return {"_err": f"국가학술정보 API 호출 실패: {e}"}


def _nanet_rows(j: dict):
    """LOSI 응답에서 (행 리스트, 에러문자열) 추출. result[0]이 에러 dict이거나 행 리스트."""
    if j.get("_err"):
        return None, j["_err"]
    res = j.get("result")
    if isinstance(res, list) and res:
        first = res[0]
        if isinstance(first, dict) and first.get("error"):
            e = (first["error"] or [{}])[0]
            return None, f"[{e.get('code')}] {e.get('message')}"
        if isinstance(first, list):
            return first, None          # result:[[ {...}, ... ]]
        return res, None                # result:[ {...}, ... ]
    return [], None


def _nanet_author_find(tool_input: dict, context=None) -> str:
    """연구자 검색(authorView) — 동명이인을 소속·출생연도·lodID로 분리."""
    name = tool_input.get("name") or tool_input.get("name_ko") or tool_input.get("query")
    if not name:
        return {"success": False, "error": "연구자명(name)이 필요합니다. 예: [sense:researcher]{name: \"정은정\", org: \"서울대\"}", "items": []}
    org = tool_input.get("org") or tool_input.get("orgName_ko")
    params = {
        "name_ko": name,
        "name_en": tool_input.get("name_en"),
        "orgName_ko": org,
        "display": tool_input.get("limit") or tool_input.get("max_results") or tool_input.get("display") or 30,
    }
    rows, err = _nanet_rows(_nanet_call("authorView", params))
    if err:
        return {"success": False, "error": f"국가학술정보 연구자 검색 실패: {err}", "items": []}
    # org 필터가 빈 결과면(authorView는 부분일치 안 함) 이름만으로 재조회 후 소속 부분일치로 거름.
    # — 침묵 빈결과 함정 방지.
    org_filtered = False
    if not rows and org:
        all_rows, err2 = _nanet_rows(_nanet_call("authorView", {**params, "orgName_ko": None}))
        if err2:
            return {"success": False, "error": f"국가학술정보 연구자 검색 실패: {err2}", "items": []}
        rows = [r for r in (all_rows or []) if isinstance(r, dict) and org in (r.get("orgName_ko") or "")]
        org_filtered = True
    if not rows:
        hint = f"(소속 '{org}' 부분일치 0건 — 소속 빼고 재시도 권장) " if org else ""
        return {"items": [], "message": f"'{name}' 연구자를 국가학술정보에서 찾지 못했습니다 {hint}(국내 학술 출판 이력 기준 — 산업/비출판 인물은 없을 수 있음)."}
    lines = [f"국가학술정보 연구자 '{name}' — {len(rows)}명 (소속·출생연도로 동명이인 분리):"]
    records = []
    for a in rows:
        if not isinstance(a, dict):
            continue
        bd = (a.get("birthday") or "")
        by = bd[:4] if len(bd) >= 4 else "?"
        en = a.get("name_en") or ""
        org_ko = a.get("orgName_ko") or "?"
        pos = a.get("position") or "-"
        lid = a.get("lodID")
        lines.append(
            f"- {a.get('name_ko')}{(' / ' + en) if en else ''} | 소속:{org_ko} "
            f"| 출생:{by} | 직위:{pos} | lodID:{lid}"
        )
        records.append({  # 레코드 통화 — 동명이인 후보를 소속·생년·lodID로 식별
            "title": a.get("name_ko") or name,
            "meta": " · ".join(x for x in [org_ko if org_ko != "?" else None,
                                            (f"출생 {by}" if by != "?" else None),
                                            (pos if pos != "-" else None)] if x),
            "summary": (f"lodID:{lid}" if lid else "") + (f" / {en}" if en else ""),
            "url": None,
            # 공통 검색 4열은 표시용이다. 식별값을 문자열에만 접으면
            # select/dedup/join 이 못 쓰므로 열린 통화의 구조 열도 보존한다.
            "name": a.get("name_ko") or name,
            "org": org_ko if org_ko != "?" else None,
            "birth_year": by if by != "?" else None,
            "position": pos if pos != "-" else None,
            "lodID": lid,
            "name_en": en or None,
        })
    lines.append("→ [sense:researcher]{op:coauthor, name:\"<이름>\"}으로 연관연구자망 교차검증 가능(이름 기반 — 동명이인 합산 주의).")
    return {"success": True, "message": "\n".join(lines), "items": records, "count": len(records)}


def _nanet_coauthor(tool_input: dict, context=None) -> str:
    """연관연구자망(relAuthor) — 이름으로 함께 연구한 학자들을 떠 신원 재확인.

    ★실측 계약(2026-08-04): 엔드포인트는 coAuthor 아니라 relAuthor. searchTerm=이름(필수),
    lodID 스코핑·페이지네이션 없음(한 번에 최대 ~80명, 동명이인의 연관연구자가 합쳐져 옴).
    inst/birth 는 대부분 null → 소속 검증은 find(authorView)와 교차."""
    name = (tool_input.get("name") or tool_input.get("query")
            or tool_input.get("searchTerm") or "")
    if not name:
        hint = " (연관연구자 API는 이름 기반 — lodID 스코핑 미지원)" if (
            tool_input.get("id") or tool_input.get("lodID") or tool_input.get("authorID")) else ""
        return {"success": False, "error": f"coauthor op은 name(연구자 이름)이 필요합니다{hint}. "
                         "예: [sense:researcher]{op:\"coauthor\", name:\"정은정\"}", "items": []}
    j = _nanet_call("relAuthor", {"searchTerm": name})
    if j.get("_err"):
        return {"success": False, "error": f"연관연구자 조회 실패: {j['_err']}", "items": []}
    res = j.get("result")
    r0 = res[0] if isinstance(res, list) and res else {}
    if not isinstance(r0, dict):
        r0 = {}
    if r0.get("error"):
        e = (r0["error"] or [{}])[0]
        return {"success": False, "error": f"연관연구자 조회 실패: [{e.get('code')}] {e.get('message')}", "items": []}
    rows = r0.get("authorList") or []
    if not rows:
        return {"items": [], "message": f"'{name}'의 연관연구자 정보가 없습니다."}
    limit = int(tool_input.get("limit") or tool_input.get("max_results") or tool_input.get("display") or 30)
    lines = [f"'{name}' 연관연구자 — {min(len(rows), limit)}명 (전체 {len(rows)}명, 동명이인 합산 주의):"]
    records = []
    for a in rows[:limit]:
        if not isinstance(a, dict):
            continue
        nm = a.get("name") or "?"
        lid = a.get("lodAuthorID") or ""
        inst = a.get("inst") or ""
        birth = a.get("birth") or ""
        lines.append(f"- {nm}" + (f" | 소속:{inst}" if inst else "") + (f" | lodID:{lid}" if lid else ""))
        records.append({  # 레코드 통화 — 연관연구자 신원
            "title": nm,
            "meta": " · ".join(x for x in [inst, (f"출생 {birth}" if birth else "")] if x),
            "summary": (f"lodID:{lid}" if lid else ""),
            "url": None,
            "name": nm,
            "org": inst or None,
            "birth_year": birth or None,
            "position": None,
            "lodID": lid or None,
            "name_en": None,
        })
    return {"success": True, "message": "\n".join(lines), "items": records, "count": len(records)}


def _search_nanet(tool_input: dict) -> str:
    """통합검색(searchTotal) — 국내 학술논문·학위논문. 학위논문=인물 신원의 결정적 닻.

    ★실측 계약(2026-08-04): 검색어 파라미터=searchTerm(query 아님), 페이지당 5건 고정
    (건수 파라미터 없음), 페이지네이션=pageNo, divFlag/pubYear 서버 필터 없음.
    → max_results 는 pageNo 추적으로, type·year 는 클라이언트 후필터로 이행."""
    query = tool_input.get("query") or tool_input.get("q") or tool_input.get("keyword")
    if not query:
        return {"success": False, "error": "검색어(query)가 필요합니다.", "items": []}
    want = int(tool_input.get("limit") or tool_input.get("max_results") or tool_input.get("display") or 10)
    year_lo, year_hi = _year_range(tool_input)   # year(정확)·year_from·year_to — 후필터(77회차 B77-1)
    year_f = year_lo is not None or year_hi is not None
    type_f = str(tool_input.get("type") or "").strip()
    # 자료유형 후필터 — divFlag 값으로 정규화(모르는 값은 대문자 부분일치)
    # divFlag 실측 분포(2026-08-04): ARTICLE(학술논문)·THESIS(학위논문)·BOOK(단행본)
    _type_map = {"학위논문": "THESIS", "학술논문": "ARTICLE", "논문": "ARTICLE", "기사": "ARTICLE",
                 "단행본": "BOOK", "도서": "BOOK", "책": "BOOK"}
    div_want = (_type_map.get(type_f) or type_f).upper() if type_f else ""

    lines_body, records = [], []
    total = None
    page = int(tool_input.get("page") or 1)
    exhausted = False
    scanned = 0
    last_page = page + 19          # 후필터가 걸러도 왕복 상한 20페이지(100행)
    while len(records) < want and page <= last_page:
        j = _nanet_call("searchTotal", {"searchTerm": query, "pageNo": page})
        if j.get("_err"):
            return {"success": False, "error": f"국가학술정보 통합검색 실패: {j['_err']}", "items": []}
        res = j.get("result")
        r0 = res[0] if isinstance(res, list) and res else {}
        if not isinstance(r0, dict):
            r0 = {}
        if r0.get("error"):
            e = (r0["error"] or [{}])[0]
            if str(e.get("code")) == "201":
                exhausted = True
                break
            return {"success": False, "error": f"국가학술정보 통합검색 실패: [{e.get('code')}] {e.get('message')}", "items": records}
        if total is None:
            total = r0.get("totalCount")
        rows = r0.get("searchList") or []
        if not rows:
            exhausted = True
            break
        for it in rows:
            scanned += 1
            if not isinstance(it, dict):
                continue
            div = str(it.get("divFlag") or "")
            yr = str(it.get("pubYear") or "")
            if div_want and div_want not in div.upper():
                continue
            if year_f and not (yr.isdigit() and (year_lo or 0) <= int(yr) <= (year_hi or 9999)):
                continue
            title = it.get("title") or "(제목없음)"
            authors = ", ".join(a.get("name", "") for a in (it.get("authorList") or [])
                                if isinstance(a, dict) and a.get("name"))
            journal = ((it.get("journal") or {}).get("title")) or ""
            publisher = it.get("publisher") or ""
            meta = " · ".join(x for x in [div, authors, journal or publisher, yr] if x)
            url = it.get("url") or ""
            summary = (it.get("abstractCont") or "").strip()
            lines_body.append(f"- {title}" + (f" [{meta}]" if meta else "") + (f"\n  {url}" if url else ""))
            records.append({  # 레코드 통화 — 국내 학술논문·학위논문
                "title": title,
                "authors": authors, "year": int(yr) if yr.isdigit() else None, "journal": journal, "publisher": publisher, "type": div,
                "meta": meta,
                "summary": summary,
                "url": url,
            })
            if len(records) >= want:
                break
        page += 1
    incomplete = not exhausted and len(records) < want and (total is None or scanned < total)
    selected = not exhausted and len(records) >= want and (total is None or scanned < total)
    return {"success": True, "items": records, "count": len(records), "total": total,
            "scanned": scanned, "truncated": incomplete or selected,  # truncation-scope: bounded — 요청량 충족은 selection, 원천 순회 상한은 source; 후필터로 줄어든 행은 절단 아님
            "truncations": ([{"scope": "source" if incomplete else "selection",
                              "reason": "scan_limit" if incomplete else "limit",
                              "limit": want, "retained": len(records)}] if incomplete or selected else []),
            "message": f"국가학술정보 통합검색 '{query}' — {len(records)}건"}



def execute(tool_input: dict, context):
    tool_name = context.tool_name
    if tool_name in _OP_DISPATCHERS:
        op = (tool_input.get("op") or _OP_DEFAULTS.get(tool_name, "")).strip()
        fn = _OP_DISPATCHERS[tool_name].get(op)
        if fn is None:
            return {"success": False, "error": f"알 수 없는 op '{op}'. 사용: {'|'.join(_OP_DISPATCHERS[tool_name])}"}
        return fn(tool_input, context)
    return json.dumps({"success": False, "error": f"Unknown tool: {tool_name}"}, ensure_ascii=False)


def _search_semantic_scholar(tool_input: dict) -> str:
    """
    Semantic Scholar API를 사용한 논문 검색

    Rate Limit: 인증 없이 5분당 100건 (429 에러 시 재시도)
    API 문서: https://api.semanticscholar.org/api-docs/
    """
    import time

    query = tool_input.get("query")
    max_results = tool_input.get("limit", tool_input.get("max_results", 5))
    lo, hi = _year_range(tool_input)

    url = "https://api.semanticscholar.org/graph/v1/paper/search"
    params = {
        "query": query,
        "limit": max_results,
        "fields": "title,authors,year,citationCount,abstract,url,openAccessPdf,venue,externalIds"
    }

    if lo is not None or hi is not None:
        params["year"] = f"{lo or ''}-{hi or ''}"
    if tool_input.get("open_access"):
        params["openAccessPdf"] = ""   # 값 없는 존재 필터 — 공개 PDF 가 있는 논문만

    # Rate limit 대응: 최대 3번 재시도
    max_retries = 3
    retry_delay = 2  # 초

    for attempt in range(max_retries):
        try:
            response = requests.get(url, params=params, timeout=15)

            # Rate limit (429) 처리
            if response.status_code == 429:
                if attempt < max_retries - 1:
                    time.sleep(retry_delay * (attempt + 1))  # 점진적 대기
                    continue
                else:
                    from common.api_client import rate_limited_failure
                    return rate_limited_failure("Semantic Scholar", response,
                                                hint="급하면 source: openalex 또는 arxiv 를 쓰세요.", items=[])

            response.raise_for_status()
            data = response.json()

            papers = data.get("data", [])
            if not papers:
                return {"items": [], "message": f"'{query}' 검색 결과가 없습니다."}

            total = data.get("total", len(papers))
            results = []
            results.append(f"Semantic Scholar 검색 결과: '{query}' (총 {total:,}건 중 {len(papers)}건 표시)\n")
            records = []

            for i, paper in enumerate(papers, 1):
                authors = ", ".join([a.get("name", "Unknown") for a in paper.get("authors", [])[:3]])
                if len(paper.get("authors", [])) > 3:
                    authors += " et al."

                raw_abstract = paper.get("abstract", "") or ""
                if raw_abstract:
                    abstract = raw_abstract[:200] + "..." if len(raw_abstract) > 200 else raw_abstract
                else:
                    abstract = "No abstract available"

                pdf_url = ""
                if paper.get("openAccessPdf"):
                    pdf_url = f"\nPDF (Open Access): {paper['openAccessPdf'].get('url', '')}"

                separator = "-" * 60
                title = paper.get('title', 'Unknown')
                year = paper.get('year', 'Unknown')
                citations = paper.get('citationCount', 0)
                paper_url = paper.get('url', '')
                paper_info = (
                    f"[{i}] {title}\n"
                    f"Authors: {authors}\n"
                    f"Year: {year} | Citations: {citations}\n"
                    f"URL: {paper_url}{pdf_url}\n"
                    f"Abstract: {abstract}\n"
                    f"{separator}"
                )
                results.append(paper_info)
                ext = paper.get("externalIds") or {}
                records.append({  # 레코드 통화
                    "title": title,
                    "meta": " · ".join(x for x in [
                        authors,
                        str(year) if year not in (None, "Unknown") else "",
                        f"인용 {citations}" if citations else "",
                    ] if x),
                    "summary": raw_abstract,
                    "url": paper_url or "",
                    # 구조 칸(R7, 77회차 F77-1) — 저자는 전원(표시는 앞 3명)
                    "authors": ", ".join(a.get("name", "") for a in paper.get("authors", []) if a.get("name")),
                    "year": year if isinstance(year, int) else None,
                    "citations": citations if isinstance(citations, int) else None,
                    "venue": paper.get("venue") or None,
                    "doi": ext.get("DOI"), "arxiv_id": ext.get("ArXiv"),
                    "paper_id": _paper_key(ext.get("DOI"), ext.get("ArXiv")),
                    "author_refs": [{"id": f"s2:{a['authorId']}" if a.get("authorId") else None,
                                     "name": a.get("name", ""), "order": n}
                                    for n, a in enumerate(paper.get("authors", []), 1)],
                })

            return {"success": True, "message": "\n".join(results), "items": records, "count": len(records)}

        except requests.RequestException as e:
            if attempt < max_retries - 1:
                time.sleep(retry_delay)
                continue
            return {"success": False, "error": f"Semantic Scholar 검색 오류: {str(e)}", "items": []}

    return {"success": False, "error": "Semantic Scholar 검색 실패. 다른 검색 도구를 사용해주세요.", "items": []}


def _search_pubmed(tool_input: dict) -> str:
    """PubMed API를 사용한 의학/생명과학 논문 검색 (PMC ID 포함)"""
    query = tool_input.get("query")
    max_results = tool_input.get("limit", tool_input.get("max_results", 5))

    # Step 1: Search for paper IDs
    search_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
    search_params = {
        "db": "pubmed",
        "term": query + (" AND free full text[sb]" if tool_input.get("open_access") else ""),
        "retmax": max_results,
        "retmode": "json",
        "sort": "pub_date" if tool_input.get("sort_by") == "recent" else "relevance",
    }
    lo, hi = _year_range(tool_input)
    if lo is not None or hi is not None:   # 발행일 범위(77회차 B77-1 — 예전엔 조용히 버렸다)
        search_params.update(datetype="pdat", mindate=f"{lo or 1800}/01/01", maxdate=f"{hi or 3000}/12/31")

    try:
        search_response = _eutils_get(search_url, params=search_params, timeout=15)
        search_response.raise_for_status()
        search_data = search_response.json()

        id_list = search_data.get("esearchresult", {}).get("idlist", [])

        if not id_list:
            return {"items": [], "message": "No papers found for the given query."}

        # Step 2: Fetch paper details with PMC links
        fetch_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
        fetch_params = {
            "db": "pubmed",
            "id": ",".join(id_list),
            "retmode": "json"
        }

        fetch_response = _eutils_get(fetch_url, params=fetch_params, timeout=15)
        fetch_response.raise_for_status()
        fetch_data = fetch_response.json()

        # Step 3: Get PMC IDs using elink
        pmc_ids = _get_pmc_ids(id_list)

        results = []
        records = []
        result_data = fetch_data.get("result", {})

        for pmid in id_list:
            paper = result_data.get(pmid, {})
            if not paper or pmid == "uids":
                continue

            title = paper.get("title", "Unknown")
            authors_list = paper.get("authors", [])
            authors = ", ".join([a.get("name", "") for a in authors_list[:3]])
            if len(authors_list) > 3:
                authors += " et al."

            pub_date = paper.get("pubdate", "Unknown")
            journal = paper.get("source", "Unknown")

            # PMC ID가 있으면 표시
            pmcid = pmc_ids.get(pmid)
            pmc_info = ""
            if pmcid:
                pmc_info = f"\nPMC ID: {pmcid} (Free full text available - use download_pubmed_pdf)"

            paper_url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
            paper_info = (
                f"Title: {title}\n"
                f"Authors: {authors}\n"
                f"Journal: {journal}\n"
                f"Published: {pub_date}\n"
                f"PMID: {pmid}{pmc_info}\n"
                f"URL: {paper_url}\n"
                "--------------------------------------"
            )
            results.append(paper_info)
            records.append({  # 레코드 통화 (PubMed esummary엔 초록이 없음 → summary 생략)
                "title": title,
                "meta": " · ".join(x for x in [
                    authors,
                    journal if journal != "Unknown" else "",
                    pub_date if pub_date != "Unknown" else "",
                    pmcid if pmcid else "",
                ] if x),
                "summary": "",
                "url": paper_url,
                # 구조 칸(R7, 77회차 F77-1)
                "authors": ", ".join(a.get("name", "") for a in authors_list if a.get("name")),
                "journal": journal if journal != "Unknown" else None,
                "pubdate": pub_date if pub_date != "Unknown" else None,
                "year": int(pub_date[:4]) if str(pub_date)[:4].isdigit() else None,
                "pmid": pmid, "pmcid": pmcid or None,
                "doi": next((a.get("value") for a in paper.get("articleids", []) if a.get("idtype") == "doi"), None),
                "paper_id": _paper_key(next((a.get("value") for a in paper.get("articleids", [])
                                             if a.get("idtype") == "doi"), None), pmid=pmid),
                "author_refs": [{"id": None, "name": a.get("name", ""), "order": n}
                                for n, a in enumerate(authors_list, 1)],
            })

        if not results:
            return {"items": [], "message": "No papers found for the given query."}

        return {"success": True, "message": "\n".join(results), "items": records, "count": len(records)}

    except requests.RequestException as e:
        return {"success": False, "error": f"Error searching PubMed: {str(e)}", "items": []}


def _get_pmc_ids(pmid_list: list) -> dict:
    """PMID 목록에서 PMC ID 매핑을 가져옴"""
    if not pmid_list:
        return {}

    link_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/elink.fcgi"
    # id 를 쉼표로 묶으면 원천이 한 묶음(linkset 하나)으로 답해 어느 논문의 PMC 인지 사라진다 —
    # 첫 PMID 에 남의 번호가 붙었다(55회차 L55-3). id 를 하나씩 보내 논문마다 linkset 을 받는다.
    link_params = [("dbfrom", "pubmed"), ("db", "pmc"), ("retmode", "json")] + [("id", str(p)) for p in pmid_list]

    try:
        response = _eutils_get(link_url, params=link_params, timeout=15)
        response.raise_for_status()
        data = response.json()

        pmc_ids = {}
        linksets = data.get("linksets", [])

        for linkset in linksets:
            pmid = str(linkset.get("ids", [None])[0])
            linksetdbs = linkset.get("linksetdbs", [])

            for linksetdb in linksetdbs:
                # pubmed_pmc = 이 논문의 전문. pubmed_pmc_refs(이 논문을 인용한 글)는 제 번호가 아니다.
                if linksetdb.get("dbto") == "pmc" and linksetdb.get("linkname", "pubmed_pmc") == "pubmed_pmc":
                    links = linksetdb.get("links", [])
                    if links:
                        pmc_ids[pmid] = f"PMC{links[0]}"
                        break

        return pmc_ids

    except Exception:
        return {}


def _download_pubmed_pdf(tool_input: dict, context) -> str:
    """PMC에서 무료 전문 PDF 다운로드 (OA API 사용)"""
    import xml.etree.ElementTree as ET
    import tarfile
    import io
    import urllib.request
    import urllib.error

    pmcid = (tool_input.get("pmcid") or tool_input.get("id") or "").strip()
    filename = tool_input.get("filename")

    if not pmcid:
        return {"success": False, "error": "PMC ID is required"}
    import re as _re
    if not _re.fullmatch(r"(?i)(PMC)?\d+", pmcid):   # 파일 이름과 원천 질의에 그대로 들어간다
        return {"success": False, "error": f"PMC ID 는 PMC 뒤에 숫자입니다: {pmcid!r}"}
    if filename:
        try:
            filename = _plain_filename(filename)
        except ValueError as exc:
            return {"success": False, "error": str(exc)}

    # PMC 접두사 정규화
    if not pmcid.upper().startswith("PMC"):
        pmcid = f"PMC{pmcid}"
    pmcid = pmcid.upper()

    download_dir = context.resolve_path("papers")
    os.makedirs(download_dir, exist_ok=True)

    try:
        # 1. OA API로 다운로드 링크 가져오기
        oa_url = f"https://www.ncbi.nlm.nih.gov/pmc/utils/oa/oa.fcgi?id={pmcid}"
        oa_response = requests.get(oa_url, timeout=30)
        oa_response.raise_for_status()

        # XML 파싱
        root = ET.fromstring(oa_response.text)
        error = root.find(".//error")
        if error is not None:
            return {"success": False, "error": f"{error.text}"}

        link = root.find(".//link")
        if link is None:
            return {"success": False, "error": f"No download link available for {pmcid}. This paper may not be open access."}

        href = link.get("href")
        file_format = link.get("format", "")

        if not href:
            return {"success": False, "error": f"Could not find download URL for {pmcid}"}

        # 2. 파일 다운로드 (FTP 및 HTTP 지원)
        if href.startswith("ftp://"):
            # FTP는 urllib 사용
            with urllib.request.urlopen(href, timeout=120) as response:
                download_content = response.read()
        else:
            # HTTP/HTTPS는 requests 사용
            download_response = requests.get(href, timeout=60)
            download_response.raise_for_status()
            download_content = download_response.content

        # 파일명 설정
        if not filename:
            filename = f"{pmcid}.pdf"
        elif not filename.endswith(".pdf"):
            filename += ".pdf"

        file_path = os.path.join(download_dir, filename)

        # 3. tar.gz인 경우 PDF 추출
        if file_format == "tgz" or href.endswith(".tar.gz"):
            tar_content = io.BytesIO(download_content)
            with tarfile.open(fileobj=tar_content, mode="r:gz") as tar:
                # PDF 파일 찾기
                pdf_found = False
                for member in tar.getmembers():
                    if member.name.endswith(".pdf"):
                        pdf_file = tar.extractfile(member)
                        if pdf_file:
                            with open(file_path, "wb") as f:
                                f.write(pdf_file.read())
                            pdf_found = True
                            break

                if not pdf_found:
                    # PDF가 없으면 전체 tar.gz 저장
                    tar_path = os.path.join(download_dir, f"{pmcid}.tar.gz")
                    with open(tar_path, "wb") as f:
                        f.write(download_content)
                    return {"success": True, "message": f"Paper archive downloaded to: {tar_path} (PDF not found in archive, may contain other formats)", "path": tar_path}
        else:
            # 직접 PDF인 경우
            with open(file_path, "wb") as f:
                f.write(download_content)

        return {"success": True, "message": f"Paper downloaded successfully to: {file_path}", "path": file_path}

    except requests.RequestException as e:
        return {"success": False, "error": f"Error downloading PDF: {str(e)}"}
    except urllib.error.URLError as e:
        return {"success": False, "error": f"Error downloading from FTP: {str(e)}"}
    except ET.ParseError as e:
        return {"success": False, "error": f"Error parsing OA API response: {str(e)}"}
    except tarfile.TarError as e:
        return {"success": False, "error": f"Error extracting archive: {str(e)}"}


def _openalex_page(url, params):
    """요청 하나 → (응답, None) 또는 (None, 실패 봉투)."""
    # OpenAlex 는 아침(00:00 UTC 한도 리셋 직후) 에 수십 초짜리 429 폭주를 상습적으로 낸다
    # (2026-09-22~28 골든 파이프 paper>>take>>document 거짓 FAIL, 09:34 KST 전후) — 단발
    # 호출이면 그 창 안의 호가 통째로 죽는다. arXiv 와 같은 백오프로 창을 넘긴다(대기 합 ≤19s).
    key = os.environ.get(_OPTIONAL_OPENALEX_KEY_ENV, "").strip()
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    response = _polite_get(url, params=params, timeout=30, tries=4, headers=headers)
    if getattr(response, "status_code", 200) == 429:
        from common.api_client import rate_limited_failure
        body = (getattr(response, "text", "") or "").strip().replace("\n", " ")[:200]
        return None, rate_limited_failure("OpenAlex", response, items=[],
                                    hint=f"4회 백오프 후에도 거절. 본문: {body} — 급하면 source: arxiv 를 쓰세요.")
    if getattr(response, "status_code", 200) == 400:
        # Preserve the provider's reason instead of guessing that punctuation
        # is invalid. Do not rewrite a user's search or retry a bad request.
        from logging_utils import mask_secrets
        try:
            detail = response.json()
            detail = detail.get("message") or detail.get("error") or ""
        except (ValueError, AttributeError, TypeError):
            detail = ""
        detail = str(detail or getattr(response, "text", "") or "원천 사유 미제공")
        detail = mask_secrets(detail.replace("\n", " "))[:600]
        return None, {"success": False, "items": [], "status_code": 400,
                "error": f"OpenAlex 검색 요청 거절(HTTP 400): {detail}",
                "hint": "원천 사유로 질의·필터를 확인하세요. 원인이 불명확하면 다른 논문 원천으로 조회하세요."}
    response.raise_for_status()
    data = response.json()

    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        return None, {"success": False, "items": [], "error": "OpenAlex 검색 응답 형식 오류"}
    return data, None


def _search_openalex(tool_input: dict) -> str:
    """
    OpenAlex API를 사용한 학술 논문 검색

    OpenAlex는 세계 최대 오픈 학술 데이터베이스로 2.6억+ 논문을 보유하고 있습니다.
    모든 학문 분야를 커버하며, 완전 무료로 API 키 없이 사용 가능합니다.

    API 문서: https://docs.openalex.org/
    """
    query = tool_input.get("query")
    try:
        chosen = _openalex_id_filter(tool_input)
    except ValueError as e:
        return {"success": False, "items": [], "error_type": "invalid_parameter", "error": str(e)}
    if not query and not chosen:
        return {"success": False, "items": [], "error": "query 또는 paper_id·author_id 가 필요합니다."}
    asked = tool_input.get("limit", tool_input.get("max_results", 200 if chosen else 10))
    max_results = min(asked, 5000 if chosen else 200)  # 식별자 조회는 끝까지 넘겨 읽는다  # clamp-ok: 검색 안전 난간 200
    year_from, year_to = _year_range(tool_input)
    open_access = tool_input.get("open_access", False)
    sort_by = tool_input.get("sort_by", "relevance")

    # API 엔드포인트
    url = "https://api.openalex.org/works"

    # 필터 구성
    filters = []

    # 연도 필터
    if year_from and year_to:
        filters.append(f"publication_year:{year_from}-{year_to}")
    elif year_from:
        filters.append(f"publication_year:>{year_from - 1}")
    elif year_to:
        filters.append(f"publication_year:<{year_to + 1}")

    # 오픈액세스 필터
    if open_access:
        filters.append("is_oa:true")

    # 정렬 옵션
    sort_mapping = {
        "relevance": "relevance_score:desc",
        "cited": "cited_by_count:desc",
        "recent": "publication_date:desc"
    }
    if not query and "sort_by" not in tool_input:
        sort_by = "recent"      # 검색어가 없으면 관련도 순서가 없다
    sort_param = sort_mapping.get(sort_by, "relevance_score:desc")

    # 요청 파라미터
    params = {
        **({"search": query} if query else {}),
        "sort": sort_param,
        "select": "id,ids,title,authorships,publication_year,publication_date,cited_by_count,doi,open_access,abstract_inverted_index,primary_location"
    }

    filters_by_request = [",".join(x for x in (one, *filters) if x) for one in (chosen or [""])]

    if _CONTACT:
        params["mailto"] = _CONTACT  # OpenAlex 공손 풀 규약

    try:
        def fetch(part, page, size=200):
            return _openalex_page(url, {**params, "per-page": size, **({"filter": part} if part else {}),
                                        **({"page": page} if page > 1 else {})})

        # 묶음의 첫 쪽을 모두 본 뒤 남은 쪽을 읽는다 — 전체 건수를 먼저 알아야 덜 읽은 것을 덜 읽었다고 말한다.
        with ThreadPoolExecutor(max_workers=4) as pool:     # OpenAlex 공손 한도(초당 10회) 안
            first = list(pool.map(lambda part: fetch(part, 1, min(200, max_results)), filters_by_request))  # clamp-ok: 한 쪽의 크기일 뿐, 남은 쪽은 아래에서 읽는다
            counts = [((data or {}).get("meta") or {}).get("count", 0) or 0 for data, _ in first]
            left = max_results - sum(len(data["results"]) for data, failure in first if not failure)
            rest = [(part, page) for part, count in zip(filters_by_request, counts)
                    for page in range(2, -(-count // 200) + 1)] if chosen and max_results > 200 else []
            pages = first + list(pool.map(lambda one: fetch(*one), rest[:max(0, -(-left // 200))]))
        failure = next((failure for _, failure in pages if failure), None)
        if failure:
            return failure
        total_count = sum(counts)
        works = [work for data, _ in pages for work in data["results"]]
        unread = len(works) < total_count
        # 저자 묶음을 나눠 물으면 함께 쓴 논문이 두 번 온다.
        works = list({w.get("id") or n: w for n, w in enumerate(works)}.values())
        if not unread:      # 묶음끼리 겹친 것을 두 번 센 수다.
            total_count = len(works)
        unread, works = unread or len(works) > max_results, works[:max_results]

        identified = _openalex_identified(tool_input, works, not unread, lambda where, asked: _openalex_page(
            where, {**asked, **({"mailto": _CONTACT} if _CONTACT else {})})) if chosen else {}
        extra = {"identified": identified} if identified else {}
        if not works:
            return {"items": [], "message": f"'{query}' 검색 결과가 없습니다." if query else "그 식별자의 결과가 없습니다.", **extra}

        results = []
        results.append(f"OpenAlex 검색 결과: '{query}' (총 {total_count:,}건 중 {len(works)}건 표시)\n")
        records = []

        for i, work in enumerate(works, 1):
            # 제목
            title = work.get("title") or "제목 없음"

            # 저자 추출
            authorships = work.get("authorships", [])
            authors = []
            for auth in authorships[:3]:
                author_name = auth.get("author", {}).get("display_name", "Unknown")
                authors.append(author_name)
            if len(authorships) > 3:
                authors.append("et al.")
            authors_str = ", ".join(authors) if authors else "저자 정보 없음"

            # 발행연도, 인용수
            year = work.get("publication_year", "Unknown")
            citations = work.get("cited_by_count", 0)

            # DOI
            doi = work.get("doi", "")
            doi_str = f"\nDOI: {doi}" if doi else ""

            # 오픈액세스 PDF URL
            oa_info = work.get("open_access", {})
            oa_url = oa_info.get("oa_url", "")
            oa_str = f"\nPDF (Open Access): {oa_url}" if oa_url else ""

            # 저널/출처 정보
            primary_loc = work.get("primary_location", {}) or {}
            source = primary_loc.get("source", {}) or {}
            journal = source.get("display_name", "")
            journal_str = f"\nJournal: {journal}" if journal else ""

            # 초록 복원 (inverted index에서) — 500자까지 허용
            full_abstract = _reconstruct_abstract(work.get("abstract_inverted_index"))
            if full_abstract:
                abstract = full_abstract[:500] + "..." if len(full_abstract) > 500 else full_abstract
                abstract_str = f"\nAbstract: {abstract}"
            else:
                abstract_str = ""

            # OpenAlex ID에서 URL 생성
            work_id = work.get("id", "")
            openalex_url = work_id if work_id else ""
            # 상세 링크는 DOI(landing page) 우선, 없으면 OpenAlex 페이지
            record_url = doi if doi else openalex_url

            separator = "-" * 60
            paper_info = (
                f"[{i}] {title}\n"
                f"Authors: {authors_str}\n"
                f"Year: {year} | Citations: {citations:,}{journal_str}{doi_str}{oa_str}{abstract_str}\n"
                f"OpenAlex: {openalex_url}\n"
                f"{separator}"
            )
            results.append(paper_info)
            records.append({  # 레코드 통화
                "title": title,
                "meta": " · ".join(x for x in [
                    authors_str if authors_str != "저자 정보 없음" else "",
                    str(year) if year not in (None, "Unknown") else "",
                    journal,
                    f"인용 {citations:,}" if citations else "",
                ] if x),
                "summary": full_abstract,
                "url": record_url or "",
                # 구조 칸(R7, 77회차 F77-1) — 저자는 전원(표시는 앞 3명)
                "authors": ", ".join((a.get("author") or {}).get("display_name", "") for a in authorships
                                     if (a.get("author") or {}).get("display_name")),
                "year": year if isinstance(year, int) else None,
                "journal": journal or None,
                "citations": citations if isinstance(citations, int) else None,
                "doi": doi or None, "openalex_id": work_id or None,
                "published": work.get("publication_date") or None,
                "paper_id": _paper_key(doi, openalex_id=work_id),
                "author_refs": [{"id": ((a.get("author") or {}).get("id") or "").rsplit("/", 1)[-1] or None,
                                 "name": (a.get("author") or {}).get("display_name", ""),
                                 "orcid": ((a.get("author") or {}).get("orcid") or "").rsplit("/", 1)[-1] or None,
                                 "order": n} for n, a in enumerate(authorships, 1)],
                "open_access": bool(oa_info.get("is_oa")), "oa_url": oa_url or None,
            })

        from common.currency import bounded_selection
        # 식별자로 물은 것은 "그 저자의 논문 전부"를 뜻한다 — 덜 왔으면 말한다. 검색은 원래 앞부분을 고르는 일이다.
        short = bounded_selection(asked, max_results, len(records), unread) if chosen else {}
        return {"success": True, "message": "\n".join(results), "items": records, "count": len(records),
                "total": total_count, **short, **extra}

    except requests.RequestException as e:
        return {"success": False, "error": f"OpenAlex 검색 오류: {str(e)}", "items": []}
    except Exception as e:
        return {"success": False, "error": f"검색 처리 오류: {str(e)}", "items": []}


def _reconstruct_abstract(inverted_index: dict) -> str:
    """
    OpenAlex의 abstract_inverted_index에서 원문 초록을 복원합니다.

    OpenAlex는 저장 공간 절약을 위해 초록을 inverted index 형태로 저장합니다.
    예: {"word1": [0, 5], "word2": [1, 3]} -> 위치 기반으로 단어 재배열
    """
    if not inverted_index:
        return ""

    try:
        # 위치-단어 매핑 생성
        word_positions = []
        for word, positions in inverted_index.items():
            for pos in positions:
                word_positions.append((pos, word))

        # 위치순 정렬 후 단어 연결
        word_positions.sort(key=lambda x: x[0])
        abstract = " ".join([word for pos, word in word_positions])

        return abstract
    except Exception:
        return ""

# _search_guardian 은 2026-08-05 어휘 압축 (2)에서 web 패키지 [sense:search]{source:"guardian"} 로 이주.


# _search_books 는 2026-08-05 어휘 압축 (6)-2b 에서 books 패키지 [sense:book]{source:"google"} 로 이주(tool_gbooks.py).


# ── 디스패치 테이블 — 진짜 함수 참조 (--check 가 AST 로 키 정확 비교) ──

_OP_DISPATCHERS = {
    "paper_op": {"search": _paper_search, "download": _paper_download},
    "researcher_op": {"find": _nanet_author_find, "coauthor": _nanet_coauthor},
}
