"""APK에 동봉한 등록 스크립트만 폰 앱 프로세스에서 실행한다."""
from importlib import import_module
import json


def run(script_id, args):
    from runtime_utils import get_base_path

    manifest = get_base_path() / "data/phone_manifest.json"
    filename = json.loads(manifest.read_text(encoding="utf-8"))["app_scripts"].get(script_id)
    if not filename:
        raise ValueError("이 폰 앱에 등록되지 않은 스크립트입니다.")
    module, suffix = filename.rsplit(".", 1)
    if suffix != "py" or not module.isascii() or not module.isidentifier():
        raise ValueError("폰 앱 스크립트 등록이 잘못됐습니다.")
    if not isinstance(args, dict):
        raise ValueError("스크립트 인수는 객체여야 합니다.")
    return import_module("." + module, __name__).run(args)


def run_ibl(params, project_path):
    """폰 내부 IBL 전용. 공개 앱 버튼용 run()과 서로 다른 허용 목록을 쓴다."""
    from runtime_utils import get_base_path
    from ibl_callable_contract import checked_values
    from ibl_v2_types import guard
    from script_mutation import registry_view
    import principal

    root = get_base_path() / "data"
    sid = params.get("id")
    filename = json.loads((root / "phone_manifest.json").read_text(encoding="utf-8"))["local_scripts"].get(sid)
    if (not principal.is_owner() or not filename or params.get("op", "run") != "run"
            or any(k for k in params if not k.startswith("_") and k not in {"op", "id", "args"})):
        raise ValueError("이 폰에 동봉된 IBL 스크립트만 실행할 수 있습니다.")
    entry = registry_view(root / "scripts/registry.yaml")[sid]
    module, suffix = filename.rsplit(".", 1)
    if (entry.get("file") != filename or not entry.get("phone_local") or suffix != "py"
            or not module.isascii() or not module.isidentifier()):
        raise ValueError("동봉된 스크립트 등록 정보가 다릅니다.")
    contract, args = checked_values(entry["callable_contract"], params.get("args", {}))
    value = import_module("." + module, __name__).run(args, project_path=project_path)
    if value.get("success") is False or value.get("error"):
        return value
    return {"success": True, "id": sid, "script_protocol": "registered-json/1",
            "value": guard(value, contract["result"], "script 반환")}


def pushed_request(code, agent_id=None):
    """클립보드 전달은 데이터로 받고, 기존 IBL 작업의 본문과 주체는 그대로 전달한다."""
    try:
        command = json.loads(code)
    except (TypeError, ValueError):
        command = None
    if isinstance(command, dict) and command.get("phone_app_script") == "폰클립보드전달":
        return "/launcher/phone-app-script/폰클립보드전달", command.get("args")
    return "/ibl/execute", {"code": code, **({"agent_id": agent_id} if agent_id else {})}
