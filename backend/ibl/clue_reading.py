"""이번 턴에 읽은 자료를 짧게 붙든다. 발췌와 파일 이름은 단서 원장으로 보내지 않는다."""
from dataclasses import dataclass, replace
from pathlib import Path
import re
from urllib.parse import parse_qs, unquote, urlsplit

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
    address_hash: str = ""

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
    if params.get("op") == "transcript" and "youtube" in (config.get("read_resources") or {}):
        return "transcript"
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


def _transcript(params, envelope):
    # items는 같은 자막의 시간별 조각이다. 요약·제목·조각을 서로 다른 증거로 세지 않는다.
    video = envelope.get("video_id")
    body = envelope.get("transcript")
    if (envelope.get("success") is not True or envelope.get("error")
            or not isinstance(body, str) or not isinstance(video, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video) or not safe(video)
            or envelope.get("partial") or envelope.get("truncated")):
        return
    if params.get("video_id") and params["video_id"] != video:
        return
    url = params.get("url")
    if url and url != video:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        if host == "youtu.be":
            ids = [parsed.path.strip("/")]
        elif host == "youtube.com" or host.endswith(".youtube.com"):
            ids = (parse_qs(parsed.query).get("v") if parsed.path == "/watch"
                   else [parsed.path.rstrip("/").split("/")[-1]])
        else:
            return
        if ids != [video]:
            return
    if url or params.get("video_id"):
        return video, body


def _driver_document(path, project_path):
    from guide_registry import is_driver_document
    from runtime_utils import expand_body_path
    try:
        source = Path(expand_body_path(path))
        if not source.is_absolute() and project_path:
            source = Path(project_path) / source
        return is_driver_document(source)
    except (OSError, ValueError, RuntimeError):
        # 원문 소유를 판별하지 못한 자료는 독서 학습에 섞지 않는다.
        return True


def collect(kind, params, result, *, project_path=None):
    binding = execution_turn.current()
    if not binding or research_context.current():
        return  # 자료실이 있으면 읽기 영수증만 인정한다.
    shape, obj, items, _ = classify_currency(result)
    if shape == "error":
        return
    if kind == "document" and _driver_document(params.get("path"), project_path):
        # 네이티브 Read와 IBL 모두 이곳을 지난다. 혼합 답변의 공개 범위는 좁게 유지한다.
        with binding.chart_lock:
            if not binding.chart_closed:
                binding.clue_private = True
        return
    envelope = obj if isinstance(obj, dict) else {}
    direct = _body(obj)
    rows = [obj] if direct else (items or [])
    group = ""
    if kind == "transcript":
        transcript = _transcript(params, envelope)
        if not transcript:
            return
        group, body = transcript
        rows = [body]
    if kind == "document" and not direct and rows:
        rows = ["\n".join(_body(block) for block in rows)]
    for row in rows[:MAX_READS]:
        body = _body(row)
        if len(body.strip()) < 24:
            continue
        fields = row if isinstance(row, dict) else {}
        url = fields.get("url") or fields.get("link") or envelope.get("url") or params.get("url") or ""
        # 자막 조회 성공만으로 영상의 공개 범위는 알 수 없다. 공유 링크·추적 인자는 버린다.
        private = kind in ("document", "transcript") or not public_url(url)
        if kind == "full" and not all(public_url(u) for u in (
                params.get("url") or url, fields.get("resolved_url") or envelope.get("resolved_url") or url)):
            private = True
        coverage = "partial" if kind == "full" and (envelope.get("truncated") or envelope.get("partial")) else kind
        source = digest(encode([params.get("path") if kind == "document" else group or url,
                                digest(body.encode()), coverage]).encode())
        with binding.chart_lock:
            if binding.chart_closed:
                return
            window = binding.__dict__.setdefault("clue_passages", {})
            passage = passage_for(source, body, coverage, private, source_group=group)
            if (coverage == "full" and url and url == params.get("url")
                    and (fields.get("resolved_url") or envelope.get("resolved_url") or url) == url):
                passage = replace(passage, address_hash=digest(url.encode()))
            window[source] = passage
            if private:
                binding.clue_private = True
            if len(window) > MAX_READS:
                # 대량 조사에서는 검색 목록이 이미 연 본문을 밀어내지 않게 한다.
                snippets = [k for k, p in window.items() if p.coverage == "snippet"]
                candidates = snippets or list(window)
                window.pop(candidates[len(candidates) // 2])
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
                            window[k] = replace(p, extra=tuple(blocks[round(i * step)] for i in range(1, count)))
                    elif len(p.text) > limit:
                        smaller = passage_for(k, p.text, p.coverage, p.private, limit, source_group=p.source_group)
                        window[k] = replace(smaller, address_hash=p.address_hash)


def split_delivery(passages, answer):
    """직접 발행하고 다시 열어 확인한 창고 파일은 답변 쪽에서만 검토한다. 경로를 따라 읽지 않는다."""
    links = _LINK.findall(answer)
    if not links or not any(p.address_hash for p in passages):
        return passages, None
    from face_config import get_public_base
    base = get_public_base()
    if not base or not base.startswith("https://"):
        return passages, None
    targets = {digest(link[2:-1].encode()) for link in links if link[2:-1].startswith(base + "/f?path=")}
    copies = [p for p in passages if p.address_hash in targets]
    if not copies:
        return passages, None
    # 여러 판본이 있거나 발행 확인이 없으면 판단 근거로도 쓰지 않는다.
    remaining = [p for p in passages if p.address_hash not in targets]
    if (len(copies) != 1 or copies[0].extra or len(copies[0].text) > 40000
            or not re.search(r"(?:발행|게시|공개|작성|등록|저장)(?:을|를)?\s*(?:했|하였|완료)", redact(answer))):
        return remaining, None
    return remaining, copies[0]


def take(binding):
    with binding.chart_lock:
        return list(binding.__dict__.pop("clue_passages", {}).values())
