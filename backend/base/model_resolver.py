"""
model_resolver.py - 모델 기어 단일 진실원
IndieBiz OS Core

흩어져 있던 모델 선택(oneshot_ai_call / load_system_ai_config)을
한 곳으로 모은다. 텍스트 역할은 4축 → 현재 기어 → 티어 → 모델로 해소한다:

    resolve(role) →
      1. 오버라이드(에이전트/역할 핀) 있으면 → 그 티어/모델
      2. role → axis        (data/model_gear.json: role_axis)
      3. axis → tier        (현재 기어 presets: 절약/균형/최대)
      4. tier → 모델        (경량=lightweight / 중급=midtier / 고급=system_ai config)

config 파일을 매 호출 읽으므로(작은 JSON) 기어 변경이 즉시 반영된다(핫리로드).
provider 객체는 (provider,model,key) 키로 캐시 — 기어가 바뀌면 캐시 키가 달라져 자동 교체.

이미지 읽기·채점은 실행 모델 우선, 입력 능력 미확인/미지원 때 비전 슬롯으로 해소한다.
그 밖의 비전 소비처와 오디오·임베딩은 별도 설정을 사용한다.
설계: docs/MODEL_GEAR_DESIGN.md
"""
import json
import hashlib
import logging
import os
import re
import unicodedata
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Optional, Dict, Any, Tuple

from runtime_utils import get_base_path


def _nfc(s):
    """핀 키 정규화 — 한글 프로젝트명이 출처마다 NFD(파일시스템 d.name)/NFC(projects.json·URL)로
    갈려 키가 안 맞는 이음매를 없앤다. 모든 override 키 비교/저장을 NFC로 통일."""
    return unicodedata.normalize("NFC", s) if isinstance(s, str) else s

logger = logging.getLogger(__name__)

# claude_code(Claude 구독 OAuth)·codex(ChatGPT 구독 로그인)·ollama(로컬)는
# 자체 인증 경로를 갖고 있어 api_key 가 불요다.
_NO_KEY_PROVIDERS = {
    "claude_code", "claude-code", "claudecode",
    "codex", "codex_cli", "codex-cli",
    "ollama", "local",
}


def provider_needs_api_key(provider) -> bool:
    """이 프로바이더가 api_key 를 필요로 하는가.

    ★"키가 있나"로 "쓸 수 있나"를 판정하는 자리는 **전부 이 함수를 지날 것**.
    claude_code(중앙 OAuth)·ollama(로컬)는 키가 원래 없고, 그 자리에서 키를 요구하면
    멀쩡한 경로가 "API 키가 설정되지 않았습니다"라며 죽는다 — 2026-08-17 실사고:
    시스템 AI 채팅 3 진입점이 provider 를 안 보고 apiKey 만 봐서, 기어가 claude_code 인데도
    인사 한 마디에 2ms 만에 거절했다(엉뚱한 비-Anthropic 키가 그 칸에 들어 있던 동안만
    우연히 가려져 있었다).
    """
    return str(provider or "").strip().lower() not in _NO_KEY_PROVIDERS

# 파일 부재/손상 시 폴백 (data/model_gear.json 과 동일 구조).
_DEFAULT_GEAR = {
    "current_gear": "균형",
    "tiers": {
        "경량": "lightweight_ai_config.json",
        "중급": "midtier_ai_config.json",
        "고급": "system_ai_config.json",
    },
    "presets": {
        "절약": {"분류": "경량", "평가": "경량", "실행": "경량", "의식": "경량"},
        "균형": {"분류": "경량", "평가": "경량", "실행": "중급", "의식": "중급"},
        "최대": {"분류": "경량", "평가": "경량", "실행": "고급", "의식": "고급"},
    },
    "role_axis": {
        "classify": "분류", "background": "분류", "evaluate": "평가",
        "consciousness": "의식", "execution": "실행", "system_ai": "실행",
        "translate": "실행", "content_text": "실행",
        "android": "실행", "auto_response": "실행",
        # 가이드 의미 순찰(주 6건)은 '전제가 뒤집혔는가' 판단이라 경량으로는 못 한다 —
        # 실측: 최소 형태 질문에도 경량 모델이 []를 뱉었다(2026-08-17). 빈도가 낮아 실행 축이 감당된다.
        "guide_audit": "실행",
    },
    "overrides": {},
    "consciousness_enabled": True,
    # 차선별 추론 예산 — 모델·티어가 아니라 무의식 관문의 판정에 걸린 규칙(2026-09-02).
    # 2026-09-06 개정(사용자 판정 "켜는 게 기본"): 전 차선 default. EXECUTE off 는 경량 반사급 턴 실측을
    # 차선 전체로 일반화한 것이라 장기 판단 작업(보고서)의 추론까지 잘랐다 — 정본 model_gear.json _doc.
    "lane_reasoning": {"EXECUTE": "default", "THINK": "default", "REPAIR": "default"},
}

