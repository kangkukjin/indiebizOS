"""음성대화에 쓰는 실시간 음성모델 설정 — 공급자(OpenAI GPT-Live·Google Gemini Live)·모델·목소리.

설정 정본 = data/voice_settings.json(개인 설정, gitignore; 폰 몸은 userdata/voice_settings.json — 폰 자신의 설정). 키는 여기 두지 않는다 — 모델 키의 보관소는
`.env` 하나다(model_resolver 의 원칙). 모델을 비워 두면 공급자 목록에서 가장 새 대화 모델을 고른다.
"""
import json
import os
import re
from pathlib import Path

import httpx
from fastapi import HTTPException

from model_resolver import env_key_for_provider, env_var_for_provider
from runtime_utils import get_data_path

PROVIDERS = {
    "openai": {"label": "OpenAI GPT-Live", "key_provider": "openai", "default_voice": "noeul"},
    "gemini": {"label": "Google Gemini Live", "key_provider": "gemini", "default_voice": "Kore"},
}
DEFAULT = {"provider": "openai", "model": "", "voice": ""}
GEMINI_API = "https://generativelanguage.googleapis.com/v1beta"
# Gemini Live 의 다국어 기본 목소리 — 모든 Live 모델이 받는다. 한국어 전용 목소리는 /voices 에서 읽는다.
GEMINI_PRESET_VOICES = (
    "Kore", "Zephyr", "Puck", "Charon", "Fenrir", "Leda", "Orus", "Aoede", "Callirrhoe", "Autonoe",
    "Enceladus", "Iapetus", "Umbriel", "Algieba", "Despina", "Erinome", "Algenib", "Rasalgethi",
    "Laomedeia", "Achernar", "Alnilam", "Schedar", "Gacrux", "Pulcherrima", "Achird",
    "Zubenelgenubi", "Vindemiatrix", "Sadachbia", "Sadaltager", "Sulafat")
# 대화가 아닌 특수 Live 모델(받아쓰기·통역·로봇)은 음성대화 후보에서 뺀다.
_GEMINI_NOT_DIALOGUE = re.compile(r"transcribe|translate|robotics")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


def _path():
    """폰 몸은 엔진 트리(data)가 앱 갱신 때 새로 풀리므로 영속 userdata 에 둔다(health_sync 와 같은 관례)."""
    userdata = (os.environ.get("INDIEBIZ_USERDATA") or "").strip()
    return (Path(userdata) if userdata else get_data_path()) / "voice_settings.json"


def load():
    try:
        saved = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    out = dict(DEFAULT)
    if isinstance(saved, dict):
        out.update({k: saved[k] for k in DEFAULT if isinstance(saved.get(k), str)})
    if out["provider"] not in PROVIDERS:
        out["provider"] = DEFAULT["provider"]
    return out


def voice_for(settings):
    return settings["voice"] or PROVIDERS[settings["provider"]]["default_voice"]


def public(settings=None):
    """화면에 내보낼 설정 — 키 값은 싣지 않고 등록 여부만."""
    settings = settings or load()
    return {**settings,
            "providers": [{"id": pid, "label": meta["label"], "default_voice": meta["default_voice"],
                           "key_env": env_var_for_provider(meta["key_provider"]),
                           "has_key": bool(env_key_for_provider(meta["key_provider"]))}
                          for pid, meta in PROVIDERS.items()]}


def save(provider, model="", voice="", api_key=""):
    if provider not in PROVIDERS:
        raise HTTPException(400, "지원하지 않는 음성모델 공급자입니다.")
    model, voice = model.strip(), voice.strip()
    for value in (model, voice):
        if value and not _NAME.match(value):
            raise HTTPException(400, "모델·목소리 이름에 쓸 수 없는 문자가 있습니다.")
    api_key = api_key.strip()
    if api_key:
        if any(c.isspace() for c in api_key) or len(api_key) > 400:
            raise HTTPException(400, "API 키 형식이 올바르지 않습니다.")
        from api_config import _write_env_value
        name = env_var_for_provider(PROVIDERS[provider]["key_provider"])
        _write_env_value(name, api_key)
        os.environ[name] = api_key
    settings = {"provider": provider, "model": model, "voice": voice}
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return public(settings)


