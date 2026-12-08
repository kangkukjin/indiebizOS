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


def pushed_request(code, agent_id=None):
    """클립보드 전달은 데이터로 받고, 기존 IBL 작업의 본문과 주체는 그대로 전달한다."""
    try:
        command = json.loads(code)
    except (TypeError, ValueError):
        command = None
    if isinstance(command, dict) and command.get("phone_app_script") == "폰클립보드전달":
        return "/launcher/phone-app-script/폰클립보드전달", command.get("args")
    return "/ibl/execute", {"code": code, **({"agent_id": agent_id} if agent_id else {})}
