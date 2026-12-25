"""local_models.py - 이 컴퓨터에서 도는 OpenAI 호환 모델 서버의 등록부

data/local_models.json 의 항목이 곧 모델 설정 화면의 '로컬 모델' 목록이다. 새 모델은 항목 하나를
더하면 된다(코드 변경·재기동 없음). 항목:
  id           설정에 저장되는 이름 = 서버가 아는 모델 이름(llama-server 는 --alias)
  label        화면에 보이는 이름
  base_url     OpenAI 호환 주소 (예: http://127.0.0.1:8088/v1)
  start        서버를 켜는 명령(문자열 목록). 생략하면 자동으로 켜지 않는다
  cwd          start 를 실행할 폴더
  context_window_tokens   서버가 알려주지 않을 때 쓰는 창 크기
  input_modalities        예: ["text", "image"]

서버는 백엔드와 분리해 띄운다. 세대 교체 때 함께 끝나지도, 교체를 붙들지도 않아야 하므로
data/lifecycle_policy.yaml 의 adopted_daemons 에 그 프로세스가 선언돼 있어야 한다.
"""
import json
import os
import threading
import time
import urllib.request
from pathlib import Path

START_TIMEOUT_S = 120
_start_lock = threading.Lock()
# 이 컴퓨터의 주소이므로 시스템 프록시를 거치지 않는다.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class LocalModelError(RuntimeError):
    """사용자에게 그대로 보여 줄 수 있는 문장을 담는다."""


def registry_path() -> Path:
    from model_resolver import _data_path
    return _data_path() / "local_models.json"


def entries() -> list:
    """등록된 모델. 파일이 없으면 빈 목록, 깨졌으면 그 사실을 알린다."""
    path = registry_path()
    if not path.exists():
        return []
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))["models"]
        return [r for r in rows if r["id"] and r["base_url"]]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise LocalModelError(f"로컬 모델 등록부를 읽지 못했습니다({path}): {exc}") from exc


def find(model_id: str) -> dict:
    for row in entries():
        if row["id"] == model_id:
            return row
    raise LocalModelError(f"등록되지 않은 로컬 모델입니다: {model_id or '(선택 안 함)'}. "
                          "모델 설정에서 목록의 모델을 골라 주세요.")


def _get(url: str, timeout: float):
    with _opener.open(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def served_models(entry: dict, timeout: float = 2.0):
    """서버가 답하면 그 서버의 모델 이름 목록, 꺼져 있거나 적재 중이면 None."""
    try:
        data = _get(entry["base_url"].rstrip("/") + "/models", timeout)
        return [str(m.get("id")) for m in data.get("data") or []]
    except (OSError, ValueError, AttributeError):
        return None


def _ready(entry: dict) -> bool:
    names = served_models(entry)
    if names is None:
        return False
    if names and entry["id"] not in names:
        raise LocalModelError(f"{entry['base_url']} 에서 다른 모델이 돌고 있습니다"
                              f"({', '.join(names[:3])}). 그 서버를 끄고 다시 시도해 주세요.")
    return True


def ensure_running(entry: dict, timeout: float = START_TIMEOUT_S) -> None:
    """꺼져 있으면 등록된 명령으로 켜고 답할 때까지 기다린다."""
    if _ready(entry):
        return
    label = entry.get("label") or entry["id"]
    if not entry.get("start"):
        raise LocalModelError(f"{label} 서버가 꺼져 있습니다. 서버를 켠 뒤 다시 시도해 주세요.")
    with _start_lock:
        if _ready(entry):       # 앞선 요청이 켰다
            return
        from common.platform_utils import spawn_detached
        from model_resolver import without_provider_keys
        env = {k: v for k, v in without_provider_keys(os.environ).items() if not k.startswith("INDIEBIZ")}
        try:
            child = spawn_detached([str(a) for a in entry["start"]], cwd=entry.get("cwd") or None, env=env)
        except OSError as exc:
            raise LocalModelError(f"{label} 서버를 켜지 못했습니다: {exc}") from exc
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if _ready(entry):
                return
            # 켜는 명령이 서버를 띄우고 정상 종료하는 꼴도 있으므로 실패 코드만 실패로 본다.
            if child.poll():
                raise LocalModelError(f"{label} 서버가 켜지다가 끝났습니다(종료 코드 {child.returncode}). "
                                      f"{entry.get('cwd') or ''} 폴더의 실행 파일을 확인해 주세요.")
            time.sleep(0.5)
        raise LocalModelError(f"{label} 서버가 {int(timeout)}초 안에 준비되지 않았습니다.")


def context_window(entry: dict) -> int:
    """서버가 실제로 잡은 창(llama.cpp /props) 우선, 없으면 등록부 값. 모르면 0."""
    base = entry["base_url"].rstrip("/").removesuffix("/v1")
    try:
        actual = int(_get(base + "/props", 2.0)["default_generation_settings"]["n_ctx"])
        if actual > 0:
            return actual
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return int(entry.get("context_window_tokens") or 0)


def listing() -> list:
    """설정 화면용 목록. 경로·실행 명령은 내보내지 않는다."""
    return [{"id": r["id"], "label": r.get("label") or r["id"],
             "running": served_models(r, 1.0) is not None, "auto_start": bool(r.get("start")),
             "input_modalities": r.get("input_modalities") or ["text"],
             "note": r.get("note") or ""} for r in entries()]
