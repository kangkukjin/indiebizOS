"""폰 몸 자신의 AI 모델(고급·중급·경량) 설정 — 조종실 '기어 모델 설정'이 쓴다.

허브의 같은 경로(/system-ai·/midtier-ai·/lightweight-ai)와 같은 모양으로 답하되, 고르는 것은
이 폰이 스스로 생각할 때 쓰는 모델이다(허브 설정과 따로).

- 제공자: 폰에서 실제로 도는 것은 SDK 없이 REST 로 부르는 둘뿐이다(anthropic·openai·google SDK 는
  이 몸에 없다 — data/bodies/android.json). 키는 keys.json 이 넣어 준 환경 변수에서 읽는다.
- 영속: 설정 파일은 엔진 트리(indiebiz_base/data) 안이라 앱을 갱신하면 새로 풀리며 기본값으로
  돌아간다. 사용자가 고른 값은 갱신에 지워지지 않는 userdata 에 따로 두고 부팅 때 다시 얹는다.
- 모델 목록: 제공자의 목록 API 를 그때 물어 제안만 한다(입력은 자유). 실패해도 저장은 된다.
"""
import json
import os
import tempfile
import time
from pathlib import Path

from fastapi import Body
from fastapi.responses import JSONResponse

PROVIDERS = {
    "deepseek_http": {"label": "DeepSeek", "key": "DEEPSEEK_API_KEY"},
    "gemini_http": {"label": "Google Gemini", "key": "GEMINI_API_KEY"},
}
TIERS = {
    "/system-ai": ("system_ai_config.json", "deepseek-v4-pro"),
    "/midtier-ai": ("midtier_ai_config.json", "deepseek-flash"),
    "/lightweight-ai": ("lightweight_ai_config.json", "deepseek-flash"),
}
# 공급자가 내린 모델 이름 → 이어받는 이름. 부팅 때 살아 있는 설정과 저장된 선택 모두 옮긴다.
RETIRED_MODELS = {"deepseek-v4-flash": "deepseek-flash"}
# 생성 모델이 아닌 것(음성 합성·이미지·음악·로봇·검색 대행 등)은 대화 두뇌 제안에서 뺀다.
_NOT_CHAT = ("tts", "image", "banana", "robotics", "computer-use", "transcribe", "lyria",
             "research", "antigravity", "customtools", "embedding")
_MODEL_CACHE = {}
_CACHE_SECONDS = 600


def _live_dir() -> Path:
    from runtime_utils import get_data_path
    return get_data_path()


def _saved_dir() -> Path:
    root = os.environ.get("INDIEBIZ_USERDATA") or str(_live_dir().parent.parent / "userdata")
    return Path(root) / "model_tiers"


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _config(endpoint: str) -> dict:
    name, model = TIERS[endpoint]
    current = {"enabled": True, "provider": "deepseek_http", "model": model, "apiKey": ""}
    current.update(_read(_live_dir() / name))
    return current


def _public(config: dict) -> dict:
    """비밀은 내보내지 않는다. 제공자별 모델 기억과 키 유무만 화면에 준다."""
    out = {k: v for k, v in config.items() if k not in ("apiKey", "api_key", "providerApiKeys")}
    models = dict(out.get("providerModels") or {})
    if out.get("provider") and out.get("model"):
        models.setdefault(out["provider"], out["model"])
    out.update(apiKey="", providerModels=models,
               providerHasApiKey={p: bool(os.environ.get(v["key"], "").strip()) for p, v in PROVIDERS.items()})
    return out


