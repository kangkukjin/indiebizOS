"""회원 대화창의 self:script. 개인 프로그램과 검토된 배포본 모두 매번 새 격리실에서 실행."""
import base64
import hashlib
import json
from pathlib import Path
import re
import time
import uuid

import member_bridge
import member_home
import member_runtime
import member_sandbox as sandbox
import principal

_SOURCE_LIMIT = 256 * 1024
_ID = re.compile(r"[\w-]{1,64}")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _reviewed():
    """개인 등록부·실행 원장·설명은 읽지 않는다. 확인한 바로 그 바이트만 전달한다."""
    from runtime_utils import get_base_path
    from script_mutation import registry_entries
    from member_profile import _package_dir
    root = Path(get_base_path()) / "data/scripts"
    published = _package_dir("system_essentials") / "member_scripts.json"
    allow = json.loads(published.read_text(encoding="utf-8"))
    entries = registry_entries(root / "registry.yaml")
    scripts = {}
    for sid, spec in allow.items():
        entry = entries.get(sid, {})
        if entry.get("interpreter") != "python" or entry.get("file") != spec["file"]:
            continue
        contract = entry.get("callable_contract")
        if _sha(json.dumps(contract, sort_keys=True).encode()) != spec["contract"]:
            continue
        path = root / spec["file"]
        if path.parent != root or path.is_symlink() or not path.is_file() or path.stat().st_size > _SOURCE_LIMIT:
            continue
        source = path.read_bytes()
        if _sha(source) == spec["sha256"]:
            scripts[sid] = ({"id": sid, "description": spec["description"], "trust": "reviewed",
                             "sha256": spec["sha256"], "callable_contract": contract,
                             "limits": spec.get("limits", {})}, source)
    return scripts


def _relative(name):
    if (not isinstance(name, str) or not name or len(name) > 400 or name.startswith("~")
            or re.search(r'[\\:\x00-\x1f]', name) or any(part in ("", ".", "..") or part.endswith((" ", "."))
            or member_home.reserved_device_name(part)
            for part in name.split("/"))):
        raise ValueError("회원 폴더 안의 상대 경로를 사용하세요")
    return name


def _source(files, name):
    if not _relative(name).endswith(".py"):
        raise ValueError("회원 폴더 안의 .py 파일이 필요합니다")
    return member_home.script_input(files, name, _SOURCE_LIMIT)


def _private(sid):
    if not isinstance(sid, str) or not _ID.fullmatch(sid):
        raise ValueError("등록 이름은 문자·숫자·밑줄·하이픈 1~64자입니다")
    return _relative(f"scripts/{sid}.py")


def _list(files, reviewed, params):
    rows = [item for item, _ in reviewed.values()]
    folder = files / "scripts"
    if folder.is_dir() and not folder.is_symlink():
        for path in folder.glob("*.py"):
            if (path.stem in reviewed or not _ID.fullmatch(path.stem) or path.is_symlink()
                    or not path.is_file() or path.stat().st_size > _SOURCE_LIMIT):
                continue
            rows.append({"id": path.stem, "path": f"scripts/{path.name}", "trust": "member"})
            if len(rows) > 1000:
                raise ValueError("회원 scripts/의 등록 파일 수를 1000개 이하로 정리하세요")
    from common.value_semantics import text_match
    query = str(params.get("query", ""))
    rows = [r for r in rows if (not params.get("id") or params["id"] == r["id"])
            and text_match("contains", r["id"] + " " + r.get("description", ""), query)]
    return {"success": True, "items": rows, "count": len(rows)}


def _inputs(files, names):
    if not isinstance(names, list) or len(names) > sandbox.MAX_FILES:
        raise ValueError("args._files는 입력 파일 상대 경로 최대 16개의 배열입니다")
    copies = {}
    remaining = sandbox.MAX_BYTES
    for name in names:
        if _relative(name).split("/")[0] in {"out", "data", "backend"}:
            raise ValueError("입력은 out, data, backend 이외의 폴더에 두세요")
        data = member_home.script_input(files, name, remaining)
        remaining -= len(data)
        copies[name] = base64.b64encode(data).decode("ascii")
    return copies


