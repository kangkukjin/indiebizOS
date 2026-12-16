"""회원 턴도 주인 턴과 같은 턴 원장·인계 장치를 쓴다 — 다른 것은 누구의 저장소인가뿐이다.

설계: docs/ACTION_PREPARATION_DESIGN_2026_12_16.md §5.
과거 도구 이력을 시험이 손으로 넣지 않는다. 회원 세션 관리자의 실제 턴 → 공통 실행 경로(인계·상황 기록) →
회원 기기 봉투의 회신(효과 보고) → 턴 끝의 상황 기록 → 다음 턴의 복원 → provider 요청 경계를 그대로 지난다.
모델이 하는 일(도구 고르기와 답)만 바꿔 끼운다.
"""
import boot_paths  # noqa: F401
import json
import sqlite3
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
import associative_recall
import conversation_sessions as sessions
import episode_logger as el
import execution_situation
import limb_keys
import member_bridge
import member_home
import member_player
import member_runtime
import member_session
import principal
import thread_context as tc
from agent_pipeline import CognitivePipelineMixin
from cognitive_consciousness import CognitiveConsciousnessMixin
from cognitive_eval import CognitiveEvalMixin
from conversation_handoff import Handoff
from situation_delivery import PREFIX, expand_delivery, prepare

TALK = {"device_id": "talk-dev", "approved": True, "env": {"client": "talk"}, "member_pc": {"enabled": True}}


def _device(device):
    """대화창 회원 기기 둘과 자기 PC 에 기억을 두는 회원 기기 하나."""
    if device in ("talk-dev", "talk-dev-2"):
        return {**TALK, "device_id": device}
    return None


class Runner(CognitivePipelineMixin, CognitiveConsciousnessMixin, CognitiveEvalMixin):
    """공통 실행 경로는 실제 것이고 모델만 없다 — 본문(_cognitive_stream_body)을 시험이 준다."""

    def __init__(self, path, body):
        self.project_path = path
        self.body = body
        self.config = {"name": "클라이언트 담당 에이전트",
                       "_member": {"limits": {"hard_token_limit": None, "deadline_s": None}}}
        self.ai = SimpleNamespace(agent_id=None, project_path=str(path), _provider=None, tools=[])

    def _sync_execution_gear(self):
        pass

    _associate = associative_recall.stub()

    def _cognitive_stream_body(self, message, history, **kwargs):
        yield from self.body(message, history)

    def select_local_memory(self, *args):
        return []

    def _log(self, *args):
        pass

    def _after_response_async(self, *args, **kwargs):
        pass


@pytest.fixture
def hub(tmp_path, monkeypatch):
    previous = tc.snapshot()
    tc.clear_all_context()
    monkeypatch.setenv("INDIEBIZ_BASE_PATH", str(tmp_path))
    monkeypatch.setattr(member_session, "_base", lambda: tmp_path)
    monkeypatch.setattr(limb_keys, "get_by_device", _device)
    monkeypatch.setattr(member_bridge, "connected", lambda device: device == "pc-dev")
    monkeypatch.setattr(el, "_extract_and_save_summary", lambda *a, **kw: None)
    monkeypatch.setattr("world_pulse._load_config", lambda: {"conscious_supervisor": {"tick_s": 1000}})
    monkeypatch.setattr("agent_pipeline._reload_gate_notice", lambda: "")
    player = {"reply": {"success": True, "playing": True}, "sent": []}
    monkeypatch.setattr(member_player, "request",
                        lambda device, command: player["sent"].append((device, command)) or dict(player["reply"]))
    manager = member_session.MemberSessionManager(tmp_path)
    bodies = []

    def ensure(session):
        session.dir.mkdir(parents=True, exist_ok=True)
        session.runner = Runner(session.dir, lambda message, history: bodies.pop(0)(message, history))
    monkeypatch.setattr(member_session.MemberSession, "_ensure_runner", ensure)

    def turn(body, message="요청", *, member="mem-1", device="talk-dev", chat="chat-1", **kwargs):
        if body:
            bodies.append(body)
        return manager.turn(member, device, 4, "회원", message, local_task_id=chat, **kwargs)
    try:
        yield SimpleNamespace(tmp=tmp_path, manager=manager, turn=turn, player=player, bodies=bodies)
    finally:
        el.EpisodeLogger.end_episode()
        tc.restore(previous)


