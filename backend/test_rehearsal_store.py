"""끝난 예행 문답은 프로젝트 대화 DB 에 남지 않는다 — 대화 DB 를 직접 읽는 턴이 예행의 답을 지난 대화로 읽지 않게."""
import boot_paths  # noqa: F401
import sqlite3
from types import SimpleNamespace

import conversation_sessions as sessions
import rehearsal_store
import task_workers
from conversation_db import ConversationDB


def project_db(tmp_path, name="p"):
    folder = tmp_path / "projects" / name
    folder.mkdir(parents=True)
    return folder / "conversations.db"


def raw(path, sql, args=()):
    """에이전트가 셸 sqlite3 로 읽을 때와 같은, 표지를 모르는 읽기."""
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def rehearsal_turn(db, path, question, answer, *, task_id, session="new", finish=True):
    """예행 턴 하나를 대화 저장소의 실제 함수로 남긴다. 돌려주는 값 = (세션 id, 닫는 함수)."""
    user, agent = db.get_or_create_agent("user", "human"), db.get_or_create_agent("agent", "ai_agent")
    owner = "rehearsal:" + sessions.pair_owner(user, agent)
    opened = sessions.open_turn(str(path), "messages", owner, session=session)
    sid = opened[1].session_id
    fresh = sessions.rehearsal_session(str(path), opened[1])
    db.create_task(task_id, "user@gui", "rehearsal", question, "agent")
    db.save_message(user, agent, question, contact_type="rehearsal", rehearsal_session=fresh)
    scope = sessions.owned_turn(str(path), "messages", owner, task_id, opened)
    scope.__enter__()
    sessions.record_event({"type": "handoff.started", "message": question})

    def close():
        scope.__exit__(None, None, None)
        db.save_message(agent, user, answer, contact_type="rehearsal", rehearsal_session=fresh)
        db.complete_task(task_id, answer)

    if finish:
        close()
    return sid, close


def test_store_lives_outside_the_project_folder(tmp_path):
    path = project_db(tmp_path)
    assert rehearsal_store.store_path(path) == (tmp_path / "data" / "rehearsal_store" / "p.db").resolve()
    assert rehearsal_store.store_path(tmp_path / "conversations.db") is None          # 프로젝트 대화 DB 의 꼴이 아니다
    assert rehearsal_store.settle(tmp_path / "conversations.db") == {
        "messages": 0, "tasks": 0, "conversation_events": 0, "sessions": 0}


def test_finished_rehearsal_text_leaves_the_conversation_db(tmp_path):
    path = project_db(tmp_path)
    db = ConversationDB(str(path))
    user, agent = db.get_or_create_agent("user", "human"), db.get_or_create_agent("agent", "ai_agent")
    db.save_message(user, agent, "실제 질문: 필터 모델은 A100", contact_type="gui")
    db.save_message(agent, user, "실제 답", contact_type="gui")
    sid, _ = rehearsal_turn(db, path, "예행 질문: 필터 모델을 알려줘", "예행 답: 모델은 A100", task_id="t1")
    assert raw(path, "SELECT COUNT(*) FROM messages WHERE content LIKE '%예행%'")[0][0] == 2   # 고치기 전의 모습

    moved = rehearsal_store.settle(path)

    assert moved["messages"] == 2 and moved["tasks"] == 1 and moved["conversation_events"] >= 1 and moved["sessions"] >= 1
    # 표지를 모르는 읽기에 예행의 글이 하나도 걸리지 않는다 — 메시지·작업·턴 이벤트·세션 제목 어디에서도.
    assert [r[0] for r in raw(path, "SELECT content FROM messages ORDER BY id")] == ["실제 질문: 필터 모델은 A100", "실제 답"]
    assert raw(path, "SELECT COUNT(*) FROM tasks")[0][0] == 0
    assert raw(path, "SELECT COUNT(*) FROM conversation_events WHERE session_id=?", (sid,))[0][0] == 0
    assert raw(path, "SELECT title FROM conversation_sessions WHERE id=?", (sid,))[0][0] == rehearsal_store.NEUTRAL_TITLE
    for table in ("messages", "tasks", "conversation_events", "conversation_sessions", "conversation_turns"):
        dump = " ".join(str(row) for row in raw(path, f"SELECT * FROM {table}"))
        assert "예행 질문" not in dump and "예행 답" not in dump, table
    # 세션과 턴의 뼈대는 남아 있다(이어 가기에 필요하다).
    assert raw(path, "SELECT state FROM conversation_turns WHERE session_id=?", (sid,)) == [("completed",)]
    # 글은 보관소에 있고, 예행을 읽는 길로는 그대로 읽힌다.
    store = rehearsal_store.store_path(path)
    assert raw(store, "SELECT COUNT(*) FROM messages")[0][0] == 2
    assert raw(store, "SELECT title FROM conversation_sessions WHERE id=?", (sid,))[0][0].startswith("예행 질문")
    task = rehearsal_store.archived_task(path, "t1")
    assert task["status"] == "completed" and task["result"] == "예행 답: 모델은 A100"
    history = ConversationDB(str(path)).get_history_for_ai(agent, user, rehearsal=True, rehearsal_session=sid)
    assert [m["role"] for m in history] == ["user", "assistant"] and "예행 답: 모델은 A100" in history[1]["content"]
    # 실제 대화의 이력에는 섞이지 않는다.
    assert "예행" not in str(ConversationDB(str(path)).get_history_for_ai(agent, user))
    # 다시 돌려도 같다.
    assert not any(rehearsal_store.settle(path).values())
    assert raw(store, "SELECT COUNT(*) FROM messages")[0][0] == 2