# 미등록 역할/축의 보수적 기본값.
_DEFAULT_AXIS = "실행"      # role_axis 에 없는 역할 → 실행 축
_DEFAULT_TIER = "고급"      # preset 에 축이 없을 때 → 고급(품질 우선 보수)


def _data_path():
    return Path(os.environ.get("INDIEBIZ_MODEL_CONFIG_ROOT") or get_base_path()) / "data"


# AI 티어 설정 파일 경로 정본 — api_config 에서 이동 (2026-08-05 감사 ⑦).
# 인지층(consciousness_agent)이 라우터를 import 하지 않도록 여기(기저층)가 정본.
SYSTEM_AI_CONFIG_PATH = _data_path() / "system_ai_config.json"
LIGHTWEIGHT_AI_CONFIG_PATH = _data_path() / "lightweight_ai_config.json"
MIDTIER_AI_CONFIG_PATH = _data_path() / "midtier_ai_config.json"
# 하위호환: 기존 unconscious_ai_config.json 경로
UNCONSCIOUS_AI_CONFIG_PATH = _data_path() / "unconscious_ai_config.json"


# ── 모델 프로바이더 자격증명 = `.env` 단일 보관소 (2026-08-17) ──────────────
# ★원칙: **API 키는 `.env` 말고 어디에도 있으면 안 된다.** 이 시스템의 도구·데이터 키
# (KAKAO/NAVER/DART/GEMINI…)는 이미 전부 `.env` 한 곳에 사는데, *모델* 키만 티어 설정
# json 에 따로 살아 보관소가 둘로 갈려 있었다. 그 결과 ①같은 키가 여러 파일에 복사되고
# ②티어의 provider 를 바꿔도 옛 프로바이더의 키가 남아 엉뚱한 벤더로 실려 가고
# ③키가 늘어난 파일 수만큼 유출면이 넓어졌다(실측: claude_code 티어가 Gemini 키를 나름).
# `.env` 는 gitignore 되어 있고 부팅 시 load_dotenv 로 올라온다.
# ★정본은 data/ai_provider_catalog.yaml(세계의 명사=데이터, 2026-09-02). 아래 표는 카탈로그가
# 없거나 깨졌을 때의 바닥일 뿐이다 — 새 벤더는 여기가 아니라 카탈로그에 적는다.
_PROVIDER_ENV_FALLBACK = {
    "google": "GEMINI_API_KEY", "gemini": "GEMINI_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
}


def _provider_env_map() -> dict:
    try:
        from ai_candidates import catalog_env_map
        m = catalog_env_map()
        if m:
            return m
    except Exception as e:   # 카탈로그 부재/손상 — 바닥으로, 단 조용히는 아니다
        logger.warning(f"[model_resolver] ai_provider_catalog 사용 불가, 내장 표로 폴백: {e}")
    return _PROVIDER_ENV_FALLBACK


def provider_env_vars() -> set:
    """모델 공급자 키가 사는 `.env` 변수 이름 전부. 카탈로그가 정본이라 새 공급자가 생기면 따라 늘어난다."""
    return {name for name in _provider_env_map().values() if name}


def without_provider_keys(env) -> dict:
    """env 의 사본에서 모델 공급자의 과금 키를 뺀 것 — 실행자가 띄우는 명령에 건네는 환경에 쓴다.

    그 키는 몸이 모델을 부를 때 쓰는 것이다. 실행자의 명령이 그것으로 모델을 직접 부르면 주인 계정에 따로
    과금된다(에피소드 6192: 환경에서 키를 찾아 164회). 모델이 할 일은 몸의 통로(원샷 질문·다른 에이전트
    위임)로 간다 — 사용자 판정 2026-11-17, data/decisions.yaml `model-work-through-body`.
    쓰는 곳은 둘이고 같은 이름 목록을 쓴다: 몸의 셸(process_sessions.start)과 CLI 실행자의 기동 환경
    (cli_provider._build_env — 그 CLI 의 자기 셸이 받는 환경). 주인이 CLI 에 과금 키를 명시로 준 경우는
    그 공급자가 제 키 하나를 다시 넣는다. 나머지 변수는 걸러 내지 않는다.
    """
    names = provider_env_vars()
    return {k: v for k, v in env.items() if k not in names}


def env_var_for_provider(provider: str) -> str:
    """프로바이더 → `.env` 변수 이름. 키가 필요 없는 프로바이더는 빈 문자열."""
    p = (provider or "").strip().lower()
    if p in _NO_KEY_PROVIDERS:
        return ""
    return _provider_env_map().get(p, "")


def env_key_for_provider(provider: str) -> str:
    """프로바이더의 키를 `.env`(환경)에서 읽는다. 없으면 빈 문자열."""
    name = env_var_for_provider(provider)
    return (os.environ.get(name, "") or "").strip() if name else ""


def _env_file() -> Path:
    return get_base_path() / ".env"


