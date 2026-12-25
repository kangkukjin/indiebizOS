import contextvars
import os
import sys
import re
import time
import subprocess
import shlex
import shutil
import json
from datetime import datetime
from pathlib import Path
import importlib.util
from ibl_edition import text_result
from source_observation import observed_tool

_CURRENT_DIR = Path(__file__).parent

_SIBLINGS = {}


def _load_sibling(module_name):
    """같은 폴더의 형제 모듈 — 이 핸들러 인스턴스가 한 번 적재해 쥔다(세대가 바뀌면 핸들러째 새로 뜬다)."""
    from common.pkg_utils import load_sibling
    return load_sibling(__file__, module_name, cache=_SIBLINGS)

_file_io = _load_sibling("essentials_file_io")
_command = _load_sibling("essentials_command")
_fs_find = _load_sibling("fs_find")
_normalize_read_range = _load_sibling("fs_read_range").normalize_read_range
_text_read_bounds = _load_sibling("fs_read_range").text_read_bounds

# 시스템 AI 전용 상태 폴더 (data/system_ai_state/)
DATA_PATH = Path(__file__).parent.parent.parent.parent
SYSTEM_AI_STATE_PATH = DATA_PATH / "system_ai_state"


_state_paths = _load_sibling("essentials_state_paths")


def get_state_paths(project_path: str, agent_id: str = None) -> dict:
    return _state_paths.get_state_paths(project_path, agent_id, SYSTEM_AI_STATE_PATH)


# 위험한 명령어 패턴 (정규식, 사용자 승인 필요)
# 단어 경계(\b)를 사용하여 'add'에서 'dd'가 매칭되는 등의 오탐 방지
import re
from runtime_utils import detect_body, expand_body_path  # 경로 펼침 단일 해소점 (~workspace/·~)

DANGEROUS_PATTERNS_RE = [
    # 파일 삭제/수정
    r'\brm\s', r'\brmdir\b', r'\bunlink\b',
    # 권한 관련
    r'\bsudo\b', r'\bchmod\b', r'\bchown\b', r'\bchgrp\b',
    # 디스크 관련 위험 명령어
    r'\bdd\s', r'\bmkfs\b', r'\bformat\b', r'\bdiskutil\s+erase\b', r'\bdiskutil\s+partitionDisk\b',
    # 시스템 종료/재시작
    r'\bshutdown\b', r'\breboot\b', r'\bhalt\b',
    # 프로세스 종료
    r'\bkill\s', r'\bkillall\b', r'\bpkill\b',
]

_DANGEROUS_RE = re.compile('|'.join(DANGEROUS_PATTERNS_RE), re.IGNORECASE)


# ── 쓰기 관문 (docs/SELF_REPAIR_ONE_PATH_DESIGN_2026_12_03.md) ──
# 에이전트는 정본을 직접 고친다. 관문은 술어 하나(program_boundary.write_decision)이고, 몸은 통과한 쓰기의
# 앞·뒤 내용을 턴 기록(turn_changes)에 남겨 그 턴의 변경만 되돌릴 수 있게 한다. 운영 워커는 봉인 세대에서
# 도므로 정본 쓰기는 도는 시스템에 닿지 않는다 — 운영에 올리는 문은 [self:patch]{op:"apply"} 뒤의 세대 교체 하나다.
# repo 루트는 backend+frontend 동시 존재로 독립 탐지 — 설치 위치·경로 깊이에 안 흔들림.
def _find_repo_root():
    env = os.environ.get("INDIEBIZ_SOURCE_ROOT")  # 세대 사본에서 돌 때 편집·git 의 정본(2026-10-27 G1)
    if env and (Path(env) / "backend").is_dir():
        return Path(env)
    p = Path(__file__).resolve()
    for anc in p.parents:
        if (anc / "backend").is_dir() and (anc / "frontend").is_dir():
            return anc
    return None  # 미탐지 시 관문 fail-open(정상 쓰기를 막지 않음 > 안전 과잉)

_REPO_ROOT = _find_repo_root()
_SELF_FILE = os.path.realpath(__file__)
# 한 도구 호출이 관문을 지나 쓴 경로들 — 호출이 끝날 때 뒤 내용을 턴 기록에 남긴다(execute).
_pending_writes = contextvars.ContextVar("essentials_pending_writes", default=None)
import write_gate as _gate


def _home():
    return str(_REPO_ROOT) if _REPO_ROOT is not None else None


def _turn():
    return _gate.turn()


def _user_origin(turn=None) -> bool:
    return _gate.user_origin(turn)


def _write_refusal(abs_path: str) -> str | None:
    """쓰기 대상이 거절되면 그 문장, 허용이면 None(정본=write_gate.refusal)."""
    return _gate.refusal(abs_path, _home()) if _REPO_ROOT is not None else None


def _owner_only_path(abs_path: str) -> bool:
    return _gate.owner_only_path(abs_path, _home())


def _program_folder(abs_path: str) -> bool:
    return _gate.program_folder(abs_path, _home())


_FOLDER_REFUSAL = _gate.FOLDER_REFUSAL


def _note_write(abs_path: str):
    """관문을 지난 쓰기의 앞 내용을 턴 기록에 남긴다. 뒤 내용은 도구 호출이 끝날 때 남긴다(execute)."""
    pending = _pending_writes.get()
    if pending is not None and _gate.before(abs_path, _home()):
        pending.append(abs_path)


def _content_refusal(path: str, new_content=None) -> str | None:
    return _gate.content_refusal(path, new_content, _home())


def live_effect_note(path: str) -> str:
    """편집 결과에 붙는 **반영 사실 한 줄**(정본=write_gate.effect_note)."""
    return _gate.effect_note(path, _home())


def _validate_path_in_scope(path: str, project_path: str) -> str | None:
    """쓰기 대상 경로가 허용 범위인지 검증. 벗어나면 에러 메시지 반환, 정상이면 None(그리고 턴 기록에 올린다).

    1. 쓰기 관문(write_gate.refusal) — 절대/상대 무관, 최종 실경로로 판정.
    2. 상대 경로가 ../로 프로젝트 밖으로 나가는 경우 차단.
    절대 경로는 관문을 지나면 허용(시스템 파일·다른 프로젝트 접근).
    """
    abs_target = path if os.path.isabs(path) else os.path.join(project_path, path)
    refusal = _write_refusal(abs_target)
    if refusal:
        return refusal
    if not os.path.isabs(path):
        abs_path = os.path.abspath(os.path.join(project_path, path))
        abs_project = os.path.abspath(project_path)
        if not abs_path.startswith(abs_project + os.sep) and abs_path != abs_project:
            return f"Error: 프로젝트 범위를 벗어나는 상대 경로입니다: {path} → {abs_path}"
    _note_write(os.path.abspath(abs_target))
    return None


