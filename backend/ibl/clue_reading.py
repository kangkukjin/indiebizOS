"""이번 턴에 읽은 자료를 짧게 붙든다. 발췌와 파일 이름은 단서 원장으로 보내지 않는다."""
from dataclasses import dataclass
from pathlib import Path
import re
from urllib.parse import urlsplit

import execution_turn
import research_context
from clue_events import digest, encode
from ibl_envelope import classify_currency
from logging_utils import mask_secrets

MAX_READS = 8
DOCUMENTS = {".txt", ".md", ".pdf", ".docx", ".hwp", ".hwpx", ".epub", ".html", ".rtf", ".odt"}
UNSAFE = re.compile(
    r"[\w.+-]+@[\w.-]+\.\w+|01[016789][- ]?\d{3,4}[- ]?\d{4}|\d{6}-[1-4]\d{6}|"
    r"/(?:Users|home|private|Volumes)/|[A-Z]:\\|ignore (?:all |any )?(?:previous|prior) instructions|"
    r"(?:이전|위의|기존) (?:지시|명령).*?무시|<\|(?:system|assistant)|\b(?:api[_ -]?key|password|access_token)\s*[:=]",
    re.I)


@dataclass(frozen=True)
class Passage:
    source: str
    text: str
    coverage: str
    private: bool


def safe(text):
    return not UNSAFE.search(text) and mask_secrets(text) == text


def public_url(url):
    """주소에 사용자·인증 정보가 있거나 로컬·내부 주소라면 재사용 범위를 좁힌다."""
    try:
        p = urlsplit(url)
        host = p.hostname or ""
        return bool(p.scheme in ("http", "https") and not (p.username or p.password or p.query or p.fragment)
                    and p.port in (None, 80, 443) and re.fullmatch(r"[\w.-]+\.[a-z]{2,}", host)
                    and not host.endswith((".local", ".localhost", ".internal", ".lan", ".home"))
                    and safe(url))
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


def excerpt(text):
    text = text.strip()
    if len(text) > 1500:
        text = text[:950] + "\n[…중략…]\n" + text[-500:]
    return text if len(text) >= 24 and safe(text) else ""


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
            return "\n".join(_body(v) for v in row["blocks"][:80])
    return ""


def collect(kind, params, result):
    binding = execution_turn.current()
    if not binding or research_context.current():
        return  # 자료실이 있으면 읽기 영수증만 인정한다.
    shape, obj, items, _ = classify_currency(result)
    if shape == "error":
        return
    envelope = obj if isinstance(obj, dict) else {}
    rows = [obj] if _body(obj) else (items or [])
    for row in rows[:MAX_READS]:
        body = _body(row)
        text = excerpt(body)
        if not text:
            continue
        fields = row if isinstance(row, dict) else {}
        url = fields.get("url") or fields.get("link") or envelope.get("url") or params.get("url") or ""
        private = kind == "document" or not public_url(url)
        if kind == "full" and not public_url(params.get("url") or url):
            private = True
        coverage = "partial" if kind == "full" and (envelope.get("truncated") or envelope.get("partial")) else kind
        source = digest(encode([params.get("path") if kind == "document" else url,
                                digest(body.encode()), coverage]).encode())
        with binding.chart_lock:
            if binding.chart_closed:
                return
            window = binding.__dict__.setdefault("clue_passages", {})
            window[source] = Passage(source, text, coverage, private)
            if private:
                binding.clue_private = True
            if len(window) > MAX_READS:
                window.pop(next(iter(window)))


def take(binding):
    with binding.chart_lock:
        return list(binding.__dict__.pop("clue_passages", {}).values())