def set_env_key(provider: str, api_key: str) -> bool:
    """프로바이더 키를 `.env` 에 upsert (설정 UI 저장 경로용).

    키가 티어 json 이 아니라 여기로 가야 보관소가 하나로 유지된다. 기존 줄은 값만
    교체하고(주석·순서 보존), 없으면 끝에 덧붙인다. 현재 프로세스 환경에도 즉시 반영."""
    name = env_var_for_provider(provider)
    if not name:
        return False
    key = (api_key or "").strip()
    if not key:
        return False
    p = _env_file()
    try:
        lines = p.read_text(encoding="utf-8").splitlines(keepends=True) if p.exists() else []
        hit = False
        for i, ln in enumerate(lines):
            if re.match(rf"^\s*{re.escape(name)}\s*=", ln):
                lines[i] = f"{name}={key}\n"
                hit = True
                break
        if not hit:
            if lines and not lines[-1].endswith("\n"):
                lines.append("\n")
            lines.append(f"{name}={key}\n")
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text("".join(lines), encoding="utf-8")
        os.replace(tmp, p)
        os.environ[name] = key          # 재부팅 없이 즉시 유효
        logger.info(f"[model_resolver] {name} 을(를) .env 에 저장했습니다.")
        return True
    except Exception as e:
        logger.warning(f"[model_resolver] .env 저장 실패 ({name}): {e}")
        return False


def _gear_path():
    return _data_path() / "model_gear.json"


def _load_gear() -> dict:
    """model_gear.json 로드 (매 호출 — 핫리로드). 부재/손상 시 기본값."""
    import member_model_settings as member_models
    if member_models.selected():
        return member_models.load()["gear"]
    p = _gear_path()
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning(f"[model_resolver] gear 로드 실패, 기본값 사용: {e}")
    return _DEFAULT_GEAR


def _tier_file_map(gear: dict) -> dict:
    return gear.get("tiers", _DEFAULT_GEAR["tiers"])


def default_model_config(tier: str) -> dict:
    provider, model = {
        "경량": ("google", "gemini-2.5-flash-lite"),
        "중급": ("google", "gemini-2.5-flash"),
        "고급": ("anthropic", "claude-sonnet-4-20250514"),
    }[tier]
    return {"enabled": True, "provider": provider, "model": model, "apiKey": ""}


def read_model_config(path, defaults=None, *, fallback_path=None, strict=False) -> dict:
    """설정 원문 조회. 부재 때만 옛 파일을 읽으며, 조회는 이전/쓰기 부작용이 없다.

    실행 해소는 손상 시 기본값, 설정 편집 API는 strict로 오류를 알려 원문 덮어쓰기를 막는다.
    """
    path = Path(path)
    if not path.exists() and fallback_path is not None:
        path = Path(fallback_path)
    if path.exists():
        try:
            config = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(config, dict):
                raise ValueError("모델 설정은 객체여야 합니다")
            return config
        except (OSError, ValueError) as exc:
            if strict:
                raise
            logger.warning("[model_resolver] 설정 로드 실패 (%s): %s", path.name, type(exc).__name__)
    return dict(defaults or {})


def describe_model_config(config: dict, *, default_provider="anthropic", default_model="", source="") -> dict:
    """원문 → 실행 모델. 키 우선순위와 키 불요 제공자 판정을 모든 진입점이 공유한다."""
    provider = str(config.get("provider") or default_provider).strip()
    key = ""
    if provider_needs_api_key(provider):
        key = env_key_for_provider(provider)
        if not key:
            key = str(config.get("apiKey") or config.get("api_key") or "").strip()
            if key:
                logger.warning("[model_resolver] %s 레거시 키 사용 — %s로 이전 필요",
                               source or "설정", env_var_for_provider(provider) or "ENV")
    result = {"provider": provider, "model": str(config.get("model") or default_model).strip(), "api_key": key}
    if isinstance(config.get("input_modalities"), list):
        result["input_modalities"] = config["input_modalities"]
    return result


def stash_model_key(config: dict) -> str:
    """명시한 키만 .env에 저장한다. 실패하면 설정 파일에서 키를 지우기 전에 중단한다."""
    provider = config.get("provider") or ""
    key = str(config.get("apiKey") or config.get("api_key") or "").strip()
    if key and provider_needs_api_key(provider) and not set_env_key(provider, key):
        raise OSError(f"{provider} 자격증명을 저장하지 못했습니다")
    return ""


def merge_model_config(config: dict, existing: dict, defaults: dict, *, with_role=False) -> dict:
    """티어 편집/옛 설정의 명시적 이전. 제공자별 모델 기억은 유지하고 키는 환경에만 쓴다."""
    provider = config.get("provider") or defaults["provider"]
    model = config.get("model") or defaults["model"]
    models = dict(existing.get("providerModels") or {})
    old_provider, old_model = existing.get("provider"), existing.get("model")
    if old_provider and old_model:
        models.setdefault(old_provider, old_model)
    models.update(config.get("providerModels") or {})
    if model:
        models[provider] = model
    for key_provider, key in (config.get("providerApiKeys") or {}).items():
        if key_provider != provider and str(key or "").strip():
            stash_model_key({"provider": key_provider, "apiKey": key})
    stash_model_key({**config, "provider": provider})
    # 비밀을 숨긴 UI의 빈 입력으로 저장해도 옛 키가 사라지지 않는다. 새/기존 환경 키가 우선.
    if old_provider and (existing.get("apiKey") or existing.get("api_key")) and not env_key_for_provider(old_provider):
        stash_model_key(existing)
    out = {"enabled": config.get("enabled", True), "provider": provider, "model": model,
           "apiKey": "", "providerModels": models}
    if with_role:
        out["role"] = config.get("role", existing.get("role", ""))
    return out


