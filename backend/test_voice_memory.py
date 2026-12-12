import json

import boot_paths  # noqa: F401
import pytest

import voice_memory
from voice_message import delegated_message


def decide(choice, mode="read", save=None, records=None):
    message = delegated_message("그날 부산에 가기로 했어. 기억해 줘.",
                                "사용자 모임은 7월 9일이야.\nAI 호텔비는 20만 원이에요.")
    def ask(prompt, **kwargs):
        assert "호텔비" not in str(json.loads(prompt)["user_units"])
        if mode == "write":
            assert "호텔비" not in prompt
        return json.dumps(choice, ensure_ascii=False)
    return voice_memory._decide(mode, message, records or [], ask, save, lambda: False)


def test_conflict_and_unverified_quotes():
    rows = [{"source": "old.md", "content": "모임 7월 9일"}, {"source": "new.md", "content": "모임 7월 10일"}]
    pick = {"op": "conflict", "hits": [{"id": i, "quote": r["content"]} for i, r in enumerate(rows, 1)]}
    reply = decide(pick, records=rows)["final"]
    assert all(r["content"] in reply and r["source"] in reply for r in rows) and reply.count("?") == 1
    pick["hits"][1]["quote"] = "7월 11일"
    assert decide(pick, records=rows) is None


def test_save_grounded_note_only_after_receipt():
    saved = []
    def save(content, *_):
        saved.append(content)
        return False
    note = "7월 9일 모임 당일 부산에 가기로 함."
    choice = {"op": "save", "ids": [1, 2], "note": note, "category": "중요날짜", "node": "모임"}
    assert decide(choice, save=save) is None and not saved
    assert decide(choice, "write", save) == {"error": "기록의 저장을 확인하지 못했어요."}
    assert saved == [note]
    choice["ids"] = [4]
    assert decide(choice, "write", save) is None and len(saved) == 1


@pytest.mark.parametrize("note", [None, "  ", "글" * 351, "모임은 7월 10일 부산에서 열림."])
def test_unusable_or_unsupported_note_passes_before_writing(note):
    choice = {"op": "save", "ids": [1, 2], "note": note, "category": "중요날짜", "node": "모임"}
    assert decide(choice, "write", lambda *_: pytest.fail("invalid write")) is None


def test_member_turn_cross_session_and_isolation(tmp_path, monkeypatch):
    import consciousness_agent
    import member_bridge
    import member_home
    from member_runner import MemberRunner
    from member_session import MemberSessionManager, MemberSession
    import member_session
    monkeypatch.setattr(member_session, '_base', lambda: tmp_path)
    monkeypatch.setattr(member_bridge, 'connected', lambda _: False)
    monkeypatch.setattr(member_bridge, 'home_served', lambda _: True)
    monkeypatch.setattr(MemberSession, '_ensure_runner', lambda self: pytest.fail("full runner"))
    monkeypatch.setattr(MemberRunner, 'member_role_provider', lambda *a: object())
    manager = MemberSessionManager(tmp_path)
    def model(provider, prompt, **kwargs):
        data = json.loads(prompt)
        if data['requested_operation'] == 'write':
            return '{"op":"save","ids":[1],"note":"독서모임 예정일은 7월 9일.","category":"중요날짜","node":"모임"}'
        text = data['records'][0]['content']
        return json.dumps({'op':'read','hits':[{'id':1,'quote':text}]})
    monkeypatch.setattr(consciousness_agent, 'call_oneshot_provider', model)
    def turn(mode, msg, sid):
        r = manager.turn('one','device', 4,'test',msg, local_task_id=sid,voice_memory=mode)
        assert r["success"] and r["memory_saved"], r
        return r["response"]
    speech = '어 그러니까 독서모임은 7월 9일로 예정하고 있어. 기억해 줘.'
    assert '독서모임 예정일은 7월 9일.' in turn('write', speech, 'first')
    manager.close('one', 'device')
    assert '7월 9일' in turn('read','독서모임이 며칠이지?', 'next')
    recall = {"op": "memory_recall", "task_id": "next"}
    memories = member_home.execute("one", recall, tmp_path)["memories"]
    assert [r["content"] for r in memories] == ["독서모임 예정일은 7월 9일."]
    prior = member_home.execute("one", {**recall, "task_id": "first"}, tmp_path)["history"]
    assert prior[0]["content"] == speech
    assert member_home.execute("two", recall, tmp_path)["memories"] == []
    assert len(member_home.execute("one", recall, tmp_path)["history"]) == 2


def test_owner_uses_agent_memory_and_existing_project_notes(tmp_path, monkeypatch):
    import consciousness_agent
    from distill_memory_adapters import memory_modules
    db, _ = memory_modules()
    # The embedding projection is independent of this test's temporary canonical DB.
    monkeypatch.setattr(db, "_index_one", lambda *a: True)
    folder = tmp_path / "대화"
    notes = folder / "outputs"
    notes.mkdir(parents=True)
    (notes / "날짜.md").write_text("공연은 8월 4일", encoding="utf-8")
    def model(prompt, **kwargs):
        data = json.loads(prompt)
        if data["requested_operation"] == "write":
            return '{"op":"save","ids":[1],"note":"기차는 8월 5일 출발 예정.","category":"중요날짜","node":"여행"}'
        assert any("공연은" in r["content"] for r in data["records"])
        r = next(r for r in data["records"] if "기차는" in r["content"])
        return json.dumps({"op":"read","hits":[{"id":r["id"],"quote":r["content"]}]})
    monkeypatch.setattr(consciousness_agent, "oneshot_ai_call", model)
    def turn(mode, msg, task):
        return voice_memory.owner(mode, msg, folder, 'agent_001', task, [], lambda:False)
    original = "음, 기차는 8월 5일에 출발할 예정이야."
    note = "기차는 8월 5일 출발 예정."
    assert note in turn("write", original + " 기억해 둬.", "first")["final"]
    assert "8월 5일" in turn("read","기차가 언제지?","second")["final"]
    assert db.count(str(folder), "agent_001") == 1 and db.count(str(folder), "agent_002") == 0
    row = db.list_all(db._get_db_path(str(folder), "agent_001"))[0]
    record = db.read(str(folder), "agent_001", row["id"], touch=False)
    assert record["content"] == note
    assert json.loads(record["source_ref"])["evidence"][0]["text"] == original
