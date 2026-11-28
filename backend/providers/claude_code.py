"""
claude_code.py - Claude Code CLI 프로바이더
IndieBiz OS Core

Claude Code를 indiebizOS의 provider로 노출. 다른 provider와 동일한 인터페이스이므로
시스템 AI·중급·프로젝트 에이전트 어디서든 드롭다운으로 선택 가능.

★몸통은 `cli_provider.CliSubprocessProvider` 에 있다 — 세션 영속·신원 전파·스트림
오케스트레이션·지도 재주입·로그 절단은 아웃오브프로세스 CLI 라면 벤더 무관이라 거기 산다.
이 파일에는 **Claude Code 에만 있는 것**만 남는다: 바이너리 탐지, OAuth/API 과금 격리,
stream-json 이벤트 어휘, --allowed-tools 계열 플래그, 네이티브 도구 정책.

특성:
- 한계비용 0 (Claude Max 플랜 사용 시) — 토큰 기반 과금 안 함
- 강력한 에이전틱 코딩/조사 능력 (Read·Edit·Bash·Grep 내장)
- CLAUDE.md 자동 로드 (cwd 기준)
- 인증: 토큰 → CLAUDE_CODE_OAUTH_TOKEN 또는 ANTHROPIC_API_KEY (subprocess env)

지원 기능:
- IBL 액션 호출: data/claude_code_mcp.json MCP 브리지로 execute_ibl 노출
- 이미지 입력: base64 → 임시 파일 → Claude Code Read 도구로 시각 처리
- 스트리밍: process_message_stream (--output-format stream-json)
- 대화 히스토리: 매 호출 stateless, history는 프롬프트에 텍스트로 직렬화 주입

config 예시 (data/system_ai_config.json 등):
  {
    "provider": "claude_code",
    "model": "sonnet",          // 또는 "opus", "haiku", 또는 full name
    "apiKey": ""                 // 비우면 data/claude_code_config.json의 OAuth 토큰 자동 사용
  }
"""

import json
import re
import os
import hashlib
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .cli_provider import (
    CliSessionStore,
    CliSubprocessProvider,
    _data_dir,
    # 재수출 — 옛 임포트 경로(`from providers.claude_code import _TOOLUSE_CAP`)를 지킨다.
    _TOOLUSE_CAP,
    _TOOLUSE_CAP_IBL,
    _TOOLRESULT_CAP,
    _TOOLRESULT_CAP_ERROR,
    _extract_map_tags,
    _failure_digest,
    _preview_with_signals,
)

__all__ = [
    "ClaudeCodeProvider",
    "find_claude_binary",
    "load_oauth_token_from_central_config",
    "get_mcp_config_path",
    "load_session_map", "save_session_map", "clear_session_for_agent",
    "load_session_sizes", "save_session_sizes",
    "record_session_size", "clear_session_size",
    "SESSION_RESET_TOKEN_THRESHOLD",
]


def find_claude_binary() -> Optional[str]:
    """claude CLI 위치 탐지 (크로스플랫폼).

    탐색 순서:
    1. PATH의 claude / claude.exe (shutil.which)
    2. 데스크톱 앱 동봉 번들(<ver>/ 바로 아래 또는 <ver>/<빌드 해시>/ 아래, 최신 판부터):
       - macOS:   ~/Library/Application Support/Claude/claude-code/<ver>[/<해시>]/claude.app/Contents/MacOS/claude
       - Windows: %APPDATA%\\Claude\\claude-code\\<ver>[\\<해시>]\\claude.exe  (LOCALAPPDATA 폴백)

    번들 실행파일은 PATH에 없으므로(설치판) 이 2단계가 없으면 윈도우에선 'claude 못 찾음'
    → init_client 가 False 반환 → provider not-ready → 사용자에겐 '키/인증 없음'으로 보인다.
    """
    found = shutil.which("claude")
    if found:
        return found

    candidates: List[Path] = []
    if os.name == "nt":  # Windows — 번들 exe: <appdata>\Claude\claude-code\<ver>\claude.exe
        roots: List[Path] = []
        for var in ("APPDATA", "LOCALAPPDATA"):
            base = os.environ.get(var)
            if base:
                roots.append(Path(base) / "Claude" / "claude-code")
        rel = Path("claude.exe")
    else:  # macOS 번들
        roots = [Path.home() / "Library" / "Application Support" / "Claude" / "claude-code"]
        rel = Path("claude.app") / "Contents" / "MacOS" / "claude"
    for root in roots:
        if root.exists():
            for version_dir in sorted((p for p in root.iterdir() if p.is_dir()), reverse=True):
                # 배치는 두 모양이다 — <ver>/claude.app 과 <ver>/<빌드 해시>/claude.app(2.1.288·289 실측,
                # 긴문장 28회차 L28-5: 한 단계만 보던 탐색이 None 을 돌려줘 provider 전부 미초기화).
                candidates.append(version_dir / rel)
                candidates.extend(sub / rel for sub in sorted((p for p in version_dir.iterdir() if p.is_dir()), reverse=True))

    for binary in candidates:
        # 윈도우 .exe 는 os.access(X_OK)가 신뢰불가 → 존재만 확인
        if binary.exists() and (os.name == "nt" or os.access(binary, os.X_OK)):
            return str(binary)

    return None


def load_oauth_token_from_central_config() -> Optional[str]:
    """data/claude_code_config.json에서 OAuth 토큰 로드.

    Provider config에 api_key가 비어있을 때 fallback으로 사용.
    파일은 .gitignore 처리되며 600 권한 권장.
    """
    config_path = _data_dir() / "claude_code_config.json"
    if not config_path.exists():
        return None
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        token = data.get("oauth_token") or data.get("token") or data.get("apiKey")
        return token.strip() if token else None
    except (json.JSONDecodeError, OSError):
        return None


def get_mcp_config_path() -> Optional[str]:
    """IBL MCP 설정 파일 경로 — 없거나 깨졌으면 이 몸의 값으로 파생 생성 후 반환."""
    from .cli_provider import ensure_mcp_bridge_config
    mcp_path = ensure_mcp_bridge_config()
    return str(mcp_path) if mcp_path else None


# ============ 세션 상태 저장소 ============
# 실체는 cli_provider.CliSessionStore. 아래 모듈 함수들은 옛 임포트 경로를 지키는 얇은 껍질이다
# (api_agents·api_system_ai·cognitive_consciousness 가 clear_session_for_agent 를 부른다).
_STORE = CliSessionStore("claude_code", "ClaudeCodeProvider")

SESSION_RESET_TOKEN_THRESHOLD = CliSubprocessProvider.SESSION_RESET_TOKEN_THRESHOLD