def play(name="아침 노래"):
    """실행자가 재생 도구 하나를 부르고 답한다. 재생 봉투는 회원 기기의 재생기까지 실제 경로로 간다."""
    def body(message, history):
        command = {"op": "media", "action": "play", "url": "/m/talk/play/x", "name": name}
        yield {"type": "tool_start", "id": "c1", "name": "execute_ibl", "input": command}
        result = execution_situation.run_tool("execute_ibl", command, lambda: member_bridge.request(command))
        yield {"type": "tool_result", "id": "c1", "name": "execute_ibl", "result": json.dumps(result, ensure_ascii=False)}
        yield {"type": "final", "content": "틀었어요."}
    return body


def look(seen):
    """실행자의 첫 모델 요청이 받는 것을 그대로 읽는다(요청 글과 provider 경계의 상황 전달)."""
    def body(message, history):
        messages = [{"role": "user", "content": message}]
        delivery = prepare(messages, SimpleNamespace(agent_role="execution"))
        payload = None
        if delivery:
            text = messages[-1]["content"]
            assert text.startswith(PREFIX)
            payload = expand_delivery(json.loads(text[len(PREFIX):]))
        seen.append({"message": message, "raw": json.dumps(messages, ensure_ascii=False),
                     "binding": sessions.current(), "observations": (payload or {}).get("observations", []),
                     "references": [row for row in (payload or {}).get("observations", []) if "origin" in row]})
        yield {"type": "final", "content": "확인했어요."}
    return body


def effects(view):
    return [row["latest"]["value"] for row in view["references"]
            if row["latest"]["subject"].get("kind") == "operation_effect"]


def rows(path, sql, *args):
    with sqlite3.connect(path) as conn:
        return conn.execute(sql, args).fetchall()


# ── 턴 원장: 원문 표를 따로 두는 저장소 ─────────────────────────────────────

def test_a_store_without_a_message_table_keeps_turns_and_leaves_the_members_tables_alone(tmp_path):
    path = member_home.database("mem-1", tmp_path)
    with member_home._db(path.parent) as conn:
        conn.execute("INSERT INTO conversations VALUES(?,?,?,?,?)", ("t0", "물음", "답", 1.0, "chat-1"))
        before = [r[1] for r in conn.execute("PRAGMA table_info(conversations)")]
    store = sessions.SessionStore(path, None, "member:mem-1")
    sid = store.named("talk-dev\nchat-1", "첫 물음")["id"]
    assert store.named("talk-dev\nchat-1")["id"] == sid               # 같은 대화 번호는 같은 세션
    assert store.named("talk-dev\nchat-2")["id"] != sid
    assert sessions.SessionStore(path, None, "member:other").named("talk-dev\nchat-1")["id"] != sid
    binding = store.begin_request(sid, turn_id="a" * 32)[0]
    assert binding.turn_id == "a" * 32 and binding.owner == "member:mem-1"
    with pytest.raises(ValueError):
        store.begin_request(sid, turn_id="b" * 32)                    # 한 대화에 실행 중인 턴은 하나
    store.finish(binding, "completed")
    with pytest.raises(ValueError):
        store.begin_request(sid, turn_id="a" * 32)                    # 쓰인 턴 번호를 다시 쓰지 않는다
    with member_home._db(path.parent) as conn:
        # 회원 기억의 표는 그대로다 — 회원 접수 원장은 이 표에 자리 순서로 넣는다.
        assert [r[1] for r in conn.execute("PRAGMA table_info(conversations)")] == before
        conn.execute("INSERT OR IGNORE INTO conversations VALUES(?,?,?,?,?)", ("t1", "물음", "답", 2.0, "chat-1"))
        assert conn.execute("SELECT count(*) FROM talk_answers").fetchone()[0] == 2


# ── 회원 턴 = 회원 자신의 저장소에 열린 대화 턴 ─────────────────────────────