def is_dangerous_command(command: str) -> bool:
    """명령어가 위험한지 검사 (정규식 단어 경계 사용)"""
    return bool(_DANGEROUS_RE.search(command))

# _get_path/_truthy/_fill_pdf/_fill_docx 는 office_ops.py 로 이동 (2026-07-18 모듈화).
# _get_path 는 다른 분기(read/write/edit/make_directory/propose_patch)도 쓰므로 별칭 유지.
_office = _load_sibling("office_ops")
_read_extra = _load_sibling("doc_read_extra")   # hwp/hwpx/pptx/epub 읽기 (2026-09-15)
_EXTRA_READ_FORMATS = ("hwp", "hwpx", "pptx", "epub")
_get_path = _office._get_path


# ── op 디스패처 (--check 가 AST 로 키 정확 비교) ──
# 로직은 형제 모듈(webapp_registry.py / sheet_ops.py) — 1500줄 규칙, 본체는 형제에.

_SIBLING_MODS = {}


def _sib_op(module_name, fn_name):
    """형제 모듈 lazy-load op 래퍼 — 첫 호출 때 로드해 캐시."""
    def _call(tool_input):
        mod = _SIBLING_MODS.get(module_name)
        if mod is None:
            mod = _SIBLING_MODS[module_name] = _load_sibling(module_name)
        return getattr(mod, fn_name)(tool_input)
    return _call


def _patch_op(fn_name):
    """[self:patch] 의 op 래퍼 — 관문이 아는 것(repo 루트·지금 턴·주인 기원·쓰기 관문)을 주입해 형제 turn_patch 에 넘긴다."""
    def _call(tool_input):
        mod = _SIBLING_MODS.get("turn_patch")
        if mod is None:
            mod = _SIBLING_MODS["turn_patch"] = _load_sibling("turn_patch")
        turn = _turn()
        return getattr(mod, fn_name)({
            **tool_input,
            "path": _get_path(tool_input),
            "old_string": tool_input.get("old_string") or tool_input.get("old"),
            "new_string": tool_input.get("new_string") or tool_input.get("new"),
            "reason": tool_input.get("reason") or tool_input.get("rationale") or "",
            "_repo_root": str(_REPO_ROOT) if _REPO_ROOT is not None else None,
            "_turn": turn,
            "_user_origin": _user_origin(turn),
            "_refusal": _write_refusal,
            "_content_refusal": _content_refusal,
            "_note_write": _note_write,
        })
    return _call


_OP_DISPATCHERS = {
    "webapp_op": {
        "list": _sib_op("webapp_registry", "op_list"),
        "status": _sib_op("webapp_registry", "op_status"),
        "register": _sib_op("webapp_registry", "op_register"),
        "remove": _sib_op("webapp_registry", "op_remove"),
    },
    # 범용 작업 공간(2026-10-05) — 문서·시트·코딩의 세션 op 를 한 낱말로 흡수(essentials_workspace → workspace_sessions)
    "workspace_op": {
        "open": _sib_op("essentials_workspace", "op_open"),
        "snapshot": _sib_op("essentials_workspace", "op_snapshot"),
        "read": _sib_op("essentials_workspace", "op_read"),
        "propose": _sib_op("essentials_workspace", "op_propose"),
        "apply": _sib_op("essentials_workspace", "op_apply"),
        "save": _sib_op("essentials_workspace", "op_save"),
        "export": _sib_op("essentials_workspace", "op_export"),
        "versions": _sib_op("essentials_workspace", "op_versions"),
        "restore": _sib_op("essentials_workspace", "op_restore"),
        "close": _sib_op("essentials_workspace", "op_close"),
        "capabilities": _sib_op("essentials_workspace", "op_capabilities"),
        "recover": _sib_op("essentials_workspace", "op_recover"),
        "collaborate": _sib_op("essentials_workspace", "op_collaborate"),
    },
    "sheet_op": {
        "find": _sib_op("sheet_ops", "op_find"),
        "append": _sib_op("sheet_ops", "op_append"),
        "update": _sib_op("sheet_ops", "op_update"),
        "range": _sib_op("sheet_range_ops", "op_range"),
        "range_write": _sib_op("sheet_range_ops", "op_range_write"),
        "calculate": _sib_op("sheet_range_ops", "op_calculate"),
    },
    "document_op": {
        "inspect": _sib_op("docx_edit_ops", "op_inspect"),
        "edit": _sib_op("docx_edit_ops", "op_edit"),
    },
    # JSON 원장 — 등록 스크립트에서 승격(2026-09-04, 사용자 판정 언어 개정). 관문 넷은 ledger_ops 머리말.
    "ledger_op": {
        "select": _sib_op("ledger_ops", "op_select"),
        "append": _sib_op("ledger_ops", "op_append"),
        "upsert": _sib_op("ledger_ops", "op_upsert"),
        "set": _sib_op("ledger_ops", "op_set"),
    },
    # SQLite 읽기 전용 조회 — Bash sqlite3 우회(새 요청 2주 65회)를 문장으로(2026-09-05). 관문은 sqlite_ops 머리말.
    "sqlite_op": {
        "query": _sib_op("sqlite_ops", "op_query"),
        "tables": _sib_op("sqlite_ops", "op_tables"),
        "schema": _sib_op("sqlite_ops", "op_schema"),
    },
    "script_op": {
        "list": _sib_op("script_ops", "op_list"),
        "register": _sib_op("script_ops", "op_register"),
        "run": _sib_op("script_ops", "op_run"),
        "status": _sib_op("script_ops", "op_status"),
        "remove": _sib_op("script_ops", "op_remove"),
    },
    # 몸 변화 회상 6 + 각인 1 — git 원장을 items 로. commit 만이 유일한 쓰기 굴절
    # (개서·전파는 낱말이 없다 — body_ops.py 머리말·docs/SELF_EVOLUTION_AUTOMATION_HANDOFF.md)
    "body_op": {
        "changes": _sib_op("body_ops", "op_changes"),
        "log": _sib_op("body_ops", "op_log"),
        "file": _sib_op("body_ops", "op_file"),
        "writes": _sib_op("body_ops", "op_writes"),
        "trajectory": _sib_op("body_ops", "op_trajectory"),
        "diff": _sib_op("body_ops", "op_diff"),
        "commit": _sib_op("body_ops", "op_commit"),
    },
    # 턴이 정본에 남긴 변경의 현황·확정·되돌리기와, 주인이 시키지 않은 턴의 제안(turn_patch).
    "patch_op": {
        "propose": _patch_op("op_propose"),
        "apply": _patch_op("op_apply"),
        "status": _patch_op("op_status"),
        "discard": _patch_op("op_discard"),
    },
}
_OP_DEFAULTS = {"webapp_op": "list", "sheet_op": "find", "script_op": "list", "ledger_op": "select", "sqlite_op": "query",
                "patch_op": "status", "body_op": "changes", "document_op": "inspect", "workspace_op": "capabilities"}