def _fetch_models(provider: str) -> list:
    import requests
    key = os.environ.get(PROVIDERS[provider]["key"], "").strip()
    if not key:
        return []
    if provider == "deepseek_http":
        r = requests.get("https://api.deepseek.com/models", headers={"Authorization": f"Bearer {key}"}, timeout=6)
        r.raise_for_status()
        return [m["id"] for m in r.json().get("data", []) if "text" in (m.get("output_modalities") or ["text"])]
    r = requests.get("https://generativelanguage.googleapis.com/v1beta/models", params={"pageSize": 1000},
                     headers={"x-goog-api-key": key}, timeout=6)
    r.raise_for_status()
    return [m["name"].split("/", 1)[-1] for m in r.json().get("models", [])
            if "generateContent" in (m.get("supportedGenerationMethods") or [])
            and m["name"].split("/", 1)[-1].startswith("gemini-")
            and not any(word in m["name"] for word in _NOT_CHAT)]


def _models(provider: str) -> list:
    hit = _MODEL_CACHE.get(provider)
    if hit and time.time() - hit[0] < _CACHE_SECONDS:
        return hit[1]
    try:
        models = _fetch_models(provider)
    except Exception as error:
        print(f"[phone model settings] {provider} 모델 목록 실패: {error}")
        return hit[1] if hit else []
    _MODEL_CACHE[provider] = (time.time(), models)
    return models


def _providers() -> list:
    return [{"id": p, "label": v["label"], "hasKey": bool(os.environ.get(v["key"], "").strip()),
             "models": _models(p)} for p, v in PROVIDERS.items()]


def _apply(endpoint: str, provider: str, model: str, enabled: bool) -> dict:
    """살아 있는 설정에 얹고 userdata 에도 남긴다(앱 갱신 뒤 부팅이 다시 얹는다)."""
    name, _ = TIERS[endpoint]
    config = _config(endpoint)
    models = dict(config.get("providerModels") or {})
    if config.get("provider") and config.get("model"):
        models.setdefault(config["provider"], config["model"])
    models[provider] = model
    config.update(enabled=bool(enabled), provider=provider, model=model, apiKey="", providerModels=models)
    _write(_live_dir() / name, config)
    _write(_saved_dir() / name, {"enabled": config["enabled"], "provider": provider, "model": model,
                                 "providerModels": models})
    return config


def restore() -> list:
    """부팅 때: userdata 에 남은 사용자 선택을 새로 풀린 엔진 트리의 설정에 다시 얹는다."""
    restored = []
    for endpoint, (name, _) in TIERS.items():
        saved = _read(_saved_dir() / name)
        provider, model = saved.get("provider"), str(saved.get("model") or "").strip()
        model = RETIRED_MODELS.get(model, model)
        if provider not in PROVIDERS or not model:
            continue
        current = _config(endpoint)
        if (current.get("provider"), current.get("model"), current.get("enabled", True)) == \
                (provider, model, saved.get("enabled", True)):
            continue
        config = _apply(endpoint, provider, model, saved.get("enabled", True))
        config["providerModels"] = {**config["providerModels"], **(saved.get("providerModels") or {})}
        _write(_live_dir() / name, config)
        restored.append(name)
    return restored


def install(app, reset_providers):
    restored = restore()
    if restored:
        print(f"[phone model settings] 사용자 선택 복원: {restored}")
        reset_providers()

    def register(endpoint):
        @app.get(endpoint)
        def read_tier():
            return {"config": _public(_config(endpoint)), "providers": _providers()}

        @app.put(endpoint)
        def write_tier(body: dict = Body(...)):
            provider = str(body.get("provider") or "").strip()
            model = str(body.get("model") or "").strip()
            if provider not in PROVIDERS:
                names = ", ".join(v["label"] for v in PROVIDERS.values())
                return JSONResponse({"detail": f"이 폰에서 쓸 수 있는 제공자는 {names}입니다."}, status_code=400)
            if not model or len(model) > 200:
                return JSONResponse({"detail": "모델 이름을 입력해 주세요."}, status_code=400)
            config = _apply(endpoint, provider, model, body.get("enabled", True) is not False)
            reset_providers()
            return {"status": "saved", "config": _public(config), "providers": _providers()}

    for endpoint in TIERS:
        register(endpoint)
