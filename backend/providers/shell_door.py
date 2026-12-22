"""셸의 문 — CLI 실행자의 셸을 자기 것 대신 몸의 셸(`run_command`)로 준다.

문을 몸으로 두는 까닭은 둘이다. 명령을 몸이 쥐어 오래 도는 명령이 모델을 붙잡지 않고
(docs/BODY_HELD_COMMANDS_DESIGN_2026_11_17.md 4.6), 프로그램 원천에 쓰지 못하는 경계가 명령에 씌워진다
(docs/SHELL_WRITE_BOUNDARY_DESIGN_2026_12_23.md). 실행자가 자기 셸을 직접 띄우면 둘 다 지나친다.
고르는 곳: data/world_pulse_config.json 의 {"executor": {"<SHELL_DOOR_KEY>": "native"}}.
"""
import json

BODY_SHELL_USAGE = (
    "명령은 사용자의 셸 환경(그 셸의 PATH와 내보낸 변수)에서 돌고, cwd로 위치를 정한다(호출 사이에 cd·변수는 이어지지 않는다). "
    "timeout(초, 기본 60·최대 300) 안에 끝나면 출력이 그대로 오고, 끝나지 않으면 명령을 계속 돌린 채 "
    "task_ref와 그때까지의 출력, signs(시작 뒤 초·마지막 출력 뒤 초·쓴 CPU 초·살아 있는 프로세스·입력 통로 "
    "상태)가 온다. 그 뒤는 `[self:task]{op:\"wait\"|\"status\"|\"cancel\", ref:task_ref}`로 기다리거나 본다. "
    "명령의 입력 통로는 닫혀 있다 — 입력을 주고받을 프로세스는 mode:\"session\"으로 시작한다. "
    "셸은 indiebizOS 의 프로그램 원천(backend·scripts·도구 패키지·어휘 원천·frontend)에 쓰지 못한다 — 그 파일은 편집 도구로 고친다."
)


class BodyShell:
    """CLI 프로바이더에 섞는 문. 도구 표면을 바꾸는 일은 각 프로바이더의 명령 조립이 한다."""
    SHELL_DOOR_KEY = ""
    BODY_SHELL_TOOL = "mcp__indiebizos__run_command"
    BODY_SHELL_POLICY = ""

    @classmethod
    def shell_door(cls) -> str:
        """'body' 또는 'native'. 설정 파일이 없거나 읽히지 않으면 'body'."""
        try:
            from world_pulse import PULSE_CONFIG_PATH
            raw = json.loads(PULSE_CONFIG_PATH.read_text(encoding="utf-8"))
            value = (raw.get("executor") or {}).get(cls.SHELL_DOOR_KEY)
        except (OSError, ValueError, ImportError):
            value = None
        return "native" if value == "native" else "body"

    def _body_shell(self) -> bool:
        """이 턴의 실행자가 몸의 셸을 쓰는가 — 문이 'body'이고, 몸의 셸이 기대는 감독 작업대가 이 턴에 있다."""
        if self.shell_door() != "body" or getattr(self, "agent_role", "execution") == "consciousness":
            return False
        # 도구 표면이 따로 정해진 턴(응답 보완·코딩 프로필·자료실 전용 조사)은 그 표면을 따른다.
        if getattr(self, "restricted_response_repair", False) or getattr(self, "execution_profile", "") == "coding":
            return False
        from research_context import library_only
        if library_only():
            return False
        agent = getattr(self, "agent_id", None)
        if not agent:
            return False
        from supervision_bus import current as supervisor_current
        return bool(supervisor_current(agent, self._current_task_id()))

    def tool_policy(self) -> str:
        policy = self.TOOL_POLICY
        return policy + self.BODY_SHELL_POLICY if policy and self._body_shell() else policy


def door_of(binding):
    """이 턴 실행자의 문. 턴이나 실행자를 모르면 Claude Code 의 설정을 따른다."""
    provider = getattr(getattr(getattr(binding, "runner", None), "ai", None), "_provider", None)
    if isinstance(provider, BodyShell):
        return provider.shell_door()
    from .claude_code import ClaudeCodeProvider
    return ClaudeCodeProvider.shell_door()
