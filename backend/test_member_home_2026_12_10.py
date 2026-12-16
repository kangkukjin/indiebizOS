"""회원의 허브 쪽 자리(member_home, 2026-12-10) — 대화창 회원의 파일과 기억은 허브의 회원 폴더에 쌓이고,
그 폴더 밖으로는 나가지 않는다."""
import boot_paths  # noqa: F401
import base64
import os
import threading
from types import SimpleNamespace

import pytest
import principal as P
import member_home as MH
import member_bridge
import member_runtime as MR
import member_session

TALK = {"device_id": "talk-dev", "approved": True, "env": {"client": "talk"}, "member_pc": {"enabled": True}}


def run(base, command, member="mem-1", **kw):
    return MH.execute(member, command, base, **kw)


def test_files_stay_inside_the_members_folder(tmp_path):
    assert run(tmp_path, {"op": "write", "path": "notes/a.txt", "content": "하나"})["saved"] is True
    assert (tmp_path / "data/member_home/mem-1/files/notes/a.txt").read_text(encoding="utf-8") == "하나"
    read = run(tmp_path, {"op": "read", "path": "notes/a.txt"})
    assert read["content"] == "하나" and read["path"] == "notes/a.txt" and str(tmp_path) not in str(read)
    outside = tmp_path / "owner.txt"
    outside.write_text("주인 것", encoding="utf-8")
    for bad in (str(outside), "../../../../owner.txt", "notes/../../../../../owner.txt", "/etc/hosts", "C:\\Windows\\win.ini"):
        for op in ("read", "list", "file_find", "mkdir"):
            assert run(tmp_path, {"op": op, "path": bad})["success"] is False, (op, bad)
        assert run(tmp_path, {"op": "write", "path": bad, "content": "x"})["success"] is False, bad
        assert run(tmp_path, {"op": "file_move", "path": "notes/a.txt", "dest": bad})["success"] is False, bad
    assert outside.read_text(encoding="utf-8") == "주인 것"
    # 폴더 안의 링크가 밖을 가리켜도 따라가지 않는다
    os.symlink(outside, tmp_path / "data/member_home/mem-1/files/link.txt")
    assert run(tmp_path, {"op": "read", "path": "link.txt"})["success"] is False
    assert run(tmp_path, {"op": "write", "path": "link.txt", "content": "덮기"})["success"] is False
    assert all(row["name"] != "owner.txt" for row in run(tmp_path, {"op": "file_find", "path": "."})["items"])
    # 다른 회원의 폴더는 다른 자리다
    assert run(tmp_path, {"op": "read", "path": "notes/a.txt"}, member="mem-2")["success"] is False


