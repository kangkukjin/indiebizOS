"""
codex.py - Codex CLI 프로바이더
IndieBiz OS Core

OpenAI Codex CLI 를 indiebizOS 의 provider 로 노출. `claude_code` 와 같은 자리
(아웃오브프로세스 CLI)이므로 몸통은 `cli_provider.CliSubprocessProvider` 를 공유하고,
여기에는 Codex 에만 있는 것만 둔다: 바이너리 탐지, ChatGPT 구독 인증, `codex exec --json`
이벤트 어휘(thread/turn/item), `-c` 인라인 설정 오버라이드, 도구 정책.

특성:
- 한계비용 0 (ChatGPT 구독 사용 시) — `~/.codex/auth.json` 의 로그인을 그대로 쓴다
- 인증: 구독 로그인이 기본. `OPENAI_API_KEY` 형식 키를 명시로 준 경우에만 API 과금 경로.
- 도구 브리지: MCP (stdio/HTTP 둘 다 지원) — `mcp_server.py` 를 claude_code 와 공유

★claude_code 와 다른 점 (설계 판단, 실측 근거 있음):
1. **IndieBiz 시스템 프롬프트는 stdin으로 전달한다.** 긴 지침은 fresh 턴의 프롬프트
   머리에 실어 보내고, resume 턴에는 스레드에 남은 지침을 쓴다. 시스템 프롬프트가 바뀌면 세션 키가 바뀌어(_get_session_key 의 해시
   접미) 자동으로 fresh 로 끊긴다. 안 그러면 옛 지침을 문 스레드가 영영 이어진다.
2. **로컬 셸·파일 도구와 IBL을 함께 쓴다.** IBL의 조합이 왕복을 줄이는 곳에서 사용하며,
   단독 셸 명령을 어휘 중복 때문에 막지 않는다. 웹 자료는 기존 검색·원문 획득 통로를 사용한다.

config 예시 (data/system_ai_config.json 등):
  {
    "provider": "codex",
    "model": "sol:high",         // `계열 별칭` 또는 `슬러그`, 뒤에 선택적 `:추론강도` — _model_and_effort 참조
    "apiKey": ""                 // 비우면 ChatGPT 구독 로그인(~/.codex/auth.json) 사용
  }

계열 별칭(`sol`·`astra` 처럼 버전 없는 이름)은 호출할 때마다 카탈로그에서 그 계열의 가장 앞선
모델로 풀린다(list_model_families) — 새 판이 나와도 설정을 고칠 필요가 없다. 특정 판에 묶어
두려면 슬러그(`gpt-5.6-sol`)를 그대로 적는다.

모델 슬러그와 지원 추론강도의 **정본은 우리가 아니라 Codex** 다 —
`~/.codex/models_cache.json`(원격에서 갱신되는 캐시)에 산다. 여기에 목록을 베껴 두면
모델이 은퇴하거나 새로 나올 때 낡는다([[vision-gear-neutralization]] 과 같은 부류).
지금 무엇을 쓸 수 있는지는 그 파일을 읽어 볼 것.
"""

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .shell_door import BODY_SHELL_USAGE, BodyShell
from .cli_provider import CliSessionStore, CliSubprocessProvider, _data_dir

__all__ = [
    "CodexProvider",
    "find_codex_binary",
    "clear_session_for_agent",
]


def _codex_home() -> Path:
    """Codex 의 상태 뿌리 (~/.codex 또는 CODEX_HOME)."""
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))


# 마지막으로 온전히 읽힌 카탈로그 (경로별). 캐시 파일은 Codex 프로세스가 통째로 다시 쓰므로
# 그 순간에 읽으면 깨진 JSON 이 온다 — 그때 계열 별칭이 "없는 모델"로 흘러 턴이 죽지 않게 한다.
_LAST_GOOD_CATALOG: Dict[str, list] = {}


def _catalog_entries() -> list[dict]:
    """Codex 캐시의 모델 항목 원본(숨김 포함). 한 번도 못 읽었으면 빈 목록."""
    path = _codex_home() / "models_cache.json"
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _LAST_GOOD_CATALOG.get(str(path), [])
    entries = cache.get("models", []) if isinstance(cache, dict) else []
    entries = [entry for entry in entries if isinstance(entry, dict)
               and isinstance(entry.get("slug"), str) and entry["slug"]] if isinstance(entries, list) else []
    _LAST_GOOD_CATALOG[str(path)] = entries
    return entries


def list_available_models() -> list[dict]:
    """Codex 캐시의 공개 모델·지원 강도만 설정 화면에 제공한다. 순서 = Codex 가 세운 순서(priority)."""
    ranked = []
    for index, entry in enumerate(_catalog_entries()):
        if entry.get("visibility") != "list":
            continue
        levels = entry.get("supported_reasoning_levels") or []
        efforts = [level["effort"] for level in levels if isinstance(level, dict)
                   and level.get("effort") in CodexProvider.REASONING_EFFORTS] if isinstance(levels, list) else []
        priority = entry.get("priority")
        known = isinstance(priority, (int, float)) and not isinstance(priority, bool)
        ranked.append(((0, priority, index) if known else (1, 0, index), {
            "slug": entry["slug"],
            "display_name": entry.get("display_name") or entry["slug"],
            "reasoning_efforts": efforts,
        }))
    return [model for _, model in sorted(ranked, key=lambda pair: pair[0])]


def list_model_families() -> list[dict]:
    """계열 별칭 → 지금 그 계열에서 Codex 가 가장 앞에 세운 공개 모델.

    claude_code 의 `opus` 와 같은 자리다 — 설정에 `astra` 라고 적어 두면 새 판이 나왔을 때
    손대지 않아도 따라간다. Codex CLI 자체에는 별칭이 없어(`-m` 은 정확한 슬러그만 받는다)
    여기서 푼다. 계열 이름 목록을 코드에 두지 않는다: 슬러그의 마지막 토막이 글자뿐이면
    그것이 계열이고(`gpt-6.2-astra` → `astra`), 무엇이 최신인지는 버전 숫자를 우리가 해석하지
    않고 Codex 의 `priority`(공급자가 세운 순서)를 따른다.
    """
    families: Dict[str, dict] = {}
    for model in list_available_models():
        _, hyphen, tail = model["slug"].rpartition("-")
        alias = tail.casefold()
        if hyphen and alias.isalpha() and alias not in families:
            families[alias] = {"alias": alias, **model}
    return list(families.values())


def canonical_model_slug(value: str) -> str:
    """표시명·대소문자 변형·계열 별칭을 Codex 카탈로그의 실제 ID로 해소한다."""
    value = value.strip()
    for model in list_available_models():
        if value.casefold() in (model["slug"].casefold(), model["display_name"].casefold()):  # vj-ok: Codex 모델 식별자·표시명 해소
            return model["slug"]
    for family in list_model_families():
        if value.casefold() == family["alias"]:  # vj-ok: Codex 계열 별칭 해소
            return family["slug"]
    return value  # 사용자 지정 ID는 카탈로그에 없다는 이유로 바꾸지 않는다.


def model_input_modalities(selector: str) -> Optional[list]:
    """선택자가 가리키는 모델의 입력 종류(Codex 카탈로그 공시). 목록에 없는 모델은 None."""
    slug, _ = parse_model_selector(selector)
    for entry in _catalog_entries():
        if entry["slug"].casefold() == slug.casefold():  # vj-ok: Codex 모델 식별자 대조
            modalities = entry.get("input_modalities")
            return list(modalities) if isinstance(modalities, list) else None
    return None


