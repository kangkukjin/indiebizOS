"""공개 API와 메모리·잠금을 공유해야 하는 배포 스크립트. 등록만으로는 이 경로가 열리지 않는다."""
import hashlib
import json
import threading
from types import ModuleType

from runtime_utils import get_base_path

# 파일명·소스·호출 계약을 함께 감사한다. 이 목록은 패키지 회원 감사 지문에도 포함된다.
_REVIEWED = {
    "음악보관함": ("music_library.py",
              "5f69681d717cc5cdde3eb859c945e18276da041eadd0b045f58f39ac688275df",
              "e2bc6087d6eb6d2e3af7df082441effeac25ed3f74902bb09df6c5ff5b33a57a"),
    "공모전검색": ("contest_search.py",
              "1b7a105f49b2241d3f8b9509b2b7222f8eea4d49604f40327774dc689ea382e8",
              "62a4a95418e6ff44486016bac17506223875884985dc1846e5fc04095d529579"),
    "공개파일관리": ("showcase_manage.py",
              "73e81b89dd5368a61fc7783637aa79a92dd0a3c0c8574dd32070fc744c599149",
              "3e105650236ad240c118812b70485dd223db5a8a19c5e42afe7949f64d3ed0f1"),
    "게시판관리": ("bulletin_manage.py",
              "e5443a5771bc1ae995bc0c02b793e21a14f2b5c29e0ed16403c9648ac562244b",
              "a14dbd03190fb03ec11e142f819141bd1660db2064cc941b4648e16e945a2d33"),
    "포털관리": ("portal_manage.py",
              "1af9fdaf6b90078c5026dcd404a59f2dc1b2fb98552d47802424bc457cccbbdb",
              "59f673d05e0367d95de96c01dd596dfec10484ce93f2d2d10c785e9eef863ee0"),
}
_MEMBER = {"공모전검색": "contest"}
_modules = {}
_lock = threading.RLock()


def _implementation(sid, entry):
    name, digest, contract = _REVIEWED[sid]
    path = get_base_path() / "data/scripts" / name
    schema = json.dumps(entry.get("callable_contract"), sort_keys=True).encode()
    if (entry.get("file") != name or entry.get("interpreter") != "python"
            or entry.get("origin") == "user" or path.is_symlink()
            or hashlib.sha256(schema).hexdigest() != contract):
        raise ValueError("앱 스크립트의 배포 계약과 일치하지 않습니다.")
    source = path.read_bytes()
    if hashlib.sha256(source).hexdigest() != digest:
        raise ValueError("앱 스크립트 변경 후 재감사가 필요합니다.")
    with _lock:
        if sid not in _modules:
            module = ModuleType("_app_" + path.stem)
            module.__file__ = str(path)
            # 검사한 바이트만 실행한다. 경로를 다시 열거나 pyc를 신뢰하지 않는다.
            exec(compile(source, str(path), "exec"), module.__dict__)
            _modules[sid] = module
        return _modules[sid]


def invoke(sid, entry, args, *, member=False, v2=True):
    """결과는 호출자에게만 돌린다. 초대 링크·회원 명부를 실행 로그에 복제하지 않는다."""
    from ibl_callable_contract import checked_values
    from ibl_v2_types import guard
    from script_process import check_invocation
    import principal

    if sid not in _REVIEWED:
        return None
    try:
        if member:
            from vocabulary_state import is_active
            if sid not in _MEMBER or not is_active(_MEMBER[sid], profile="member"):
                raise PermissionError("회원에게 열리지 않은 앱입니다.")
        elif not principal.is_owner():
            from thread_context import get_task_origin
            if (sid not in _MEMBER or get_task_origin() != "portal"
                    or principal.current().kind not in (principal.KIND_PORTAL, principal.KIND_ANONYMOUS)):
                raise PermissionError("소유자 전용 앱입니다.")
        module = _implementation(sid, entry)
        contract, values = checked_values(entry["callable_contract"], args)
        check_invocation()
        result = module.run(values)
        if not principal.is_owner():
            import member_profile
            result = member_profile.scrub(result)
        if result.get("success") is False or result.get("error"):
            return result
        value = guard(result, contract["result"], "script 반환")
        if not v2:
            return {**value, "success": True, "id": sid}
        from ibl_honesty import merge_into
        response = {"success": True, "id": sid, "script_protocol": "registered-json/1", "value": value}
        merge_into(value, response)
        return response
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def member_query(params):
    """인증된 회원 변환에서 경로 없이 고정한 조회만 허용한다."""
    sid = params.get("id")
    if not isinstance(sid, str) or sid not in _MEMBER or params.get("op", "run") != "run":
        return None
    if any(k not in {"id", "op", "args"} and not k.startswith("_") for k in params):
        return {"success": False, "error": "회원 조회는 명시 args만 받습니다."}
    import yaml
    # 회원은 개인 등록 원장·경로·실행기와 접촉하지 않는다.
    path = get_base_path() / "data/scripts/registry.yaml"
    entry = yaml.safe_load(path.read_text(encoding="utf-8"))[sid]
    return invoke(sid, entry, params.get("args", {}), member=True)