def load_session_map() -> Dict[str, str]:
    return _STORE.load_map()


def save_session_map(m: Dict[str, str]):
    _STORE.save_map(m)


def clear_session_for_agent(session_key: str):
    """특정 agent의 세션 매핑 제거. UI '새 대화' 등에서 호출.

    ★프로바이더 무관 리셋이 필요하면 `providers.clear_cli_sessions_for_agent` 를 쓸 것 —
    이 함수는 Claude Code 매핑만 비운다.
    """
    _STORE.clear_agent(session_key)


def load_session_sizes() -> Dict[str, int]:
    return _STORE.load_sizes()


def save_session_sizes(m: Dict[str, int]):
    _STORE.save_sizes(m)


def record_session_size(session_key: str, size: int):
    """직전 턴의 실측 컨텍스트 토큰 수를 기록 (다음 턴 리셋 판단용)."""
    _STORE.record_size(session_key, size)


def clear_session_size(session_key: str):
    _STORE.clear_size(session_key)


# 선택자(예: 'opus') → CLI 가 지난 결과에서 밝힌 창. 프로세스가 사는 동안만 — 재기동 뒤 첫 결과에서 다시 배운다.
_CONTEXT_WINDOWS: Dict[str, int] = {}


class ClaudeCodeProvider(CliSubprocessProvider):
    """Claude Code CLI를 subprocess로 호출하는 provider."""

    CLI_LABEL = "ClaudeCode"
    CLI_DISPLAY = "Claude Code"
    STATE_PREFIX = "claude_code"
    SESSION_STORE = _STORE
    # 창은 CLI 가 모델·계정별로 정한다(_build_env). base 의 "openai" 를 물려받으면 선택자 'opus' 가 OpenAI 표에서
    # 안 찾아져 128K 로 잡히고 호출마다 '문맥 한도 미확인: openai/opus' 가 찍혔다(로그 600회, 에피소드 6756 점검).
    CONTEXT_PROVIDER = "claude_code"

    def context_limits(self):
        """평가 입력 예산이 CLI 가 스스로 밝힌 창을 따른다(model_context.context_window).
        이 선택자의 결과를 아직 못 봤으면 None — 자료(model_context_windows.yaml)의 보수적 기본값을 쓴다."""
        window = _CONTEXT_WINDOWS.get((self.model or "").lower())
        return (window, window) if window else None

    def _learn_context_window(self, model_usage) -> None:
        """result.modelUsage 는 이 턴에 쓴 모델마다 contextWindow 를 싣는다. 주 모델(부속 에이전트가 아닌
        assistant 응답의 model)의 값을 선택자에 묶는다. 키에 '[1m]' 같은 꼬리가 붙을 수 있어 앞머리로 맞춘다."""
        if not isinstance(model_usage, dict) or not model_usage:
            return
        main = getattr(self, "_main_model", None)
        entry = model_usage.get(main) if main else None
        if entry is None and main:
            entry = next((v for k, v in model_usage.items()
                          if isinstance(k, str) and (k.startswith(main) or main.startswith(k))), None)
        if entry is None and len(model_usage) == 1:
            entry = next(iter(model_usage.values()))
        try:
            window = int(entry.get("contextWindow") or 0)
        except (AttributeError, TypeError, ValueError):
            return
        if window > 0:
            key = (self.model or "").lower()
            if _CONTEXT_WINDOWS.get(key) != window:  # 호출마다가 아니라 값이 정해지거나 바뀔 때만 남긴다.
                self._log(f"문맥 창 확인: {key or '(선택자 없음)'} = {window:,} 토큰 (CLI 보고)")
            _CONTEXT_WINDOWS[key] = window

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._effective_token: Optional[str] = None
        self._mcp_temp_path: Optional[str] = None

    # ================= 인증·바이너리 =================

    @classmethod
    def _find_binary(cls) -> Optional[str]:
        return find_claude_binary()

    def _resolve_auth(self) -> str:
        """토큰 우선순위 해소 + 로그용 출처 설명 반환.

        1. provider config의 api_key (단, sk-ant- 형식일 때만 — 다른 provider 키가 폴백으로
           잘못 흘러들어오는 경우 방어)
        2. 중앙 config 파일 (data/claude_code_config.json)의 OAuth 토큰
        """
        provided_key = (self.api_key or "").strip()
        if provided_key.startswith("sk-ant-"):
            self._effective_token = provided_key
            return "config.api_key"

        self._effective_token = load_oauth_token_from_central_config()
        if provided_key and not self._effective_token:
            return "config.api_key (비Anthropic 형식 무시, 중앙 토큰 없음)"
        if provided_key:
            return "중앙 OAuth (config.api_key는 비Anthropic 형식이라 무시)"
        if self._effective_token:
            return "data/claude_code_config.json"
        return "없음"

    def _build_env(self) -> Dict[str, str]:
        """subprocess에 전달할 env 구성.

        - OAuth 토큰 (sk-ant-oat...) → CLAUDE_CODE_OAUTH_TOKEN (Max/Pro 구독 빌링)
        - API 키 (sk-ant-api...) → ANTHROPIC_API_KEY (per-call 빌링)
        - 신원(INDIEBIZOS_*) 은 상위(CliSubprocessProvider)가 채운다.
        """
        env = super()._build_env()
        # 완료는 공통 실행 계층이 소유한다. 장기 MCP 호출을 모델에게 작업 ID로 넘기지 않는다.
        env["CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS"] = "0"
        # ★자동 기억 차단(2026-10-20, docs/AGENT_INSTRUCTION_LEAK_AUDIT_2026_10_20.md R1): CLI 자동 기억은
        #  git 저장소 단위라 cwd 가 projects/·data/·backend/·.worktrees/ 어디든 주인 하네스 세션의
        #  memory/MEMORY.md 가 첫 턴 instructions 로 실리고, 시스템 프롬프트 "# Memory" 절이 그 폴더에
        #  쓰라고까지 한다. `--setting-sources ""` 로는 안 빠진다(의식·수리 트랜스크립트 전수·탐침 A).
        #  env 한 줄이 분기(EXECUTE·의식·원샷·수리) 수와 무관하게 전수를 덮는다. 문서화된 공개 변수.
        env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
        # ★구독(OAuth) vs API 과금 경로를 코드로 격리한다. 기본은 "구독만" —
        #  .env 의 ANTHROPIC_API_KEY 가 claude 서브프로세스에 새어들어 구독 대신 API 로
        #  과금되는 것을 원천 차단한다(토큰 로딩이 실패해 _effective_token 이 None 인 코너 포함).
        #  명시적으로 API 키(sk-ant-api…)를 준 경우에만 API 과금 경로를 연다.
        #  ANTHROPIC_API_KEY 는 os.environ(.env)에 그대로 남아 *다른* 프로바이더에서는 계속 쓰인다.
        # CLI가 모델/계정별 최대 창에 맞춰 압축한다. 옛 300K 강제 문턱을 전달하지 않는다.
        env.pop("CLAUDE_CODE_AUTO_COMPACT_WINDOW", None)
        tok = self._effective_token
        if tok and tok.startswith("sk-ant-api"):
            env["ANTHROPIC_API_KEY"] = tok
            env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
        else:
            env.pop("ANTHROPIC_API_KEY", None)
            if tok:  # sk-ant-oat… (구독 토큰)
                env["CLAUDE_CODE_OAUTH_TOKEN"] = tok
        return env

    # ================= 세션 =================

    def _start_native_observation(self, env, resume_session_id):
        # stdout에는 없는 queue/API 입력 사건만 기존 궤적에 연결한다.
        from cli_native_trace import ClaudeNativeTrace
        return ClaudeNativeTrace(
            Path(env.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude'),
            resume_session_id,
            enabled=not getattr(self, 'disable_session_persistence', False),
        )

    def _is_session_issue(self, combined: str) -> bool:
        """resume 실패(세션 만료/무효) 판정 — Claude CLI 의 문구."""
        low = (combined or "").lower()
        return ("no conversation found" in low) or (
            "session" in low and ("not found" in low or "invalid" in low)
        )

    # ================= 도구 브리지 =================

    def _mcp_bridge_acquire(self) -> Optional[str]:
        """MCP 브리지: HTTP 우선(플래그 ON일 때) → stdio 폴백."""
        self._mcp_temp_path = self._http_mcp_config_path()
        if self._mcp_temp_path:
            return self._mcp_temp_path
        source = get_mcp_config_path()
        if not source:
            return None
        with open(source, encoding="utf-8") as f:
            cfg = json.load(f)
        server = cfg.get("mcpServers", {}).get("indiebizos")
        if server is not None:
            server["env"] = {**server.get("env", {}), **self._identity_env()}
        fd, path = tempfile.mkstemp(prefix="ccmcp_", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        self._mcp_temp_path = path
        return path

    def _mcp_bridge_release(self, handle: Optional[str]) -> None:
        """HTTP/stdio 턴별 신원 설정을 담은 유니크 temp config 정리."""
        if self._mcp_temp_path:
            try:
                os.remove(self._mcp_temp_path)
            except OSError:
                pass
            self._mcp_temp_path = None

    def _http_mcp_config_path(self) -> Optional[str]:
        """HTTP MCP config 를 spawn 마다 유니크 temp 파일로 쓴다 (플래그 ON일 때만).

        INDIEBIZOS_MCP_HTTP="1" 이 아니면 None → 호출부에서 stdio(get_mcp_config_path())로 폴백.
        신원(agent_id/project_path)은 config 안 헤더로 실린다. 동시에 여러 에이전트가
        돌 수 있으므로 고정 파일을 덮어쓰면 서로의 신원을 읽는 레이스가 난다 → spawn 마다
        유니크 파일로 쓰고 실행 후 정리한다.
        """
        if os.environ.get("INDIEBIZOS_MCP_HTTP", "0") != "1":
            return None
        from completion_lease import MCP_CLIENT_TIMEOUT_S
        cfg = {"mcpServers": {"indiebizos": {
            "type": "http",
            # ★트레일링 슬래시: backend mount /mcp + 내부 streamable_http_path "/" → /mcp/ 가 직행
            "url": "http://localhost:8765/mcp/",
            "headers": self._identity_headers(),
            # 외부 CLI의 숫자형 연결 한도. 작업 수명과 분리한다.
            "timeout": MCP_CLIENT_TIMEOUT_S * 1000,
        }}}
        fd, path = tempfile.mkstemp(prefix="ccmcp_", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        return path

    def _image_prompt_prefix(self, image_paths: List[str]) -> str:
        img_lines = "\n".join(f"첨부 이미지 경로: {p}" for p in image_paths)
        instruction = (
            "위 이미지 파일을 Read 도구로 읽어 시각 내용을 확인할 수 있다"
            if getattr(self, "no_tools", False) or getattr(self, "agent_role", "") == "consciousness"
            else "위 첨부 이미지는 execute_ibl의 [engines:image_read]{op:\"read\", path:이미지경로, "
                 "question:판독할내용}으로 확인한다"
        )
        return (
            f"{img_lines}\n"
            f"({instruction})\n\n"
        )

    # ================= 도구 정책 =================

    # eager 도구 목록(권한 + `--tools` 내장 집합의 원천).
    # --allowed-tools 는 restrictive이므로 Claude Code가 흔히 쓰는 built-in + MCP IBL을 명시.
    # 이 목록에 없는 도구는 사용 불가 (트레이드오프: 속도 향상 vs 도구 범위 제한).
    # 더 많은 도구가 필요해지면 여기에 추가.
    # 네이티브 파일·셸 도구와 IBL 조합을 함께 제공한다. 도구 수는 eager 목록으로 제한한다.
    EAGER_TOOLS = [
        # 로컬 파일 작업 — 단독 작업을 IBL로 재번역할 필요가 없다
        "Read", "Grep", "Glob",
        "Write", "Edit", "MultiEdit", "NotebookEdit",
        # 셸 명령과 도구 조합은 서로 보완한다.
        "Bash", "BashOutput", "KillShell",
        # 작업 관리
        "mcp__indiebizos__todo_write",
        # MCP — IBL 브리지 (5노드 전체)
        "mcp__indiebizos__execute_ibl",
        # MCP — 가이드 읽기 브리지. in-process 프로바이더(Gemini 등)는 read_guide 를 자기
        # 프로세스에서 직접 갖지만, 아웃오브프로세스인 Claude Code 는 MCP 로만 닿아 가이드 읽기
        # 통로가 없었다(read_guide 호출이 'No such tool' 로 실패→file_find 우회 헛걸음). 이 한 줄이 메운다.
        # ★Claude Code 한정 — IBL 어휘로 승격하지 않으므로 다른 프로바이더 표면엔 영향 없음.
        "mcp__indiebizos__read_guide",
        # MCP — 턴 안 재규정 브리지(reframe.py). read_guide 와 같은 이유로 MCP 로만 닿는다.
        "mcp__indiebizos__reframe",
        "mcp__indiebizos__supervision",
    ]

    # `--tools` 에 실을 내장 도구 = EAGER_TOOLS 중 내장(MCP 이름 제외). 2026-09-04 실측(CLI 2.1.258):
    # `--allowed-tools` 만 주면 내장 36개 + ToolSearch 가 뜨고 MCP 두 도구는 deferred 라 매 에피소드
    # 첫 왕복이 ToolSearch(스키마 로드)였다. `--tools` 로 내장을 이 목록으로 좁히면 ToolSearch 자체가
    # 사라지고 MCP 두 도구가 init 부터 eager 로 뜬다(왕복 1회 절감 + 왕복당 컨텍스트 45K→20K 토큰).
    # 환경변수(ENABLE_TOOL_SEARCH)는 쓰지 않는다 — 플래그 하나가 더 좁고 이식성 있다.
    EAGER_BUILTIN_TOOLS = [t for t in EAGER_TOOLS if not t.startswith("mcp__")]
    REPAIR_COMMAND_TOOL = "mcp__indiebizos__run_command"

    # ── 셸의 문(2026-11-17, docs/BODY_HELD_COMMANDS_DESIGN_2026_11_17.md 4.6) ──
    # 자기 Bash는 명령이 끝날 때까지 모델을 붙잡는다(`--print`에서 최대 10분, 그동안 아무도 명령을 보지
    # 못한다 — 에피소드 6178). 'body'(기본)는 Bash를 내리고 몸의 셸(run_command)을 준다: 명령은 몸이 쥐고,
    # 끝나거나 제한 시간이 지나면 살아 있다는 신호와 함께 돌아온다. 'native'는 예전 그대로다.
    # 고르는 곳: data/world_pulse_config.json 의 {"executor": {"claude_code_shell": "native"}}.
    NATIVE_SHELL_TOOLS = ("Bash", "BashOutput", "KillShell")
    BODY_SHELL_POLICY = (
        "\n셸 명령 도구의 정확한 이름은 `mcp__indiebizos__run_command` 다(Bash 도구는 없다). "
        "명령은 사용자의 셸 환경(그 셸의 PATH와 내보낸 변수)에서 돌고, cwd로 위치를 정한다(호출 사이에 cd·변수는 이어지지 않는다). "
        "timeout(초, 기본 60·최대 300) 안에 끝나면 출력이 그대로 오고, 끝나지 않으면 명령을 계속 돌린 채 "
        "task_ref와 그때까지의 출력, signs(시작 뒤 초·마지막 출력 뒤 초·쓴 CPU 초·살아 있는 프로세스·입력 통로 "
        "상태)가 온다. 그 뒤는 `[self:task]{op:\"wait\"|\"status\"|\"cancel\", ref:task_ref}`로 기다리거나 본다. "
        "명령의 입력 통로는 닫혀 있다 — 입력을 주고받을 프로세스는 mode:\"session\"으로 시작한다."
    )

    @classmethod
    def shell_door(cls) -> str:
        """'body' 또는 'native'. 설정 파일이 없거나 읽히지 않으면 'body'."""
        try:
            from world_pulse import PULSE_CONFIG_PATH
            raw = json.loads(PULSE_CONFIG_PATH.read_text(encoding="utf-8"))
            value = (raw.get("executor") or {}).get("claude_code_shell")
        except (OSError, ValueError, ImportError):
            value = None
        return "native" if value == "native" else "body"

    def _body_shell(self) -> bool:
        """이 턴의 실행자가 몸의 셸을 쓰는가 — 문이 'body'이고, 몸의 셸이 기대는 감독 작업대가 이 턴에 있다."""
        if self.shell_door() != "body" or getattr(self, "agent_role", "execution") == "consciousness":
            return False
        # 도구 표면이 따로 정해진 턴(응답 보완·코딩 프로필·자료실 전용 조사·승인된 수리)은 그 표면을 따른다.
        if getattr(self, "restricted_response_repair", False) or getattr(self, "execution_profile", "") == "coding":
            return False
        from research_context import library_only
        from repair_context import active as repair_active
        if library_only() or repair_active():
            return False
        agent = getattr(self, "agent_id", None)
        if not agent:
            return False
        from supervision_bus import current as supervisor_current
        return bool(supervisor_current(agent, self._current_task_id()))

    def tool_policy(self) -> str:
        policy = self.TOOL_POLICY
        return policy + self.BODY_SHELL_POLICY if policy and self._body_shell() else policy

    # 명시적으로 차단할 도구 — 우회 로드되더라도 호출 거부됨.
    # AskUserQuestion: indiebizOS UI 미연결, 응답 채널 없음 → IBL [user:ask] 사용.
    # 웹 획득은 기존 원문 보존·검색 연결을 사용한다. 로컬 파일·셸은 별도로 제한하지 않는다.
    DISALLOWED_TOOLS = [
        "AskUserQuestion",          # → IBL [user:ask] / [self:ask_user]
        "WebSearch",                # → [sense:search]{source: ddg/naver/gnews/...}
        "WebFetch",                 # → [sense:crawl]
    ]

    # 도구 정책 — 시스템 프롬프트에 append. **Claude Code 프로바이더 전용**:
    # 이 네이티브 도구들은 Claude Code 에만 존재하므로, 공용 프롬프트(base_prompt_v7)가 아니라
    # 여기서만 주입한다(Gemini 등 다른 프로바이더는 이런 도구가 없어 안내가 불필요·혼란).
    # 차단된 네이티브 대신 IBL 등가물을 첫 시도에 쓰게 해 헛걸음을 막는다.
    #
    # 도구 이름 정규화: Claude Code 에서 IBL 실행기는 MCP 브리지로 노출되므로 정확한 이름이
    # `mcp__indiebizos__execute_ibl` 다(맨이름 `execute_ibl` 아님). 그런데 공용 프롬프트·해마
    # 용례·system_docs 는 다른 프로바이더 기준이라 맨이름을 수십 번 가르친다 → 모델이 첫 호출에
    # 맨이름을 써 `No such tool available: execute_ibl` → ToolSearch round-trip 낭비.
    # append 는 시스템 프롬프트 *맨 뒤*에 붙으므로, 여기서 정규화 이름을 명시해 앞쪽 priming 을 덮는다.
    # (공용 프롬프트는 손대지 않는다 — 거긴 맨이름이 정답인 프로바이더들이 공유한다.)
    TOOL_POLICY = (
        "\n\n# 도구 정책\n"
        "액션 계약은 describe=[node:action]으로 조회한다. code가 비면 조회만, 있으면 조회 성공 후 한 번 실행하고 descriptions를 반환한다. 기존 결과 전문은 code 없이 read_result={id,offset,limit}로 조회한다. "
        "verbose로 중간 본문을 다시 받으려고 원래 작업을 재실행하지 않는다.\n"
        "IBL 실행 도구의 정확한 이름은 `mcp__indiebizos__execute_ibl` 다 — 이 이름 그대로 호출하라. "
        "다른 안내나 과거 용례에 `execute_ibl` 로 줄여 적힌 곳이 있어도, 실제 도구 이름은 "
        "`mcp__indiebizos__execute_ibl` 뿐이다(맨이름 `execute_ibl` 은 존재하지 않아 호출이 실패한다).\n"
        "가이드 읽기 도구의 정확한 이름은 `mcp__indiebizos__read_guide` 다(맨이름 `read_guide` 아님). "
        "공용 프롬프트·IBL 액션 설명이 `read_guide(query=...)` 로 가르치는 곳은 모두 이 도구를 뜻하니, "
        "`mcp__indiebizos__read_guide` 로 호출하라(file_find 로 data/guides 를 뒤지지 말 것 — 이 도구가 가이드 DB를 검색해 본문까지 준다).\n"
        "공통 지침의 reframe은 `mcp__indiebizos__reframe`이다. 차트 기록·중간 점검·재규정은 "
        "같은 도구의 kind로 구분한다.\n"
        "할일 관리는 `mcp__indiebizos__todo_write`로 현재 대화의 목록을 갱신한다. "
        "pending/in_progress/completed 상태를 실제 진행과 맞추며 막힌 일은 pending과 이유로 남긴다.\n"
        "이 MCP 도구들은 세션 시작부터 로드돼 있다 — 스키마를 따로 찾거나 불러올 필요 없이 곧장 호출하라.\n"
        "IBL과 셸은 함께 쓰는 실행 수단이다. 도구 사이의 값 전달·실패 처리·재개·반복을 묶어 "
        "모델 왕복을 줄일 때 IBL을 사용한다. 파일 읽기·검색·가공·편집·빌드는 셸이나 네이티브 도구로 "
        "직접 처리해도 된다. 비슷한 IBL 어휘가 있다는 이유로 실행을 나누거나 다시 번역하지 않는다. "
        "셸의 인용·필터·종료 코드·파이프 의미를 보존하고 결과를 확인한다. "
        "자기수리 사본·대상 권한·위험 명령 승인과 작업별 완료 조건은 실행 수단과 무관하게 지킨다. "
        "계산 결과를 IBL 값·참조로 이어야 하면 `~turn/`에 작업 스크립트를 두고 `[self:script]{path,args}`로 잇는다.\n"
        "웹 자료는 `[sense:search]`·`[sense:crawl]`로 획득한다(WebSearch/WebFetch는 비활성)."
    )

    # 발화의 지배 문자 → CLI `language` 설정값 (CLI 는 "언어 이름 또는 ISO 코드"를 받는다).
    # 세계의 명사(사용자의 언어)는 데이터다 — 사용자 프로필에 언어 항목이 생기면 그것이 이 파생을 이긴다.
    SCRIPT_LANGUAGES = {"hangul": "Korean"}
    LANGUAGE_MIN_LETTERS = 5

    @classmethod
    def output_language_for(cls, message: Optional[str]) -> Optional[str]:
        """이 턴 사용자 발화의 언어 → CLI `language` 설정값. 판정 불가면 None(키 생략 = CLI 기본
        "Match the user's language").

        왜 여기인가(L84-3, docs/ANSWER_LANGUAGE_TRACE_2026_10_20.md): 공용 프롬프트의 "사용자가 쓰는
        언어로 응답하라"는 실제로 전달되는데도(마지막 절 6행) Claude Code 하네스의 영어 페르소나·영어
        system-reminder 와의 경합에서 작업 보고 문체가 영어로 기운다(L81 14/16·L83 17/24·L84 0/14 한국어).
        같은 층의 스위치(CLI 가 `# Language / Always respond in …` 블록을 자기 책임으로 주입)로 묶는다 —
        프롬프트 문장 0, 다른 공급자 영향 0, 모델 교체와 무관.
        발화 = 메시지에서 하네스 배경(`</turn_context>`) 뒤의 본문. 경로·코드 토큰은 세지 않는다.
        """
        text = message or ""
        tail = text.rsplit("</turn_context>", 1)
        text = tail[1] if len(tail) == 2 else text
        text = re.sub(r"`[^`\n]*`", " ", text)                       # 코드 스팬
        text = " ".join(t for t in text.split() if "/" not in t and "\\" not in t)   # 경로·URL
        hangul = len(re.findall(r"[가-힣]", text))
        latin = len(re.findall(r"[A-Za-z]", text))
        if hangul >= cls.LANGUAGE_MIN_LETTERS and hangul > latin:
            return cls.SCRIPT_LANGUAGES["hangul"]
        return None

    @classmethod
    def native_hook_settings(cls) -> Dict[str, Any]:
        """네이티브 도구에도 감독의 중단·개입 경계를 유지한다."""
        root = Path(__file__).resolve().parents[2]
        return {"hooks": {"PreToolUse": [{
            "matcher": "|".join(cls.EAGER_BUILTIN_TOOLS),
            "hooks": [{"type": "command", "command": f'"{sys.executable}" "{root / "backend/base/supervision_hook.py"}"',
                       "timeout": 230}],
        }], "PostToolUse": [{
            "matcher": "Edit|Write|MultiEdit",
            "hooks": [{"type": "command", "command": f'"{sys.executable}" "{root / "backend/base/supervision_hook.py"}" --post',
                       "timeout": 12}],
        }]}}

    # ================= 세션 =================

    def _turn_settings(self) -> Dict[str, Any]:
        """`--settings` JSON = 네이티브 훅 + (판정되면) 이 턴 발화 언어. resume 세션에도 CLI 가
        settings_sync 로 블록을 다시 주입한다(2026-10-20 실측, 세션 aa56fe43)."""
        settings = self.native_hook_settings()
        language = self.output_language_for(getattr(self, "_turn_message", ""))
        if language:
            settings["language"] = language
        return settings

    @classmethod
    def tool_policy_fingerprint(cls) -> str:
        """도구 집합·정책의 지문 — EAGER/DISALLOWED 목록 + TOOL_POLICY 본문의 md5 앞 8자."""
        blob = ("|".join(cls.EAGER_TOOLS) + "||" + "|".join(cls.DISALLOWED_TOOLS) + "||" + cls.TOOL_POLICY
                + "||hook:supervision"
                + "||repair-owner-only:" + cls.REPAIR_COMMAND_TOOL
                + "||shell-door:" + cls.shell_door() + ":" + hashlib.md5(cls.BODY_SHELL_POLICY.encode("utf-8")).hexdigest()[:6]
                # 2026-10-20: 설정 소스 없음·자동 기억 차단. resume 세션은 첫 요청의 시스템 프롬프트
                # 기록본과 옛 instructions attachment 를 압축 전까지 재생하므로 키를 갈아 fresh 로 보낸다.
                + "||setting-sources:none;auto-memory:off")
        return hashlib.md5(blob.encode("utf-8")).hexdigest()[:8]

    def _get_session_key(self) -> str:
        """세션 키에 도구 정책 지문을 붙인다 (codex 의 시스템 프롬프트 해시와 같은 선례).

        이유(2026-09-04, ep2811 실측): `--tools` 로 ToolSearch 를 없애고 TOOL_POLICY 에서 그 지시를
        지운 뒤에도, resume 된 세션은 옛 트랜스크립트(ToolSearch 를 시키던 정책 + 실제 ToolSearch
        호출들)를 다시 재생해 첫 왕복을 존재하지 않는 도구 호출로 날렸다. 시스템 프롬프트는 매 턴
        다시 실리지만 **습관은 트랜스크립트에 산다**. 도구 집합·정책이 바뀌면 키가 바뀌어 옛
        세션이 안 잡히고 자동으로 fresh 가 된다. 옛 키 잔재는 CliSessionStore.clear_agent 의
        `키#…` 접두 스윕이 '새 대화' 때 함께 지운다.
        """
        base = super()._get_session_key()
        return f"{base}#{self.tool_policy_fingerprint()}"

    # ================= 명령 조립 =================

    def _build_command(
        self,
        mcp_config_path: Optional[str] = None,
        stream: bool = False,
        resume_session_id: Optional[str] = None,
        system_prompt_file: Optional[str] = None,
        tools_mode: Optional[str] = None,
    ) -> List[str]:
        """공통 CLI 인자 구성 (유저 프롬프트는 stdin 으로 간다).

        tools_mode(2026-08-21, 원샷 다이어트): None=평소(eager 내장 도구+MCP) / "none"=`--tools ""`
        (도구 스키마 0 — 원샷 텍스트 호출) / "read"=`--tools Read`(원샷이 이미지를 봐야 할 때만).
        실측: 같은 한 줄 질문이 평소 29.5K 컨텍스트·$0.30, 도구 없음 3.9K·$0.04.

        일반 대화는 디스크에 저장해 --resume으로 이어간다. 원샷처럼
        disable_session_persistence가 설정된 호출은 CLI의 디스크 저장도 막는다.

        --allowed-tools 는 권한(permission)이고 스키마 로드가 아니다 — CLI 2.1.205~258 실측:
        allowed 만 주면 내장 36개+ToolSearch 가 eager, MCP 두 도구는 deferred 라 매 에피소드 첫
        왕복이 ToolSearch 였다. `--tools EAGER_BUILTIN_TOOLS` 로 내장을 좁히면(2026-09-04) ToolSearch
        가 사라지고 MCP 도구가 init 부터 뜬다. 그래서 TOOL_POLICY 는 "곧장 호출"이라고 말한다.
        """
        if getattr(self, 'execution_profile', '') == 'coding':
            from .coding_profile import claude_command
            return claude_command(self, stream, system_prompt_file)
        cmd = [
            self._binary_path,
            "--print",
            "--output-format", "stream-json" if stream else "json",
            # 비대화 모드에서 권한 프롬프트로 멈추지 않도록 — MCP 호출은 indiebizOS 자체 게이트
            "--permission-mode", "bypassPermissions",
        ]
        persist_session = not getattr(self, "disable_session_persistence", False)
        if not persist_session:
            cmd += ["--no-session-persistence"]
        supervisor_role = getattr(self, "agent_role", "execution") == "consciousness"
        response_repair = getattr(self, "restricted_response_repair", False)
        from research_context import library_only
        research_library = library_only()
        from repair_context import active as repair_active
        repair_mode = bool(repair_active())
        repair_executor = repair_mode and not (supervisor_role or response_repair or research_library)
        if repair_executor and not tools_mode:
            cmd += ["--strict-mcp-config"]
            cmd += ["--tools", "", "--allowed-tools", ",".join(
                    [t for t in self.EAGER_TOOLS if t.startswith("mcp__indiebizos__")]
                    + [self.REPAIR_COMMAND_TOOL]),
                    "--disallowed-tools", ",".join(self.EAGER_BUILTIN_TOOLS)]
        elif research_library and not response_repair:
            names = [t for t in self.EAGER_TOOLS if t.startswith("mcp__indiebizos__")]
            cmd += ["--tools", "", "--allowed-tools", ",".join(names),
                    "--disallowed-tools", ",".join(t for t in self.EAGER_TOOLS if t not in names)]
        elif response_repair:
            cmd += ["--tools", "", "--allowed-tools", "mcp__indiebizos__supervision",
                    "--disallowed-tools", ",".join(t for t in self.EAGER_TOOLS if t != "mcp__indiebizos__supervision")]
        elif supervisor_role:
            cmd += ["--tools", "Read", "--allowed-tools", "Read,mcp__indiebizos__supervision",
                    "--disallowed-tools", ",".join(t for t in self.EAGER_TOOLS if t not in ("Read", "mcp__indiebizos__supervision"))]
        elif tools_mode == "none":
            cmd += ["--tools", ""]                  # 원샷: 도구 스키마 0
        elif tools_mode == "read":
            cmd += ["--tools", "Read"]              # 원샷+이미지: 파일 읽기만
        # 설정 소스는 전 분기 공통으로 비운다 — user/project/local 설정 파일과 cwd 조상의 CLAUDE.md·
        # .claude/rules·CLAUDE.local.md 를 읽지 않는다. 모델·권한·도구는 인자로 명시되고, 감독 훅은
        # `--settings`(명령줄 층, 소스 목록과 별개)로 그대로 산다(2026-10-20 탐침 A/B/C).
        # 원샷 다이어트(08-21: 조상 지침 ~3.4K, 8.5K→5.1K)의 전제가 EXECUTE 에도 성립한다 — 실측으로
        # cwd 상위 Desktop/AI/CLAUDE.md(5,070자, 하네스 전용 뷰)가 프로젝트 에이전트·시스템 AI 첫 턴에
        # 실렸다(docs/AGENT_INSTRUCTION_LEAK_AUDIT_2026_10_20.md R2). 자동 기억은 이 플래그로 안 빠진다
        # → _build_env 의 CLAUDE_CODE_DISABLE_AUTO_MEMORY.
        cmd += ["--setting-sources", ""]
        if not (tools_mode or supervisor_role or response_repair or repair_mode or research_library):
            body_shell = self._body_shell()
            keep = lambda name: not (body_shell and name in self.NATIVE_SHELL_TOOLS)
            cmd += [
                # 내장 도구 집합 자체를 좁힌다 → ToolSearch 소멸 + MCP eager (위 docstring)
                "--tools", ",".join(t for t in self.EAGER_BUILTIN_TOOLS if keep(t)),
                # 권한: 내장 + MCP IBL 브리지 (+ 몸의 셸)
                "--allowed-tools", ",".join([t for t in self.EAGER_TOOLS if keep(t)]
                                            + ([self.REPAIR_COMMAND_TOOL] if body_shell else [])),
                # 명시 차단: indiebizOS UI와 연결되지 않은 도구 (AskUserQuestion 등)
                "--disallowed-tools", ",".join(self.DISALLOWED_TOOLS
                                               + ([] if keep("Bash") else list(self.NATIVE_SHELL_TOOLS))),
                # 네이티브 호출도 감독 경계에 연결한다 + 이 턴 발화 언어를 CLI 자체 스위치로(L84-3)
                "--settings", json.dumps(self._turn_settings(), ensure_ascii=False),
            ]

        # allowed-tools is permission, not an MCP schema allowlist. Explicitly
        # hide this server tool wherever /ibl/command would reject the role.
        normal_executor = not (tools_mode or supervisor_role or response_repair or repair_mode or research_library)
        if not (repair_executor or normal_executor and self._body_shell()) or tools_mode:
            if "--disallowed-tools" in cmd:
                index = cmd.index("--disallowed-tools") + 1
                cmd[index] += "," + self.REPAIR_COMMAND_TOOL
            else:
                cmd += ["--disallowed-tools", self.REPAIR_COMMAND_TOOL]

        # stream-json 출력은 verbose 필수
        if stream:
            cmd += ["--verbose"]

        # 세션 이어가기 (Claude Code가 자기 과거 도구 호출·plan·파일 편집 이력을 봄)
        if resume_session_id and persist_session:
            cmd += ["--resume", resume_session_id]

        if self.model:
            cmd += ["--model", self.model]

        # 시스템 프롬프트 + Claude Code 전용 도구 정책(차단 네이티브 → IBL 등가물 안내).
        # ★파일 경로로 넘긴다(--append-system-prompt-file): 윈도우 명령줄 상한(32,767자)에
        #  ~62K 시스템 프롬프트를 인자로 실으면 [WinError 206]로 실행 자체가 실패한다. 파일
        #  생성이 실패했을 때만 인자 방식으로 폴백(맥 등 상한 큰 OS는 어느 쪽이든 무해).
        if system_prompt_file:
            cmd += ["--append-system-prompt-file", system_prompt_file]
        else:
            cmd += ["--append-system-prompt",
                    (self.system_prompt or "") + ("" if tools_mode or supervisor_role else self.tool_policy())]

        # MCP 브리지 (IBL execute_ibl 등) — 도구 없는 원샷은 브리지도 안 세운다(프로세스 기동 비용)
        if mcp_config_path and tools_mode is None:
            cmd += ["--mcp-config", mcp_config_path]

        return cmd

    def _reset_turn_state(self) -> None:
        super()._reset_turn_state()
        self._response_ids = set()

    def _observe_response(self, msg: Dict) -> None:
        """assistant는 내용 블록별로 여러 번 온다. 응답 ID로 계수하고 비용 내역을 보존한다."""
        response_id = msg.get("id")
        seen = getattr(self, "_response_ids", None)
        if seen is None:
            self._response_ids = seen = set()
        if not response_id or response_id not in seen:
            self._note_model_round(msg.get("model"))
            if response_id:
                seen.add(response_id)
        if response_id:
            try:
                from .base import normalize_usage
                from episode_logger import notify_response_snapshot
                usage = normalize_usage(msg.get("usage"))
                if usage is not None:
                    callback = getattr(self, "usage_snapshot_callback", None)
                    if callback:
                        callback(response_id, usage)
                    notify_response_snapshot(self.CLI_DISPLAY, msg.get("model") or self.model or "",
                                             response_id, usage,
                                             [b.get("type", "") for b in msg.get("content", [])])
            except Exception:
                pass  # 관측 실패가 실행·스트림을 바꾸지 않는다.

    # ================= 이벤트 번역 =================

    def _stream_error_text(self, event: Dict) -> Optional[str]:
        if event.get("type") == "result" and event.get("is_error"):
            return str(event.get("result") or "")
        return None

    def _translate_stream_event(
        self, event: Dict, accumulated_text: str, start_time: float
    ) -> List[tuple]:
        """Claude Code stream-json 이벤트 → indiebizOS provider 이벤트 형식 변환.

        Returns:
            [(event_dict, new_accumulated_text_or_None), ...]
        """
        out: List[tuple] = []
        etype = event.get("type")

        if etype == "assistant":
            msg = event.get("message") or {}
            self._observe_response(msg)
            if not event.get("parent_tool_use_id") and msg.get("model"):
                self._main_model = msg["model"]
            # 라운드별 컨텍스트 크기 추적 — 매 assistant 라운드의 입력 컨텍스트
            # (in+cache_read+cache_create)를 갱신해 *마지막* 라운드 값을 남긴다.
            # result 이벤트의 usage 는 라운드 누적이라 세션 크기를 7배 부풀린다(버그).
            # 마지막 라운드 컨텍스트 = 다음 --resume 에서 재생될 트랜스크립트 크기 근사.
            _u = msg.get("usage") or {}
            if _u:
                self._last_context_size = (
                    int(_u.get("input_tokens") or 0)
                    + int(_u.get("cache_read_input_tokens") or 0)
                    + int(_u.get("cache_creation_input_tokens") or 0)
                )
            # 마지막 턴의 stop_reason 포착 (2026-08-29 ⑫) — max_tokens 절단이 종전엔
            # 여기서 버려져 침묵했다(실측 ep2307: 서로 다른 두 세대가 같은 ~11K자에서
            # 문장 중간 절단, 표지 없음 → GoalEval 재실행이 전체 재작성→재절단 루프).
            if msg.get("stop_reason"):
                self._last_stop_reason = msg.get("stop_reason")
            for block in msg.get("content", []):
                btype = block.get("type")
                if btype == "text":
                    text = block.get("text", "")
                    if text:
                        out.append(({"type": "text", "content": text}, accumulated_text + text))
                        accumulated_text = accumulated_text + text
                elif btype == "tool_use":
                    tool_name = block.get("name", "")
                    tool_input = block.get("input", {})
                    self._log_tool_use(tool_name, tool_input)
                    out.append((
                        {
                            "type": "tool_start",
                            "id": block.get("id", ""),
                            "name": tool_name,
                            "input": tool_input,
                        },
                        None,
                    ))
                elif btype == "thinking":
                    # Anthropic 표준: {"type":"thinking","thinking":"...","signature":"..."}
                    _t = (
                        block.get("thinking")
                        or block.get("text")
                        or block.get("content")
                        or ""
                    )
                    if isinstance(_t, list):
                        _t = " ".join(
                            (c.get("text", "") if isinstance(c, dict) else str(c))
                            for c in _t
                        )
                    _t_str = str(_t).strip()
                    if not _t_str and block.get("signature"):
                        # signature만 있고 텍스트 비어있음 = Anthropic 안전 정책으로 redact됨
                        # (특히 opus는 thinking 텍스트가 거의 항상 redact됨)
                        # 사실 발생 자체는 회고에 의미 있으므로 명확한 마커로 기록.
                        _t_str = "[extended_thinking — 텍스트 redacted (Anthropic 안전 정책), signature만 보존됨]"
                    out.append((
                        {"type": "thinking", "content": _t_str},
                        None,
                    ))
                elif btype == "redacted_thinking":
                    out.append((
                        {"type": "thinking", "content": "[redacted_thinking — 안전 정책으로 감춰짐]"},
                        None,
                    ))

        elif etype == "user":
            # tool_result blocks (Claude Code가 자기 도구 호출한 결과)
            msg = event.get("message") or {}
            for block in msg.get("content", []):
                if block.get("type") != "tool_result":
                    continue
                result_content = block.get("content", "")
                if isinstance(result_content, list):
                    result_text = " ".join(
                        c.get("text", "") for c in result_content
                        if isinstance(c, dict) and c.get("type") == "text"
                    )
                else:
                    result_text = str(result_content)
                is_error = bool(block.get("is_error"))
                # MCP가 덧붙인 실행 상황은 결과가 아니다 — 여기서 갈라 결과만 흘린다(2026-11-14).
                # 안 가르면 결과를 JSON으로 읽는 소비자(경험 증류·지도 봉투)가 조용히 전부 놓친다.
                from situation_delivery import split_result
                result_text, delivery = split_result(result_text)
                self._log_tool_result(result_text, is_error)
                out.append((
                    {
                        "type": "tool_result",
                        "id": block.get("tool_use_id", ""),  # start↔result 페어링 키
                        "name": "",  # stream-json의 tool_result에는 name 없음
                        "result": result_text,
                        "is_error": is_error,
                        **({"situation_delivery_id": delivery["delivery_id"]}
                           if delivery and delivery.get("delivery_id") else {}),
                    },
                    None,
                ))

            # Native background receipts are structured protocol data, not tool prose.
            receipt = event.get("tool_use_result")
            if (isinstance(receipt, dict) and isinstance(receipt.get("backgroundTaskId"), str)
                    and receipt["backgroundTaskId"]):
                out.append(({"type": "task_started", "id": receipt["backgroundTaskId"]}, None))

        elif etype == "system" and event.get("subtype") in {
            "task_started", "task_progress", "task_notification"
        }:
            if isinstance(event.get("task_id"), str) and event["task_id"]:
                kind = "task_finished" if event["subtype"] == "task_notification" else event["subtype"]
                out.append(({"type": kind, "id": event["task_id"]}, None))

        elif etype == "system" and event.get("subtype") == "compact_boundary":
            # 턴 안 압축 사건(창은 _build_env 의 CLAUDE_CODE_AUTO_COMPACT_WINDOW) — 세기만 한다.
            meta = event.get("compact_metadata") or {}
            self._note_compaction({k: meta.get(k) for k in ("trigger", "pre_tokens", "post_tokens") if meta.get(k) is not None})

        elif etype == "result":
            final_text = event.get("result") or accumulated_text
            latency_ms = (time.time() - start_time) * 1000
            usage = event.get("usage") or {}
            input_tokens = int(usage.get("input_tokens") or 0)
            output_tokens = int(usage.get("output_tokens") or 0)
            # 캐시 통계 — prefix 분리 작업의 실효성 측정.
            # cache_read = 캐시 hit으로 즉시 처리된 input (저렴, 빠름)
            # cache_create = 새로 캐시에 쓰인 input (write 비용)
            cache_read = int(usage.get("cache_read_input_tokens") or 0)
            cache_create = int(usage.get("cache_creation_input_tokens") or 0)
            # _last_context_size 는 assistant 라운드별로 갱신됨(마지막 라운드 = 세션 크기).
            # result.usage 는 라운드 누적이라 *세션 크기*로는 쓰면 안 되지만, 턴 원장이
            # 원하는 것이 바로 그 누적(이 턴의 모델 소요 합)이다.
            # ★2026-09-06 실측: 여기가 cache_read·cache_create 를 안 넘겨 Claude Code 턴의
            # [턴비용]·해마 avg_tokens·turn_budget 고정물이 캐시분을 못 봤다 — 16일치
            # 캐시 읽기 13.99억 토큰(전체 비용의 95%)이 원장에 0 으로 남았고, 토큰
            # 선택압이 가장 큰 비용을 못 본 채 돌았다. Anthropic 은 input_tokens 에 캐시분이
            # 빠져 있으므로 원장의 input 은 전체 프롬프트(=input+cache_read+cache_create)로
            # 적어 다른 벤더와 같은 뜻으로 맞춘다(providers/anthropic.py 와 같은 규약).
            self.metrics.record_usage(latency_ms, usage)   # 규약은 base.normalize_usage 한 곳
            self._learn_context_window(event.get("modelUsage"))
            err_flag = " (error)" if event.get("is_error") else ""
            cache_info = (f" cache_read={cache_read} cache_create={cache_create}"
                          if (cache_read or cache_create) else "")
            self._log(
                f"result{err_flag} {latency_ms:.0f}ms "
                f"in={input_tokens} out={output_tokens}{cache_info}"
            )

            if event.get("is_error"):
                if isinstance(final_text, str) and ("Not logged in" in final_text or "/login" in final_text):
                    out.append((
                        {
                            "type": "error",
                            "content": (
                                "Claude Code 인증 필요. 터미널에서 한 번 실행:\n"
                                f"  '{self._binary_path}' setup-token"
                            ),
                        },
                        None,
                    ))
                else:
                    out.append(({"type": "error", "content": f"Claude Code 응답 오류: {final_text}"}, None))
            else:
                _truncated = self._last_stop_reason == "max_tokens"
                _fin = {"type": "final", "content": self._finalize_text((final_text or "").strip())}
                if _truncated:
                    _fin["truncated_output"] = True
                out.append((_fin, None))

        return out