def write_model_config(path, config: dict) -> None:
    """키 이관 성공 뒤 설정을 원자적으로 교체한다. 읽기는 원본을 바꾸지 않는다."""
    import tempfile
    saved = dict(config)
    for provider, key in saved.pop("providerApiKeys", {}).items():
        stash_model_key({"provider": provider, "apiKey": key})
    saved["apiKey"] = stash_model_key(saved)
    saved.pop("api_key", None)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(saved, stream, ensure_ascii=False, indent=2)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    clear_provider_cache()


def resolve_compat_model(kind: str) -> dict | None:
    """옛 getter의 기본값/활성 조건을 보존하되 자격증명 해소는 정본 계약을 사용한다."""
    import member_model_settings as member_models
    if member_models.selected():
        tier = {"lightweight": "경량", "midtier": "중급", "system": "고급"}[kind]
        return _load_tier_config(tier, _load_gear())
    path, fallback, model = {
        "lightweight": (LIGHTWEIGHT_AI_CONFIG_PATH, UNCONSCIOUS_AI_CONFIG_PATH, "gemini-2.5-flash-lite"),
        "midtier": (MIDTIER_AI_CONFIG_PATH, None, "gemini-2.5-flash"),
        "system": (SYSTEM_AI_CONFIG_PATH, None, ""),
    }[kind]
    if not path.exists() and not (fallback and fallback.exists()):
        return None
    cfg = read_model_config(path, fallback_path=fallback, strict=True)
    if kind == "midtier" and not cfg.get("enabled", True):
        return None
    d = describe_model_config(cfg, default_provider="google", default_model=model, source=path.name)
    if not d["api_key"] and provider_needs_api_key(d["provider"]):
        if kind == "midtier":
            system = read_model_config(SYSTEM_AI_CONFIG_PATH, strict=True)
            if str(system.get("provider") or "").strip() == d["provider"]:
                d["api_key"] = describe_model_config(system, source=SYSTEM_AI_CONFIG_PATH.name)["api_key"]
        if not d["api_key"]:
            return None
    return d


def _load_tier_config(tier: str, gear: dict) -> dict:
    """티어(경량/중급/고급) → {provider, model, api_key, tier}.

    키는 `.env` 의 프로바이더별 변수에서 온다(티어 json 은 provider/model 만 나른다)."""
    import member_model_settings as member_models
    if member_models.selected():
        cfg = member_models.load()["models"][tier]
        return {**describe_model_config(cfg, source="member_models"), "tier": tier}
    fname, cfg = _read_tier_file(tier, gear)
    return {**describe_model_config(cfg, source=fname), "tier": tier}


def _read_tier_file(tier: str, gear: dict, *, strict=False) -> tuple[str, dict]:
    """중앙과 회원이 동일한 티어 파일 매핑과 경량 구버전 대체 경로를 사용한다."""
    tiers = _tier_file_map(gear)
    fname = tiers.get(tier) or tiers.get("고급", "system_ai_config.json")
    fallback = _data_path() / "unconscious_ai_config.json" if fname == "lightweight_ai_config.json" else None
    cfg = read_model_config(_data_path() / fname, default_model_config(tier) if strict else None,
                            fallback_path=fallback, strict=strict)
    return fname, cfg