def _apply_limits(limits, args, paths):
    """공개 검토를 통과한 기능·입력만 허용한다. 정책은 지문을 검증한 패키지에서만 받는다."""
    if (not isinstance(paths, list) or len(paths) > sandbox.MAX_FILES
            or any(not isinstance(name, str) or len(name) > 400 for name in paths)):
        raise ValueError("args._files는 파일 경로 배열이어야 합니다")
    for k in limits.get("forbid", ()):
        if k in args:
            raise ValueError(f"회원 공개 범위 밖의 인자입니다 ({k})")
    unless = limits.get("unless")
    fixed = {} if unless and all(args.get(k) == v for k, v in unless.items()) else limits.get("fixed", {})
    for k, v in fixed.items():
        if k in args and (type(args[k]) is not type(v) or args[k] != v):
            raise ValueError(f"회원은 {k}={v}만 사용할 수 있습니다")
        args[k] = v
    if "input" in limits and args.get(limits["input"]) not in paths:
        raise ValueError(f'{limits["input"]} 파일을 args._files에 넣어 주세요')
    if "output" in limits:
        name = _relative(args.get(limits["output"]))
        if Path(name).parent != Path("out") or not name.lower().endswith(".html"):
            raise ValueError("out/ 바로 아래 .html 파일을 지정하세요")
    if "files_match" in limits:
        pattern = limits["files_match"]
        if "{source}" in pattern:
            source = args.get("source") or "g2b"
            if not isinstance(source, str) or not re.fullmatch(r"[a-z0-9_-]{1,32}", source):
                raise ValueError("표본 출처를 확인하세요")
            pattern = pattern.replace("{source}", re.escape(source))
        if not paths or not all(re.fullmatch(pattern, name) for name in paths):
            raise ValueError("등록 설명에 맞는 파일을 args._files에 지정하세요")


def _run(params, runtime, state, key, files, reviewed, check):
    from ibl_callable_contract import selected
    sid, path = params.get("id"), params.get("path")
    if ("id" in params) == ("path" in params):
        raise ValueError("run은 id 또는 path 하나를 사용하세요")
    registered = sid in reviewed
    if registered:
        item, source = reviewed[sid]
        contract = item["callable_contract"]
    else:
        source = _source(files, _private(sid) if "id" in params else path)
        contract = None
    if params.get("expected_source_hash", _sha(source)) != _sha(source):
        raise ValueError("스크립트 내용이 바뀌었습니다")
    args = params.get("args", {})
    if not isinstance(args, dict):
        raise ValueError("args는 JSON 객체여야 합니다")
    args = dict(args)
    if len(json.dumps(args, ensure_ascii=False, allow_nan=False).encode()) > 4 * 1024 * 1024:
        raise ValueError("args는 4 MiB까지 지원합니다")
    paths = args.pop("_files", [])
    if registered:
        _apply_limits(item["limits"], args, paths)
    if contract:
        from ibl_v2_ir import Fault
        try:
            wire = runtime.v2_input({"callable_contract": contract}, args)
            contract = selected(contract, args)
            args = wire
        except Fault as exc:
            raise ValueError(str(exc)) from exc
    seconds = min(30, int(params.get("timeout", 30)), int(state["policy"].get("command_timeout_s", 120)))
    if seconds < 1:
        raise ValueError("timeout은 1초 이상입니다")
    with state["lock"]:
        if state.get("script_runs", 0) >= 12:
            raise sandbox.SandboxError("limit", "한 턴에 Python은 12회까지 실행합니다")
        state["script_runs"] = state.get("script_runs", 0) + 1
    # 동시 실행 한도를 확보한 뒤에만 큰 입력 사본을 만든다.
    stdout, outputs = sandbox.run(source.decode("utf-8"), args, lambda: _inputs(files, paths),
                                  registered, seconds, check)
    if contract:
        value, error = runtime.v2_output(stdout, contract)
    else:
        value, error = runtime.legacy_value_output(stdout)
    if error:
        raise sandbox.SandboxError("script", error[:4096])
    if isinstance(value, dict) and "saved_files" in value:
        raise ValueError("saved_files는 저장 영수증 전용 필드입니다")
    from ibl_honesty import merge_into
    result = {"success": True, "sha256": _sha(source), "trust": "reviewed" if registered else "member"}
    merge_into(value, result)
    outcomes = runtime.operation_outcomes(value, uuid.uuid4().hex)
    if outcomes:
        result["operation_outcomes"] = outcomes
    receipts = member_home.publish_script_files(files, outputs, state["policy"].get("home_quota_bytes"), check)
    if isinstance(receipts, dict):
        return receipts
    if receipts:
        for i, receipt in enumerate(receipts):
            member_bridge.record_delivery(state, f"{key}:{i}", receipt)
        value = {**(value if isinstance(value, dict) else {"result": value}), "saved_files": receipts}
    return {**result, "value": value, "files": receipts}