def test_file_operations_and_write_conditions(tmp_path):
    first = run(tmp_path, {"op": "write", "path": "a.txt", "content": "one two", "expected_hash": "missing"})
    assert run(tmp_path, {"op": "write", "path": "a.txt", "content": "x", "expected_hash": "missing"})["error_type"] == "conflict"
    assert run(tmp_path, {"op": "write", "path": "a.txt", "content": "x", "expected_hash": "0" * 64})["error_type"] == "conflict"
    assert run(tmp_path, {"op": "write", "path": "a.txt", "content": "one two two", "expected_hash": first["sha256"]})["saved"]
    assert run(tmp_path, {"op": "file_edit", "path": "a.txt", "old_string": "two", "new_string": "2"})["error_type"] == "match"
    assert run(tmp_path, {"op": "file_edit", "path": "a.txt", "old_string": "one", "new_string": "1"})["saved"]
    assert run(tmp_path, {"op": "read", "path": "a.txt"})["content"] == "1 two two"
    binary = base64.b64encode(b"%PDF\x00\xff").decode()
    assert run(tmp_path, {"op": "write", "path": "papers/p.pdf", "encoding": "base64", "content": binary})["size"] == 6
    assert run(tmp_path, {"op": "read", "path": "papers/p.pdf", "encoding": "base64"})["content"] == binary
    assert run(tmp_path, {"op": "read", "path": "papers/p.pdf"})["error_type"] == "text_required"
    listed = run(tmp_path, {"op": "list", "path": ".", "hash": True})["files"]
    assert {row["name"]: row["dir"] for row in listed} == {"a.txt": False, "papers": True}
    assert next(row for row in listed if row["dir"])["sha256"] is None
    assert [r["path"] for r in run(tmp_path, {"op": "file_find", "path": ".", "pattern": "*.pdf"})["items"]] == ["papers/p.pdf"]
    assert run(tmp_path, {"op": "grep", "path": ".", "pattern": "two"})["items"][0] == {"path": "a.txt", "line": 1, "text": "1 two two"}
    assert run(tmp_path, {"op": "file_move", "path": "a.txt", "dest": "papers/p.pdf"})["error_type"] == "exists"
    assert run(tmp_path, {"op": "file_move", "path": "a.txt", "dest": "kept/b.txt"})["path"] == "kept/b.txt"
    assert run(tmp_path, {"op": "write", "path": "big.bin", "content": "x" * 200}, quota=100)["error_type"] == "quota"
    for op in ("shell", "script", "media", "location", "screen"):
        assert run(tmp_path, {"op": op})["error_type"] == "no_body", op     # 허브에서 회원 프로그램을 돌리지 않는다
    shown = MH.listing("mem-1", tmp_path)
    assert {row["path"] for row in shown["files"]} == {"kept/b.txt", "papers/p.pdf"} and shown["usage_bytes"] == 15
    assert MH.file_path("mem-1", "papers/p.pdf", tmp_path).read_bytes() == b"%PDF\x00\xff"
    with pytest.raises(ValueError):
        MH.file_path("mem-1", "../../../owner.txt", tmp_path)
    # 허브 경로가 링크를 거쳐도 회원에게 보이는 경로는 폴더 안의 상대 경로다(실측: /var → /private/var)
    os.symlink(tmp_path, tmp_path.parent / (tmp_path.name + "-link"))
    linked = tmp_path.parent / (tmp_path.name + "-link")
    assert {row["path"] for row in MH.listing("mem-1", linked)["files"]} == {"kept/b.txt", "papers/p.pdf"}
    assert run(linked, {"op": "list", "path": "kept"})["files"][0]["path"] == "kept/b.txt"


def test_memory_accumulates_across_conversations(tmp_path):
    def save(identifier, task, **record):
        return run(tmp_path, {"op": "memory_save", "task_id": task, "record": {"id": identifier, **record}})
    assert save("t1", "talk-1", user="나는 청주에 산다", assistant="알겠습니다", episode={"success": True})["saved"]
    assert save("t2", "talk-1", user="날씨는?", assistant="맑습니다", episode={})["saved"]
    assert save("t1:memory:0", "talk-1", content="나는 청주에 산다")["saved"]
    assert save("t2:memory:0", "talk-1", content="나는 청주에 산다")["saved"]          # 같은 문장은 한 번만 쌓인다
    assert save("t3:memory:0", "talk-1", content="보고서는 한 장으로 받는 것을 좋아한다")["saved"]
    same = run(tmp_path, {"op": "memory_recall", "task_id": "talk-1", "query": "오늘 날씨"})
    assert [m["content"] for m in same["history"]] == ["나는 청주에 산다", "알겠습니다", "날씨는?", "맑습니다"]
    assert same["earlier_conversations"] == [] and same["files_available"] and not same["shell_available"]
    fresh = run(tmp_path, {"op": "memory_recall", "task_id": "talk-2", "query": "청주에 맛집 있나"})
    assert fresh["history"] == []                                   # 새 대화의 문맥은 비어 있지만
    assert fresh["memories"][0]["content"] == "나는 청주에 산다" and len(fresh["memories"]) == 2   # 기억은 따라온다
    assert [row["user"] for row in fresh["earlier_conversations"]] == ["나는 청주에 산다", "날씨는?"]
    assert run(tmp_path, {"op": "memory_recall", "task_id": "talk-2", "query": ""}, member="mem-2")["memories"] == []