def resolve(role: str, agent_id: Optional[str] = None) -> dict:
    """역할(+선택 agent_id) → 해소된 모델 디스크립터.

    Returns: {provider, model, api_key, tier, axis, source}
      - source: 어떻게 해소됐는지 추적 문자열 (디버깅/계기판 표시용)
    """
    gear = _load_gear()
    overrides = gear.get("overrides", {}) or {}
    # 키를 NFC로 통일 — 저장된 핀이 NFD(한글 프로젝트명)여도 NFC 조회 키와 매칭된다.
    overrides = {_nfc(k): v for k, v in overrides.items()}

    # 1. 오버라이드 — agent_id(구체 에이전트) 우선, 그다음 role(역할군)
    for key in (_nfc(agent_id), _nfc(role)):
        if key and key in overrides:
            ov = overrides[key]
            if isinstance(ov, str):  # 티어 이름으로 핀
                d = _load_tier_config(ov, gear)
                d.update(axis="(override)", source=f"override:{key}→{ov}")
                return d
            if isinstance(ov, dict):  # 직접 모델 핀
                return {
                    **({"input_modalities": ov["input_modalities"]}
                       if isinstance(ov.get("input_modalities"), list) else {}),
                    "provider": (ov.get("provider") or "anthropic").strip(),
                    "model": (ov.get("model") or "").strip(),
                    "api_key": (ov.get("apiKey") or ov.get("api_key") or "").strip(),
                    "tier": "(custom)", "axis": "(override)",
                    "source": f"override:{key}(custom)",
                }

    # 포식(forage) 에이전트는 기본 *경량* — 빈도 높은 가벼운 검색이라 최저 티어로 충분.
    # 계기판 설정의 overrides["forage"] 핀으로 변경(위 override 루프가 먼저 처리하므로 핀이 이긴다).
    if role == "forage":
        d = _load_tier_config("경량", gear)
        d.update(axis="(forage)", source="forage→경량(기본)")
        return d

    # 2. role → axis
    axis = gear.get("role_axis", {}).get(role)
    if axis is None:
        axis = _DEFAULT_AXIS
        logger.warning(f"[model_resolver] 미등록 role '{role}' → '{axis}' 축 기본")

    # 3. axis → tier (현재 기어)
    gear_name = gear.get("current_gear", "균형")
    preset = gear.get("presets", {}).get(gear_name, {})
    tier = preset.get(axis, _DEFAULT_TIER)

    # 4. tier → 모델
    d = _load_tier_config(tier, gear)
    d.update(axis=axis, source=f"gear:{gear_name}|{axis}→{tier}")
    return d


# ============ 기어 조회/변경 ============

# UI·검증용 상수 — 프리셋 편집기가 고를 수 있는 축/티어.
AXES = ["분류", "평가", "실행", "의식"]
TIERS = ["경량", "중급", "고급"]


REASONING_MODES = ("off", "default")


def reasoning_for_lane(lane: str) -> str:
    """차선(EXECUTE/THINK) → 추론 예산 모드("off"|"default"). 정본=model_gear.json lane_reasoning.

    모델·티어가 아니라 작업의 모양(무의식 관문의 판정)에 걸린 규칙이라 모델을 바꿔도 남는다.
    미설정·미지 값이면 "default"(프로바이더 기본) — 부재가 동작을 바꾸지 않는다."""
    try:
        table = (_load_gear().get("lane_reasoning") or {})
        mode = str(table.get(str(lane or "").upper(), "default")).strip().lower()
        return mode if mode in REASONING_MODES else "default"
    except Exception:
        return "default"


def get_gear() -> str:
    return _load_gear().get("current_gear", "균형")


def list_gears() -> list:
    return list(_load_gear().get("presets", {}).keys())


def api_key_for_provider(provider: str) -> str:
    """주어진 provider 와 같은 provider 를 쓰는 티어 config(경량/중급/고급)의 api_key 반환.

    에이전트 yaml 이 provider/model 만 핀하고 키를 생략했을 때 채운다 — 에이전트가 키를
    직접 들고 다니지 않아도 기어 티어에서 상속받게(개별 설정 불요). 없으면 빈 문자열."""
    if not provider or not provider_needs_api_key(provider):
        return ""
    key = env_key_for_provider(provider)
    if key:
        return key
    for fname in _tier_file_map(_load_gear()).values():
        config = read_model_config(_data_path() / fname)
        if str(config.get("provider") or "").strip().lower() == provider.strip().lower():  # vj-ok: 제공자 식별자
            key = describe_model_config(config, source=fname)["api_key"]
            if key:
                return key
    return ""


def get_presets() -> dict:
    return _load_gear().get("presets", {}) or {}


def get_overrides() -> dict:
    return _load_gear().get("overrides", {}) or {}


def _write_gear(gear: dict):
    """gear dict 를 파일에 쓰고 provider 캐시 무효화(핫리로드)."""
    import member_model_settings as member_models
    if member_models.selected():
        member_models.save_gear(gear)
        return
    _gear_path().write_text(json.dumps(gear, ensure_ascii=False, indent=2), encoding="utf-8")
    clear_provider_cache()
    # 쓰기 관문 원장 — 기어·핀 변경은 실행 모델을 바꾸는 사건(관측, 실패 무해)
    try:
        from write_ledger import log_write
        log_write(_gear_path(), event="write", gate="model_gear")
    except Exception:
        pass


def set_gear(name: str) -> bool:
    """현재 기어 변경 + provider 캐시 무효화(핫리로드). 알 수 없는 기어면 False."""
    gear = _load_gear()
    if name not in gear.get("presets", {}):
        return False
    gear["current_gear"] = name
    _write_gear(gear)
    return True


def consciousness_enabled() -> bool:
    """의식(THINK 경로) 토글 — model_gear.json 의 consciousness_enabled (기본 True, 핫리로드).

    False 면 인지 파이프라인이 무의식 분류(THINK 판정)를 건너뛰고 바로 EXECUTE 로 간다.
    기억과 회상은 토글과 무관하게 유지된다 — OFF 는 THINK 분류를 생략한다."""
    v = _load_gear().get("consciousness_enabled", True)
    return bool(v) if isinstance(v, bool) else True