def test_a_member_turn_is_a_conversation_turn_in_that_members_own_store(hub):
    seen = []
    result = hub.turn(look(seen), "오늘 뭐 하지")
    assert result["success"], result
    binding = seen[0]["binding"]
    path = member_home.database("mem-1", hub.tmp)
    assert binding and Path(binding.db_path) == path and binding.owner == "member:mem-1"
    assert rows(path, "SELECT state FROM conversation_turns WHERE id=?", binding.turn_id) == [("completed",)]
    assert rows(path, "SELECT turn_id FROM conversation_task_links WHERE task_id=?", result["task_id"]) == [(binding.turn_id,)]
    kinds = [r[0] for r in rows(path, "SELECT json_extract(payload,'$.type') FROM conversation_events WHERE turn_id=? ORDER BY id",
                                binding.turn_id)]
    assert kinds[0] == "handoff.started" and {"handoff.finished", "handoff.situation"} <= set(kinds)
    assert sessions.current() is None                                  # 턴 밖으로 새지 않는다
    # 대화가 바뀌면 세션이 바뀐다. 다른 회원은 저장소가 다르다.
    hub.turn(look(seen), chat="chat-2")
    hub.turn(look(seen), member="mem-2", device="talk-dev-2")
    assert seen[1]["binding"].session_id != binding.session_id and seen[1]["binding"].db_path == binding.db_path
    assert Path(seen[2]["binding"].db_path) == member_home.database("mem-2", hub.tmp) != path
    assert seen[2]["binding"].owner == "member:mem-2"


def test_the_surfaces_turn_number_is_the_journals_turn_number(hub):
    seen = []
    event = lambda value: None
    event.track_receipt, event.turn_id = True, "c" * 32
    hub.turn(look(seen), on_event=event)
    assert seen[0]["binding"].turn_id == "c" * 32


def test_a_member_whose_memory_lives_on_their_own_pc_has_no_turn_here(hub, monkeypatch):
    """기억이 자기 PC 에 있는 회원은 허브에 둘 자리가 없다 — 전처럼 대화 턴 없이 돈다."""
    seen = []
    monkeypatch.setattr(member_bridge, "request", lambda command, timeout=None: {
        "success": True, "saved": True, "history": [], "memories": []})
    result = hub.turn(look(seen), member="mem-3", device="pc-dev")
    assert result["success"] and seen[0]["binding"] is None
    assert not member_home.root("mem-3", hub.tmp).exists()


def test_failed_and_cancelled_turns_close_with_their_own_state(hub):
    def broken(message, history):
        raise RuntimeError("model disconnected")
        yield
    assert not hub.turn(broken)["success"]
    path = member_home.database("mem-1", hub.tmp)
    assert [r[0] for r in rows(path, "SELECT state FROM conversation_turns ORDER BY started_at")] == ["failed"]
    seen = []
    assert hub.turn(look(seen), "다시 해줘")["success"]               # 닫혔으므로 같은 대화의 다음 턴이 열린다
    # 끝내지 못한 턴은 완료 작업이 아니라 복구 관측으로 온다 — 주인 턴과 같은 글, 허브 경로는 없다.
    assert "[이전 실행의 복구 관측" in seen[0]["message"] and "[이번 사용자 요청]\n다시 해줘" in seen[0]["message"]
    assert str(hub.tmp) not in seen[0]["message"] and "memory.sqlite3" not in seen[0]["message"]