def test_running_rehearsal_turn_is_left_alone(tmp_path):
    path = project_db(tmp_path)
    db = ConversationDB(str(path))
    done, _ = rehearsal_turn(db, path, "끝난 예행 질문", "끝난 예행 답", task_id="done")
    running, close = rehearsal_turn(db, path, "도는 예행 질문", "도는 예행 답", task_id="run", finish=False)

    moved = rehearsal_store.settle(path)

    assert moved["messages"] == 2 and moved["tasks"] == 1                       # 끝난 것만 옮겨졌다
    left = [r[0] for r in raw(path, "SELECT content FROM messages")]
    assert left == ["도는 예행 질문"]
    assert raw(path, "SELECT status FROM tasks WHERE task_id='run'") == [("pending",)]
    assert raw(path, "SELECT title FROM conversation_sessions WHERE id=?", (running,))[0][0] != rehearsal_store.NEUTRAL_TITLE
    close()
    moved = rehearsal_store.settle(path)
    assert moved["messages"] == 2 and moved["tasks"] == 1 and raw(path, "SELECT COUNT(*) FROM messages")[0][0] == 0
    assert rehearsal_store.archived_task(path, "run")["result"] == "도는 예행 답"


def test_sessionless_rehearsal_messages_wait_while_any_rehearsal_runs(tmp_path):
    path = project_db(tmp_path)
    db = ConversationDB(str(path))
    user, agent = db.get_or_create_agent("user", "human"), db.get_or_create_agent("agent", "ai_agent")
    db.save_message(user, agent, "세션 없는 예행 문답", contact_type="rehearsal")
    _, close = rehearsal_turn(db, path, "도는 예행 질문", "도는 예행 답", task_id="run", finish=False)
    rehearsal_store.settle(path)
    assert ("세션 없는 예행 문답",) in raw(path, "SELECT content FROM messages")   # 도는 턴의 것일 수 있어 남긴다
    close()
    rehearsal_store.settle(path)
    assert raw(path, "SELECT COUNT(*) FROM messages")[0][0] == 0


def test_real_conversation_is_never_moved(tmp_path):
    path = project_db(tmp_path)
    db = ConversationDB(str(path))
    user, agent = db.get_or_create_agent("user", "human"), db.get_or_create_agent("agent", "ai_agent")
    owner = sessions.pair_owner(user, agent)
    opened = sessions.open_turn(str(path), "messages", owner)
    db.create_task("real", "user@gui", "gui", "실제 요청", "agent")
    db.save_message(user, agent, "실제 요청", contact_type="gui")
    with sessions.owned_turn(str(path), "messages", owner, "real", opened):
        sessions.record_event({"type": "handoff.started", "message": "실제 요청"})
    db.save_message(agent, user, "실제 응답", contact_type="gui")
    db.complete_task("real", "실제 응답")
    before = {t: raw(path, f"SELECT * FROM {t}") for t in ("messages", "tasks", "conversation_events", "conversation_sessions")}

    assert not any(rehearsal_store.settle(path).values())

    assert before == {t: raw(path, f"SELECT * FROM {t}") for t in before}
    assert not rehearsal_store.store_path(path).exists()                        # 옮길 것이 없으면 보관소도 만들지 않는다