def set_consciousness(enabled: bool) -> bool:
    """의식 토글 on/off 저장 + 캐시 무효화(핫리로드). 항상 True 반환."""
    gear = _load_gear()
    gear["consciousness_enabled"] = bool(enabled)
    _write_gear(gear)
    return True


def set_presets(presets: dict) -> bool:
    """기어 프리셋 정의 갱신(각 기어가 축→티어를 어떻게 매핑하는지). 캐시 무효화.

    presets 형식: {기어명: {축: 티어}}. 축은 AXES, 티어는 TIERS 만 허용(검증).
    빈/누락 축은 기존 값 보존하지 않고 그대로 덮어씀(호출측이 전체를 보냄)."""
    if not isinstance(presets, dict) or not presets:
        return False
    for gname, axismap in presets.items():
        if not isinstance(axismap, dict):
            return False
        for axis, tier in axismap.items():
            if axis not in AXES or tier not in TIERS:
                return False
    gear = _load_gear()
    gear["presets"] = presets
    # 현재 기어가 사라졌으면 첫 기어로 보정
    if gear.get("current_gear") not in presets:
        gear["current_gear"] = next(iter(presets))
    _write_gear(gear)
    return True


def set_overrides(overrides: dict) -> bool:
    """에이전트/역할 핀 갱신. {키(agent_id 또는 role): 티어명 또는 {provider,model,apiKey}}.
    티어명 핀은 TIERS 만 허용. 빈 dict 면 전부 해제."""
    if overrides is None:
        overrides = {}
    if not isinstance(overrides, dict):
        return False
    for key, val in overrides.items():
        if isinstance(val, str):
            if val not in TIERS:
                return False
        elif not isinstance(val, dict):
            return False
    # 키를 NFC로 저장 — 출처(파일시스템 NFD / json·URL NFC)와 무관하게 일관 매칭.
    overrides = {_nfc(k): v for k, v in overrides.items()}
    gear = _load_gear()
    gear["overrides"] = overrides
    _write_gear(gear)
    return True


# ============ provider 객체 캐시 (핫리로드 친화) ============
# 캐시 키 = 버킷|provider|model|key해시. 기어/설정이 바뀌면 키가 달라져 자동으로 새 객체.
# system_prompt/tools 는 호출 시점에 전달되는 계약이라(provider.process 인자) 캐시 안전.
#
# ★버킷 분리(oneshot vs session): 옛 구조의 두 싱글턴(lightweight=원샷 / midtier=세션)을 재현.
#   - oneshot: 분류·평가·증류 — system_prompt 임시 스왑, 세션 비활성. 같은 객체를 변이하지 않음.
#   - session(역할 전환 등): provider 자체를 변이(system_prompt/tools/agent_id 복사)해 ai._provider 로 스왑.
#   둘이 같은 모델로 해소돼도 *다른 객체*여야 서로의 system_prompt/tools 를 짓밟지 않는다.

_provider_cache: Dict[str, Any] = {}


def clear_provider_cache():
    _provider_cache.clear()


def _provider_from_desc(d: dict, system_prompt: str = "", tools=None,
                        oneshot: bool = False):
    """디스크립터({provider, model, api_key}) → 캐시된 provider 객체 (실패/모델 없음=None).

    get_provider_for 와 get_vision_provider 가 같은 구성·캐시를 쓴다 — 사본이면 드리프트."""
    if not d.get("model"):
        return None
    keyhash = hashlib.md5((d["api_key"] or "").encode()).hexdigest()[:8]
    bucket = "oneshot" if oneshot else "session"
    cache_key = f"{bucket}|{d['provider']}|{d['model']}|{keyhash}"
    from member_runtime import is_member
    member = is_member()
    # 회원 제공자는 주인 캐시를 빌리지도, 주인 캐시에 넣지도 않는다.
    prov = None if member else _provider_cache.get(cache_key)
    if prov is not None and not prov.is_ready:
        _provider_cache.pop(cache_key, None)
        prov = None
    if prov is None:
        try:
            from providers import create_initialized_provider
            prov = create_initialized_provider(
                d["provider"], api_key=d["api_key"], model=d["model"],
                system_prompt=system_prompt, tools=tools or [],
                isolated_session=oneshot, no_tools=oneshot, disable_thinking=oneshot)
            if not prov.is_ready:
                logger.warning("[model_resolver] 초기화되지 않은 provider: %s/%s", d["provider"], d["model"])
                return None
            if not member:
                _provider_cache[cache_key] = prov
        except Exception as e:
            logger.warning(f"[model_resolver] provider 생성 실패 ({d['provider']}/{d['model']}): {e}")
            return None
    return prov