_file_views = _fs_find.file_views


# 출구에서 평문 실패를 공통 실패 봉투로 감싸도 되는 도구 — 성공 본문이 외부 텍스트가 아니라 접두가 모호하지 않다.
# read_file(원문 그대로)·run_command(셸 출력 그대로)는 정상 본문이 `Error:` 로 시작할 수 있어 제외된다.
# 판본 2 경계에서는 어댑터가 평문 `Error:` 를 프로토콜 규약으로 TOOL 로 읽는다(ibl_v2_adapters, 74회차 후속);
# 이 봉투는 판본 1 파이프(workflow_verdict)·조종실이 읽는 모양이다.
_ENVELOPED_FAILURE_TOOLS = ("copy_path", "move_path", "delete_path")


@observed_tool
def execute(tool_input: dict, context) -> str:
    token = _pending_writes.set([])
    try:
        result = _execute(tool_input, context)
    except (PermissionError, ValueError, RuntimeError) as exc:
        return json.dumps({"success": False, "error": str(exc)}, ensure_ascii=False)
    finally:
        pending = _pending_writes.get()
        _pending_writes.reset(token)
        _gate.after(pending, _home())
    if context.tool_name in _ENVELOPED_FAILURE_TOOLS and isinstance(result, str) and result.startswith("Error:"):
        return json.dumps({"success": False, "error": result.removeprefix("Error:").strip()}, ensure_ascii=False)
    return result