def test_rehearsal_commands_leave_no_text_and_still_continue(tmp_path, monkeypatch):
    """명령 입구를 지난 예행: 턴이 끝나면 글이 대화 DB 에 없고, 같은 예행 대화를 이으면 앞선 문답이 이력에 온다."""
    import api_agents as api
    import delegation_tasks
    from episode_logger import EpisodeLogger
    path = project_db(tmp_path)
    monkeypatch.setattr(api, "project_manager", SimpleNamespace(get_project_path=lambda _: path.parent))
    monkeypatch.setattr(delegation_tasks, "get_base_path", lambda: str(tmp_path))
    monkeypatch.setattr(task_workers, "dispatch", lambda *args: None)
    monkeypatch.setattr(EpisodeLogger, "start_episode", lambda *a, **kw: None)
    monkeypatch.setattr(EpisodeLogger, "end_episode", lambda: None)
    seen = []

    def cognitive(command, history, **kwargs):
        # 예행 에이전트가 대화 DB 를 직접 읽는 것과 같은 읽기 — 앞선 예행의 글이 보이면 안 된다.
        visible = " ".join(r[0] for r in raw(path, "SELECT content FROM messages"))
        seen.append((command, [row["content"] for row in history], visible))
        yield {"type": "final", "content": command + " 답"}

    runner = SimpleNamespace(config={"id": "a", "name": "agent"}, cognitive_stream=cognitive, ai=object())
    monkeypatch.setattr(api, "agent_runners", {"p": {"a": {"runner": runner}}})

    def send(command, **fields):
        return api.send_agent_command("p", "a", api.AgentCommand(command=command, origin="training", **fields))

    old = send("기존 예행 문답")
    first = send("독립 과제 하나", session="new")
    assert raw(path, "SELECT COUNT(*) FROM messages")[0][0] == 0                 # 턴이 끝나면 대화 DB 에 예행 글이 없다
    second = send("독립 과제 둘", session="new")
    assert seen[2][1] == [] and "독립 과제 하나" not in seen[2][2] and "기존 예행" not in seen[2][2]
    again = send("하나의 후속", session=first["session_id"])
    assert again["session_id"] == first["session_id"]
    assert any(t.endswith("독립 과제 하나") for t in seen[3][1]) and "독립 과제 하나 답" in seen[3][1]
    assert not any("과제 둘" in t or "기존 예행" in t for t in seen[3][1])
    later = send("기존 예행 대화의 후속")
    assert later["session_id"] == old["session_id"]
    assert any("기존 예행 문답" in t for t in seen[4][1]) and not any("독립 과제" in t for t in seen[4][1])
    assert raw(path, "SELECT COUNT(*) FROM messages")[0][0] == 0 and raw(path, "SELECT COUNT(*) FROM tasks")[0][0] == 0
    store = rehearsal_store.store_path(path)
    grouped = dict(raw(store, "SELECT session_id, COUNT(*) FROM messages GROUP BY session_id"))
    assert grouped == {None: 4, first["session_id"]: 4, second["session_id"]: 2}
    # 끝난 예행 작업의 접수증은 보관소에서 답을 찾는다.
    task_id = raw(store, "SELECT task_id FROM tasks WHERE original_request='독립 과제 둘'")[0][0]
    view = delegation_tasks.task_view("p", task_id)
    assert view["state"] == "succeeded" and view["result"] == "독립 과제 둘 답"
    # 실제 명령은 전과 같이 대화 DB 에 남는다.
    api.send_agent_command("p", "a", api.AgentCommand(command="실제 명령"))
    assert [r[0] for r in raw(path, "SELECT content FROM messages ORDER BY id")] == ["실제 명령", "실제 명령 답"]