def test_the_talk_receipt_and_the_turn_journal_are_one_turn_in_one_store(hub, monkeypatch):
    """대화창 접수부터 실제로 지난다 — 접수 원장과 턴 원장이 같은 회원 저장소에서 같은 턴 번호로 만난다."""
    import member_talk
    from member_session import MemberSessionManager
    monkeypatch.setattr(MemberSessionManager, "instance", classmethod(lambda cls: hub.manager))
    monkeypatch.setattr(MemberSessionManager, "_instance", hub.manager)
    member_talk.TURNS.clear()
    rec = {"device_id": "talk-dev", "member_id": "mem-1", "alias": "회원", "key": "none"}
    seen = []
    def reporting(message, history):
        yield {"type": "text", "content": "먼저 "}
        yield {"type": "text", "content": "살펴볼게요."}
        yield {"type": "tool_start", "name": "read", "input": {"secret": "private"}}
        yield {"type": "tool_result", "name": "read", "result": "private"}
        yield {"type": "text", "content": "확인했어요."}
        yield from look(seen)(message, history)

    try:
        for index, text in enumerate(("안녕", "하나 더")):
            hub.bodies.append(look(seen) if index else reporting)
            receipt = member_talk.submit(rec, "mem-1", 4, "chat-1", "req-%d" % index, "digest-%d" % index, "",
                                         lambda: {"message": text, "files": [], "count": 0})
            row = member_talk.TURNS[receipt["turn_id"]]
            with member_talk.TURN_CHANGED:
                assert member_talk.TURN_CHANGED.wait_for(lambda: row["finished"] is not None, timeout=30)
            status = member_talk.state(rec, receipt["turn_id"], "chat-1")
            assert status["state"] == "completed" and status["response"] == "확인했어요.", status
            assert seen[index]["binding"].turn_id == receipt["turn_id"]
            assert status["interim"] == ([] if index else ["먼저 살펴볼게요."])
    finally:
        member_talk.TURNS.clear()
    path = member_home.database("mem-1", hub.tmp)
    import member_receipts
    history = member_receipts.history("mem-1", "chat-1")["turns"]
    assert history[0]["interim"] == ["먼저 살펴볼게요."] and "interim" not in history[1]
    assert rows(path, "SELECT state FROM talk_receipts ORDER BY seq") == [("completed",), ("completed",)]
    assert rows(path, "SELECT t.state FROM conversation_turns t JOIN talk_receipts r ON r.turn=t.id ORDER BY r.seq") == [
        ("completed",), ("completed",)]
    assert len({view["binding"].session_id for view in seen}) == 1     # 같은 기기·같은 대화 = 한 세션


# ── 효과 보고와 턴 사이 인계 ───────────────────────────────────────────────

def test_what_the_members_player_confirmed_reaches_the_next_turns_model_input(hub):
    assert hub.turn(play("아침 노래"), "노래 틀어줘")["success"]
    seen = []
    assert hub.turn(look(seen), "그거 꺼줘")["success"]
    found = effects(seen[0])
    assert len(found) == 1, seen[0]["references"]
    effect = found[0]
    assert effect["status"] == "confirmed" and effect["contract"] == "operation-effect/1"
    assert effect["resource"] == {"kind": "media_player", "id": "talk-dev"}
    assert effect["requested"] == {"operation": "play", "playing": True, "name": "아침 노래"}
    assert effect["actual"] == {"playing": True}
    row = next(r for r in seen[0]["references"] if r["latest"]["subject"].get("kind") == "operation_effect")
    assert row["origin"]["turn_state"] == "completed" and row["origin"]["turn_id"]
    assert "conflict" not in row and row["availability"] == "last_observed"
    # 회원 턴의 근거 저장소는 턴이 끝나면 지워진다 — 값만 가고, 열 수 없는 원문을 열 수 있다고 하지 않는다.
    assert row["latest"]["source_ref"] == {"availability": "unavailable"}
    # 회원 실행자가 열 수 없는 허브 경로를 출처로 대지 않는다.
    assert str(hub.tmp) not in seen[0]["raw"] and "memory.sqlite3" not in seen[0]["raw"]
    index = next(r for r in seen[0]["observations"] if r["latest"]["subject"].get("kind") == "completed_work_references")
    assert index["latest"]["value"]["included"] == 1 and index["latest"]["value"]["scope"] == "conversation"


def test_references_do_not_cross_conversations_devices_or_members(hub):
    assert hub.turn(play())["success"]
    seen = []
    hub.turn(look(seen), chat="chat-2")
    hub.turn(look(seen), member="mem-2", device="talk-dev-2")
    assert [effects(view) for view in seen] == [[], []]
    hub.turn(look(seen))
    assert len(effects(seen[2])) == 1                                  # 같은 회원·기기·대화에서만 이어진다


def test_a_reply_that_does_not_confirm_is_carried_as_unknown_or_mismatch_not_as_done(hub):
    hub.player["reply"] = {"success": False, "error_type": "result_unknown", "error": "아직 알리지 않았습니다"}
    hub.turn(play())
    hub.player["reply"] = {"success": True, "playing": False}
    hub.turn(play("둘째 노래"))
    seen = []
    hub.turn(look(seen))
    found = {e["requested"].get("name"): e for e in effects(seen[0])}
    assert found["아침 노래"]["status"] == "unknown" and found["아침 노래"]["reason"] == "result_unknown"
    assert found["아침 노래"]["actual"] == {}
    assert found["둘째 노래"]["status"] == "mismatch" and found["둘째 노래"]["actual"] == {"playing": False}


