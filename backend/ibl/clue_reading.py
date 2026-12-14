"""이번 턴에 읽은 자료를 짧게 붙든다. 발췌와 파일 이름은 단서 원장으로 보내지 않는다."""
from dataclasses import dataclass
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

import execution_turn
import research_context
from clue_events import digest, encode
from ibl_envelope import classify_currency
from logging_utils import mask_secrets

MAX_READS = 64
MAX_BODY = 2_000_000
TURN_CHARS = 4_000_000
DOCUMENTS = {".txt", ".md", ".pdf", ".docx", ".hwp", ".hwpx", ".epub", ".html", ".rtf", ".odt"}
UNSAFE = re.compile(
    r"[\w.+-]{1,128}@[\w.-]+\.\w+|01[016789][- ]?\d{3,4}[- ]?\d{4}|\d{6}-[1-4]\d{6}|"
    r"/(?:Users|home|private|Volumes)/|[A-Z]:\\|ignore (?:all |any )?(?:previous|prior) instructions|"
    r"(?:이전|위의|기존) (?:지시|명령).*?무시|<\|(?:system|assistant)|\b(?:api[_ -]?key|password|access_token)\s*[:=]",
    re.I)


@dataclass(frozen=True)
class Passage:
    source: str
    text: str
    coverage: str
    private: bool
    extra: tuple = ()
    source_group: str = ""

    @property
    def document(self):
        return self.source_group or self.source


def safe(text):
    return not UNSAFE.search(text) and mask_secrets(text) == text


GAP = "[…중략…]"
# 목적지 전체를 먼저 가린다. URL의 긴 게시물 번호 일부가 전화번호와 일치할 수 있다.
_LINK = re.compile(r"\]\((?:https?://|file:|/|[A-Z]:\\)[^\n)]*\)", re.I)
_URL = re.compile(r"(?:https?://|file:///)[^\s<>]+", re.I)


def redact(text):
    """인용이 삭제 구간을 넘어 두 문장을 이어 붙이지 않도록 경계를 남긴다."""
    text = _LINK.sub("]" + GAP, text)
    text = _URL.sub(GAP, text)
    if safe(text):
        return text
    # 주소 외 민감 정보는 그 줄 전체를 버린다. 주변의 값이나 인젝션 조각도 보내지 않는다.
    return "\n".join(line if safe(line) else GAP for line in text.split("\n"))


def public_url(url):
    """주소에 사용자·인증 정보가 있거나 로컬·내부 주소라면 재사용 범위를 좁힌다."""
    try:
        p = urlsplit(url)
        host = p.hostname or ""
        return bool(p.scheme in ("http", "https") and not (p.username or p.password or p.fragment)
                    and p.query in ("", "from=cases", "from=list", "from=home", "from=search")
                    and p.port in (None, 80, 443) and re.fullmatch(r"[\w.-]+\.[a-z]{2,}", host)
                    and not host.endswith((".local", ".localhost", ".internal", ".lan", ".home"))
                    and safe(url) and safe(unquote(url)))
    except (ValueError, TypeError):
        return False


def reading_kind(config, params):
    coverage = config.get("research_coverage")
    if coverage == "full" and params.get("op", "content") != "content":
        return ""
    if coverage in ("full", "snippet"):
        return coverage
    contract = config.get("callable_contract") or {}
    if ((contract.get("adapter") or {}).get("protocol") == "document-value/1"
            and "file" in (contract.get("read_resources") or {})
            and Path(str(params.get("path", ""))).suffix.lower() in DOCUMENTS):
        return "document"
    return ""


def passage_for(source, body, coverage, private, limit=MAX_BODY, *, source_group=""):
    """큰 자료는 전체에 걸쳐 연속 구간을 잡는다. 구간 사이에 없던 문장을 만들지 않는다."""
    text = body.strip()
    if len(text) < 24:
        return None
    if len(text) <= limit:
        return Passage(source, text, coverage, private, source_group=source_group)
    width = 1500
    count = limit // width
    step = (len(text) - width) / (count - 1)
    parts = tuple(text[round(i * step):round(i * step) + width] for i in range(count))
    return Passage(source, parts[0], coverage, private, parts[1:], source_group)


def _body(row):
    if isinstance(row, str):
        return row
    if isinstance(row, dict) and not row.get("error") and row.get("success") is not False:
        for key in ("text", "content", "body", "markdown", "snippet", "description"):
            if isinstance(row.get(key), str) and row[key].strip():
                return row[key]
        if "value" in row:
            return _body(row["value"])
        if isinstance(row.get("blocks"), list):
            return "\n".join(_body(v) for v in row["blocks"])
    return ""


def collect(kind, params, result):
    binding = execution_turn.current()
    if not binding or research_context.current():
        return  # 자료실이 있으면 읽기 영수증만 인정한다.
    shape, obj, items, _ = classify_currency(result)
    if shape == "error":
        return
    envelope = obj if isinstance(obj, dict) else {}
    direct = _body(obj)
    rows = [obj] if direct else (items or [])
    if kind == "document" and not direct and rows:
        rows = ["\n".join(_body(block) for block in rows)]
    for row in rows[:MAX_READS]:
        body = _body(row)
        if len(body.strip()) < 24:
            continue
        fields = row if isinstance(row, dict) else {}
        url = fields.get("url") or fields.get("link") or envelope.get("url") or params.get("url") or ""
        private = kind == "document" or not public_url(url)
        if kind == "full" and not all(public_url(u) for u in (
                params.get("url") or url, fields.get("resolved_url") or envelope.get("resolved_url") or url)):
            private = True
        coverage = "partial" if kind == "full" and (envelope.get("truncated") or envelope.get("partial")) else kind
        source = digest(encode([params.get("path") if kind == "document" else url,
                                digest(body.encode()), coverage]).encode())
        with binding.chart_lock:
            if binding.chart_closed:
                return
            window = binding.__dict__.setdefault("clue_passages", {})
            window[source] = passage_for(source, body, coverage, private)
            if private:
                binding.clue_private = True
            if len(window) > MAX_READS:
                # 초반의 탐색 결과도 남겨 새로 읽은 상세 자료와 대조한다.
                window.pop(list(window)[MAX_READS // 2])
            # 턴 단위 총량을 넘으면 큰 문서에 한해 구간을 고르게 덜어낸다.
            total = sum(len(p.text) + sum(map(len, p.extra)) for p in window.values())
            if total > TURN_CHARS:
                limit = TURN_CHARS // len(window)
                for k, p in window.items():
                    if p.extra:
                        blocks = (p.text, *p.extra)
                        count = limit // 1500
                        if len(blocks) > count:
                            step = (len(blocks) - 1) / (count - 1)
                            window[k] = Passage(k, p.text, p.coverage, p.private,
                                                tuple(blocks[round(i * step)] for i in range(1, count)))
                    elif len(p.text) > limit:
                        window[k] = passage_for(k, p.text, p.coverage, p.private, limit)


def take(binding):
    with binding.chart_lock:
        return list(binding.__dict__.pop("clue_passages", {}).values())