def _execute(tool_input: dict, context) -> str:
    """ToolContext 기반 신규 시그니처."""
    tool_name = context.tool_name
    project_path = context.project_path
    agent_id = context.agent_id

    # op 디스패처 액션 ([self:webapp]·[self:sheet] — music-player execute 규약)
    # _project_path(상대경로 해석)·_path_guard(쓰기 범위 검증)를 주입 — 형제 모듈이 소비.
    if tool_name in _OP_DISPATCHERS:
        op = tool_input.get("op") or _OP_DEFAULTS.get(tool_name)
        if tool_name == "script_op" and detect_body().get("kind") == "phone":
            from indiebiz_app_scripts import run_ibl
            return json.dumps(run_ibl(tool_input, project_path), ensure_ascii=False)
        if tool_name == "script_op" and "input_as" in tool_input and op != "run":
            return json.dumps({"success": False, "error": "input_as는 run 전용입니다."}, ensure_ascii=False)
        if tool_name == "sheet_op" and "if_exists" in tool_input and op not in ("range_write", "calculate"):
            return json.dumps({"success": False, "error": "if_exists는 range_write/calculate의 결과 파일 정책입니다."}, ensure_ascii=False)
        fn = _OP_DISPATCHERS[tool_name].get(op)
        if fn is None:
            return json.dumps({"success": False,
                               "message": f"알 수 없는 op: {op} (가능: {', '.join(_OP_DISPATCHERS[tool_name])})"},
                              ensure_ascii=False)
        try:
            return json.dumps(fn({**tool_input, "_project_path": project_path,
                                  "_path_guard": _validate_path_in_scope, "_code_path": _owner_only_path}), ensure_ascii=False)
        except Exception as e:
            return json.dumps({"success": False, "error": f"{tool_name} 오류: {e}"}, ensure_ascii=False)

    # 단일 액션 패턴: read {format} 통합 액션. format 명시 또는 확장자 자동 인식.
    if tool_name == "read_op":
        try:
            tool_input = _normalize_read_range(tool_input)
        except ValueError as exc:
            return json.dumps({"success": False, "error": f"read 범위 오류: {exc}"}, ensure_ascii=False)
        # 파이프라인 자동 바인딩: path 가 없으면 직전 step 결과에서 파일 경로 추출.
        # "방금 찾은 파일을 읽기"([self:file_find]{...} | take: 1 >> [self:read]) 조합 개통.
        if not (tool_input.get("path") or tool_input.get("file_path") or tool_input.get("target")):
            prev = tool_input.get("_prev_result") or tool_input.get("params", {}).get("_prev_result", "")
            if prev:
                try:
                    from ibl_executors import extract_path_from_prev
                    extracted = extract_path_from_prev(prev if isinstance(prev, str) else json.dumps(prev, ensure_ascii=False))
                    if extracted:
                        tool_input = {**tool_input, "path": extracted}
                except Exception:  # noqa: BLE001 — 추출 실패 시 기존 경로 없음 흐름
                    pass
        fmt = (tool_input.get("format") or "").strip().lower()
        if not fmt:
            raw = _get_path(tool_input)
            ext = os.path.splitext(raw)[1].lower().lstrip(".")
            if ext == "pdf":
                fmt = "pdf"
            elif ext in ("docx", "doc"):
                fmt = "docx"
            elif ext in ("xlsx", "xlsm", "xls"):
                fmt = "xlsx"
            elif ext in _EXTRA_READ_FORMATS:   # hwp/hwpx/pptx/epub (2026-09-15 확장)
                fmt = ext
            else:
                fmt = "text"
        # 분기 후 tool_name 재할당해 기존 코드로 위임
        if fmt == "pdf":
            tool_name = "read_pdf"
        elif fmt == "docx":
            tool_name = "read_docx"
        elif fmt in ("xlsx", "xlsm", "xls"):
            tool_name = "read_xlsx"
        elif fmt in _EXTRA_READ_FORMATS:
            tool_name = f"read_{fmt}"
        else:
            tool_name = "read_file"

    try:
        if tool_name == "read_file":
            raw_path = _get_path(tool_input)
            # system_docs/ 경로는 어떤 프로젝트에서든 data/system_docs/로 매핑
            if raw_path.startswith("system_docs/") and not os.path.isabs(raw_path):
                from runtime_utils import get_base_path
                path = str(get_base_path() / "data" / raw_path)
            else:
                path = os.path.join(project_path, raw_path)
            # client:true — 파일을 바이너리로 읽어 호출한 몸(폰)이 네이티브 저장하도록 b64 봉투로 반환.
            # 폰 /ibl/execute 프록시(phone_api)가 download_in_client+b64 를 가로채 MediaStore(Music)에
            # 네이티브 저장 → 음악앱이 인식(오프라인·백그라운드·잠금화면 재생). 텍스트 read 와 달리
            # 바이너리(mp3·pdf·이미지)를 나른다. 일반 능력: 어떤 맥 파일이든 부른 몸으로. (오디오 브리핑
            # "폰에 저장" 이 소비자 — [self:read]{path, client:true, mime:"audio/mpeg"}@hub)
            if tool_input.get("client"):
                import base64 as _b64
                import mimetypes as _mt
                if not os.path.isfile(path):
                    return json.dumps({"success": False, "error": f"파일을 찾을 수 없습니다: {path}"}, ensure_ascii=False)
                with open(path, 'rb') as _bf:
                    _bytes = _bf.read()
                _fn = os.path.basename(path)
                _mime = (tool_input.get("mime") or "").strip() or _mt.guess_type(_fn)[0] or "application/octet-stream"
                return json.dumps({
                    "success": True, "download_in_client": True,
                    "filename": _fn, "mime": _mime, "bytes": len(_bytes),
                    "b64": _b64.b64encode(_bytes).decode("ascii"),
                    "message": f"{_fn} 을(를) 폰에 저장 준비",
                }, ensure_ascii=False)
            # blocks: 문서를 *타입 있는 문서 IR* items 로 반환(2026-07-03 승격 — 옛 {text}
            # 문단 조각은 표면에서 마크다운이 생으로 보였음). markdown_to_blocks(backend/doc_ir)
            # 가 heading/list/quote/table/code/divider 를 살려 blocks 뷰·render_document 가
            # 그대로 소비. docx·pdf 읽기의 자체 IR 방출과 같은 통화로 3경로 정렬.
            # 원문은 message 로도 보존. 어느 파일이든 쓰는 일반 표시 옵션.
            file_size = os.path.getsize(path)
            data_format = (tool_input.get("format") or os.path.splitext(path)[1].lstrip(".")).lower()
            structured = tool_input.get("blocks") and data_format in {"json", "csv", "tsv"}
            content, total, start, end, ranged, truncated = _file_io.read_text_window(
                path, tool_input, _text_read_bounds,
                max_chars=None if structured else _file_io.TEXT_PREVIEW_CHARS)
            if tool_input.get("blocks") and data_format == "json" and not ranged and not truncated and content.strip():
                parsed = _file_io.structured_data(content, data_format, path)
                return json.dumps({"success": True, "text": content, "blocks": [],
                                   "structured_data": parsed, "path": path}, ensure_ascii=False,
                                  default=str)
            if tool_input.get("blocks") and data_format in {"csv", "tsv"} and not ranged and not truncated:
                try:
                    data = _file_io.structured_data(content, data_format, path)
                except ValueError as exc:
                    raise ValueError(f"{path}: {exc}") from exc
                return json.dumps({"success": True, "text": content, "blocks": [],
                                   "structured_data": data, "path": path}, ensure_ascii=False)
            if tool_input.get("blocks"):
                from doc_ir import markdown_to_blocks
                parts = markdown_to_blocks(content)
                env = {"success": True, "items": parts, "message": content,
                       "path": path, "count": len(parts)}
                if ranged:
                    env.update(start_line=start + 1 if content else None,
                               end_line=end if content else None, total_lines=total)
                if truncated:
                    env.update(truncated=True, total_lines=total,  # truncation-scope: bounded — 파일 범위 선택과 자원 상한을 truncations로 구분; 전체 목록은 false
                               warning=_file_io.preview_note(total))
                return json.dumps(env, ensure_ascii=False)
            if ranged:
                span = f"{start + 1}-{end}" if content else "없음"
                return f"[줄 {span} / 전체 {total}줄, {file_size:,}바이트]\n" + content
            if truncated:
                content += (f"\n\n... (파일이 {file_size // 1000}KB로 큽니다. {_file_io.preview_note(total)})")
            return content

        elif tool_name == "write_file":
            raw_path = _get_path(tool_input)
            if not raw_path:
                return json.dumps({"success": False, "error": "파일 경로(path)가 지정되지 않았습니다."}, ensure_ascii=False)
            # 배치 규칙(절대경로 존중 / 디렉토리 포함 상대는 프로젝트 기준 / bare 파일명은
            # outputs/ 리다이렉트)의 정본은 ToolContext.resolve_output_path 하나다 —
            # 이 자리가 그 규약의 **출처**지만, 형제 emitter 셋이 같은 규칙을 각자 들고
            # 있다가 3인3색이 된 것이 29회차 F29-2 였다. 출처도 정본을 통과시켜야
            # 다음 변경이 갈라지지 않는다(J29-1).
            _res = context.resolve_output_path(raw_path, guard=_validate_path_in_scope)
            if _res.get("error"):
                return _res["error"]
            path = _res["path"]
            from script_workspace import prepare_path
            prepare_path(path)
            redirected = _res["redirected"]
            # 싱크 본체는 형제 sink_ops(2026-09-02, 1500줄 규칙) — 경로·관문은 여기서 끝내고 넘긴다.
            _sink = _SIBLING_MODS.get("sink_ops")
            if _sink is None:
                _sink = _SIBLING_MODS["sink_ops"] = _load_sibling("sink_ops")
            return _sink.write_sink(tool_input, path, redirected, content_refusal=_content_refusal,
                                    effect_note=live_effect_note, agent_id=agent_id)

        elif tool_name == "fill_op":
            # 양식 채우기(PDF 폼/DOCX 자리표시자) — office_ops 로 이동 (2026-07-18 모듈화).
            return _office.fill_op(tool_input, project_path)

        elif tool_name == "list_directory":
            hash_content = _fs_find.hash_requested(tool_input)
            dir_path = os.path.join(project_path, expand_body_path(tool_input.get("dir_path") or tool_input.get("path") or tool_input.get("target") or "."))
            from source_observation import file_state, listing_evidence, capture
            observation_before = file_state(dir_path)
            import unicodedata
            items = sorted(os.listdir(dir_path), key=lambda n: (unicodedata.normalize("NFC", n), n))
            # 선언(ibl_actions.yaml 의 list.params.pattern)이 약속한 glob 을 실제로 건다.
            # ★2026-09-03 #repair: 선언만 있고 여기서 읽는 곳이 없어 pattern 이 **조용히**
            #   무시됐다 — [self:list]{path:"/tmp", pattern:"ait_*.json"} 이 /tmp 전체를
            #   절단까지 돌려줬다(같은 glob 을 [self:file_find] 는 처리하므로, 어휘가
            #   약속한 것을 구현이 안 지킨 자리다). 여기서 안 걸면 '0건'과 '필터 없음'이
            #   구별되지 않는다.
            pattern = tool_input.get("pattern")
            total_before = len(items)
            if pattern:
                items = [n for n in items if _fs_find.match_basename(n, pattern)]
            text = "\n".join(items)
            # === 공유 통화 table {columns, rows} (비파괴 ADD) ===
            # 파일 목록 → [이름, 크기, 수정일, 경로]. 디렉터리는 크기 "".
            rows = []
            records = []  # records 통화(보편) — 파일=명사. 선언 returns:records와 일치.
            for name in items:
                record, row = _file_views(os.path.join(dir_path, name), hash_content=hash_content)
                records.append(record)
                rows.append(row)
            capture(listing_evidence(dir_path, observation_before, records, pattern=pattern))
            table = {"columns": ["이름", "크기", "수정일", "경로"], "rows": rows}
            _out = {"text": text, "table": table, "items": records, "total": len(records)}
            if pattern:
                # 필터가 걸렸다는 사실을 봉투가 말한다 — 0건일 때 '없다'와 '패턴이 안 맞았다'를
                # 부르는 쪽이 구별할 수 있어야 한다.
                _out["pattern"] = pattern
                _out["total_before_pattern"] = total_before
            return json.dumps(_out, ensure_ascii=False)

        elif tool_name == "grep_files":
            # 구현=fs_grep.py 형제 모듈 (2026-08-08 분리 — 1500줄 규칙.
            # 전수 계수·결정적 표본·total/truncated 봉투는 그 파일에)
            mod = _SIBLING_MODS.get("fs_grep")
            if mod is None:
                mod = _SIBLING_MODS["fs_grep"] = _load_sibling("fs_grep")
            return mod.run(tool_input, project_path)

        elif tool_name == "get_current_time":
            fmt = tool_input.get("format", "%Y-%m-%d %H:%M:%S %Z%z")
            return text_result(datetime.now().astimezone().strftime(fmt))

        elif tool_name == "ai_ask":
            # 시스템 AI 원샷 호출 — 도구·다단계 없이 경량 LLM 으로 즉답. [self:ask]
            # 능력=어휘: 앱(선언형/커스텀)이 raw fetch 없이 IBL 로 AI 를 부른다.
            prompt = (tool_input.get("prompt") or "").strip()
            if not prompt:
                return json.dumps({"success": False, "error": "prompt(지시/질문)가 필요합니다."}, ensure_ascii=False)
            # context 명시가 없으면 파이프 입력(_prev_result)을 맥락으로 받는다 → 조합 가능
            # (예: [sense:search_gnews]{...} >> [self:ask]{prompt: "요약해줘"}).
            ctx = tool_input.get("context")
            if ctx is None:
                prev = tool_input.get("_prev_result")
                if prev not in (None, ""):
                    ctx = prev if isinstance(prev, str) else json.dumps(prev, ensure_ascii=False)
            if ctx is not None and not isinstance(ctx, str):
                ctx = json.dumps(ctx, ensure_ascii=False)
            message = f"{ctx}\n\n---\n\n{prompt}" if ctx else prompt
            sys_prompt = (tool_input.get("system") or
                          "당신은 앱에 내장된 유능한 조수입니다. 사용자의 지시에 간결하고 정확하게 답하세요. "
                          "불필요한 서론·맺음말 없이 요청한 결과만 반환하세요.")
            try:
                from consciousness_agent import oneshot_ai_call
                answer = oneshot_ai_call(message, system_prompt=sys_prompt, role="background")
            except Exception as e:
                return json.dumps({"success": False, "error": f"AI 호출 실패: {e}"}, ensure_ascii=False)
            if not answer:
                return json.dumps({"success": False, "error": "AI 응답을 받지 못했습니다(모델 미설정 가능)."}, ensure_ascii=False)
            return json.dumps({"result": answer, "text": answer}, ensure_ascii=False)

        elif tool_name == "glob_files":
            hash_content = _fs_find.hash_requested(tool_input)
            pattern = tool_input.get("pattern")
            if not pattern:  # 메타 검색 모드(구 fs_query 흡수 2026-08-05) — fs_meta.py 분리
                return _load_sibling("fs_meta").meta_query_or_error(tool_input, project_path)

            # 검색 루트 결정 (우선순위: path > root_path > project_path)
            # - 절대경로(/...): 그대로 사용 → 컴퓨터 어디든 검색 가능
            # - ~ 시작: 홈 디렉토리로 확장
            # - 상대경로: project_path 기준
            # - 미지정: project_path
            root = _fs_find.resolve_root(tool_input, project_path)

            # 적지 않으면 패턴에 맞는 것 전부다(셸의 find 와 같다, 0=개수 제한 없음). 남는 경계는 시간 예산뿐이다 —
            # 옛 기본 200 은 limit 없는 찾기를 모두 '덜 읽음'으로 거절하게 했다(2026-12-24).
            asked = tool_input.get("limit", tool_input.get("max_results"))
            try:
                max_results = int(asked)
            except (TypeError, ValueError):
                asked, max_results = None, 0

            absolute_paths, cut, skips = _fs_find.find(root, pattern, max_results)
            total = len(absolute_paths)
            # 잘림의 두 갈래: 호출자가 적은 limit 은 고른 일부(selection), 시간 예산은 못 읽은 원천(source).
            truncations, warning = [], None
            if cut == "limit":
                truncations.append({"scope": "selection", "reason": "limit", "selected": total, "limit": max_results})
            elif cut == "time":
                budget = int(_fs_find.FIND_DEADLINE_S)
                truncations.append({"scope": "source", "reason": f"시간 예산 {budget}초", "selected": total})
                warning = ("path 를 더 깊은 폴더로 좁히거나, `**` 대신 단계를 적거나(예: pattern:\"*/x.md\"), "
                           "pattern 대신 search_term(이름 일부, 색인 검색)을 쓰세요.")
            skipped = skips.text()
            if skipped:
                skipped = f"들어가지 않은 곳: {skipped}. 안을 보려면 그 폴더를 path 로 주세요."
            envelope = {"total": total, "total_complete": cut is None, "truncated": cut is not None,  # truncation-scope: bounded — 명시 limit 선택과 기본 상한·시간 예산을 truncations로 구분
                        "truncations": truncations, "excluded": skipped or None}

            if absolute_paths:
                header_parts = [f"{total}개 매칭" + ("" if cut is None else " (더 있을 수 있음)")]
                if cut == "limit":
                    header_parts.append(f"(limit {max_results}개까지만 반환 — 더 받으려면 limit 을 올리거나 path 를 좁히세요)")
                if warning:
                    header_parts.append(f"(시간 예산 도달 — 부분 결과. {warning})")
                header_parts.append(f"root: {root}")
                if skipped:
                    header_parts.append(skipped)
                header = " | ".join(header_parts)
                text = header + "\n" + "\n".join(absolute_paths)
                # === 공유 통화 table {columns, rows} (비파괴 ADD) ===
                # 매칭 파일 → [이름, 크기, 수정일, 경로]. 디렉터리는 크기 "".
                rows = []
                records = []  # records 통화(보편) — 파일=명사. 선언 returns:records와 일치.
                for p in absolute_paths:
                    record, row = _file_views(p, hash_content=hash_content)
                    records.append(record)
                    rows.append(row)
                table = {"columns": ["이름", "크기", "수정일", "경로"], "rows": rows}
                # 잘림·제외는 기계가 읽는 봉투 키로도 싣는다 — text 헤더에만 살면 파이프에서 소멸한다.
                # 값이 목록이라 excluded 는 판본 2 에서 떨어진다. warning 은 실행 기록(execution_notes)으로 남는다.
                return json.dumps({"text": text, "table": table, "items": records, **envelope,
                                   # 잘린 결과는 거절문이 되므로 고칠 길만 싣는다(제외는 excluded 에 있다).
                                   **({"warning": warning or skipped} if warning or (skipped and not truncations) else {})},
                                  ensure_ascii=False)

            # 결과 없을 때 — 힌트는 준 것을 안 준 것처럼 말하지 않는다(2026-08-29 ①:
            # path 를 이미 준 호출에 "path 를 쓰세요"는 오진단 — 다른 원인을 못 보게 한다).
            if not os.path.isdir(root):
                hint = f"path 가 있는 폴더가 아닙니다: {root}"
            elif cut:
                hint = f"시간 예산 안에서는 못 찾았습니다. {warning}"
            elif "/" in pattern and "**" not in pattern:
                hint = "`/` 가 든 패턴은 적은 단계만 봅니다. 하위 전체에서 찾으려면 앞에 `**/` 를 붙이세요."
            elif tool_input.get("path") or tool_input.get("root_path"):
                hint = ("그 경로 아래 실제로 없거나 패턴이 어긋난 것입니다 — 패턴은 글롭"
                        "(*·?·**·{a,b} 중괄호 확장)이고, / 없는 패턴은 하위 전체를 재귀 검색합니다. "
                        "패턴을 넓혀 재시도하거나 위치가 불확실하면 메타 검색(search_term)을 쓰세요.")
            else:
                hint = ("프로젝트 밖을 검색하려면 path 파라미터를 사용하세요. "
                        '예: {pattern: "*.docx", path: "~/Desktop"} 또는 {pattern: "*.docx", path: "/Users"}')
            note = " ".join(x for x in (hint, skipped) if x)
            # 0건도 통화 봉투로(2026-08-08 ⑯) — 맨 문자열은 ??(폴백)의 빈손 술어가 못 잡는다
            return json.dumps({"success": True, "items": [], **envelope, "warning": warning or note,
                               "text": f"매칭 없음: pattern={pattern!r} root={root}\n힌트: {note}"}, ensure_ascii=False)

        elif tool_name == "edit_file":
            if "patch" in tool_input or "patch_ref" in tool_input:
                return json.dumps(_load_sibling("essentials_patch").edit(
                    tool_input, project_path, _validate_path_in_scope), ensure_ascii=False)
            file_path = os.path.join(project_path, _get_path(tool_input))
            scope_err = _validate_path_in_scope(file_path, project_path)
            if scope_err:
                return scope_err
            old_string = tool_input.get("old_string")
            new_string = tool_input.get("new_string", "")
            if new_string is None:
                new_string = ""

            with _file_io.file_lock(file_path):
                # 파일 읽기
                if not os.path.exists(file_path):
                    return f"Error: 파일이 존재하지 않습니다: {_get_path(tool_input)}"

                with open(file_path, 'r', encoding='utf-8', newline='') as f:
                    content = f.read()
                # read는 LF로 보여 준다. 균일 CRLF 파일은 그 읽기 결과로 편집해도 원래 개행을 유지한다.
                if "\r\n" in content and "\n" not in content.replace("\r\n", ""):
                    if isinstance(old_string, str):
                        old_string = old_string.replace("\r\n", "\n").replace("\n", "\r\n")
                    new_string = new_string.replace("\r\n", "\n").replace("\n", "\r\n")

                if tool_input.get("start_line") is not None:
                    # 줄 범위 편집(2026-09-05 그림자 관문): [start_line, end_line] 을 new_string 으로 교체(""=삭제).
                    # ep2862 실측 — 127줄 블록을 old_string 으로 되타이핑할 수 없어 /tmp 파이썬 스크립트로 갔던 자리.
                    _rng = _load_sibling("fs_edit").replace_line_range(
                        content, tool_input.get("start_line"), tool_input.get("end_line"), new_string, old_string)
                    if _rng.get("error"):
                        return "Error: " + _rng["error"]
                    new_content = _rng["content"]
                    _replaced_n = 1
                    _range_note = _rng["note"]
                else:
                    _range_note = ""
                    if old_string is None:
                        return "Error: old_string 또는 start_line(줄 범위) 중 하나는 필요합니다."
                    # old_string이 파일에 있는지 확인
                    count = content.count(old_string)
                    if count == 0:
                        # 왜 안 맞았는지 말한다 (2026-08-22). 실측한 실패 둘(ep1395·ep1393)이
                        # 전부 *근접 실패*였다 — 내용은 맞는데 들여쓰기·공백이 달랐다. 옛 신고는
                        # "파일 내용을 다시 확인하세요" 뿐이라 매번 grep 한 번을 더 쓰게 했다.
                        # 구현=fs_edit.py 형제 모듈 (1500줄 규칙 — handler 는 부채 파일)
                        return "Error: " + _load_sibling("fs_edit").miss_diagnosis(
                            content, old_string, new_string)
                    replace_all = bool(tool_input.get("replace_all", False))   # 2026-09-05(ep2836): 모델이 이미 쓰던 인자 — 선언·구현
                    if count > 1 and not replace_all:
                        return (f"Error: 교체할 문자열이 {count}번 발견되었습니다. 더 구체적인 문자열을 지정하거나, "
                                f"전부 바꾸려면 replace_all: true 를 주세요.")

                    # 교체 수행 — replace_all 이면 전부, 아니면(고유) 첫 하나
                    new_content = content.replace(old_string, new_string) if replace_all else content.replace(old_string, new_string, 1)
                    _replaced_n = count if replace_all else 1

                _refused = _content_refusal(file_path, new_content)  # 프로그램 .py 의 구문 사전검증
                if _refused:
                    return _refused

                _file_io.atomic_write_text(file_path, new_content)

                # 절대 경로로 반환 (에이전트 간 경로 혼동 방지)
                return (f"Successfully edited {os.path.abspath(file_path)}"
                        + (f" ({_range_note})" if _range_note else (f" ({_replaced_n}곳 교체)" if _replaced_n > 1 else ""))
                        + " — " + live_effect_note(os.path.abspath(file_path)))

        elif tool_name == "run_command":
            return _command.execute_command(
                __import__("types").SimpleNamespace(**globals()), tool_input, project_path)

        elif tool_name == "copy_path":
            _src = tool_input.get("src") or tool_input.get("source")  # src 우선(코퍼스/자연어), source 별칭
            _dst = tool_input.get("dest") or tool_input.get("destination")
            # src 생략 + 파이프 통화 = "앞에서 고른 것들을 여기에 저장" (여러 개를 한 번에)
            if not _src and _dst:
                return _load_sibling("copy_ops").copy_piped_items(
                    tool_input, _dst, project_path, _validate_path_in_scope)
            if not _src or not _dst:
                return "Error: src(원본)와 dest(대상) 경로가 필요합니다."
            src = os.path.join(project_path, expand_body_path(_src))
            dst = os.path.join(project_path, expand_body_path(_dst))
            _load_sibling("copy_ops").check_overlap(src, dst)
            scope_err = _validate_path_in_scope(dst, project_path)
            if scope_err:
                return scope_err

            if not os.path.exists(src):
                raise FileNotFoundError(2, "원본이 존재하지 않습니다", src)
            if os.path.isdir(src) and _program_folder(dst):
                return _FOLDER_REFUSAL
            if dst.endswith(".py") and os.path.isfile(src):
                try:
                    with open(src, encoding="utf-8") as _f:
                        _refused = _content_refusal(dst, _f.read())
                except (OSError, UnicodeDecodeError):
                    _refused = None
                if _refused:
                    return _refused

            result = _load_sibling("copy_ops").transfer_path(src, dst, if_exists=tool_input.get("if_exists", "rename"),
                guard=lambda p: _validate_path_in_scope(p, project_path))
            return json.dumps(result, ensure_ascii=False)

        elif tool_name == "move_path":
            _src = tool_input.get("src") or tool_input.get("source")  # src 우선(코퍼스/자연어), source 별칭
            _dst = tool_input.get("dest") or tool_input.get("destination")
            if not _src or not _dst:
                return "Error: src(원본)와 dest(대상) 경로가 필요합니다."
            src = os.path.join(project_path, expand_body_path(_src))
            dst = os.path.join(project_path, expand_body_path(_dst))
            _load_sibling("copy_ops").check_overlap(src, dst)
            scope_err = _validate_path_in_scope(dst, project_path)
            if scope_err:
                return scope_err

            # 이동은 '대상 쓰기 + 원본 삭제' 한 쌍이다 — 사라질 원본도 같은 관문을 지나고 턴 기록에 오른다.
            scope_err = _validate_path_in_scope(src, project_path)
            if scope_err:
                return scope_err
            if not os.path.exists(src):
                raise FileNotFoundError(2, "원본이 존재하지 않습니다", src)
            if os.path.isdir(src) and (_program_folder(src) or _program_folder(dst)):
                return _FOLDER_REFUSAL

            result = _load_sibling("copy_ops").transfer_path(src, dst, move=True)
            if result.get("path") and os.path.abspath(result["path"]) != os.path.abspath(dst):
                _note_write(os.path.abspath(result["path"]))   # 대상이 폴더여서 그 안에 놓인 경우
            return json.dumps(result, ensure_ascii=False)

        elif tool_name == "delete_path":
            target = os.path.join(project_path, expand_body_path(tool_input["path"]))
            scope_err = _validate_path_in_scope(target, project_path)
            if scope_err:
                return scope_err

            if not os.path.exists(target):
                # missing_ok: 없으면 '이미 없음'을 성공으로 — 지우고 다시 올리는 정기 작업처럼
                # 멱등하게 돌아야 하는 곳에서, 첫 실행이 에러로 파이프를 끊지 않게 한다.
                if tool_input.get("missing_ok"):
                    return text_result(f"이미 없습니다: {os.path.abspath(target)}")
                raise FileNotFoundError(2, "경로가 존재하지 않습니다", target)

            abs_target = os.path.abspath(target)

            if os.path.isdir(target) and _program_folder(abs_target):
                return _FOLDER_REFUSAL

            if os.path.isdir(target):
                count = sum(len(files) for _, _, files in os.walk(target))
                shutil.rmtree(target)
                return text_result(f"폴더를 삭제했습니다: {abs_target} ({count}개 파일 포함)")
            else:
                from conversation_sessions import current
                if current():
                    from file_changes import delete_file
                    delete_file(target)
                else:
                    os.remove(target)
                return text_result(f"파일을 삭제했습니다: {abs_target}")

        elif tool_name == "make_directory":
            raw_path = _get_path(tool_input)
            if not raw_path:
                return json.dumps({"success": False, "error": "폴더 경로(path)가 지정되지 않았습니다."}, ensure_ascii=False)
            target = os.path.join(project_path, expand_body_path(raw_path))
            scope_err = _validate_path_in_scope(target, project_path)
            if scope_err:
                return scope_err
            abs_target = os.path.abspath(target)
            if os.path.isfile(abs_target):
                return json.dumps({"success": False, "error": f"같은 이름의 파일이 이미 있습니다: {abs_target}"}, ensure_ascii=False)
            existed = os.path.isdir(abs_target)
            os.makedirs(abs_target, exist_ok=True)
            return json.dumps({"success": True, "path": abs_target, "existed": existed}, ensure_ascii=False)

        elif tool_name == "read_pdf":
            return _office.read_pdf(tool_input, project_path)

        elif tool_name == "read_docx":
            return _office.read_docx(tool_input, project_path)

        elif tool_name == "read_xlsx":
            return _office.read_xlsx(tool_input, project_path)

        elif tool_name in ("read_hwp", "read_hwpx", "read_pptx", "read_epub"):
            # 확장 형식은 형제 모듈이 안다 — 봉투는 read_docx 와 같다(text+blocks).
            return getattr(_read_extra, tool_name)(tool_input, project_path)

        elif tool_name == "spreadsheet":
            # [table:spreadsheet] — office_ops 로 이동. 경로 가드는 handler 소유라 주입.
            # context 도 넘긴다: 형제 emitter 와 공유하는 산출 경로 해소기가 거기 산다(J29-1).
            return _office.spreadsheet(tool_input, project_path, _validate_path_in_scope,
                                       context=context)

        elif tool_name == "todo_write":
            return _load_sibling("essentials_todo").write(
                tool_input, get_state_paths(project_path, agent_id)["todo"], _file_io)

        elif tool_name == "ask_user_question":
            # GoalEval 재실행 중에는 사용자에게 질문할 수 없음
            try:
                from thread_context import get_current_task_id
                current_task = get_current_task_id() or ""
                if current_task.startswith("goal_retry_"):
                    return (
                        "현재 평가 재실행 중이므로 사용자에게 질문할 수 없습니다. "
                        "보유한 정보만으로 최선의 답변을 작성하세요. "
                        "확실하지 않은 부분은 가정을 명시하고 진행하세요."
                    )
            except Exception:
                pass

            questions = tool_input.get("questions", [])
            paths = get_state_paths(project_path, agent_id)

            # 질문 상태 저장 (프론트엔드에서 폴링)
            state = {
                "questions": questions,
                "status": "pending",  # pending, answered
                "answers": None,
                "created_at": datetime.now().isoformat()
            }

            with open(paths["question"], 'w', encoding='utf-8') as f:
                json.dump(state, f, ensure_ascii=False, indent=2)

            # 특수 마커와 함께 반환 - 프론트엔드가 질문 UI를 표시
            return "[[QUESTION_PENDING]]사용자에게 질문을 전달했습니다. 응답을 기다리는 중..."

        elif tool_name == "enter_plan_mode":
            paths = get_state_paths(project_path, agent_id)

            # 계획 모드 상태 저장
            state = {
                "active": True,
                "phase": "exploring",  # exploring, designing, reviewing, finalizing
                "entered_at": datetime.now().isoformat(),
                "plan_file": str(paths["plan_file"])
            }

            with open(paths["plan_mode"], 'w', encoding='utf-8') as f:
                json.dump(state, f, ensure_ascii=False, indent=2)

            # 계획 파일 초기화
            with open(paths["plan_file"], 'w', encoding='utf-8') as f:
                f.write(f"# 구현 계획\n\n생성일: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n\n## 목표\n\n(작성 중...)\n\n## 구현 단계\n\n1. \n\n## 수정할 파일\n\n- \n\n## 테스트 방법\n\n- \n")

            return "[[PLAN_MODE_ENTERED]]계획 모드로 진입했습니다. 코드를 탐색하고 구현 계획을 수립한 후 exit_plan_mode를 호출하세요."

        elif tool_name == "exit_plan_mode":
            paths = get_state_paths(project_path, agent_id)

            # 계획 모드 상태 확인
            if not paths["plan_mode"].exists():
                return "Error: 계획 모드가 활성화되어 있지 않습니다."

            with open(paths["plan_mode"], 'r', encoding='utf-8') as f:
                state = json.load(f)

            if not state.get("active"):
                return "Error: 계획 모드가 활성화되어 있지 않습니다."

            # 계획 파일 읽기
            plan_content = ""
            if paths["plan_file"].exists():
                with open(paths["plan_file"], 'r', encoding='utf-8') as f:
                    plan_content = f.read()

            # 상태 업데이트 - 승인 대기
            state["phase"] = "awaiting_approval"
            state["plan_content"] = plan_content

            with open(paths["plan_mode"], 'w', encoding='utf-8') as f:
                json.dump(state, f, ensure_ascii=False, indent=2)

            return f"[[PLAN_APPROVAL_REQUESTED]]계획 수립이 완료되었습니다. 사용자 승인을 기다리는 중...\n\n---\n{plan_content}"

        else:
            return json.dumps({"success": False, "error": f"Unknown tool: {tool_name}"}, ensure_ascii=False)

    except Exception as e:
        if tool_name == "todo_write":
            return json.dumps({"success": False, "error": str(e)}, ensure_ascii=False)
        if tool_name.startswith("read_") or tool_name in {"list_directory", "glob_files", "copy_path", "move_path", "delete_path"}:
            # 읽기 실패도 성공과 같은 JSON 경계를 사용한다. 평문 Error는
            # document 어댑터에서 파일 부재를 봉투 파손으로 오진하게 한다.
            error_type = ("not_found" if isinstance(e, FileNotFoundError) else
                          "permission" if isinstance(e, PermissionError) else
                          "io" if isinstance(e, OSError) else "read")
            said = (_file_io.read_failure(e, _get_path(tool_input)) if tool_name.startswith("read_") else None) or str(e)
            failure = {"success": False, "error": said, "error_type": error_type,
                       "errno": getattr(e, "errno", None)}
            if isinstance(e, FileNotFoundError):
                failure.update(error=f"파일을 찾을 수 없습니다: {getattr(e, 'filename', None)}",
                               path=getattr(e, "filename", None), base_path=str(project_path),
                               hint="상대경로는 base_path 기준입니다. 도구가 반환한 절대경로를 그대로 사용하고 경로 접두사를 덧붙이지 마세요.")
            return json.dumps(failure, ensure_ascii=False)
        return f"Error: {str(e)}"
