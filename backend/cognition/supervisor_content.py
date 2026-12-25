"""Content approval is bound to actual artifact bytes and observed source passages."""
import hashlib
import json
from pathlib import Path

SUBMISSION_ROLES = ("submission", "supporting_evidence")
#: 평가자에게 본문을 글자로 실을 수 있는 형식 — 제출물과 사용자가 가리킨 문서가 같은 목록을 쓴다.
TEXT_SUFFIXES = frozenset({".md", ".txt", ".html", ".json", ".csv", ".tsv", ".py", ".js", ".ts", ".tsx", ".jsx",
                           ".css", ".yaml", ".yml", ".sh", ".sql", ".toml", ".xml", ".svg", ".log"})


def read_body(path):
    """평가자에게 실을 본문과 파일 바이트의 지문. 싣지 못하면 까닭을 ValueError·OSError 로 말한다.

    PDF·워드 같은 문서는 글자를 뽑아 싣는다(ep8017: 논문 PDF 두 편이 말없이 빠져, 평가자가 실행자의 설명만
    보고 달성으로 판정했다). 지문은 뽑은 글자가 아니라 파일 바이트의 것이다 — 검수 중 변경은 파일로 가린다.
    """
    from document_converter import DOCUMENT_SUFFIXES, convert_document
    raw = path.read_bytes()
    suffix = path.suffix.lower()
    if suffix in TEXT_SUFFIXES:
        content = raw.decode("utf-8")
    elif suffix in DOCUMENT_SUFFIXES:
        converted = convert_document(str(path), max_chars=None)
        if converted.get("error"):
            raise ValueError(f"파일은 있으나({len(raw):,}바이트) 글자를 뽑지 못했습니다: {converted['error']}")
        content = converted.get("text") or ""
        if not content.replace("-", "").strip():  # 쪽 사이 구분선만 남은 PDF 도 빈 것이다
            raise ValueError(f"파일은 있으나({len(raw):,}바이트) 뽑을 글자가 없습니다(스캔 이미지일 수 있음)")
    else:
        raise ValueError(f"파일은 있으나({len(raw):,}바이트) 본문을 글자로 실을 수 있는 형식이 아닙니다")
    return content, hashlib.sha256(raw).hexdigest()