def test_recall_shows_what_was_recorded_earlier(tmp_path):
    """기록해 두라고 한 것을 나중에 물으면(2026-12-10 아버지 제사) — 새 대화의 턴도 회원 폴더에 무엇이 있는지와
    기억이 언제 한 말인지를 처음부터 받는다. 다른 대화의 최근 말 6개 밖으로 밀려난 뒤에도."""
    import time
    assert run(tmp_path, {"op": "write", "path": "일정/가족행사.md", "content": "| 2026-12-19 | 아버지 제사 |"})["saved"]
    assert run(tmp_path, {"op": "write", "path": ".x.tmp", "content": "쓰는 중"})["saved"]
    run(tmp_path, {"op": "memory_save", "task_id": "talk-1", "record": {"id": "t1:memory:0", "content": "이번 달 19일은 아버지 제사야."}})
    for n in range(8):                                              # 그 뒤로 다른 말이 여덟 번 오갔다
        run(tmp_path, {"op": "memory_save", "task_id": f"talk-{n + 2}", "record": {"id": f"n{n}", "user": "라디오 틀어줘", "assistant": "틀었습니다"}})
    fresh = run(tmp_path, {"op": "memory_recall", "task_id": "talk-99", "query": "아버지 제삿날이 언제지?"})
    today = time.strftime("%Y-%m-%d")
    assert fresh["files"] == [{"path": "일정/가족행사.md", "modified": today}] and fresh["files_count"] == 1
    assert fresh["memories"] == [{"id": "t1:memory:0", "content": "이번 달 19일은 아버지 제사야.", "when": today}]
    assert all("제사" not in row["user"] for row in fresh["earlier_conversations"])
    for n in range(MH.FILES_SHOWN + 5):
        run(tmp_path, {"op": "write", "path": f"많음/{n}.txt", "content": "x"})
    many = run(tmp_path, {"op": "memory_recall", "task_id": "talk-99", "query": ""})
    assert len(many["files"]) == MH.FILES_SHOWN and many["files_count"] == MH.FILES_SHOWN + 6
    assert run(tmp_path, {"op": "memory_recall", "task_id": "t", "query": ""}, member="mem-2")["files"] == []


def test_past_conversations_list_and_open(tmp_path):
    """'지난 대화'(2026-12-10): 대화마다 첫 질문·질문 수, 최근 대화부터 — 열면 질문과 답이 오래된 것부터."""
    assert MH.conversations("mem-1", tmp_path) == {"conversations": []}      # 기록 전에는 빈 목록(폴더를 만들지 않음)
    def save(identifier, task, user, assistant):
        run(tmp_path, {"op": "memory_save", "task_id": task, "record": {"id": identifier, "user": user, "assistant": assistant}})
    save("a1", "talk-a", "어제 코스피\n종가는?", "5,260입니다")
    save("a2", "talk-a", "코스닥은?", "724입니다")
    save("b1", "talk-b", "청주 날씨", "맑습니다")
    run(tmp_path, {"op": "memory_save", "task_id": "talk-b", "record": {"id": "b1:memory:0", "content": "청주에 산다"}})
    listed = MH.conversations("mem-1", tmp_path)["conversations"]
    assert [c["id"] for c in listed] == ["talk-b", "talk-a"]                  # 최근 대화부터
    assert listed[1]["title"] == "어제 코스피 종가는?" and listed[1]["count"] == 2 and listed[0]["count"] == 1
    opened = MH.conversation("mem-1", "talk-a", tmp_path)
    assert [(t["user"], t["assistant"]) for t in opened["turns"]] == [("어제 코스피\n종가는?", "5,260입니다"), ("코스닥은?", "724입니다")]
    assert MH.conversations("mem-2", tmp_path)["conversations"] == []        # 다른 회원의 대화는 보이지 않는다
    assert MH.conversation("mem-2", "talk-a", tmp_path)["turns"] == []


def test_uploads_land_in_the_members_uploads_folder(tmp_path):
    """대화창에서 올린 파일(2026-12-10)은 회원 폴더 uploads/<날짜>/ 에 — 같은 이름은 번호, 경로 문자는 지운다."""
    first = MH.save_upload("mem-1", "보고서.pdf", b"%PDF-1", tmp_path)
    second = MH.save_upload("mem-1", "보고서.pdf", b"%PDF-2", tmp_path)
    odd = MH.save_upload("mem-1", "../../owner/x:y.txt", b"hi", tmp_path)
    assert first["success"] and first["path"].startswith("uploads/") and first["path"].endswith("/보고서.pdf")
    assert second["path"].endswith("/보고서-2.pdf") and odd["path"].endswith("/x_y.txt")
    assert MH.file_path("mem-1", first["path"], tmp_path).read_bytes() == b"%PDF-1"
    assert not (tmp_path / "data/member_home/owner").exists()
    assert MH.save_upload("mem-1", "big.bin", b"x" * 10, tmp_path, quota=5)["error_type"] == "quota"