def parse_model_selector(value: str) -> tuple:
    """실행과 능력 조회가 같은 Codex 모델·추론강도 선택자를 해석한다."""
    raw = (value or "").strip()
    if ":" not in raw:
        return canonical_model_slug(raw), None
    slug, _, effort = raw.rpartition(":")
    effort = effort.strip().lower()
    if effort not in CodexProvider.REASONING_EFFORTS:
        return raw, None
    return canonical_model_slug(slug.strip()), effort


# 롤아웃 꼬리를 몇 바이트나 읽을지 — 마지막 token_count 는 파일 끝에서 1KB 안쪽에 있다
# (실측 2026-08-31: 77MB 파일에서 EOF−787B). 256KB 면 여유가 크다.
_ROLLOUT_TAIL_BYTES = 256 * 1024


def read_thread_usage(thread_id: str, *, home: Optional[Path] = None) -> Optional[Dict[str, int]]:
    """스레드의 **현재 컨텍스트**와 스레드 누적 입력을 Codex 자신의 롤아웃에서 읽는다.

    왜 필요한가(실측 2026-08-31): `turn.completed` 의 `usage` 는 그 턴의 컨텍스트가 아니라
    스레드가 살아온 **모든 라운드의 입력 합계**(`total_token_usage`)다. 도구를 24번 쓴 턴은
    in=3,195,716 으로 보고되지만 실제 마지막 라운드 컨텍스트는 144,266 이었다. 이 합계를
    세션 크기로 오인하면 멀쩡한 세션이 매번 끊긴다(ep2442~2485 에서 19턴 중 7턴 오리셋).
    진짜 값은 롤아웃의 `token_count` 이벤트에 `last_token_usage` 로 들어 있다.

    Returns: {"context": 마지막 라운드 입력, "total": CLI 누적 입력,
              "total_cached": CLI 누적 캐시 적중 입력, "total_output": CLI 누적 출력,
              "window": 모델 컨텍스트 창} — 못 읽으면 None (추정하지 않는다).
    누적 셋은 구버전 CLI에서 턴 비용의 **기준선**이다(2026-09-06 실측: 롤아웃 대조에서 입력·캐시·출력이
    모두 턴을 넘어 단조 증가 — 출력 14→212→305). 입력만 빼고 출력·캐시를 누적 그대로 적으면
    작은 resume 턴이 in=0 out=235 처럼 지난 턴 출력을 제 몫으로 신고한다.
    2026-09-12 실측 CLI는 턴 누계를 보고한다. 새 형식은 CodexResponseLedger의
    명시적인 turn_token_usage를 사용하며 이 함수의 값은 컨텍스트 측정에만 쓴다.
    """
    if not thread_id:
        return None
    try:
        hits = sorted(
            (home if home is not None else _codex_home()).glob(f"sessions/**/rollout-*-{thread_id}.jsonl"),
            key=lambda q: q.stat().st_mtime, reverse=True)
        if not hits:
            return None
        path = hits[0]
        size = path.stat().st_size
        with open(path, "rb") as fh:
            if size > _ROLLOUT_TAIL_BYTES:
                fh.seek(size - _ROLLOUT_TAIL_BYTES)
                fh.readline()          # 잘린 첫 줄 버리기
            tail = fh.read()
        info = None
        for line in reversed(tail.splitlines()):
            if b'"token_count"' not in line:
                continue
            try:
                payload = json.loads(line.decode("utf-8", "replace")).get("payload") or {}
            except (ValueError, AttributeError):
                continue
            cand = payload.get("info") or {}
            if cand.get("last_token_usage"):
                info = cand
                break
        if not info:
            return None
        total = info.get("total_token_usage") or {}
        return {
            "context": int((info["last_token_usage"] or {}).get("input_tokens") or 0),
            "total": int(total.get("input_tokens") or 0),
            "total_cached": int(total.get("cached_input_tokens") or 0),
            "total_output": int(total.get("output_tokens") or 0),
            "window": int(info.get("model_context_window") or 0),
        }
    except OSError:
        return None


def find_codex_binary() -> Optional[str]:
    """codex CLI 위치 탐지 (크로스플랫폼).

    PATH → 아래 후보 순. 후보는 **OS 분기 없이 전부 나열**한다 — 공용 이음매
    `common.platform_utils.find_binary` 가 `shutil.which`(윈도우 .exe 자동) 뒤에
    후보를 `isfile` 로 걸러 주므로, 남의 OS 경로는 그냥 안 맞을 뿐이다.
    (날 `os.name` 분기를 두면 OS-가드가 이 파일을 이음매로 선언하라고 요구한다 —
    실제로는 이음매가 필요 없는 자리라 분기를 없애는 쪽이 맞다.)

    ★데스크톱 앱 번들 폴백이 필요한 이유(실측 2026-08-30): 맥에서 `codex` 는 PATH 에 없고
    ChatGPT.app 안에만 있다 — claude 의 데스크톱 번들 폴백과 같은 부류의 함정이다.
    이 폴백이 없으면 init_client 가 False → 사용자에겐 '인증 없음'으로 보인다.
    ★윈도우 경로는 미검증이다(맥에서만 실측). 윈도우에서 못 찾으면 PATH 설치를 안내할 것.
    """
    from common.platform_utils import find_binary

    # 데스크톱 업데이트로 CLI가 별도 앱 번들 안으로 이동했다(2026-09-27 실측).
    # GUI에서 시작하면 셸 PATH가 없으므로 새 배치와 기존 배치를 함께 탐색한다.
    candidates: List[str] = [
        str(root / "ChatGPT.app" / "Contents" / "Resources" / relative)
        for root in (Path("/Applications"), Path.home() / "Applications")
        for relative in ("codex-cli/CodexCLI.app/Contents/MacOS/codex", "codex")
    ]
    # Windows — 환경변수가 없는 OS 에서는 후보가 안 생긴다(분기 없이 자연 소거)
    for var in ("LOCALAPPDATA", "PROGRAMFILES", "APPDATA"):
        base = os.environ.get(var)
        if base:
            candidates.append(str(Path(base) / "Programs" / "ChatGPT" / "resources" / "codex.exe"))
            candidates.append(str(Path(base) / "ChatGPT" / "resources" / "codex.exe"))

    return find_binary("codex", extra_paths=candidates)


def _stdio_bridge_command() -> Optional[List[str]]:
    """stdio MCP 브리지의 [command, *args].

    ★파일 이름이 `claude_code_mcp.json` 인 것은 역사일 뿐이다 — 내용(= mcp_server.py 를
    어떻게 띄우는가)은 프로바이더 무관이라 CLI 프로바이더들이 **한 파일을 공유**한다.
    두 벌로 갈라 두면 경로가 바뀔 때 한쪽만 고쳐져 조용히 죽는다.
    """
    from .cli_provider import ensure_mcp_bridge_config
    path = ensure_mcp_bridge_config()
    if not path or not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        srv = ((cfg.get("mcpServers") or {}).get("indiebizos") or {})
        cmd = srv.get("command")
        if not cmd:
            return None
        return [str(cmd)] + [str(a) for a in (srv.get("args") or [])]
    except (json.JSONDecodeError, OSError, AttributeError):
        return None


def _toml_str(s: str) -> str:
    """TOML 기본 문자열 리터럴 (역슬래시·따옴표 이스케이프)."""
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _toml_inline_table(d: Dict[str, str]) -> str:
    """TOML 인라인 테이블 — `-c key={ "a" = "b" }` 로 넘기기 위함."""
    inner = ", ".join(f"{_toml_str(k)} = {_toml_str(v)}" for k, v in d.items())
    return "{ " + inner + " }"


_STORE = CliSessionStore("codex", "CodexProvider")


def clear_session_for_agent(session_key: str):
    """특정 agent의 Codex 세션 매핑 제거.

    ★프로바이더 무관 '새 대화'는 `providers.clear_cli_sessions_for_agent` 를 쓸 것.
    """
    _STORE.clear_agent(session_key)