def get_provider_for(role: str, agent_id: Optional[str] = None,
                     system_prompt: str = "", tools=None,
                     oneshot: bool = False) -> Tuple[Any, dict]:
    """역할에 맞는 provider 객체와 디스크립터 반환. 모델 없으면 (None, desc).

    oneshot=True: 원샷 버킷(세션 비활성). 역할 전환용 provider와 캐시 객체를 분리.
    """
    d = resolve(role, agent_id)
    prov = _provider_from_desc(d, system_prompt=system_prompt, tools=tools, oneshot=oneshot)
    if prov is not None:
        # 호출자의 역할·핀은 캐시된 provider에 공유 변이하지 않는다.
        import copy
        prov = copy.copy(prov)
        prov.distill_descriptor = freeze_descriptor(d, role=role, pin_key=agent_id)
        from member_runtime import current as member_turn
        state = member_turn()
        if state is not None:
            item = {'role': role, 'provider': d['provider'], 'model': d['model']}
            with state['lock']:
                if item not in state.setdefault('models', []):
                    state['models'].append(item)
    return prov, d


def freeze_descriptor(d, *, role="execution", pin_key=None):
    """재개에 필요한 공개 모델 선택만 보존한다. 비밀은 allowlist 밖이다."""
    from datetime import datetime, timezone
    fields = ("provider", "model", "tier", "source", "thinkingBudget", "reasoning_mode")
    return {**{k: d[k] for k in fields if k in d}, "role": role,
            "pin_key": _nfc(pin_key or ""),
            "selected_at": datetime.now(timezone.utc).isoformat()}


def provider_from_frozen(descriptor):
    """기어를 재해소하지 않고 동결 모델을 원샷으로 복원한다."""
    if not descriptor.get("provider") or not descriptor.get("model"):
        raise ValueError("증류 실행 모델 정보 없음")
    d = dict(descriptor)
    d["api_key"] = env_key_for_provider(d["provider"])
    if provider_needs_api_key(d["provider"]) and not d["api_key"]:
        raise RuntimeError("증류 모델 자격 증명 사용 불가")
    provider = _provider_from_desc(d, oneshot=True)
    if provider is None:
        raise RuntimeError("동결 증류 모델 사용 불가")
    import copy
    provider = copy.copy(provider)
    provider.MAX_AUTO_CONTINUES = 0
    budget = d.get("thinkingBudget", 0)
    provider.distill_max_output_tokens = max(4000, budget + 1024) if type(budget) is int else 4000
    provider.DEFAULT_MAX_TOKENS = provider.distill_max_output_tokens
    provider.distill_single_decision = True
    # 동결한 것은 모델 선택이다. 주 실행의 추론 설정이 원샷 계약을 덮으면
    # 출력 예산을 추론만으로 소진하고 큐 재시도마다 같은 빈 응답을 만든다.
    # 사본에만 적용해 실행 모델·캐시된 제공자의 설정은 보존한다.
    provider.disable_thinking = True
    provider.reasoning_mode = "off"
    provider.thinking_budget = 0
    return provider


def resolve_vision() -> dict:
    """별도 비전 슬롯의 설정만 해소한다. 조회는 프로바이더를 생성하지 않는다."""
    gear = _load_gear()
    fname = str(((gear.get("modality") or {}).get("image")) or "").strip()
    if not fname:
        return {"provider": "", "model": "", "api_key": "",
                "tier": "(modality)", "axis": "(vision)", "source": "modality.image 미설정"}
    cfg = read_model_config(_data_path() / fname)
    return {**describe_model_config(cfg, default_provider="", source=fname),
            "tier": "(modality)", "axis": "(vision)", "source": f"modality.image→{fname}"}


def get_vision_provider(oneshot: bool = True) -> Tuple[Any, dict]:
    """별도 비전 프로바이더. 이미지 추출·최종 시각 검수 등이 사용한다."""
    d = resolve_vision()
    return _provider_from_desc(d, oneshot=oneshot), d


def get_image_evaluation_provider(agent_id=None):
    """평가 축의 이미지 지원 모델을 유지하고, 준비된 비전 슬롯으로만 대체한다."""
    primary = resolve("evaluate", agent_id)
    for descriptor in (primary, resolve_vision()):
        if image_input_support(descriptor) is not True:
            continue
        provider = _provider_from_desc(descriptor, oneshot=True)
        if provider is not None:
            return provider, descriptor
    return None, {"source": "이미지 평가 모델을 사용할 수 없음"}


