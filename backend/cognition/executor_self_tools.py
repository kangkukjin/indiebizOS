"""실행자 자기관리 도구 — 주인·회원 실행기가 함께 쓰는 단일 정의.

자기관리 도구는 이번 턴의 실행자 상태(문제공간차트·의식 통로·할일 판)에만 닿고
바깥 자원(파일·셸·네트워크·IBL 어휘)을 다루지 않는다. 그래서 역할과 무관하게
실행자라면 누구나 가진다. 주인 목록 = 이 목록 + 주인 몫, 회원 목록 = 이 목록 + 회원 몫.
새 자기관리 도구는 여기에만 더한다(회원 쪽을 따로 고치지 않는다).

넣지 않은 것과 이유:
- read_guide: 가이드 DB에 주인 시스템 내부 자료(코드 지도·수리 교리 등)가 있다. 회원 프롬프트는
  주인 교재를 일부러 숨긴다(MemberRunner._build_agent_prompt_split). 회원용 가이드 필터가 생기면 재검토.
- enter_plan_mode/exit_plan_mode: 주인 UI·프로젝트 폴더의 계획 파일에 결부돼 있다.
- ask_user_question: 두 실행기 모두 갖지만 계약이 다르다(주인=질문 UI, 회원=input_required로 턴 종료).
"""
import json

EXECUTOR_SELF_TOOLS = ("reframe", "todo_write")


def schemas() -> list:
    """자기관리 도구 스키마 목록(EXECUTOR_SELF_TOOLS 순서). 로드 실패는 숨기지 않는다."""
    from reframe import TOOL_SCHEMA
    from runtime_utils import get_installed_packages_root
    with open(get_installed_packages_root() / "tools" / "system_essentials" / "tool.json", encoding="utf-8") as f:
        essentials = {t.get("name"): t for t in json.load(f).get("tools", [])}
    found = {"reframe": dict(TOOL_SCHEMA), "todo_write": essentials.get("todo_write")}
    missing = [name for name in EXECUTOR_SELF_TOOLS if not found.get(name)]
    if missing:
        raise RuntimeError(f"자기관리 도구 스키마 없음: {missing}")
    return [found[name] for name in EXECUTOR_SELF_TOOLS]


def execute(tool_name: str, tool_input: dict, agent_id: str) -> str:
    """자기관리 도구 실행. agent_id 는 재규정 통로·차트의 키(공급자의 agent_id)와 같아야 한다."""
    if tool_name == "reframe":
        from reframe import execute_reframe
        return execute_reframe(tool_input, agent_id)
    if tool_name == "todo_write":
        # 순수 응답 표식(_ibl_user_action). 허브 상태에 쓰지 않는다 — 주인 채팅 스트림만 표식을 소비한다.
        from system_tools import execute_todo_write
        return execute_todo_write(tool_input, "")
    raise KeyError(tool_name)