def test_a_turn_answered_without_the_executor_leaves_the_same_record(hub):
    """대화창의 직접 제어('노래 꺼줘')는 실행자를 거치지 않는다 — 그 효과도 같은 길로 다음 턴에 간다."""
    hub.player["reply"] = {"success": True, "playing": False}
    event = lambda value: None
    event.track_receipt, event.turn_id = True, "d" * 32
    result = hub.turn(None, "노래 꺼줘", on_event=event)
    assert result["success"] and result["response"] == "음악을 멈췄어요."
    assert hub.player["sent"] == [("talk-dev", {"op": "media", "action": "stop"})]
    path = member_home.database("mem-1", hub.tmp)
    kinds = [r[0] for r in rows(path, "SELECT json_extract(payload,'$.type') FROM conversation_events WHERE turn_id=? ORDER BY id",
                                "d" * 32)]
    assert kinds == ["handoff.started", "handoff.tool_start", "handoff.tool_result", "handoff.situation", "handoff.finished"]
    seen = []
    hub.turn(look(seen), "지금 뭐 나와?")
    found = effects(seen[0])
    assert [(e["requested"], e["actual"], e["status"]) for e in found] == [
        ({"operation": "stop", "playing": False}, {"playing": False}, "confirmed")]


def test_a_turn_whose_end_was_never_written_does_not_lock_the_conversation(hub):
    seen = []
    hub.turn(look(seen))
    path, binding = member_home.database("mem-1", hub.tmp), seen[0]["binding"]
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE conversation_turns SET state='running',finished_at=NULL WHERE id=?", (binding.turn_id,))
    assert hub.turn(look(seen))["success"]
    assert rows(path, "SELECT state FROM conversation_turns WHERE id=?", binding.turn_id) == [("interrupted",)]


# ── 재생 봉투의 효과 보고 ───────────────────────────────────────────────────

@pytest.mark.parametrize("command,reply,status,actual", [
    ({"action": "play", "name": "곡"}, {"success": True, "playing": True}, "confirmed", {"playing": True}),
    ({"action": "stop"}, {"success": True, "playing": False}, "confirmed", {"playing": False}),
    ({"action": "stop"}, {"success": True, "playing": True}, "mismatch", {"playing": True}),
    ({"action": "volume", "volume": 30}, {"success": True, "playing": True}, "confirmed", {"playing": True}),
    ({"action": "play"}, {"success": True}, "unknown", {}),
    ({"action": "play"}, {"success": False, "error_type": "no_body", "error": "닫혀 있음"}, "unknown", {}),
])
def test_media_reply_becomes_the_same_effect_contract_as_the_owners_player(command, reply, status, actual):
    from operation_effects import valid
    effect = member_bridge.media_effect({"op": "media", **command}, reply, "talk-dev")
    assert valid(effect) and effect["status"] == status and effect["actual"] == actual
    assert effect["resource"] == {"kind": "media_player", "id": "talk-dev"}
    assert effect["target"]["device_id"] == "talk-dev"


def test_asking_the_player_for_its_state_is_not_an_effect():
    assert member_bridge.media_effect({"op": "media", "action": "status"}, {"success": True, "playing": True}, "d") is None


def test_only_media_envelopes_get_an_effect_report(hub, monkeypatch):
    monkeypatch.setattr(member_home, "execute", lambda *a, **kw: {"success": True, "items": []})
    with principal.narrow(principal.member("mem-1", 4, "talk-dev"), "t"), member_runtime.turn_scope(
            hub.tmp / "turn", "talk-dev", "task", threading.Event(), {}) as state:
        state["audit_base"] = hub.tmp
        assert member_bridge.request({"op": "list", "path": "."}) == {"success": True, "items": []}
        played = member_bridge.request({"op": "media", "action": "play", "url": "u"})
    assert played["success"] and played["playing"] and played["observation"]["status"] == "confirmed"