def image_input_support(descriptor: dict) -> Optional[bool]:
    """이미지 입력 능력: 명시 설정 → 관측 데이터. 미확인은 None(지원으로 추측하지 않음).

    모델 이름은 세계의 명사이므로 코드 분기가 아니라 데이터가 소유한다.
    HTTP 등 이미지 전달이 없는 어댑터는 모델 설정으로 우회할 수 없다.
    """
    import yaml
    try:
        catalog = yaml.safe_load((_data_path() / "model_input_capabilities.yaml").read_text()) or {}
    except (OSError, ValueError, yaml.YAMLError):
        catalog = {}
    if not isinstance(catalog, dict):
        catalog = {}
    provider = str(descriptor.get("provider") or "").lower()
    if provider in catalog.get("image_transport_disabled", []):
        return False
    modalities = descriptor.get("input_modalities")
    if isinstance(modalities, list):
        return "image" in modalities
    if provider == "local":     # 로컬 모델의 입력 종류는 그 등록부가 선언한다.
        import local_models
        try:
            declared = local_models.find(descriptor.get("model")).get("input_modalities")
        except local_models.LocalModelError:
            return None
        return "image" in declared if isinstance(declared, list) else None
    model = str(descriptor.get("model") or "").lower()
    if provider in {"codex", "codex_cli", "codex-cli"}:
        # Codex 구독 모델의 입력 종류는 Codex 카탈로그가 공시한다 — 계열 별칭이 새 판으로
        # 넘어가도 아래 관측표를 손으로 늘릴 필요가 없다. 카탈로그에 없는 모델만 관측표로 간다.
        from providers.codex import parse_model_selector, model_input_modalities
        published = model_input_modalities(model)
        if published is not None:
            return "image" in published
        model, _ = parse_model_selector(model)
        model = model.lower()
    for entry in catalog.get("rules", []):
        if not isinstance(entry, dict):
            continue
        if provider in entry.get("providers", []) and any(
                fnmatchcase(model, pattern) for pattern in entry.get("models", [])):
            return entry.get("image") if isinstance(entry.get("image"), bool) else None
    return None


def resolve_image_execution(agent_id: Optional[str] = None, execution: Optional[dict] = None) -> dict:
    """이미지 읽기·채점 = 실행 역할. 해당 모델이 볼 수 없으면 비전 슬롯으로 보완.

    실행 중에는 호출자가 실제 실행 설정을 전달해 핀·수리 승격·턴 도중 기어 변경도 보존한다.
    이미지 입력을 거부/누락하는 모델에 유료 시험 호출을 보내지 않는다.
    """
    d = dict(execution) if execution is not None else resolve("execution", agent_id)
    if "source" not in d and d.get("_gear_source"):
        d["source"] = d["_gear_source"]
    support = image_input_support(d)
    if support is True and d.get("model"):
        return {**d, "image_route": "execution", "image_reason": "이미지 입력 지원 — 실행 모델 사용"}
    reason = "실행 모델의 이미지 입력 미지원" if support is False else "실행 모델의 이미지 입력 지원 미확인"
    fallback = resolve_vision()
    if fallback.get("model") and image_input_support(fallback) is not False:
        return {**fallback, "image_route": "fallback", "image_reason": reason + " — 별도 비전 모델 사용"}
    return {"provider": "", "model": "", "api_key": "", "image_route": "unavailable",
            "source": fallback.get("source", ""), "image_reason": reason + " — 사용 가능한 비전 대체 모델 없음"}


def get_image_execution_provider(agent_id: Optional[str] = None,
                                 execution: Optional[dict] = None) -> Tuple[Any, dict]:
    d = resolve_image_execution(agent_id, execution)
    return _provider_from_desc(d, oneshot=True), d


def resolve_agent_ai(base_ai: Optional[dict], project_id: str, agent_id: str) -> dict:
    """에이전트 실행 ai_config = **모델 기어가 단독 결정**한다 (공용 단일 출처).

    ★per-agent 모델 설정(agents.yaml `ai.provider/model/api_key/apiKey`)은 폐지됐다 —
    런처의 모델 티어(경량/중급/고급)가 유일한 모델 설정이다. 그런데 그 폐지가 러너
    한 곳에만 적용돼, 에이전트를 *자기 자리에서 직접 세우는* 경로들(동기 위임·스위치·
    멀티채팅)은 계속 옛 yaml 을 읽고 있었다 — 같은 에이전트가 부르는 길에 따라 다른
    모델로 도는 드리프트. 이 함수가 그 해소를 한 곳으로 모은다.

    ★`api_key` 유무로 게이트하지 말 것 — 현재 기어의 고급 티어(claude_code)처럼 키가
    **원래 없는** 프로바이더가 있다(_NO_KEY_PROVIDERS). 키 없음은 오류가 아니다.

    base_ai 의 비-모델 필드(thinkingBudget 등)는 보존한다.
    Returns: ai_config(dict). 해소 실패 시 model 키가 없는 dict → 호출자가 정직하게 거절.
    """
    out = dict(base_ai or {})
    for k in ("provider", "model", "api_key", "apiKey", "input_modalities"):
        out.pop(k, None)                     # 레거시 제거 — 기어가 전적으로 채운다
    pin = f"{project_id}:{agent_id}" if (project_id and agent_id) else (agent_id or "")
    try:
        d = resolve("execution", agent_id=pin)
    except Exception as e:
        logger.warning(f"[model_resolver] 에이전트 실행 축 해소 실패 ({pin}): {e}")
        return out
    if d.get("model"):
        out["provider"] = d.get("provider") or "anthropic"
        out["model"] = d["model"]
        out["api_key"] = d.get("api_key", "")
        out["_gear_source"] = d.get("source", "")
        out["_execution_descriptor"] = freeze_descriptor(d, role="execution", pin_key=pin)
        if "input_modalities" in d:
            out["input_modalities"] = d["input_modalities"]
    return out