def _version(name):
    match = re.search(r"(\d+(?:\.\d+)*)", name)
    return tuple(int(p) for p in match[1].split(".")) if match else ()  # path-ok: 모델 판 번호(예: 3.8) 비교 — 경로 아님


async def gemini_models(client, headers=None):
    """키가 열 수 있는 Gemini Live 대화 모델. 새 버전이 앞, 같은 버전이면 기본형이 앞."""
    response = await client.get(GEMINI_API + "/models", params={"pageSize": 1000}, headers=headers)
    if response.status_code in (400, 401, 403):
        raise HTTPException(502, "Gemini API 키 인증에 실패했습니다.")
    if response.is_error:
        raise HTTPException(502, f"Gemini 모델 목록을 읽지 못했습니다 (HTTP {response.status_code}).")
    try:
        rows = response.json().get("models", [])
        names = [row["name"].split("/", 1)[-1] for row in rows
                 if "bidiGenerateContent" in row.get("supportedGenerationMethods", [])]
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(502, "Gemini 모델 목록을 해석할 수 없습니다.") from exc
    names = [n for n in names if not _GEMINI_NOT_DIALOGUE.search(n)]
    # 기본형(접미사 없음) → 정식 → preview 순. 'latest' 별칭은 같은 모델의 다른 이름이라 맨 뒤.
    return sorted(names, key=lambda n: (_version(n), "preview" not in n and "latest" not in n,
                                        "thinking" not in n), reverse=True)


async def gemini_voices(client):
    voices = [{"id": v, "label": v + " · 다국어 기본"} for v in GEMINI_PRESET_VOICES]
    try:
        response = await client.get(GEMINI_API + "/voices",
                                    params={"type": "prebuilt", "pageSize": 1000, "languageCode": "ko-KR"})
        rows = response.json().get("voices", []) if response.is_success else []
        for row in rows:
            bits = [row.get("gender") == "female" and "여성" or row.get("gender") == "male" and "남성" or "",
                    row.get("persona", "").split(" (")[0], row.get("accent", "")]
            voices.append({"id": row["id"], "label": row["id"] + " · " + " · ".join(b for b in bits if b)})
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        pass  # 한국어 전용 목록은 덤 — 기본 목소리로도 쓸 수 있다
    return voices


async def openai_models(client):
    import launcher_chat_voice
    return await launcher_chat_voice._live_models(client)


async def options(provider):
    """설정 화면의 고르기 목록. 키가 없으면 목록 대신 그 사실을 돌려준다."""
    if provider not in PROVIDERS:
        raise HTTPException(400, "지원하지 않는 음성모델 공급자입니다.")
    key = env_key_for_provider(PROVIDERS[provider]["key_provider"])
    if not key:
        return {"provider": provider, "models": [], "voices": [], "error": "API 키가 등록되어 있지 않습니다."}
    try:
        if provider == "gemini":
            async with httpx.AsyncClient(timeout=20, headers={"x-goog-api-key": key}) as client:
                models, voices = await gemini_models(client), await gemini_voices(client)
        else:
            async with httpx.AsyncClient(timeout=20, headers={"Authorization": "Bearer " + key}) as client:
                models, voices = await openai_models(client), []
    except HTTPException as exc:
        return {"provider": provider, "models": [], "voices": [], "error": exc.detail}
    except httpx.HTTPError:
        return {"provider": provider, "models": [], "voices": [], "error": "공급자 서버에 연결할 수 없습니다."}
    return {"provider": provider, "models": models, "voices": voices, "error": ""}
