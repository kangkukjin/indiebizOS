"""음성대화 전용 '대화' 프로젝트 (2026-12-09 사용자 결정).

음성대화는 열어 둔 대화창이 아니라 이 몸의 '대화' 프로젝트에서 한다. 음성 연결을 열 때마다 그
프로젝트 에이전트의 새 세션을 열어, 끊겼다 다시 이어도 실행 문맥이 무한히 자라지 않게 한다.
이어지는 것은 보통의 기억(심층기억·일화)이고, 새 음성 연결에는 직전 세션의 마지막 말 4개만 건넨다.
PC 와 폰은 각자 자기 몸의 '대화' 프로젝트를 쓴다(폰은 userdata 프로젝트 — 앱 갱신에 남는다).
"""
from pathlib import Path

PROJECT = "대화"
AGENT = "대화"
CARRY = 4
_ROLE = (
    "당신은 사용자와 음성으로 대화하는 상대다. 음성 인터페이스가 사용자의 말을 받아 넘겨 주고, "
    "당신의 답은 음성으로 읽혀 사용자에게 전해진다. 필요한 일은 보통처럼 처리하고, 답은 귀로 듣기 "
    "좋게 짧고 자연스럽게 한다."
)


def _agent_entry():
    return {"id": "agent_001", "name": AGENT, "type": "internal", "active": True, "ibl_only": True,
            "allowed_nodes": [], "role": "", "channels": [],
            "role_description": "음성대화 상대 — 말로 나누는 대화를 받아 필요한 일을 처리한다"}


def ensure(pm):
    """'대화' 프로젝트와 그 에이전트를 보장한다(멱등). 반환: (project_id, agent_id)."""
    from project_manager import agent_settings, save_agent_settings
    path = pm.get_project_path(PROJECT)
    registered = any(p.get("id") == PROJECT for p in pm.list_projects() if isinstance(p, dict))
    if not registered:
        if path.exists():
            raise ValueError(f"'{PROJECT}' 폴더가 프로젝트로 등록되어 있지 않습니다.")
        pm.create_project(PROJECT)
        data = agent_settings(path)
        data["agents"] = [_agent_entry()]
        save_agent_settings(path, data)
        role = path / f"agent_{AGENT}_role.txt"
        if not role.exists():
            role.write_text(_ROLE, encoding="utf-8")
    agents = [a for a in (agent_settings(path).get("agents") or []) if a.get("active", True)]
    if not agents:
        raise ValueError(f"'{PROJECT}' 프로젝트에 쓸 수 있는 에이전트가 없습니다.")
    chosen = next((a for a in agents if a.get("name") == AGENT), agents[0])
    return PROJECT, str(chosen.get("id") or chosen.get("name"))


def open_session(pm):
    """음성 연결 하나를 위한 새 세션을 연다. 아무 말도 없이 끝난 빈 세션은 다시 쓴다."""
    import chat_session_service as service
    project_id, agent_id = ensure(pm)
    service.project_manager = service.project_manager or pm
    store, _ = service.store_for("agent", project_id, agent_id)
    return {"target": "agent", "project_id": project_id, "agent_id": agent_id,
            "session": store.create(reuse_empty=True)}


def is_voice_store(store):
    return Path(store.path).parent.name == PROJECT


def carried(store, sid, messages):
    """새 세션이 아직 비었으면 직전 세션의 마지막 말로 CARRY 개까지 채운다(오래된 것이 앞)."""
    need = CARRY - len(messages)
    if need <= 0 or not is_voice_store(store):
        return messages
    # 최근에 바뀐 세션부터 — 빈 세션(옛 기록용 세션·말 없이 끝난 세션)은 건너뛴다.
    for row in store.list():
        if row["id"] == sid:
            continue
        older = store.history(row["id"], limit=CARRY)["messages"]
        usable = [m for m in older if m["role"] in ("user", "assistant") and isinstance(m.get("content"), str)]
        if usable:
            return usable[-need:] + messages
    return messages