def execute(params, runtime):
    """오직 감사된 회원 변환에서 호출한다. 기기 접속 정보는 모델 인자에서 받지 않는다."""
    from member_profile import gate, scrub
    from script_process import check_invocation
    import limb_keys
    p, state = principal.current(), member_runtime.current()
    if (p.kind != principal.KIND_MEMBER or not state or state["device_id"] != p.device_id
            or not state["policy"].get("talk_scripts", True)):
        return member_home._fail("permission", "회원 대화창 스크립트 권한이 없습니다")

    def check():
        if state["cancel"].is_set() or time.monotonic() >= state["deadline"]:
            raise sandbox.SandboxError("cancelled", "종료된 회원 턴입니다")
        check_invocation()
        rec = limb_keys.get_by_device(p.device_id) or {}
        if (not rec.get("web") or rec.get("member_id") != p.id or not member_bridge.home_served(p.device_id)):
            raise sandbox.SandboxError("permission", "대화창 기기 연결이 해제되었습니다")

    try:
        check()
        denial = gate("self", "script", {}, params=params)
        if denial:
            return denial
        key = member_bridge.claim_home_job(p, state)
        if isinstance(key, dict):
            return key
        if (params.get("background") or any(k in params for k in
                ("args_file", "interpreter", "target", "dependencies", "resources", "callable_contract",
                 "input_as", "expected_revision", "job_id", "wait"))):
            raise ValueError("대화창은 동기 Python, 명시 args와 args._files만 지원합니다")
        base = state.get("audit_base")
        home = member_home.root(p.id, base)
        if any(folder.is_symlink() for folder in (home.parent, home, home / "files")):
            raise ValueError("회원 폴더 링크는 지원하지 않습니다")
        files = member_home.files_root(p.id, base)
        reviewed = _reviewed()
        op = params.get("op", "run" if "id" in params or "path" in params else "list")
        if op == "list":
            return _list(files, reviewed, params)
        if op == "register":
            source = _source(files, params.get("path"))
            sid = params.get("id", Path(params["path"]).stem)
            if sid in reviewed or params.get("expected_source_hash", _sha(source)) != _sha(source):
                raise ValueError("검토된 이름이거나 본문 지문이 다릅니다")
            check()
            result = member_home._write_bytes(files, _private(sid), source, "missing",
                                              int(state["policy"].get("home_quota_bytes") or member_home.DEFAULT_QUOTA))
            return {**result, "id": sid, "trust": "member"}
        if op == "run":
            return _run(params, runtime, state, key, files, reviewed, check)
        raise ValueError("대화창은 list, register, run을 지원합니다")
    except sandbox.SandboxError as exc:
        return member_home._fail(exc.kind, scrub(str(exc)))
    except (OSError, UnicodeError, RecursionError, TypeError, OverflowError) as exc:
        return member_home._fail("input", "회원 파일과 입력 형식을 확인하세요 (" + type(exc).__name__ + ")")
    except ValueError as exc:
        return member_home._fail("input", scrub(str(exc)[:1024]))


def definition(spec):
    """주인 전용 ~turn 예제와 등록부 관리 설명을 대화창에 주지 않는다."""
    contract = spec["callable_contract"]
    keys = {"op", "id", "path", "args", "query", "timeout", "expected_source_hash"}
    return {"description": ("회원 폴더의 .py 또는 등록 id. 매번 새 Python 3.13, 망 없음. "
                            "Pillow, pandas, NumPy, openpyxl, XlsxWriter, xlrd, Matplotlib, pypdf, "
                            "pdfplumber, ReportLab 지원. 한글 폰트 /opt/NanumGothic.ttf."),
            "operations": {"list": "query 또는 id로 검색", "register": "path를 회원 scripts/<id>.py로 신규 복사",
                           "run": "args._files로 입력 경로 지정. 30초, 파일 16개·합계 32MiB. JSON stdin, "
                                  "print 또는 INDIEBIZ_SCRIPT_RESULT에 JSON. out/ 바로 아래 결과는 saved_files로 확인."},
            "callable_contract": {**contract, "params": {k: v for k, v in contract["params"].items() if k in keys},
                                  "variants": [v for v in contract["variants"] if v["when"]["op"] == "list"]},
            "authoring_examples": [{"call": '[self:script]{path:"main.py",args:{_files:["표.csv"]}}',
                                    "python": 'import json, pathlib\np = pathlib.Path("표.csv")\nprint(json.dumps({"bytes":p.stat().st_size}))'}]}