def _result_value(value):
    """실행 결과의 JSON만 해석한다. 명령문·로그 속 경로는 추측하지 않는다."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def _receipt_paths(value, *, submissions=None):
    """실행 반환 봉투의 파일 영수증. 원문/source/input/임의 데이터는 순회하지 않는다.

    영수증은 파일 후보의 출처일 뿐 완료 증명이 아니다. 실제 바이트·지문은
    discover가 읽고, 내용의 적합성은 기존 최종 평가가 판단한다.
    """
    value = _result_value(value)
    if isinstance(value, list):
        for item in value:
            yield from _receipt_paths(item, submissions=submissions)
    elif isinstance(value, dict):
        if (value.get("success") is False or value.get("executed") is False
                or value.get("not_executed") is True
                or value.get("exit_code") not in (None, 0)):
            return
        # path만 있는 목록/검색 행과 구분한다. src/source는 입력 자료다.
        if (any(key in value for key in ("bytes", "size", "chars", "sha256"))
                or value.get("role") in SUBMISSION_ROLES):
            if isinstance(value.get("path"), str):
                if submissions is not None and value.get("role") in SUBMISSION_ROLES:
                    submissions.add(value["path"])
                yield value["path"]
        for key in ("output_path", "output_file"):
            if isinstance(value.get(key), str):
                yield value[key]
        for key in ("value", "result", "items", "artifact", "artifacts", "stdout", "output"):
            if key in value:
                yield from _receipt_paths(value[key], submissions=submissions)


def result_paths(controller, call, *, submissions=None):
    """공통 출력 영수증은 도구 이름과 무관하게, 암묵적 path는 생산자에서만 읽는다."""
    from seam_metrics import is_shell_tool

    if call.get("is_error") or call.get("success") is False:
        return []
    name = (call.get("name") or call.get("tool_name") or "").rsplit("__", 1)[-1].rsplit("/", 1)[-1]
    name = name.rsplit(".", 1)[-1]
    runtime = call.get("runtime_calls") or []
    producer = is_shell_tool(name) or name in {"exec_command", "run_shell_command", "run_script"}
    producer |= any(row.get("action") in {"self:script", "self:write", "self:edit", "self:patch"}
                    for row in runtime if isinstance(row, dict))
    if not producer:
        shown = _result_value(call.get("result"))
        if isinstance(shown, dict) and shown.get("role") in SUBMISSION_ROLES:
            return list(_receipt_paths(shown, submissions=submissions))
        if isinstance(shown, dict):
            # Explicit output envelopes are already declared by the producer
            # adapter. Bare path/size in reads and searches remain input data.
            return list(_receipt_paths({key: value for key, value in shown.items()
                if key in {"output_path", "output_file", "artifact", "artifacts",
                           "success", "executed", "not_executed", "exit_code"}},
                submissions=submissions))
        return []
    shown = _result_value(call.get("result"))
    if isinstance(shown, dict):
        if (shown.get("success") is False or shown.get("executed") is False
                or shown.get("not_executed") is True):
            return []
        # 축약된 value만 보지 않고 이미 보존된 동일 실행의 원문을 읽는다.
        ref = shown.get("result_ref")
        if shown.get("edition") == 2 and isinstance(ref, dict) and ref.get("id"):
            try:
                raw = controller.store.read_evidence(ref["id"], 0, None)["text"]
                return list(_receipt_paths(raw, submissions=submissions))
            except (OSError, ValueError, KeyError):
                pass
    return list(_receipt_paths(shown, submissions=submissions))


def discover(controller, response, tool_calls=None, *, submitted=()):
    """Snapshot the files explicitly delivered in the answer, not the execution trail.

    A referenced existing file is a final result too. Creation provenance and
    links inside the delivered document do not participate in this comparison.

    주인 턴은 프로젝트와 공유창고를 함께 연다(ep8018: 보고서가 공유창고에만 있어 제출물 0자로 달성이 났다).
    회원 등 다른 신원의 답에 적힌 경로로 주인 창고를 읽지 않는다. 경계 밖 링크는 읽지 않은 까닭을 남긴다.
    """
    import principal
    from cognitive_eval import CognitiveEvalMixin
    from research_review import local_link_paths, outside_links, submission_paths
    from warehouse_paths import root as warehouse_root
    root = Path(controller.project_path).resolve()
    owner = principal.is_owner()
    shared = (warehouse_root(),) if owner else ()
    paths = set(submitted) | submission_paths(response, root, *shared) | local_link_paths(response, root, *shared)
    artifacts, seen = [], set()
    for name in sorted(paths):
        path = (root / name).resolve()
        if path in seen:
            continue
        seen.add(path)
        # 폴더 링크는 제출물 본문이 아니고, 그림은 시각 증거로 따로 간다(그쪽이 오류도 적는다).
        if path.is_dir() or path.suffix.lower() in CognitiveEvalMixin._VISUAL_EXTS:
            continue
        try:
            content, fingerprint = read_body(path)
        except (OSError, UnicodeError, ValueError) as exc:
            artifacts.append({"path": str(path), "error": str(exc)})
            continue
        ref = controller.store.evidence(content)
        artifacts.append({"path": str(path), "hash": fingerprint,
                          "evidence_id": ref["id"], "chars": len(content), "role": "submission"})
    for name in sorted(outside_links(response, root, *shared)) if owner else ():
        if Path(name).resolve() not in seen and Path(name).suffix.lower() not in CognitiveEvalMixin._VISUAL_EXTS:
            artifacts.append({"path": name, "error": "파일은 있으나 프로젝트와 공유창고 밖이라 본문을 싣지 않았습니다"})
    return artifacts