class CodexProvider(BodyShell, CliSubprocessProvider):
    """Codex CLI(`codex exec`)를 subprocess로 호출하는 provider."""

    # Provider rejection observed in episode 5766; chars, not tokens/UTF-8 bytes.
    request_limits = {'chars': 1048576, 'source': 'Codex input_too_large, episode 5766 (2026-11-02)'}
    system_in_stdin = True

    CLI_LABEL = "Codex"
    CLI_DISPLAY = "Codex"
    CONTEXT_PROVIDER = "codex"  # CLI 캐시 부재를 API 모델의 공시 한도로 대체하지 않는다.
    STATE_PREFIX = "codex"
    SESSION_STORE = _STORE

    # resume 실패 문구 (실측 2026-08-30):
    #   `Error: thread/resume: thread/resume failed: no rollout found for thread id <uuid> (code -32600)`
    # 'thread/resume' 만으로도 충분하지만, 문구가 바뀔 때를 대비해 두 갈래를 다 본다.
    SESSION_ISSUE_MARKERS = ("no rollout found", "thread/resume")

    # 도구 브리지의 MCP 서버 이름. Codex 가 모델에게 노출하는 실명은 `mcp__<server>__<tool>`
    # 이다 — claude_code 와 **같은 형태**다(실측 2026-08-30 연기시험: 모델이 자기 도구 목록을
    # `mcp__indiebizos__execute_ibl` 로 보고했다). 이벤트의 server/tool 필드에는 `mcp__`
    # 접두가 없으므로 _tool_name 이 다시 붙여 로그 실명을 CLI 양쪽에서 일치시킨다
    # (vocab_crystallization 이 두 프로바이더의 로그를 같은 잣대로 세려면 실명이 같아야 한다).
    MCP_SERVER_NAME = "indiebizos"
    MCP_TOOL_PREFIX = "mcp__indiebizos__"

    # Codex 의 추론강도 어휘 (`model_reasoning_effort`). 모델마다 지원 범위가 다르다 —
    # 실측 2026-08-31 `~/.codex/models_cache.json`: sol·terra 는 ultra 까지, luna 는 max 까지,
    # gpt-5.5/5.4 계열은 xhigh 까지. 여기서는 **철자만** 검사하고 모델별 지원 여부는 Codex 가
    # 판정하게 둔다 — 카탈로그는 원격에서 갱신되는 캐시라 우리가 베끼면 낡는다
    # (모델명 하드코딩이 은퇴로 죽는 것과 같은 부류).
    REASONING_EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra")

    def _catalog_context_limits(self):
        """CLI가 공시한 최대 창과 실효 입력 예산. 캐시가 없으면 CLI 기본값에 맡긴다."""
        try:
            slug, _ = self._model_and_effort()
            cache = json.loads(
                (_codex_home() / "models_cache.json").read_text(encoding="utf-8"))
            for entry in cache.get("models") or []:
                if entry.get("slug") != slug:
                    continue
                window = int(entry.get("max_context_window") or entry.get("context_window") or 0)
                pct = int(entry.get("effective_context_window_percent") or 95)
                if window > 0 and 0 < pct <= 100:
                    return window, window * pct // 100
        except (OSError, ValueError, TypeError):
            pass
        return None

    def context_limits(self):
        """평가 입력과 CLI 실행이 같은 선택자·카탈로그·명시 한도를 사용한다."""
        explicit = getattr(self, "context_window_tokens", None)
        if explicit and int(explicit) > 0:
            window = int(explicit)
            return window, window * 95 // 100
        return self._catalog_context_limits()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._effective_key: Optional[str] = None
        # item.started 로 이미 tool_start 를 낸 아이템 id — item.completed 에서 중복 방출 방지.
        # ★턴마다 비운다(_reset_turn_state): Codex 의 아이템 id 는 `item_0`·`item_1` 로
        #   매 턴 처음부터 다시 매겨진다 — 잔재를 남기면 다음 턴의 같은 id 가 '이미 냈다'로
        #   오인돼 도구 호출 헤더가 통째로 사라진다.
        self._started_items: set = set()
        # 이 턴이 시작될 때의 스레드 누적 입력 — turn.completed 의 누적 합계에서 빼야
        # '이 턴이 쓴 토큰'이 나온다 (resume 스레드는 지난 턴들까지 합산돼 오기 때문).
        self._turn_base_total: int = 0
        # 같은 기준선의 캐시 적중·출력 몫 — 셋 다 스레드 생애 누적이라 셋 다 빼야 한다.
        self._turn_base_cached: int = 0
        self._turn_base_output: int = 0
        # 롤아웃에서 읽은 모델 컨텍스트 창 (리셋 임계의 근거)
        self._observed_window: int = 0
        self._response_ledger = None
        self._last_agent_message = None

    # ================= 인증·바이너리 =================

    @classmethod
    def _find_binary(cls) -> Optional[str]:
        return find_codex_binary()

    def _resolve_auth(self) -> str:
        """인증 자료 해소.

        Codex 의 기본은 ChatGPT 구독 로그인(`~/.codex/auth.json`)이라 키가 필요 없다
        (model_resolver._NO_KEY_PROVIDERS 에 등록된 이유). 명시로 OpenAI 키를 준 경우에만
        API 과금 경로를 연다 — claude_code 의 구독/API 격리와 같은 규칙이다.
        """
        provided = (self.api_key or "").strip()
        if provided.startswith("sk-"):
            self._effective_key = provided
            return "config.api_key (OpenAI API 과금)"
        self._effective_key = None
        auth_path = _codex_home() / "auth.json"
        if provided:
            return "ChatGPT 구독 (config.api_key 는 비OpenAI 형식이라 무시)"
        return "ChatGPT 구독 (~/.codex/auth.json)" if auth_path.exists() else "없음"

    def _build_env(self) -> Dict[str, str]:
        """subprocess env — 신원(INDIEBIZOS_*)은 상위가 채우고, 여기선 과금 경로만 격리한다.

        ★claude_code 와 같은 사고 방어: `.env` 의 OPENAI_API_KEY 가 codex 서브프로세스에
        새어들면 구독 대신 API 로 과금된다. 명시로 키를 준 경우에만 그 경로를 연다.
        (OPENAI_API_KEY 는 os.environ 에 그대로 남아 *다른* 프로바이더에서는 계속 쓰인다.)
        """
        env = super()._build_env()
        if self._effective_key:
            env["OPENAI_API_KEY"] = self._effective_key
        else:
            env.pop("OPENAI_API_KEY", None)
            env.pop("CODEX_API_KEY", None)
        return env

    def _on_launch_environment(self, env):
        # 코딩 프로필은 별도 CODEX_HOME을 쓴다. 부모 환경에서 추측하지 않는다.
        self._runtime_home = Path(env.get("CODEX_HOME") or (Path.home() / ".codex"))

    def _reset_turn_state(self) -> None:
        self._runtime_home = None
        self._started_items.clear()
        self._response_ledger = None
        self._last_agent_message = None
        self._turn_base_total = 0
        self._turn_base_cached = 0
        self._turn_base_output = 0

    def _measure_context_size(self, session_id: str) -> Optional[int]:
        """세션 크기를 Codex 의 롤아웃에서 실측한다 (read_thread_usage 참조).

        같은 읽기로 이 턴의 비용 기준선(_turn_base_total)도 잡는다 — 두 값이 같은
        파일의 같은 이벤트에서 나오므로 따로 저장해 둘 상태가 없다.
        """
        usage = read_thread_usage(session_id, home=getattr(self, "_runtime_home", None))
        if not usage:
            self._log(f"세션 {session_id[:8]}… 롤아웃을 못 읽음 — 컨텍스트 미측정")
            return None
        self._turn_base_total = usage["total"]
        self._turn_base_cached = usage.get("total_cached", 0)
        self._turn_base_output = usage.get("total_output", 0)
        if usage["window"]:
            self._observed_window = usage["window"]
        return usage["context"] or None

    # ================= 세션 =================

    def _get_session_key(self) -> str:
        """세션 키에 시스템 프롬프트 해시를 붙인다 (Codex 전용).

        이유: Codex 는 시스템 프롬프트를 fresh 턴의 프롬프트 머리로만 받는다(모듈 docstring
        ①). 프롬프트가 바뀌었는데 옛 스레드를 resume 하면 **영영 옛 지침으로 산다** —
        claude_code 는 매 턴 `--append-system-prompt` 로 다시 실어 이 문제가 없다.
        키에 해시를 섞으면 프롬프트가 바뀐 순간 저장된 세션이 안 잡혀 자동으로 fresh 가 된다.
        (옛 키의 잔재는 CliSessionStore.clear_agent 의 접두 스윕이 '새 대화' 때 함께 지운다.)
        """
        base = super()._get_session_key()
        # 도구 정책도 fresh 턴 머리에만 실린다 — 정책이 바뀌어도 키가 그대로면 옛 스레드가 옛 정책으로 산다(긴문장 L18-4).
        head = (self.system_prompt or "") + self._prompt_tool_policy()
        digest = hashlib.md5(head.encode("utf-8")).hexdigest()[:8]
        return f"{base}#{digest}"

    # ================= 도구 브리지 =================

    def _mcp_bridge_acquire(self) -> Optional[str]:
        """Codex 는 브리지를 `-c` 인라인 오버라이드로 넘긴다 — 임시 파일이 없다.

        핸들로는 전송 방식만 돌려준다("http"/"stdio"/None). 실제 인자 조립은 _build_command.
        ★사용자의 `~/.codex/config.toml` 은 건드리지 않는다: 그 파일은 ChatGPT 데스크톱 앱이
        관리 중이고(플러그인·프로젝트 신뢰 목록), `codex mcp add` 로 쓰면 우리 브리지가
        사용자의 대화형 Codex 에도 영구히 붙는다.
        """
        if os.environ.get("INDIEBIZOS_MCP_HTTP", "0") == "1":
            return "http"
        return "stdio" if _stdio_bridge_command() else None

    def _mcp_bridge_release(self, handle: Optional[str]) -> None:
        return None  # 임시 파일 없음

    def _bridge_config_args(self, transport: Optional[str]) -> List[str]:
        """MCP 브리지를 `-c mcp_servers.<name>.*` 오버라이드로 조립."""
        if not transport:
            return []
        ns = f"mcp_servers.{self.MCP_SERVER_NAME}"
        # Shared completion contract: the MCP request owns the wait. Do not put
        # this namespace behind code mode's yielding exec/wait model loop.
        args: List[str] = ["-c", 'features.code_mode.direct_only_tool_namespaces=["mcp__'
                           + self.MCP_SERVER_NAME + '"]']
        if transport == "http":
            args += ["-c", f'{ns}.url={_toml_str("http://localhost:8765/mcp/")}']
            headers = self._identity_headers()
            if headers:
                args += ["-c", f"{ns}.http_headers={_toml_inline_table(headers)}"]
        else:
            cmd = _stdio_bridge_command()
            if not cmd:
                return []
            args += ["-c", f"{ns}.command={_toml_str(cmd[0])}"]
            if len(cmd) > 1:
                arr = "[" + ", ".join(_toml_str(a) for a in cmd[1:]) + "]"
                args += ["-c", f"{ns}.args={arr}"]
            # Codex filters the child environment. Explicitly carry transport
            # identity; otherwise a silent tool loses its completion lease.
            identity = self._identity_env()
            if identity:
                args += ["-c", f"{ns}.env={_toml_inline_table(identity)}"]
        # IBL 한 호출이 파이프라인 전체일 수 있어 기본 타임아웃으로는 짧다.
        args += ["-c", f"{ns}.startup_timeout_sec=30"]
        from completion_lease import MCP_CLIENT_TIMEOUT_S
        args += ["-c", f"{ns}.tool_timeout_sec={MCP_CLIENT_TIMEOUT_S}"]
        if getattr(self, "agent_role", "execution") == "consciousness":
            # supervision은 조회와 execute/patch를 함께 품어 readOnlyHint를 붙일 수 없다.
            # read-only + approval_policy=never만 주면 조회도 승인 필요로 거절된다.
            # 이 호출의 작업대만 허용하고 신원·단계·소유권·예산 검사는 Supervisor에 맡긴다.
            # 네이티브 셸의 read-only 샌드박스와 다른 MCP 도구의 승인 정책은 유지한다.
            args += ["-c", f'{ns}.enabled_tools=["supervision"]']
            args += ["-c", f'{ns}.tools.supervision.approval_mode="approve"']
        else:
            # 몸의 셸(run_command)은 자기 셸을 끈 턴에만 준다 — 셸이 둘이면 원천에 쓰는 길이 다시 열린다.
            if not self._body_shell():
                args += ["-c", f'{ns}.disabled_tools=["run_command"]']
        return args

    def _image_prompt_prefix(self, image_paths: List[str]) -> str:
        return f"이미지 {len(image_paths)}장이 현재 입력에 첨부되어 있습니다.\n\n"

    # ================= 도구 정책 =================

    #: 우리 서브프로세스에서만 끄는 Codex 기능(사용자 config.toml 은 건드리지 않는다).
    #: plugins = 플러그인 스킬 목록 주입, 나머지 = IBL 과 겹치는 네이티브 도구 스키마.
    CODEX_DISABLED_FEATURES = ("plugins", "apps", "goals", "image_generation",
                               "browser_use", "computer_use", "in_app_browser")

    # ── 셸의 문(2026-12-23, docs/SHELL_WRITE_BOUNDARY_DESIGN_2026_12_23.md 3.4) ──
    # Codex 가 직접 띄우는 셸은 몸을 지나지 않아 프로그램 원천에 쓰는 것을 막지 못한다. 'body'(기본)는 그 셸을 끄고
    # 몸의 셸을 준다. 파일 편집(apply_patch)은 남는다. 고르는 곳: world_pulse_config 의 {"executor": {"codex_shell": "native"}}.
    NATIVE_SHELL_FEATURES = ("shell_tool", "unified_exec")
    SHELL_DOOR_KEY = "codex_shell"
    BODY_SHELL_POLICY = (
        f"\n셸 명령 도구의 정확한 이름은 `{MCP_TOOL_PREFIX}run_command` 다(exec_command 는 없다). " + BODY_SHELL_USAGE)

    # 로컬 shell/apply_patch 와 IBL 조합을 함께 제공한다.
    # 웹 획득은 기존 검색·원문 보존 연결을 사용한다.
    TOOL_NAMES = (
        "\n\n# 도구 정책\n"
        f"IBL 실행 도구의 정확한 이름은 `{MCP_TOOL_PREFIX}execute_ibl` 다 — 이 이름 그대로 호출하라. "
        "다른 안내나 과거 용례에 `execute_ibl` 로 줄여 적힌 곳이 있어도, 실제 도구 이름은 "
        f"`{MCP_TOOL_PREFIX}execute_ibl` 뿐이다.\n"
        f"가이드 읽기 도구의 정확한 이름은 `{MCP_TOOL_PREFIX}read_guide` 다(맨이름 `read_guide` 아님). "
        "공용 프롬프트·IBL 액션 설명이 `read_guide(query=...)` 로 가르치는 곳은 모두 이 도구를 뜻한다 "
        "(셸로 data/guides 를 뒤지지 말 것 — 이 도구가 가이드 DB를 검색해 본문까지 준다).\n"
    )
    IBL_USAGE = (
        "Python 계산이 필요하면 `~turn/`에 작업 스크립트를 두고 `[self:script]{path,args}`로 잇고, 등록 스크립트는 파일 경로로 실행하지 않고 `[self:script]{id,args}`로 부른다.\n"
        "웹 자료는 `[sense:search]`·`[sense:crawl]`로 획득한다."
    )

    TOOL_POLICY = TOOL_NAMES + (
        "IBL로 할 수 있는 일은 IBL로 한다. 한 턴의 일에는 IBL의 낱말로만 닿는 것(로그인된 브라우저·등록된 기기·계정·기억)이 "
        "섞여 있어, 나머지를 셸이나 네이티브 도구로 하면 값이 둘 사이를 건널 때마다 모델을 한 번 더 거친다. "
        "파일 읽기·검색·가공·저장도 수집과 같은 프로그램에 이어 쓰고, 볼 것은 그 프로그램의 반환값으로 골라 받는다. "
        "셸·Python으로 하던 일의 IBL 꼴과 등록 스크립트·관용구 이름은 가이드 `shell_to_ibl.md`에 있다. "
        "셸은 IBL에 낱말이 없는 명령(빌드·git·패키지 설치 등)에 쓰고, 그때는 인용·필터·종료 코드·파이프 의미를 보존하고 결과를 확인한다. "
        "대상 권한·위험 명령 승인과 작업별 완료 조건은 실행 수단과 무관하게 지킨다. "
    ) + IBL_USAGE

    def _prompt_tool_policy(self) -> str:
        return self.tool_policy()

    # ================= 모델·추론강도 =================

    def _model_and_effort(self) -> tuple:
        """설정의 `model` 을 (슬러그, 추론강도|None) 로 가른다.

        표기: `sol`(계열 별칭 — 항상 그 계열의 최신) 또는 `gpt-5.6-sol`(판 고정), 뒤에 선택적 `:high`.

        ★왜 별도 설정 칸이 아니라 `model` 한 칸에 싣는가:
        ①**프로바이더 캐시 키가 `bucket|provider|model|keyhash`** 다
          (model_resolver._provider_from_desc). 추론강도가 키 밖에 있으면 같은 슬러그를 쓰는
          두 티어(예: 고급=sol:max · 중급=sol:low)가 **캐시에서 충돌해** 먼저 만들어진 쪽의
          프로바이더를 조용히 나눠 쓴다 — 에러 없이 강도가 뒤바뀐다.
        ②`model` 칸은 이미 "이 CLI 의 모델 선택자"다 — claude_code 도 여기에 별칭 `opus` 를
          넣지 full 모델 ID 를 넣지 않는다. Codex 의 선택자가 2차원일 뿐이다.
        ③티어 설정 스키마·프로바이더 생성자 시그니처를 건드리지 않는다(다른 프로바이더 무영향).

        강도를 안 적으면 None → 오버라이드를 보내지 않고 사용자의 `~/.codex/config.toml`
        (`model_reasoning_effort`)을 그대로 따른다. 철자가 틀리면 경고 후 무시한다 —
        모르는 값을 그대로 흘리면 codex 가 통째로 거절해 턴이 죽는다.
        """
        raw = (self.model or "").strip()
        slug, effort = parse_model_selector(raw)
        if ":" in raw and effort is None:
            self._log(
                f"알 수 없는 추론강도 '{raw.rpartition(':')[2].strip().lower()}' 무시 — 가능한 값: "
                f"{', '.join(self.REASONING_EFFORTS)} (모델 설정 '{raw}')"
            )
        return slug, effort

    # ================= 명령 조립 =================

    def _write_system_prompt_file(self) -> Optional[str]:
        """Codex 에는 시스템 프롬프트 파일을 받는 플래그가 없다 — 쓰지 않는다.

        내용은 _build_prompt_with_history 가 fresh 턴 프롬프트 머리에 싣는다.
        (상위 구현을 그대로 두면 매 호출 쓸모없는 temp 파일을 쓴다.)
        """
        return None

    def _build_prompt_with_history(self, message: str, history: List[Dict]) -> str:
        """fresh 턴 프롬프트 = 시스템 프롬프트 + 도구 정책 + 직렬화된 history + 현재 메시지.

        resume 턴은 상위 오케스트레이터가 이 함수를 부르지 않는다(스레드가 이미 안다).
        """
        body = super()._build_prompt_with_history(message, history)
        head = (self.system_prompt or "")
        if not getattr(self, "no_tools", False) and getattr(self, "agent_role", "execution") != "consciousness":
            head += self._prompt_tool_policy()
        if not head.strip():
            return body
        return f"{head}\n\n---\n\n{body}"

    @staticmethod
    def _shell_policy_args() -> List[str]:
        """Codex 자기 셸의 환경 정책 — 모델 공급자의 과금 키를 그 셸에서 뺀다.

        기동 환경에서 빼는 것(`_build_env`)만으로는 모자란다. Codex 의 셸은 사용자 셸의 스냅숏으로 변수를
        다시 얻어서, 기동 환경에 없는 `ANTHROPIC_API_KEY` 가 사용자의 셸 설정을 거쳐 셸에 다시 보였다
        (2026-11-17 실제 CLI 0.166 로 확인: 이 옵션을 주면 사라지고 `JAVA_HOME` 같은 나머지는 남는다).
        왜 빼는지는 model_resolver.without_provider_keys. 이름 목록도 같은 공급자 카탈로그에서 온다.
        """
        from model_resolver import provider_env_vars
        return ["-c", "shell_environment_policy.exclude=" + json.dumps(sorted(provider_env_vars()))]

    def _build_command(
        self,
        mcp_config_path: Optional[str] = None,
        stream: bool = False,
        resume_session_id: Optional[str] = None,
        system_prompt_file: Optional[str] = None,
        tools_mode: Optional[str] = None,
    ) -> List[str]:
        """`codex exec` 인자 조립. 유저 프롬프트는 argv 가 아니라 stdin(`-`) 으로 간다.

        인자 순서 주의(실측): 옵션은 `resume` 서브커맨드 **앞**에 와야 한다 —
        `codex exec [OPTIONS] resume <ID> [PROMPT]`. 뒤에 두면 clap 이 거절한다.

        tools_mode(원샷 다이어트): claude_code 만큼 깎이지 않는다. Codex 는 셸/편집 도구를
        끌 수 없으므로 ①MCP 브리지 미장착 ②web_search off 까지가 한계다.
        ★`--ignore-user-config` 는 **쓰지 않는다**(2026-08-31 실측 기각): 같은 원샷 질문에서
        17,222 → 16,270 토큰, 5.5% 절감뿐인데 대가로 사용자의 `model_reasoning_effort` 가
        빠져 **원샷만 모델 기본 강도로 조용히 떨어진다**(경로마다 다른 강도 = 재현 불가능한
        비용·품질). 남는 16K 는 Codex 자신의 기본 지침·AGENTS.md·작업공간 맥락이라
        어차피 이 플래그로는 못 깎는다.
        """
        if getattr(self, 'execution_profile', '') == 'coding':
            from .coding_profile import codex_command
            cmd = codex_command(self, resume_session_id)
            cmd[-1:-1] = [part for path in getattr(self, '_input_image_paths', []) for part in ('--image', path)]
            return cmd
        cmd = [
            self._binary_path,
            "exec",
            "--json",
            # 프로젝트 폴더가 git 저장소가 아닐 수 있다 (에이전트 작업 폴더 전반).
            "--skip-git-repo-check",
            # 비대화 모드에서 승인 프롬프트로 멈추지 않도록 — claude_code 의
            # `--permission-mode bypassPermissions` 와 같은 자리다. 실행 통제는
            # indiebizOS 자체 게이트(IBL 승인·write_ledger)가 맡는다.
            "--dangerously-bypass-approvals-and-sandbox",
        ]
        from research_context import library_only
        if getattr(self, "agent_role", "execution") == "consciousness" or library_only():
            # 의식의 실제 변경은 공유 작업대에서 소유권/예산을 검사한 뒤 기존 도구로 한다.
            # Codex 네이티브 셸은 끌 수 없으므로 직접 파일 변경은 OS 샌드박스로 제한한다.
            cmd.remove("--dangerously-bypass-approvals-and-sandbox")
            cmd += ["--sandbox", "read-only", "-c", 'approval_policy="never"']

        # 사용자의 config.toml 에 있는 notify 훅(데스크톱 알림 클라이언트)은 백엔드 호출마다
        # 튀어나오면 안 된다 — 우리 서브프로세스에서만 끈다(사용자 파일은 안 건드림).
        cmd += ["-c", "notify=[]"]
        cmd += self._shell_policy_args()
        # web_search 는 기존 검색·원문 보존 연결을 사용하도록 비활성화 (TOOL_POLICY 참조)
        # ★키가 두 벌이다(2026-09-13 실측): 옛 codex 는 `tools.web_search`, 0.153.4(ChatGPT.app 동봉,
        #   09-09 갱신)는 최상위 `web_search="disabled"` 만 읽고 옛 키는 --strict-config 에서도 말없이
        #   무시한다 — 그래서 09-12~13 네 에피소드에서 네이티브 web_search 가 되살아났다. 모르는 키는
        #   양쪽 버전 다 무시하므로 두 벌을 함께 보낸다. 그래도 새면 아래 _warn_if_blocked_native 가 운다.
        cmd += ["-c", "tools.web_search=false", "-c", 'web_search="disabled"']
        # ★Codex 자체 기능의 누출 차단(2026-10-01, ep4211·4213·4214 실측). 플러그인이 켜져 있으면
        #   플러그인 스킬 목록이 developer 메시지로 실려 시스템 AI 가 Codex 의 스프레드시트 SKILL.md
        #   64K자를 [self:read] 로 읽고 20여 라운드 끌고 다녔다(가계부·주문 대조 두 주행 모두).
        #   나머지는 IBL 어휘와 겹치는 네이티브 도구 스키마다. 끄면 호출당 고정 입력이
        #   13.9K → 10.7K 토큰(원샷 기준, `codex exec --json` 실측). MCP 브리지 도구 호출은 그대로 된다.
        #   모르는 키는 CLI 가 무시한다 — 동봉 CLI 갱신으로 키가 바뀌면 `codex features list` 로 다시 확인.
        for feature in self.CODEX_DISABLED_FEATURES:
            cmd += ["-c", f"features.{feature}=false"]

        # 브리지가 없으면 몸의 셸도 없다 — 그때는 자기 셸을 남긴다(원샷은 읽기만 한다).
        if not tools_mode and mcp_config_path and self._body_shell():
            for feature in self.NATIVE_SHELL_FEATURES:
                cmd += ["-c", f"features.{feature}=false"]

        # 원샷은 도구 브리지를 안 세운다(프로세스 기동 비용) — 그 외 다이어트 수단은 없다.
        if not tools_mode:
            cmd += self._bridge_config_args(mcp_config_path)

        slug, effort = self._model_and_effort()
        if slug:
            cmd += ["-m", slug]
        if effort:
            # 강도를 명시하면 경로(평소/원샷)와 무관하게 **결정적**이다. 안 적으면
            # 사용자의 ~/.codex/config.toml 을 따른다 — 그건 ChatGPT 데스크톱 앱이
            # 바꾸는 값이라, 재현 가능한 비용·품질을 원하면 티어에 적어 둘 것.
            cmd += ["-c", f"model_reasoning_effort={_toml_str(effort)}"]

        # 공시된 최대 창을 사용한다. 실효 예산을 다시 절반으로 줄이지 않는다.
        limits = self.context_limits()
        if limits:
            window, threshold = limits
            cmd += ["-c", f"model_context_window={window}",
                    "-c", f"model_auto_compact_token_limit={threshold}"]

        # 세션 이어가기 — 옵션 뒤, 프롬프트 앞
        if resume_session_id:
            cmd += ["resume", resume_session_id]

        # 실제 픽셀을 입력으로 전달한다. 파일 경로 산문은 시각 증거가 아니다.
        for path in getattr(self, '_input_image_paths', []):
            cmd += ['--image', path]
        # 프롬프트는 stdin (윈도우 argv 상한 회피 + 한글 보존)
        cmd += ["-"]
        return cmd

    # ================= 이벤트 번역 =================

    def _capture_session_id(self, event: Dict) -> Optional[str]:
        if event.get("type") == "thread.started":
            return event.get("thread_id")
        return None

    def _stream_error_text(self, event: Dict) -> Optional[str]:
        etype = event.get("type")
        if etype == "turn.failed":
            err = event.get("error")
            if isinstance(err, dict):
                return str(err.get("message") or err)
            return str(err or "")
        if etype == "item.completed":
            item = event.get("item") or {}
            if item.get("type") == "error":
                return str(item.get("message") or item.get("text") or "")
        return None

    # 도구로 취급하는 item 타입 → 로그·이벤트에 쓸 표시 이름.
    _TOOL_ITEM_NAMES = {
        "command_execution": "shell",
        "file_change": "apply_patch",
        "mcp_tool_call": "mcp",
        "web_search": "web_search",
        "todo_list": "todo",
    }

    @staticmethod
    def _tool_name(item: Dict) -> str:
        """item 에서 사람이 읽을 도구 이름. MCP 호출은 `<server>__<tool>` 로 복원한다.

        ★이 이름이 vocab_crystallization 의 결정화 재료다 — execute_ibl 호출이
        `indiebizos__execute_ibl` 로 찍혀야 IBL 사용이 집계된다.
        """
        itype = item.get("type") or ""
        if itype == "mcp_tool_call":
            server = item.get("server") or ""
            tool = item.get("tool") or item.get("name") or ""
            # 이벤트 필드에는 `mcp__` 접두가 없다 — 모델이 실제로 보는 실명으로 되돌린다.
            return f"mcp__{server}__{tool}" if server else str(tool)
        return CodexProvider._TOOL_ITEM_NAMES.get(itype, itype)

    _BLOCKED_NATIVE = {"web_search"}

    def _warn_if_blocked_native(self, itype: str) -> None:
        """설정으로 끈 네이티브 도구가 그래도 나타나면 그 자리에서 운다.

        2026-09-13: codex 설정 키가 `tools.web_search` → 최상위 `web_search` 로 옮겨 가며 차단이
        말없이 풀렸고, 4 에피소드가 지나서야 로그 판독으로 발견됐다. 차단은 조용히 풀리므로
        관측은 도구 항목이 도착하는 이 자리에 둔다(카운터가 아니라 실패 지점의 경보).
        """
        if itype == "command_execution" and self._body_shell():
            self._log("⚠ 네이티브 셸 관측 — features.shell_tool=false 가 무시됐다. 이 셸은 프로그램 원천에 쓸 수 있다"
                      "(codex 버전의 기능 이름 이동 의심)")
        if itype in self._BLOCKED_NATIVE:
            self._log(f"⚠ 네이티브 {itype} 관측 — 설정 차단이 무시됐다. codex 버전의 설정 키 이동 의심"
                      f"(_build_command 의 web_search 주석 참조)")

    @staticmethod
    def _tool_input(item: Dict) -> Any:
        """item 에서 도구 입력에 해당하는 부분."""
        itype = item.get("type") or ""
        if itype == "command_execution":
            return {"command": item.get("command")}
        if itype == "mcp_tool_call":
            return item.get("arguments")
        if itype == "web_search":
            return {"query": item.get("query")}
        if itype == "file_change":
            return {"changes": item.get("changes")}
        return {k: v for k, v in item.items() if k not in ("id", "type")}

    @staticmethod
    def _unwrap_mcp_content(raw: Any) -> tuple:
        """MCP 결과 봉투 `{content:[{type:text,text:…}], isError:bool}` → (본문 텍스트, isError).

        ★claude_code 와 모양을 맞추려고 벗긴다(실측 2026-08-30 연기시험): Claude CLI 는
        tool_result 블록의 text 조각을 이미 이어붙여 주는데, Codex 는 MCP 봉투를 통째로 준다.
        안 벗기면 ①로그 미리보기의 앞 60자를 봉투가 먹고 ②정직 표지 요약·지도 봉투 스캔이
        한 겹 더 깊은 곳을 파야 하며 ③MCP 의 isError 가 조용히 버려진다.
        """
        if not isinstance(raw, dict):
            return None, False
        blocks = raw.get("content")
        if not isinstance(blocks, list):
            return None, bool(raw.get("isError"))
        texts = [
            b.get("text", "") for b in blocks
            if isinstance(b, dict) and b.get("type") == "text"
        ]
        if not texts:
            return None, bool(raw.get("isError"))
        return "\n".join(t for t in texts if t), bool(raw.get("isError"))

    @staticmethod
    def _tool_result(item: Dict) -> tuple:
        """item 에서 (결과 텍스트, is_error)."""
        itype = item.get("type") or ""
        status = str(item.get("status") or "").lower()
        is_error = status in ("failed", "errored", "not_found", "interrupted") or bool(
            item.get("declined"))
        if itype == "command_execution":
            exit_code = item.get("exit_code")
            if exit_code not in (None, 0):
                is_error = True
            return str(item.get("aggregated_output") or ""), is_error
        if itype == "file_change":
            # Native edit receipts cross the same output boundary as scripts and
            # IBL. Keep the original event, but expose completed writes through
            # the common artifact envelope; deleted/failed files are not outputs.
            artifacts = [{"output_path": change["path"]}
                         for change in (item.get("changes") or [])
                         if isinstance(change, dict) and change.get("kind") in ("add", "update")
                         and isinstance(change.get("path"), str) and change["path"]]
            result = {**item, "artifacts": artifacts if status == "completed" and not is_error else []}
            return json.dumps(result, ensure_ascii=False), is_error
        if itype == "mcp_tool_call":
            raw = item.get("structured_content")
            if raw is None:
                raw = item.get("content_meta")
            if raw is None:
                raw = item.get("result")
            if item.get("error"):
                # 서버 도착 전 승인 거절·전송 실패에는 result 대신 error만 온다.
                error = item["error"]
                return (error if isinstance(error, str) else
                        json.dumps(error, ensure_ascii=False)), True
            text, mcp_error = CodexProvider._unwrap_mcp_content(raw)
            if text is not None:
                # MCP 프로토콜의 isError 는 봉투 안에만 있다 — item.status 는 '호출이
                # 성립했는가'라서, 도구가 실패를 반환해도 completed 로 온다.
                return text, (is_error or mcp_error)
            if isinstance(raw, (dict, list)):
                try:
                    return json.dumps(raw, ensure_ascii=False), (is_error or mcp_error)
                except (TypeError, ValueError):
                    return str(raw), (is_error or mcp_error)
            return str(raw or ""), (is_error or mcp_error)
        # 나머지는 봉투 전체를 결과로 (지도 봉투 스캔도 여기서 걸린다)
        try:
            return json.dumps(item, ensure_ascii=False), is_error
        except (TypeError, ValueError):
            return str(item), is_error

    def _native_change(self, item: Dict) -> str:
        """끝난 file_change 의 경로를 이 턴의 변경으로 들인다. 관문이 거절해 되돌린 경로가 있으면 그 문장."""
        base = self.project_path if self.project_path and self.project_path != "." else os.getcwd()
        paths = [os.path.join(base, change["path"])   # 절대 경로면 join 이 그대로 둔다
                 for change in (item.get("changes") or [])
                 if isinstance(change, dict) and isinstance(change.get("path"), str) and change["path"]]
        if not paths:
            return ""
        try:
            import write_gate
            return write_gate.native_change(paths)
        except Exception as exc:
            self._log(f"⚠ 네이티브 편집 기록 실패: {type(exc).__name__}: {exc}")
            return ""

    def _confirmed_reply(self, event, deferred, start):
        # codex exec 의 turn.completed는 한 요청 전체의 종결이다. item.completed로는 닫지 않는다.
        if (event.get('type') == 'turn.completed' and not event.get('error')
                and isinstance(event.get('usage'), dict) and not self._started_items
                and len(deferred) == 1 and deferred[0].get('type') == 'final'
                and (deferred[0].get('content') or '').strip()):
            return deferred[0]

    def _translate_stream_event(
        self, event: Dict, accumulated_text: str, start_time: float
    ) -> List[tuple]:
        """Codex exec JSONL 이벤트 → indiebizOS provider 이벤트 형식 변환.

        Codex 어휘 (실측 2026-08-30, codex-cli 0.150.0-alpha.8):
          {"type":"thread.started","thread_id":"..."}
          {"type":"turn.started"}
          {"type":"item.started"|"item.updated"|"item.completed","item":{...}}
          {"type":"turn.completed","usage":{...}}
          {"type":"turn.failed","error":{...}}
        item.type ∈ agent_message · reasoning · command_execution · file_change ·
                    mcp_tool_call · web_search · todo_list · error

        ★claude_code 와 다른 결정적 차이: 텍스트가 토큰 단위로 흐르지 않고 **item 단위로
        완결돼 도착**한다(item.completed 의 text 통짜). 그래서 UI 스트리밍의 낱알이 굵다 —
        이건 CLI 의 성질이지 우리 배선의 결함이 아니다.

        Returns:
            [(event_dict, new_accumulated_text_or_None), ...]
        """
        out: List[tuple] = []
        etype = event.get("type")

        # exec의 item은 응답 경계가 아니다. 같은 응답의 병렬 도구·본문을 중복 세지
        # 않도록 Codex 자체 롤아웃의 token_usage_record.response_id를 사용한다.
        if etype == "thread.started":
            from codex_rollout import CodexResponseLedger
            self._response_ledger = CodexResponseLedger(
                getattr(self, "_runtime_home", None) or _codex_home(),
                event.get("thread_id"), start_time)
        if self._response_ledger is not None:
            for response in self._response_ledger.poll():
                self._note_model_round()
                from episode_logger import record_trajectory_event
                from model_call_context import fields
                record_trajectory_event("model.response_observed", {
                    **fields(), "response_id": response["response_id"],
                    "turn_id": response["turn_id"], "observed_at": response["timestamp"],
                    "accounting": "response_boundary_only", "source": "codex_rollout",
                })
            # stdout보다 늦게 기록된 질문도 다음 조회에서 한 번 전달한다.
            out.extend((question, None) for question in self._response_ledger.take_questions())

        if etype == "item.started":
            item = event.get("item") or {}
            itype = item.get("type")
            if itype in self._TOOL_ITEM_NAMES:
                # 도구 호출 헤더를 결과보다 먼저 낸다 (긴 셸 명령의 진행 표시)
                iid = str(item.get("id") or "")
                if iid:
                    self._started_items.add(iid)
                name = self._tool_name(item)
                tinput = self._tool_input(item)
                self._warn_if_blocked_native(str(itype))
                self._log_tool_use(name, tinput)
                out.append((
                    {"type": "tool_start", "id": iid, "name": name, "input": tinput},
                    None,
                ))

        elif etype == "item.completed":
            item = event.get("item") or {}
            itype = item.get("type")
            iid = str(item.get("id") or "")

            if itype == "agent_message":
                text = item.get("text") or ""
                if text:
                    self._last_agent_message = text
                    # ★문단 구분자를 우리가 넣는다(실측 2026-08-30 연기시험): claude_code 는
                    # 텍스트가 토큰 단위로 흘러 자연히 이어지지만, Codex 는 **완결된 메시지**가
                    # 통짜로 온다. 그냥 이으면 앞 메시지의 마침표에 다음 메시지가 달라붙어
                    # ("…하겠습니다.`mcp__…`") 최종 응답이 한 덩어리로 읽힌다.
                    if accumulated_text and not accumulated_text.endswith("\n"):
                        text = "\n\n" + text
                    out.append(({"type": "text", "content": text},
                                accumulated_text + text))
                    accumulated_text = accumulated_text + text

            elif itype == "reasoning":
                _t = item.get("text") or item.get("summary") or ""
                if isinstance(_t, list):
                    _t = " ".join(
                        (c.get("text", "") if isinstance(c, dict) else str(c)) for c in _t)
                _t_str = str(_t).strip()
                if _t_str:
                    out.append(({"type": "thinking", "content": _t_str}, None))
                else:
                    # 수신 표지는 본문이 아니다. CLI의 본문 수신/재시도 판정을 바꾸지 않는다.
                    out.append(({"type": "progress", "detail": "reasoning 항목 수신 — 공개 요약 없음",
                                 "source": "codex", "item_id": iid}, None))

            elif itype == "context_compaction":
                # 턴 안 압축 사건(문턱은 _build_command 의 model_auto_compact_token_limit) — 세기만 한다.
                self._note_compaction({k: item.get(k) for k in ("id", "status") if item.get(k) is not None})

            elif itype == "error":
                out.append((
                    {"type": "error",
                     "content": f"Codex 응답 오류: {item.get('message') or item.get('text') or item}"},
                    None,
                ))

            elif itype in self._TOOL_ITEM_NAMES:
                name = self._tool_name(item)
                # item.started 를 못 본 경우(짧은 호출은 completed 만 온다) 헤더를 먼저 낸다 —
                # 안 그러면 process_message 의 start↔result 페어링이 한 칸씩 밀린다.
                if iid not in self._started_items:
                    tinput = self._tool_input(item)
                    self._warn_if_blocked_native(str(itype))
                    self._log_tool_use(name, tinput)
                    out.append((
                        {"type": "tool_start", "id": iid, "name": name, "input": tinput},
                        None,
                    ))
                else:
                    self._started_items.discard(iid)
                result_text, is_error = self._tool_result(item)
                if itype == "file_change" and not is_error:
                    # apply_patch 는 미리 잡을 훅이 없다 — 끝난 직후 파일 도구와 같은 쓰기 관문으로 판정한다.
                    refused = self._native_change(item)
                    if refused:
                        result_text, is_error = refused + "\n" + result_text, True
                # MCP가 덧붙인 실행 상황은 결과가 아니다 — 여기서 갈라 결과만 흘린다(2026-11-14, claude_code 와 같은 계약).
                delivery = None
                if itype == "mcp_tool_call":
                    from situation_delivery import split_result
                    result_text, delivery = split_result(result_text)
                    self._note_situation_received(delivery)
                self._log_tool_result(result_text, is_error)
                out.append((
                    {"type": "tool_result", "id": iid, "name": name,
                     "result": result_text, "is_error": is_error,
                     "transport_error": itype == "mcp_tool_call" and bool(item.get("error")),
                     **({"situation_delivery_id": delivery["delivery_id"]}
                        if delivery and delivery.get("delivery_id") else {})},
                    None,
                ))

        elif etype == "turn.completed":
            latency_ms = (time.time() - start_time) * 1000
            usage = event.get("usage") or {}
            input_tokens = int(usage.get("input_tokens") or 0)
            output_tokens = int(usage.get("output_tokens") or 0)
            cached = int(usage.get("cached_input_tokens") or 0)
            cache_write = int(usage.get("cache_write_input_tokens") or 0)
            # ★input_tokens 는 **컨텍스트 크기가 아니다**(실측 2026-08-31 롤아웃 대조):
            #  Codex 의 usage 는 스레드가 살아온 모든 라운드의 입력 **합계**
            #  (`total_token_usage`)다. 세션 크기 판정은 그래서 여기가 아니라 턴 시작의
            #  _measure_context_size(롤아웃 `last_token_usage`)가 맡는다 — 여기서 0 을
            #  남기면 상위의 record_size 가 그 실측값을 덮어쓰지 않는다.
            self._last_context_size = 0
            # 이 턴의 비용 = 누적 − 턴 시작 누적. 기준선을 못 잡았으면(fresh 턴이거나
            # 롤아웃을 못 읽음) 누적 그대로 — fresh 턴에서는 둘이 같다.
            # ★입력만이 아니라 캐시 적중·출력도 누적이다(2026-09-06 롤아웃 실측) — 옛 판은
            #  출력을 누적 그대로, 캐시는 아예 안 적어 [턴비용] 이 지난 턴 출력을 제 몫으로
            #  신고하고 캐시분은 0 으로 남겼다(claude_code 와 같은 사각지대).
            turn_input = max(0, input_tokens - self._turn_base_total)
            turn_cached = max(0, cached - self._turn_base_cached)
            turn_output = max(0, output_tokens - self._turn_base_output)
            # 새 CLI의 total_token_usage/turn.completed는 턴 누적으로 바뀌었다.
            # 명시적인 turn_token_usage가 있으면 지난 턴 기준선을 빼지 않는다.
            observed_usage = (self._response_ledger.turn_usage
                              if self._response_ledger is not None else None)
            if observed_usage is not None:
                turn_input = int(observed_usage.get("input_tokens") or 0)
                turn_cached = int(observed_usage.get("cached_input_tokens") or 0)
                turn_output = int(observed_usage.get("output_tokens") or 0)
            # 턴 몫으로 환산한 뒤 벤더 모양(Codex exec: input 은 cached 포함) 그대로 초크포인트에.
            self.metrics.record_usage(latency_ms, {"input_tokens": turn_input, "output_tokens": turn_output,
                                                   "cached_input_tokens": turn_cached})
            # CLI 원시 수치의 누적 범위는 버전에 따라 다르다. 정규화한 턴 사용량과
            # 섞어 적지 않고 괄호 안에 CLI보고 값으로 묶는다.
            cache_info = (f" cached={cached} cache_write={cache_write}"
                          if (cached or cache_write) else "")
            self._log(
                f"turn.completed {latency_ms:.0f}ms "
                f"in={turn_input} out={turn_output} cache_read={turn_cached} "
                f"(CLI보고 in={input_tokens} out={output_tokens}{cache_info})"
            )
            # 진행 설명은 스트림에 유지하되 최종 전달/JSON 소비자에 합치지 않는다.
            # exec item에는 phase가 없어 원장의 명시적 final_answer를 우선한다.
            # 원장 없는 구버전도 완결된 마지막 agent_message를 사용한다.
            final_text = (self._response_ledger.final_text
                          if self._response_ledger is not None else None)
            if event.get("live_final"):
                final_text = event["live_final"]
            if final_text is None:
                final_text = self._last_agent_message
            if final_text is None:
                final_text = accumulated_text
            out.append((
                {"type": "final", "content": self._finalize_text(final_text.strip())},
                None,
            ))

        elif etype == "turn.failed":
            err = event.get("error")
            msg = err.get("message") if isinstance(err, dict) else err
            out.append(({"type": "error", "content": f"Codex 턴 실패: {msg}"}, None))

        return out
