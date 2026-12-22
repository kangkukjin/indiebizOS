"""[self:script] — 등록 스크립트 실행기 (결정화 사다리의 가운데 가로대).

실행 입구는 파일 참조다. 이 모듈은 등록 id·원장·background를 맡는다.
미등록 path는 판본 2 ibl_file_script 어댑터가 독립 file_script 실행부로 전달한다.
저작과 부분 수정은 inputs Text와 기존 write/edit를 사용한다. 여기엔 code: 파라미터가 없다.
공통 프로세스 수명은 script_process가 소유한다. 등록 id는 JSON 입력(.wl은 파일 경로, 그 외 stdin)과 stdout 계약,
미등록 path는 별도 결과 파일과 원문 진단을 쓰며 같은 실행부를 CLI로 재현한다.

**등록 스크립트는 어휘처럼 다룬다** (2026-08-16 개정 — 사용자 판정):
- 본문은 `data/scripts/<파일>` 에만 산다. 여기 아니면 register 가 거절한다.
  옛날엔 outputs/ 아래라 .gitignore 에 걸려 **버전 관리 밖**이었다 — 어휘 바로 아래
  가로대인데 백업도 없고 다른 기기에 따라가지도 않았다(경로도 절대경로였다).
- 정의(파일·인터프리터·설명·타임아웃)=`data/scripts/registry.yaml` **추적 대상**.
  어휘가 `ibl_nodes_src/*.yaml` 로 사는 것과 같은 자리.
- 실행 상태(last_run·last_error)=`data/scripts.json` **무시 대상**. 정의와 상태를 안 가르면
  실행할 때마다 원장이 바뀌어 git 이 시끄럽다.
- 파일 경로는 registry 에 **이름만** 적힌다(저장소 상대) — 클론한 어느 기기에서나 돈다.
- 인터프리터도 같은 이유로 **역할 이름**(python·bash·node·wolframscript)만 적는다 (2026-08-22). 실경로는
  실행 시점에 그 몸이 해소한다 — 원장은 3 OS 로 클론되므로 경로를 얼리면 원리적으로 부서진다.
  옛 형식(경로가 박힌) 원장은 런타임이 자가치유하고, CI(check_win_portability)가 재발을 막는다.

로그: data/script_runs/<id>-<실행 UUID>.log (실행별 보존).

긴 작업 핸들(2026-08-21): `run{background:true}` 는 즉시 job_id 를 돌려주고 별도 프로세스
(`_bg_runner.py`, 백엔드 리로드와 무관하게 생존)가 실행·기록한다. `status{job_id|id, wait}` 가
상태·결과를 읽는다(wait≤240초 유한 대기). 왜: ep1253~1256 에서 나레이션 생성이 타임아웃된 뒤
네 에피소드가 Bash `until …; sleep` 폴링이었다 — 폴링 1회=모델 왕복 1회. 원칙(worker-thread-dies-on-reload):
긴 작업=별도 프로세스+상태 파일, "running" 은 살아 있다는 뜻이어야 한다(pid 생존 검사).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import yaml

from common.pkg_utils import load_singleton
from script_languages import INTERPRETERS as _INTERPRETERS, registered_command, wolfram_path

_runtime = load_singleton(__file__, "script_runtime")

from common import platform_utils  # OS 이식성 단일 소스(분리 실행·생존 판정)
from runtime_utils import WORKSPACE_TOKEN, expand_body_path  # 경로 펼침 단일 해소점 (~workspace/·~)

_ROOT = Path(__file__).resolve().parents[5]  # indiebizOS/
_SCRIPT_DIR = _ROOT / "data" / "scripts"           # 본문 (추적)
_REGISTRY = _SCRIPT_DIR / "registry.yaml"          # 정의 (추적)
_STATE = _ROOT / "data" / "scripts.json"           # 실행 상태 (무시)
_RUN_DIR = _ROOT / "data" / "script_runs"
_JOB_DIR = _RUN_DIR / "jobs"
_BG_RUNNER = Path(__file__).with_name("_bg_runner.py")
_MAX_WAIT = 240

_STDOUT_TAIL = 8000
_STDERR_TAIL = 2000
_DEFAULT_TIMEOUT = 300


_STATE_NAMES = ("_STATE", "_RUN_DIR", "_JOB_DIR")
_STATE_DEFAULTS = {"_STATE": _STATE, "_RUN_DIR": _RUN_DIR, "_JOB_DIR": _JOB_DIR}
_BODY_DEFAULTS = {'_ROOT': _ROOT, '_SCRIPT_DIR': _SCRIPT_DIR, '_REGISTRY': _REGISTRY}


def _path(name):
    original = globals()[name]
    # 실행 상태 원장(상태·로그·잡)만 런타임 상태 루트(INDIEBIZ_RUNTIME_STATE_DIR) 아래로 — 회귀 격리
    # 시임(2026-10-04, docs/REGRESSION_TESTING.md). 정의 원장(_REGISTRY)·본문(_SCRIPT_DIR) 은 그대로.
    # 시험이 전역을 직접 바꿨으면(기본값과 다르면) 그 값을 존중한다.
    state_dir = os.environ.get("INDIEBIZ_RUNTIME_STATE_DIR")
    if state_dir and name in _STATE_NAMES and original == _STATE_DEFAULTS[name]:
        return Path(state_dir) / original.relative_to(_ROOT / "data")
    if (_ROOT == _BODY_DEFAULTS['_ROOT'] and name in _BODY_DEFAULTS
            and original == _BODY_DEFAULTS[name]):
        from runtime_utils import get_base_path
        return get_base_path() / original.relative_to(_ROOT)
    return original


def _review_environment():
    """등록 스크립트에 턴의 비공개 검수 작업대를 전달한다(스크립트 이름과 무관한 계약)."""
    from supervision_bus import current
    supervisor = current()
    return supervisor.delivery.environment() if supervisor and supervisor.evaluation_enabled else None


SCRIPT_MODE_ENV = "INDIEBIZ_SCRIPT_MODE"
SCREEN_CONTEXT_ENV = "INDIEBIZOS_SCREEN_CONTEXT"   # control_conditions.screen_context() JSON — 자식 부품의 needs_front 검사 근거


def _child_env(mode, project_path=None):
    """자식 스크립트의 환경 — 검수 작업대(있으면) + 실행 방식(foreground|background).

    ep3855(2026-09-18): 수리 턴이 8분짜리 전수 시험을 전경으로 돌리고 끝나기를 30여 호출로 폴링했다. 오래 걸리는 일을
    전경으로 받을지는 스크립트가 제일 잘 안다 — 그래서 실행 방식을 알려 주고, 거절은 스크립트가 자기 말로 한다(시험.py)."""
    env = dict(_review_environment() or os.environ)
    env.pop("INDIEBIZ_SCRIPT_RESULT", None)  # 등록 실행은 부모 작업의 결과 파일을 상속하지 않는다.
    if project_path:
        env["INDIEBIZOS_PROJECT_PATH"] = str(project_path)
    else:
        env.pop("INDIEBIZOS_PROJECT_PATH", None)
    env[SCRIPT_MODE_ENV] = mode
    from conversation_sessions import current, effect_current
    from dataclasses import asdict
    binding = current()
    if binding:
        env['INDIEBIZ_CONVERSATION_BINDING'] = json.dumps(asdict(binding))
    else:
        env.pop('INDIEBIZ_CONVERSATION_BINDING', None)
    origin = effect_current()
    if origin:
        env['INDIEBIZ_EFFECT_BINDING'] = json.dumps(asdict(origin))
    else:
        env.pop('INDIEBIZ_EFFECT_BINDING', None)
    # Read-only definition discovery in a child keeps the management owner's
    # scope; writes still go through the parent IBL management operation.
    import function_store
    env['INDIEBIZ_FUNCTION_STORE_ROOT'] = str(function_store.storage_root())
    # 화면 문맥(설계 §6 '실행 직전 경계가 검사'): needs_front 동작을 가진 부품(Android제어부품 등)이 정기·배경
    # 문맥에서 사람 화면을 쓰지 않게 한다. 규칙은 control_conditions 한 곳(긴문장 87회차 L87-2: 폰 UI 동작이
    # origin=scheduler 에서 검사 없이 전송됐다). 계산 실패는 '미상' 으로 두고 부품이 보수적으로 다룬다.
    try:
        import control_conditions
        env[SCREEN_CONTEXT_ENV] = json.dumps(control_conditions.screen_context(), ensure_ascii=False)
    except Exception:
        env.pop(SCREEN_CONTEXT_ENV, None)
    return env


def _coerce_args(args):
    """run 의 args 경계 관용 (2026-08-30, ep2357): dict 또는 JSON 객체 *문자열*.

    받은 dict 는 어차피 json.dumps 로 stdin 에 나가므로, 문자열이 JSON 객체면 같은
    바이트다 — dict 만 고집하던 제약이 41건짜리 원장 배치를 IBL 문장 8KB 인라인
    또는 Bash stdin 우회(등록 통로 밖 실행)로 내몰았다. 이 관용으로
    args: "$file:0" + files_from(큰 본문의 정본 통로)와 조합된다.
    반환: (dict|None, 에러 문자열|None) — 객체 아닌 JSON(배열·스칼라)은 정직 거절.
    """
    if args is None or isinstance(args, dict):
        return args, None
    if isinstance(args, str):
        try:
            parsed = json.loads(args)
        except (ValueError, TypeError):
            return None, ("args 문자열이 JSON 으로 파싱되지 않습니다 — JSON 객체({키: 값}) "
                          "리터럴이나 그 문자열($file:0/files_from 경유 포함)을 주세요.")
        if isinstance(parsed, dict):
            return parsed, None
        return None, f"args 는 JSON 객체({{키: 값}})여야 합니다 — 문자열을 파싱하니 {type(parsed).__name__} 이(가) 나왔습니다."
    return None, "args 는 JSON 객체({키: 값}) 또는 그 JSON 문자열이어야 합니다 — 스크립트 stdin 으로 전달됩니다."


def _args_from_file(path_str):
    """args_file — stdin 으로 보낼 JSON 객체를 **파일에서** 읽는다 (2026-09-01).

    왜 필요했나 (2026-08-30 실측 ④ → 09-01 실측 ⑥ 재발): args 는 JSON 객체(또는 그
    문자열)여야 하는데, 원장 48행 upsert 처럼 payload 가 킬로바이트급인 호출은
    **IBL 문장 안에 8KB 를 리터럴로 박는 것** 말고는 길이 없었다. `$file:0`+files_from
    은 표면이 그 본문을 인라인으로 실어 보내야 해서 같은 값을 두 번 나르고, MCP
    호출 크기 한도에도 걸린다. 그래서 이틀 연속 셸 stdin 우회를 썼다 — 등록 통로 밖
    실행이라 실행 이력·상태·해마가 전부 굶었다(어휘가 있는데 못 쓰는 상태).

    ★파일은 이미 이 몸 안에 있다. 나르지 말고 **가리키면** 된다:
        [self:write]{path: "…/payload.json", content: …} >> …
        [self:script]{op: "run", id: "<등록 id>", args_file: "…/payload.json"}

    계약은 args 와 **같다** — JSON 객체 하나. 배열·스칼라는 정직 거절(스크립트들이
    `{op, path, items}` 모양의 dict 를 stdin 으로 받기로 한 규약).
    반환: (dict|None, 에러 문자열|None)
    """
    p = Path(expand_body_path(str(path_str)))
    if not p.is_absolute():
        p = (_path("_ROOT") / p)
    if not p.is_file():
        return None, (f"args_file 을 찾지 못했습니다: {p} — 실존 파일 경로를 주세요"
                      "(상대경로는 저장소 루트 기준).")
    try:
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return None, f"args_file 을 읽지 못했습니다: {e}"
    try:
        parsed = json.loads(text)
    except ValueError as e:
        return None, (f"args_file 이 JSON 이 아닙니다 ({e}) — {p} 의 내용은 JSON 객체"
                      "({키: 값}) 하나여야 합니다.")
    if not isinstance(parsed, dict):
        return None, (f"args_file 은 JSON 객체({{키: 값}})여야 합니다 — {p} 를 파싱하니 "
                      f"{type(parsed).__name__} 이(가) 나왔습니다.")
    return parsed, None


def _resolve_run_args(tool_input):
    """run 의 stdin payload 해소 — args(인라인) 또는 args_file(가리키기) 하나.

    둘 다 오면 정직 거절한다: 어느 쪽이 stdin 이 되는지 조용히 고르면, 고르지 않은
    쪽을 준 사람은 자기 값이 갔다고 믿는다(침묵 오선택 금지).
    반환: (dict|None, 에러|None, 출처 표시 문자열|None)
    """
    has_file = bool(str(tool_input.get("args_file") or "").strip())
    has_args = tool_input.get("args") is not None
    if "input_as" in tool_input and has_file:
        return None, "input_as와 args_file을 함께 쓸 수 없습니다.", None
    if has_file and has_args:
        return None, ("args 와 args_file 을 함께 줬습니다 — stdin 은 하나입니다. "
                      "큰 payload 면 args_file 만, 작은 리터럴이면 args 만 주세요."), None
    if has_file:
        args, err = _args_from_file(str(tool_input["args_file"]).strip())
        return args, err, str(tool_input["args_file"]).strip()
    args, err = _coerce_args(tool_input.get("args"))
    return args, err, None


def _stdin_args(tool_input, *, expand_paths=True):
    """명시 args의 경로만 펼친 후 실제 파이프 봉투를 그대로 주입한다."""
    args, err, source = _resolve_run_args(tool_input)
    if err:
        return None, err, source
    if expand_paths:
        args = _expand_args_body_paths(args)
    if "input_as" not in tool_input:
        return args, None, source
    name = tool_input["input_as"]
    if not isinstance(name, str) or not name.strip():
        return None, "input_as는 비어 있지 않은 최상위 키 이름이어야 합니다.", source
    if name in (args or {}):
        return None, "input_as가 args의 기존 키와 충돌합니다: " + name, source
    if "_prev_result" not in tool_input or tool_input["_prev_result"] is None:
        return None, "input_as에는 >> 파이프 입력이 필요합니다(빈 items는 허용).", source
    value = tool_input["_prev_result"]
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None, "input_as에는 JSON 파이프 봉투가 필요합니다.", source
    from common.spill import resolve_ref
    value, err = resolve_ref(value)
    if err:
        return None, "input_as 원본 복원 실패: " + err, source
    if not isinstance(value, dict):
        return None, "input_as에는 객체 파이프 봉투가 필요합니다.", source
    return {**(args or {}), name: value}, None, source


def member_script(params, command, exchange, workspace):
    """기기 위임과 서명 등록 대화창의 격리 실행. 주인의 경로·실행기는 사용하지 않는다."""
    import member_bridge
    import principal
    answer = load_singleton(__file__, "app_runtime", module_key="indiebiz_app_runtime").member_query(params)
    if answer is not None:
        return answer
    if member_bridge.home_served(principal.current().device_id):
        from member_script import execute
        return execute(params, _runtime)
    if "path" in params and params.get("op", "run") == "run" and params.get("_ibl_edition") == 2:
        return {"success": False, "error_type": "permission", "error": "회원 기기는 등록 id로 실행하세요."}
    if params.get("_ibl_edition") == 2:
        return _runtime.member_value_script(params, command, exchange)
    if "input_as" in params:
        if params.get("op") != "run":
            return {"success": False, "error": "input_as는 run 전용입니다."}
        # args_file과 input_as의 병용은 _resolve_run_args가 파일을 읽기 전에 거절한다.
        args, error, _ = _stdin_args(params, expand_paths=False)
        if error:
            return {"success": False, "error": error}
        command = {**command, "args": args}
    return exchange(command)



def _expand_args_body_paths(obj):
    """stdin args 안의 `~workspace/…` 문자열 값을 몸의 절대 경로로 펼친다 (2026-09-06, ep2890).

    실측: `[self:script]{op:"run", id:"보고서HTML", args:{src:"~workspace/outputs/…"}}` 가
    "src 파일이 없습니다: <repo>/~workspace/outputs/…" 로 죽고 절대경로 재실행에 성공했다.
    토큰은 몸의 표기(runtime_utils.WORKSPACE_TOKEN)라 스크립트(세계의 코드)는 모른다 — 해소는
    토큰을 아는 쪽, 즉 러너의 stdin 경계 한 곳에서 한다(스크립트마다 펼치면 30곳 산재의 재판).
    `~/` 는 건드리지 않는다(스크립트 자신의 expanduser 몫). dict·list 는 재귀, 그 외 값은 불변.
    """
    if isinstance(obj, dict):
        return {k: _expand_args_body_paths(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_expand_args_body_paths(v) for v in obj]
    if isinstance(obj, str) and (obj == WORKSPACE_TOKEN or obj.startswith(WORKSPACE_TOKEN + "/")):
        return expand_body_path(obj)
    return obj


def _atomic_write(path, text):
    _runtime.atomic_write(path, text)


def _read_registry():
    from script_mutation import registry_view
    return registry_view(_path('_REGISTRY'))


def _write_registry(d):
    from script_mutation import registry_entries, registry_owner
    path = _path('_REGISTRY')
    before = _read_registry()
    changed = [sid for sid in before.keys() | d.keys() if before.get(sid) != d.get(sid)]
    if len(changed) != 1:
        raise ValueError('등록 변경은 한 스크립트에 적용합니다.')
    sid = changed[0]
    target = registry_owner(path, sid, d.get(sid))
    entries = registry_entries(target)
    if sid in d:
        entries[sid] = d[sid]
    else:
        entries.pop(sid)
    _atomic_write(target, yaml.safe_dump(entries, allow_unicode=True, sort_keys=True))


def _read_state():
    try:
        d = json.loads(_path("_STATE").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(d):
    _atomic_write(_path("_STATE"), json.dumps(d, ensure_ascii=False, indent=1))


def _update_state(sid, **values):
    with _runtime.STATE_LOCK:
        state = _read_state()
        state.setdefault(sid, {}).update(values)
        _write_state(state)


def _script_path(entry):
    """registry 의 file(이름)을 실경로로. 저장소 상대라 어느 기기에서나 푼다."""
    return _path("_SCRIPT_DIR") / str(entry.get("file") or "")


def _rel_to_root(raw):
    """저장소 안 경로면 상대경로로 접는다 — 다른 기기에서도 풀리도록.
    밖(시스템 인터프리터 등)이면 그대로 둔다.
    ★resolve() 를 쓰지 않는다 — .venv/bin/python3 은 homebrew 로 가는 심볼릭 링크라
      따라가면 저장소 밖이 되어 접히지 않는다(접어야 하는 바로 그 대상이다)."""
    try:
        return Path(raw).relative_to(_path("_ROOT")).as_posix()
    except ValueError:
        return str(raw)


def _is_python_name(name):
    """python / python3 / python3.13 / python.exe / pythonw … 파이썬 가족인가."""
    n = str(name).lower()
    if n.endswith(".exe"):
        n = n[:-4]
    return n.rstrip("0123456789.") in ("python", "pythonw")


def _resolve_interpreter(raw, suffix=None):
    """원장 값 → **이 몸에서** 실행 가능한 경로. 반환 (경로, note|None).

    ★인터프리터는 '몸의 명사'다 — "지금 무슨 파이썬으로 도는가"는 그 몸의 런타임만 아는
      사실이지, 원장에 적어 다른 몸에 부칠 데이터가 아니다("명사의 자리" 헌법).
      registry.yaml 은 추적되어 3 OS 로 클론되므로 여기에 경로를 얼리면 원리적으로 부서진다
      (맥 .venv/bin/python3 ↔ 윈도우 .venv\\Scripts\\python.exe, 마이너 버전 고착, 홈브루 절대경로).

    해소 순서:
      1. 경로가 박혀 있고(옛 원장·명시 override) 이 몸에 실존하면 → 존중
      2. 박힌 경로가 없으면 → **역할로 되살린다**(다른 기기에서 온 원장 자가치유) + note
      3. 역할 이름: 파이썬 가족 → sys.executable(그 몸 자신) / 그 외 → PATH 조회
    이래서 옛 형식 원장도 마이그레이션 없이 어디서든 돈다.
    """
    s = str(raw or "").strip()
    if not s:
        s = _INTERPRETERS.get(str(suffix or "").lower(), "")
    if not s:
        return "", "인터프리터를 알 수 없습니다 — interpreter 파라미터로 지정하세요."
    note = None
    if "/" in s or "\\" in s:                      # 경로가 박힌 값
        p = Path(s)
        if not p.is_absolute():
            p = _path("_ROOT") / s                          # 저장소 상대
        if p.is_file():
            return str(p), None
        note = (f"원장에 박힌 인터프리터 경로({s})가 이 몸에 없어 역할로 해소했습니다 — "
                f"interpreter 를 생략해 재등록하면 어느 기기에서나 풉니다.")
        # ★파일명은 두 구분자 모두로 자른다 — POSIX 의 Path 는 백슬래시를 구분자로 안 봐서
        #   윈도우에서 등록된 원장(C:\\Python\\python.exe)이 맥에 오면 자가치유가 안 된다.
        s = re.split(r"[\\/]", s)[-1]
    if _is_python_name(s):
        return (sys.executable or shutil.which("python3") or shutil.which("python") or "python3"), note
    if s == "wolframscript":
        found = wolfram_path()
        return (found, note) if found else ("", "로컬 wolframscript를 찾지 못했습니다. 설치와 PATH를 확인하세요.")
    found = shutil.which(s)
    if not found and s.lower().endswith(".exe"):
        found = shutil.which(s[:-4])          # 윈도우 원장(bash.exe)이 유닉스에 온 경우
    if found:
        return found, note
    return s, (note or f"'{s}' 을 PATH 에서 찾지 못했습니다.")


def _sanitize_id(raw):
    s = re.sub(r"[^0-9A-Za-z가-힣_\-]", "_", str(raw).strip())
    return s[:64]


def _resolve_path(tool_input, raw):
    p = Path(str(raw))
    if not p.is_absolute():
        # 공개 계약과 가이드의 register 예시는 저장소 상대 경로
        # (`data/scripts/정산.py`)다. 시스템 AI의 _project_path 는 보통
        # `<repo>/data`라 여기에 다시 붙이면 `<repo>/data/data/scripts/...`가 되어
        # 문서에 적힌 정답이 실패한다(ep1950). 명시적인 data/scripts 경로는
        # 등록 스크립트의 정본 루트에서 먼저 해소한다.
        parts = p.parts
        if len(parts) >= 2 and parts[:2] == ("data", "scripts"):
            p = _path("_ROOT") / p
        else:
            p = Path(tool_input.get("_project_path") or ".") / p
    return p.resolve()


def _entry_item(sid, e, state):
    from script_mutation import revision
    lr = (state.get(sid) or {}).get("last_run") or {}
    if lr:
        verdict = "✅ 성공" if lr.get("ok") else f"🔴 실패(exit {lr.get('exit_code')})"
        status = f"마지막 실행 {str(lr.get('at', ''))[:16]} — {verdict}"
    else:
        status = "실행 이력 없음"
    # ⑱(2026-08-08, 실험 9): 원장은 '마지막 실행'만 알고 '지금 돌 수 있는가'를 몰랐다 —
    # 파일이 사라져도 목록엔 ✅ 로 남는다. 실행자는 대개 새벽의 스케줄러이고 list 가
    # 유일한 점검 창구이므로, pre-flight(파일 실존·인터프리터 해석)를 여기서 한다.
    problems = []
    if e.get("phone_app"):
        problems.append("Android 앱에서 실행")
    if not _script_path(e).is_file():
        problems.append("⚠️ 파일 없음")
    interp, _note = _resolve_interpreter(e.get("interpreter"), _script_path(e).suffix)
    if not interp or not (shutil.which(interp) or Path(interp).is_file()):
        problems.append("⚠️ 인터프리터 없음")
    if problems:
        status = " · ".join(problems) + f" — {status}"
    # F16-3 (2026-08-20 상상훈련 16회차): 성패가 summary 산문에만 접혀 "실패한 것만
    # 골라줘"가 파이프 표현 불가였다(F1 규약: 파이프가 물 값은 칸으로 병기).
    # last_status = ok|error|none — 원장이 이미 아는 값의 투영일 뿐.
    # ep3855(2026-09-18): 스크립트는 `id` 로 부르는데 목록 행에 `id` 가 없어 모델이 select·filter 에서 `id` 를 두 번
    # 추측해 두 번 실패했다 — 부르는 이름과 고르는 열은 같은 낱말이어야 한다. description·path 도 같은 부류(칸으로 병기).
    return {"id": sid, "title": sid, "meta": f"{e.get('interpreter', '')} · data/scripts/{e.get('file', '')}",
            "revision": revision(e, _path('_SCRIPT_DIR')),
            "summary": f"{e.get('description', '')} — {status}".strip(" —"),
            "description": e.get("description", ""), "path": f"data/scripts/{e.get('file', '')}",
            "interpreter": e.get("interpreter", ""),
            "registered_at": e.get("registered_at", ""),
            "created_at": e.get("created_at"),
            "registration_updated_at": e.get("registration_updated_at"),
            "last_status": ("ok" if lr.get("ok") else "error") if lr else "none",
            "last_run": str(lr.get("at", "")) if lr else "",
            "runnable": not problems,
            "execution": {"protocol": (e.get('callable_contract') or {}).get('adapter', {}).get('protocol', 'registered-json/1'),
                          "foreground": True,
                          "background": (e.get('callable_contract') or {}).get('adapter', {}).get('protocol') != 'ibl-script-session/1'},
            **({'callable_contract': e['callable_contract']} if e.get('callable_contract') else {}),
            **({'yields': e['yields']} if e.get('yields') else {})}


def op_list(tool_input):
    """등록 목록 + 마지막 실행 상태 (items 통화)."""
    started = time.monotonic()
    registry, state = _read_registry(), _read_state()
    items = [_entry_item(sid, e, state) for sid, e in sorted(registry.items())]
    if tool_input.get('id'):
        items = [row for row in items if row['id'] == tool_input['id']]
    if tool_input.get('query'):
        from reusable_catalog import explicit_matches
        items = [row for row, _ in explicit_matches(str(tool_input['query']), items)[:10]]
    result = {"success": True, "count": len(items), "items": items}
    if tool_input.get('id') or tool_input.get('query'):
        from guide_registry import callable_control_briefs
        if briefs := callable_control_briefs('script:' + row['id'] for row in items if row['runnable']):
            result['control_briefs'] = briefs
    if not items:
        result["message"] = (
            "검색 조건에 맞는 스크립트가 없습니다 — query/id를 바꾸거나 조건 없이 목록을 조회하세요."
            if registry else "등록된 스크립트가 없습니다 — op:register 로 등록 (path 필수).")
    from reusable_usage import lookup
    lookup('script.id' if tool_input.get('id') else 'script.query' if tool_input.get('query') else 'script.list',
           result, started)
    return result


def _mutation(function):
    from functools import wraps
    @wraps(function)
    def wrapped(tool_input):
        from script_mutation import transaction
        import function_store
        try:
            with function_store.transaction(), transaction(_path('_REGISTRY')):
                return function(tool_input)
        except (ValueError, OSError, yaml.YAMLError) as exc:
            return {'success': False, 'error': str(exc)}
    return wrapped


@_mutation
def op_register(tool_input):
    """스크립트 등록/갱신 — 실존 파일만, 같은 id 재등록=갱신."""
    raw_path = tool_input.get("path") or tool_input.get("file_path")
    if not raw_path:
        return {"success": False, "error": "path 가 필요합니다 — 등록할 스크립트 파일 경로."}
    p = _resolve_path(tool_input, raw_path)
    if not p.is_file():
        return {"success": False, "error": f"파일을 찾을 수 없습니다: {p}"}

    # 본문은 data/scripts/ 에만 산다 — 여기 있어야 버전 관리되고 다른 기기에서도 돈다.
    # (옛날엔 outputs/ 아래라 .gitignore 에 걸려 백업조차 없었다.)
    try:
        # A sealed generation shares this directory through a symlink. Compare
        # both resolved paths, while still rejecting links escaping the boundary.
        rel = p.relative_to(_path("_SCRIPT_DIR").resolve()).as_posix()
    except ValueError:
        return {"success": False,
                "error": f"등록 스크립트는 data/scripts/ 안에 있어야 합니다 (지금: {p}).",
                "hint": f"mv '{p}' data/scripts/ 로 옮긴 뒤 그 경로로 다시 register 하세요 — "
                        f"어휘와 같이 버전 관리되고 다른 기기에서도 실행되게 하기 위함입니다."}

    # 원장에는 **역할 이름**만 적는다 — 경로를 얼리면 그 몸에서만 도는 원장이 된다.
    # (registry.yaml 은 git 추적 대상이라 3 OS 로 그대로 클론된다.)
    raw_interp = str(tool_input.get("interpreter") or "").strip()
    warn = None
    if not raw_interp:
        interpreter = _INTERPRETERS.get(p.suffix.lower())
        if not interpreter:
            return {"success": False,
                    "error": f"인터프리터를 추론할 수 없습니다({p.suffix}) — interpreter 파라미터로 지정 (예 python3)."}
    elif "/" in raw_interp or "\\" in raw_interp:
        interpreter = _rel_to_root(raw_interp)          # 명시 override — 존중하되 경고
        warn = ("인터프리터에 경로를 박았습니다 — registry.yaml 은 추적되어 다른 기기·OS 로 "
                "클론되므로 그쪽에선 이 경로가 없습니다(런타임이 역할로 되살리지만 의도와 다를 수 있음). "
                "특별한 이유가 없으면 interpreter 를 생략하세요 — 그 몸 자신의 파이썬이 잡힙니다.")
    elif _is_python_name(raw_interp):
        interpreter = "python"                          # python3.13 등 버전 고착을 역할로 정규화
    else:
        interpreter = raw_interp

    is_wolfram = p.suffix.lower() == ".wl"  # vj-ok: 실행 프로토콜을 정하는 파일 확장자
    if is_wolfram != (interpreter == "wolframscript"):
        return {"success": False, "error": ".wl 파일은 interpreter를 생략하거나 wolframscript로 등록하세요."}
    sid = _sanitize_id(tool_input.get("id") or p.stem)
    if not sid:
        return {"success": False, "error": "유효한 id 를 만들 수 없습니다 — id 파라미터로 지정."}

    registry = _read_registry()
    import copy
    before = copy.deepcopy(registry)
    updated = sid in registry
    prev = registry.get(sid) or {}
    from script_mutation import check_expected, revision, publish, FIELDS
    check_expected(tool_input, registry.get(sid), _path('_SCRIPT_DIR'))
    if 'expected_source_hash' in tool_input:
        import hashlib
        if hashlib.sha256(p.read_bytes()).hexdigest() != tool_input['expected_source_hash']:
            raise ValueError('등록할 스크립트 본문이 검사 이후 바뀌었습니다.')
    # timeout 미지정 = "그대로 두라" — 승계하지 않으면 재등록이 기존 값을 조용히 깎는다(silent clamp).
    raw_timeout = tool_input.get("timeout")
    try:
        timeout = int(raw_timeout) if raw_timeout not in (None, "") else int(prev.get("timeout") or _DEFAULT_TIMEOUT)
    except (TypeError, ValueError):
        timeout = int(prev.get("timeout") or _DEFAULT_TIMEOUT)

    contract = tool_input.get("callable_contract", prev.get("callable_contract"))
    if contract is not None:
        try:
            _runtime.validate_v2_contract(contract)
            if is_wolfram and contract["adapter"]["protocol"] == "ibl-script-session/1":
                raise ValueError(".wl 파일은 세션 워커가 아닌 독립 프로그램입니다.")
        except Exception as exc:
            return {"success": False, "error": f"script 계약 거절: {exc}"}
    yields = tool_input.get("yields", prev.get("yields"))
    if yields:
        from ibl_noun_yields import script_problems
        found = script_problems(yields)
        if found:
            return {"success": False, "error": "명사 선언(yields) 거절: " + "; ".join(found[:4])}
    registry[sid] = {
        "file": rel,
        "interpreter": interpreter,
        "description": str(tool_input.get("description", prev.get("description", "")) or ""),
        "timeout": timeout,
        "registered_at": prev.get("registered_at") or datetime.now(timezone.utc).isoformat(),
        "created_at": prev.get("created_at") if prev else datetime.now(timezone.utc).isoformat(),
        "registration_updated_at": datetime.now(timezone.utc).isoformat(),
    }
    if contract is not None:
        registry[sid]["callable_contract"] = contract
    if yields:
        registry[sid]["yields"] = yields
    # origin: user 는 등록부에 손으로 적는 설치 제외 선언이다(build_core_manifest). 승계하지 않으면 재등록이
    # 개인 업무 스크립트를 조용히 코어로 되돌려 설치 파일에 싣는다(2026-11-30 실측).
    for key in ("origin", "phone_app"):
        if key in prev:
            registry[sid][key] = prev[key]
    changed = any(prev.get(k) != registry[sid].get(k) for k in FIELDS)
    if not changed:
        return {'success': True, 'id': sid, 'updated': updated, 'changed': False,
                'revision': revision(prev, _path('_SCRIPT_DIR')), 'path': str(p),
                'interpreter': interpreter, 'timeout': timeout}
    result = publish(_path('_ROOT'), _path('_REGISTRY'), _path('_SCRIPT_DIR'),
                     _write_registry, before, registry, sid)
    return {"success": True, "id": sid, "updated": updated, "path": str(p), "interpreter": interpreter,
            'changed': True, **result,
            "timeout": timeout,
            **({"warning": warn} if warn else {}),
            "message": f"등록 {'갱신' if updated else '완료'} — 실행: [self:script]{{op: \"run\", id: \"{sid}\"}}"}


@_mutation
def op_remove(tool_input):
    """등록 해제 — 파일은 지우지 않는다."""
    sid = _sanitize_id(tool_input.get("id") or "")
    registry = _read_registry()
    from script_mutation import check_expected, publish
    if not sid or sid not in registry:
        removed = (_read_state().get(sid) or {}).get('registration_removed')
        if sid and removed and tool_input.get('expected_revision') == removed['revision']:
            return {'success': True, 'id': sid, 'changed': False, 'revision': '',
                    'previous_revision': removed['revision']}
        return {"success": False,
                "error": f"등록되지 않은 id: {sid or '(비어 있음)'} — op:list 로 확인. 등록: {', '.join(sorted(registry)) or '없음'}"}
    previous = check_expected(tool_input, registry[sid], _path('_SCRIPT_DIR'))
    after = {k: v for k, v in registry.items() if k != sid}
    result = publish(_path('_ROOT'), _path('_REGISTRY'), _path('_SCRIPT_DIR'),
                     _write_registry, registry, after, sid)
    with _runtime.STATE_LOCK:
        state = _read_state()
        state.setdefault(sid, {})['registration_removed'] = {'revision': previous}
        _write_state(state)
    return {"success": True, "id": sid, 'changed': True, 'previous_revision': previous,
            **result, "message": "등록 해제 (파일·실행 기록은 보존)."}


def op_run(tool_input):
    """등록 id 실행 — argv 리스트(셸 미경유), args=JSON stdin. 실패=exit_code·stderr 정직 반환."""
    if 'path' in tool_input:
        return {'success': False, 'error': 'path 실행은 현재 IBL의 로컬 파일 실행 경로를 사용하세요. id와 함께 지정할 수 없습니다.'}
    sid = _sanitize_id(tool_input.get("id") or "")
    registry = _read_registry()
    entry = registry.get(sid) if sid else None
    if entry is None:
        return {"success": False,
                "error": f"등록되지 않은 id: {sid or '(비어 있음)'} — 반복 실행은 register, 임시 실행은 현재 IBL에서 path를 사용하세요. "
                         f"등록: {', '.join(sorted(registry)) or '없음'}"}
    if entry.get("phone_app"):
        return {"success": False, "error": "이 등록 스크립트는 Android 앱에서 실행합니다."}
    v2 = tool_input.get("_ibl_edition") == 2
    wire_v2 = bool(entry.get("callable_contract"))
    if (entry.get('callable_contract') or {}).get('adapter', {}).get('protocol') == 'ibl-script-session/1':
        return {'success': False, 'error_type': 'capability',
                'error': '이 등록 스크립트는 현재 로컬 IBL 실행의 세션 계약으로 호출하세요.'}
    plain_contract = (entry.get('callable_contract') or {}).get('adapter', {}).get('protocol') == 'registered-json/1'
    if wire_v2 and not v2 and not plain_contract:
        return {"success": False, "error": "이 스크립트는 현재 IBL의 명시 값 호출 계약을 사용합니다."}
    p = _script_path(entry)
    if not p.is_file():
        # pre-flight 실패도 상태에 남긴다(⑱) — 안 남기면 list/이력이 이 실패를 영영 모른다
        _update_state(sid, last_error={
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "exit_code": None,
            "preflight": "file_missing", "stderr_tail": f"등록된 파일이 사라짐: {p}"})
        return {"success": False,
                "error": f"등록된 파일이 사라졌습니다: {p} — 파일 복구 후 재등록하거나 op:remove."}

    args, _aerr, _args_src = _stdin_args(tool_input, expand_paths=not v2)
    if _aerr:
        return {"success": False, "error": _aerr}
    # 스캔 스레드와 공개 서버 잠금은 같은 프로세스에 남긴다.
    apps = load_singleton(__file__, "app_runtime", module_key="indiebiz_app_runtime")
    if sid in apps._REVIEWED:
        if tool_input.get("background"):
            return {"success": False, "error": "앱 스크립트는 동기 호출하세요. 음악 스캔은 자체적으로 계속됩니다."}
        return apps.invoke(sid, entry, {} if args is None else args, v2=v2)
    if wire_v2 and (v2 or plain_contract):
        try:
            args = _runtime.v2_input(entry, args or {}, tool_input.get("_ibl_context"))
            from ibl_callable_contract import selected
            values = args if plain_contract else args['args']
            entry = {**entry, 'callable_contract': selected(entry['callable_contract'], values)}
        except Exception as exc:
            return {"success": False, "error": f"script 입력 계약 위반: {exc}"}
    stdin_data = json.dumps(args, ensure_ascii=False) if args is not None else None
    try:
        timeout = int(tool_input.get("timeout") or entry.get("timeout") or _DEFAULT_TIMEOUT)
    except (TypeError, ValueError):
        timeout = _DEFAULT_TIMEOUT

    _path("_RUN_DIR").mkdir(parents=True, exist_ok=True)
    log_path = _path("_RUN_DIR") / f"{sid}-{uuid.uuid4().hex}.log"
    interp, interp_note = _resolve_interpreter(entry.get("interpreter"), p.suffix)
    if not interp:
        return {"success": False, "error": interp_note}
    if tool_input.get("background"):
        job = _run_background(sid, entry, p, stdin_data, timeout, interp, interp_note, v2=v2,
                              project_path=tool_input.get("_project_path"))
        return {**job, "value": job} if v2 else job
    started = time.time()
    try:
        from script_process import run_process
        from coding_process import turn_command
        from tv_transport import registered_process
        proc = registered_process(p, entry, args, timeout=timeout)
        if proc is None:
            with registered_command(interp, p, stdin_data) as (argv, feed):
                proc = run_process(
                    turn_command(argv), (feed or '').encode('utf-8'),
                    timeout=timeout, cwd=str(p.parent),
                    env=_child_env("foreground", tool_input.get("_project_path")),
                )
        exit_code, stdout, stderr = proc['exit_code'], proc['stdout'], proc['stderr']
        timed_out = proc['timed_out']
    except subprocess.TimeoutExpired as te:
        exit_code, timed_out = -1, True
        stdout = (te.stdout or b"").decode("utf-8", "replace") if isinstance(te.stdout, bytes) else (te.stdout or "")
        stderr = (te.stderr or b"").decode("utf-8", "replace") if isinstance(te.stderr, bytes) else (te.stderr or "")
    except OSError as e:
        return {"success": False,
                "error": f"실행 불가: {e} — interpreter({interp or entry.get('interpreter')}) 를 이 몸에서 찾지 못했습니다.",
                **({"interpreter_note": interp_note} if interp_note else {})}
    duration_ms = int((time.time() - started) * 1000)

    try:
        log_path.write_text(f"# {sid} @ {time.strftime('%Y-%m-%dT%H:%M:%S')} exit={exit_code} {duration_ms}ms\n"
                            f"--- stdout ---\n{stdout}\n--- stderr ---\n{stderr}", encoding="utf-8")
    except OSError:
        pass

    if v2:
        try:
            script_value, result_error = (_runtime.v2_output(stdout, entry["callable_contract"])
                                          if wire_v2 else _runtime.legacy_value_output(stdout))
        except ValueError as exc:
            script_value, result_error = None, str(exc)
        parsed = None
    elif plain_contract:
        parsed, result_error = _runtime.v2_output(stdout, entry['callable_contract'])
    else:
        parsed, result_error = _runtime.parse_output(stdout)
    if exit_code == 0 and not result_error:
        result_error = _runtime.output_error(p, stdout)
    ok = (exit_code == 0) and not timed_out and not result_error
    last_run = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "ok": ok,
                "exit_code": exit_code, "duration_ms": duration_ms}
    changes = {"last_run": last_run}
    if not ok:
        changes["last_error"] = {"at": last_run["at"], "exit_code": exit_code,
                                 "stderr_tail": stderr[-_STDERR_TAIL:], "error": result_error}
    _update_state(sid, **changes)

    if not ok:
        # Preserve declared legacy failure/permission evidence at the adapter boundary.
        details = {}
        failure_value = script_value if v2 else parsed
        if (not wire_v2 or plain_contract) and isinstance(failure_value, dict):
            details = {k: failure_value[k] for k in
                       ("blocked", "denied", "permission_denied", "error_type",
                        "error_code", "failure", "recovery") if k in failure_value}
            details["result"] = failure_value
        from coding_process import write_note
        note = write_note(stderr)
        if note:
            details["note"] = note
        return {**details, "success": False, "id": sid, "exit_code": exit_code, "duration_ms": duration_ms,
                **({"timed_out": True, "error": f"타임아웃 {timeout}초 초과 — 스크립트 중단."} if timed_out
                   else {"error": result_error or f"스크립트 실패 (exit {exit_code}) — 로그를 보고 self:edit 또는 run_command로 수정하세요. 같은 파일이면 재등록은 필요하지 않습니다."}),
                "stderr_tail": stderr[-_STDERR_TAIL:], "log": str(log_path),
                **({"result": parsed} if parsed is not None else {}),
                **({"interpreter_note": interp_note} if interp_note else {})}

    res = {"success": True, "id": sid, "exit_code": 0, "duration_ms": duration_ms, "log": str(log_path)}
    # Typed protocol value is arbitrary business data, not a legacy stdout envelope.
    outcomes = _runtime.output_operation_outcomes(stdout, entry.get('callable_contract'), log_path)
    if outcomes:
        res['operation_outcomes'] = outcomes
    if interp_note:
        res["interpreter_note"] = interp_note
    if _args_src:
        # 어디서 온 payload 로 돌았는지 말한다 — 파일을 고쳤는데 옛 값으로 돈 것을
        # 결과만 보고는 알 수 없다(가리키기의 값은 호출 밖에서 바뀐다).
        res["args_file"] = _args_src
        res["args_bytes"] = len(stdin_data or "")
    if v2:
        res["value"] = script_value
        if not wire_v2 or plain_contract:
            from ibl_honesty import merge_into
            merge_into(script_value, res)
            res["script_protocol"] = "registered-json/1"
        return res
    # stdout 이 JSON 이고 items/table 을 실으면 통화로 승격 — 파이프로 흐른다.
    if isinstance(parsed, dict) and (isinstance(parsed.get("items"), list) or isinstance(parsed.get("table"), dict)):
        for k, v in parsed.items():
            res.setdefault(k, v)
    else:
        res["stdout"] = stdout[-_STDOUT_TAIL:]
    return res


# ───────────── 긴 작업 핸들 (background run / status) ─────────────

def _pid_alive(pid):
    """살아 있나? — 판정은 common.platform_utils 한 곳에 있다.
    (윈도우에서 os.kill(pid, 0) 은 질문이 아니라 TerminateProcess 라 그 작업을 죽인다.)"""
    return platform_utils.pid_alive(pid)


def _read_job(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


_PROGRESS_LINES = 3


def _progress_tail(log_path, n=_PROGRESS_LINES):
    """실행 중·종료 로그의 stderr 꼬리. stdout 결과를 진행 줄로 섞지 않는다."""
    if not log_path:
        return []
    try:
        raw = Path(log_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    body = (raw.split("--- stderr ---", 1)[1] if "--- stderr ---" in raw
            else raw.split("---", 2)[-1] if "---" in raw else raw)
    lines = [ln.rstrip() for ln in body.splitlines() if ln.strip() and not ln.startswith("---")]
    return lines[-n:]


def _run_background(sid, entry, script_path, stdin_data, timeout, interp, interp_note=None, *, v2=False,
                    project_path=None):
    """별도 프로세스로 실행 — 즉시 job_id 반환. 상태는 data/script_runs/jobs/<job_id>.json."""
    _path("_JOB_DIR").mkdir(parents=True, exist_ok=True)
    job_id = f"{sid}-{time.strftime('%Y%m%d_%H%M%S')}-{uuid.uuid4().hex}"
    job_path = _path("_JOB_DIR") / f"{job_id}.json"
    log_path = _path("_RUN_DIR") / f"{job_id}.log"
    job = {"job_id": job_id, "id": sid, "status": "starting", "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "created_epoch": time.time(), "timeout": timeout, "log": str(log_path), "interpreter": interp,
           "script": str(script_path), "stdin": stdin_data,
           "value_edition": 2 if v2 else 1, "callable_contract": entry.get('callable_contract')}
    from coding_process import turn_write_rule
    rule = turn_write_rule()   # 러너는 턴 밖의 프로세스라, 이 턴의 쓰기 경계를 작업 기록으로 건넨다
    if rule:
        job["write_rule"] = rule
    _atomic_write(job_path, json.dumps(job, ensure_ascii=False))
    # 러너는 부모(백엔드)의 죽음·리로드를 넘어 살아야 한다 — 분리 방식은 OS 마다 다르므로
    # 공용 spawn_detached 에 맡긴다(유닉스=새 세션 / 윈도우=DETACHED_PROCESS, 세션 개념 없음).
    try:
        command = [sys.executable or "python3", str(_BG_RUNNER), str(job_path)]
        environment = _child_env("background", project_path)
        runner = platform_utils.spawn_detached(
            command,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            cwd=str(script_path.parent),
            env=environment,
        )
    except OSError as e:
        job["status"] = "failed"; job["error"] = f"러너 기동 실패: {e}"
        _atomic_write(job_path, json.dumps(job, ensure_ascii=False))
        return {"success": False, "job_id": job_id, "error": job["error"]}
    # 이후 상태 파일의 유일한 작성자는 러너다. 빠른 완료를 부모의 starting으로 덮지 않는다.
    _update_state(sid, last_job=job_id)
    import task_receipts
    # ③ 공통 접수증 — task_ref{kind: script} 를 [self:task]{op: wait} 가 읽는다. 옛 키(job_id·status)는 호환으로 남긴다.
    return task_receipts.receipt(TASK_KIND, job_id, state=task_receipts.QUEUED, job_id=job_id, id=sid, status="running",
                                 log=str(log_path), **({"interpreter_note": interp_note} if interp_note else {}),
                                 message=(f"백그라운드 시작 — [self:task]{{op: \"wait\", ref: $r.task_ref, timeout: 60}} 또는 "
                                          f"[self:script]{{op: \"status\", job_id: \"{job_id}\", wait: 60}} 로 확인(폴링 대신 wait)."))


def op_status(tool_input):
    """작업 상태 — job_id(하나) 또는 id(그 스크립트의 최근 작업들) 또는 전체. wait(초, ≤240)=끝날 때까지 유한 대기."""
    _path("_JOB_DIR").mkdir(parents=True, exist_ok=True)
    job_id = str(tool_input.get("job_id") or "").strip()
    sid = _sanitize_id(tool_input.get("id") or "") if tool_input.get("id") else ""
    try:
        requested_wait = int(tool_input.get("wait") or 0)
        wait = max(0, min(requested_wait, _MAX_WAIT))
    except (TypeError, ValueError):
        requested_wait = wait = 0
    notes = []
    if requested_wait > _MAX_WAIT:
        notes.append(f"wait 상한 {_MAX_WAIT}초로 줄임")

    def _collect():
        rows = []
        for jp in sorted(_path("_JOB_DIR").glob("*.json"), reverse=True):
            j = _read_job(jp)
            if not j:
                continue
            if job_id and j.get("job_id") != job_id:
                continue
            if sid and j.get("id") != sid:
                continue
            # "running" 은 살아 있다는 뜻이어야 한다 — 러너 pid 가 죽었는데 종료 기록이 없으면 lost
            starting = j.get("status") == "starting" and time.time() - j.get("created_epoch", 0) < 30
            if not starting and j.get("status") in ("starting", "running") and not _pid_alive(j.get("runner_pid") or j.get("pid")):
                j["status"] = "lost"
                j["error"] = "러너 프로세스가 종료 기록 없이 사라짐(강제 종료·재부팅?) — 로그 확인"
                # 조회는 러너가 방금 완료한 상태를 덮어쓰지 않는다.
            rows.append(j)
        return rows

    deadline = time.time() + wait
    while True:
        rows = _collect()
        pending = [r for r in rows if r.get("status") in ("starting", "running")]
        if not wait or not pending or time.time() >= deadline:
            break
        time.sleep(2)
    if job_id and not rows:
        return {"success": False, "error": f"job_id 없음: {job_id}"}
    items = []
    for j in rows[:50]:
        row = {k: j.get(k) for k in ("job_id", "id", "status", "started_at", "ended_at", "exit_code", "duration_ms", "log")}
        # 시작 전·실행 중·종료 후 모두 같은 목록 계약. 빈 목록은 관측한 진행 줄 없음.
        row["progress"] = _progress_tail(j.get("log")) or []
        if j.get("error"):
            row["error"] = j["error"]
        if j.get("status") in ("done", "failed") and "result" in j:
            row["result"] = j["result"]
        row['value_protocol'] = (j.get('callable_contract') or {}).get('adapter', {}).get('protocol', 'registered-json/1')
        if j.get('status') == 'done' and j.get('operation_outcomes'):
            row['operation_outcomes'] = j['operation_outcomes']
        items.append(row)
    still = [r["job_id"] for r in items if r.get("status") in ("starting", "running")]
    text = f"작업 {len(items)}건" + (f" · 진행 중 {len(still)}" if still else "") + (" · " + ", ".join(notes) if notes else "")
    if len(still) == 1 and len(items) == 1 and items[0].get("progress"):
        text += " · " + items[0]["progress"][-1]
    res = {"success": True, "items": items, "count": len(items), "running": still, "text": text}
    outcomes = [outcome for row in items if row['status'] == 'done'
                for outcome in (row.get('operation_outcomes') or (
                    _runtime.operation_outcomes(row.get('result'), row['job_id'])
                    if row['value_protocol'] == 'registered-json/1' else []))]
    if outcomes:
        res['operation_outcomes'] = outcomes
    if job_id and len(items) == 1:
        res["status"] = items[0]["status"]
        if items[0]["status"] in ("failed", "lost", "cancelled"):
            res["success"] = False
            res["error"] = items[0].get("error") or "스크립트 작업 실패"
        if "result" in items[0]:
            res["result"] = items[0]["result"]
            r = items[0]["result"]
            if isinstance(r, dict):
                # items는 항상 작업 행이다. 스크립트의 업무 행은 result.items에 둔다.
                for k in ("table", "stdout"):
                    if k in r:
                        res[k] = r[k]
    return res


# ── ③ 접수증 어댑터(kind=script) — system_essentials/ibl_actions.yaml 최상위 task_kinds 가 가리킨다 ──
TASK_KIND = "script"
_TASK_STATES = {"starting": "queued", "running": "running", "done": "succeeded", "failed": "failed", "lost": "interrupted",
                "cancelled": "cancelled"}
_CANCEL_CONFIRM_SECONDS = 4.0     # 러너가 표식을 보는 주기(1초) + 자식 정리 — 이 안에 확인되면 cancelled, 아니면 cancel_requested


def _cancel_marker(job_id):
    """러너(_bg_runner.cancel_marker)와 같은 자리 — job json 옆 `<job_id>.cancel`."""
    return _path("_JOB_DIR") / f"{job_id}.cancel"


def task_status(ref: dict) -> dict:
    """백그라운드 작업 json(op_status 와 같은 읽기·lost 판정) → 공통 투영. 결과는 done 일 때만."""
    import task_receipts as T
    res = op_status({"job_id": ref["task_id"], "wait": 0})
    rows = res.get("items") or []
    if not rows:
        return T.view(ref, T.UNKNOWN, error=res.get("error") or f"job_id 없음: {ref['task_id']}")
    row = rows[0]
    state = _TASK_STATES.get(row.get("status"), T.UNKNOWN)
    if state in (T.QUEUED, T.RUNNING) and _cancel_marker(ref["task_id"]).exists():
        state = T.CANCEL_REQUESTED          # 요청은 남았고 러너가 아직 끝을 기록하지 않았다
    return T.view(ref, state, progress={"lines": row.get("progress") or [], "log": row.get("log")},
                  result=row.get("result"), error=row.get("error"), job=row,
                  accepted_at=row.get("started_at"), ended_at=row.get("ended_at"),
                  **({'operation_outcomes': res['operation_outcomes']} if res.get('operation_outcomes') else {}))


def task_status_cancel(ref: dict) -> dict:
    """취소 어댑터(27회차 L27-3) — 표식을 남기고, 러너가 끝을 기록하면 cancelled, 아직이면 cancel_requested.

    job json 은 러너만 쓴다(조회가 완료 기록을 덮지 않게 한 규칙 그대로) — 그래서 요청은 옆 파일이다.
    러너는 1초마다 표식을 보고 스크립트와 그 자손을 끝낸 뒤 status=cancelled 를 적는다.
    이미 끝났거나 모르는 작업이면 표식을 남기지 않고 현재 투영을 돌려준다(등록부가 값·거절로 가른다)."""
    import task_receipts as T
    cur = task_status(ref)
    if cur["state"] not in (T.QUEUED, T.RUNNING, T.CANCEL_REQUESTED):
        return cur
    _atomic_write(_cancel_marker(ref["task_id"]), time.strftime("%Y-%m-%dT%H:%M:%S"))
    deadline = time.monotonic() + _CANCEL_CONFIRM_SECONDS
    while True:
        cur = task_status(ref)
        if cur["state"] != T.CANCEL_REQUESTED or time.monotonic() >= deadline:
            return cur
        time.sleep(0.2)