def test_talk_members_envelopes_land_in_the_hub_home(tmp_path, monkeypatch):
    import limb_keys
    monkeypatch.setattr(limb_keys, "get_by_device", lambda device: dict(TALK) if device == "talk-dev" else None)
    monkeypatch.setattr(member_bridge, "connected", lambda device: False)
    assert member_bridge.has_body("talk-dev") and not member_bridge.has_body("other-dev")
    monkeypatch.setattr(limb_keys, "get_by_device", lambda device: {**TALK, "revoked": True})
    assert not member_bridge.has_body("talk-dev")                   # 등록이 풀리면 자리도 닫힌다
    monkeypatch.setattr(limb_keys, "get_by_device", lambda device: dict(TALK) if device == "talk-dev" else None)
    events = []
    with P.narrow(P.member("mem-1", 4, "talk-dev"), "t"), MR.turn_scope(tmp_path / "turn", "talk-dev", "task", threading.Event(), {}) as state:
        state["audit_base"], state["on_event"], state["local_task_id"] = tmp_path, events.append, "talk-1"
        source = tmp_path / "made.bin"
        source.write_bytes(b"abc")
        receipt = member_bridge.deliver_file(source, "out/made.bin")
        assert receipt["saved"] and receipt["path"] == "out/made.bin"
        assert member_bridge.request({"op": "read", "path": "out/made.bin", "encoding": "base64"})["content"] == "YWJj"
        assert member_bridge.request({"op": "shell", "command": "id"})["error_type"] == "no_body"
        assert state["delivered_files"][0]["on"] == "hub_home" and events[0]["type"] == "delivered"
    assert (tmp_path / "data/member_home/mem-1/files/out/made.bin").read_bytes() == b"abc"
    with P.narrow(P.member("mem-1", 4, "other-dev"), "t"), MR.turn_scope(tmp_path / "turn2", "other-dev", "task", threading.Event(), {}):
        assert member_bridge.request({"op": "read", "path": "out/made.bin"})["error_type"] == "no_body"


def test_talk_turn_recalls_and_saves_in_the_hub_home(tmp_path, monkeypatch):
    """대화창 회원의 턴은 허브의 회원 폴더에서 기억을 받아 시작하고, 끝나면 대화와 지속 기억을 거기에 쌓는다."""
    import limb_keys
    monkeypatch.setattr(member_session, "_base", lambda: tmp_path)
    monkeypatch.setattr(limb_keys, "get_by_device", lambda device: dict(TALK))
    monkeypatch.setattr(member_bridge, "connected", lambda device: False)
    seen, kept = [], []

    def runner_for(session):
        def stream(message, history, **kwargs):
            seen.append({"memory": session.runner.config.get("_member_memory", ""), "history": list(history)})
            yield {"type": "final", "content": "답: " + message}
        def select(message, known=()):
            kept.append(list(known))
            return ["나는 청주에 산다"] if "청주" in message else []
        session.runner = SimpleNamespace(config={}, cognitive_stream=stream, select_local_memory=select)
    monkeypatch.setattr(member_session.MemberSession, "_ensure_runner", runner_for)
    manager = member_session.MemberSessionManager(tmp_path)
    first = manager.turn("mem-1", "talk-dev", 4, "회원", "나는 청주에 산다", local_task_id="talk-1")
    assert first["success"] and first["memory_saved"] is True
    manager.sessions.clear()                                        # 세션이 닫히고 허브가 다시 떠도
    second = manager.turn("mem-1", "talk-dev", 4, "회원", "맛집 추천해 줘", local_task_id="talk-2")
    assert second["success"]
    assert kept == [[], ["나는 청주에 산다"]]                        # 선별은 이미 보관된 기억을 받아 대조한다
    assert "나는 청주에 산다" in seen[1]["memory"] and "earlier_conversations" in seen[1]["memory"]
    assert "회원 작업 폴더" in seen[1]["memory"] and "files_in_member_folder" not in seen[1]["memory"]
    MH.execute("mem-1", {"op": "write", "path": "일정/가족행사.md", "content": "12-19 아버지 제사"}, tmp_path)
    third = manager.turn("mem-1", "talk-dev", 4, "회원", "하나 더", local_task_id="talk-2")
    assert third["success"] and [m["content"] for m in seen[2]["history"]][:2] == ["맛집 추천해 줘", "답: 맛집 추천해 줘"]
    assert '"files_in_member_folder": [{"path": "일정/가족행사.md"' in seen[2]["memory"]      # 적어 둔 파일이 턴에 보인다
    assert (tmp_path / "data/member_home/mem-1/memory.sqlite3").is_file()
