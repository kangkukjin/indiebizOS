"""도구 호출 읽기/쓰기 분류(_classify_call)·읽기 셸 판별 — 의식 감독이 쓴다.

처음(2026-09-02)에는 자기반성 게이트(should_self_reflect) 시험이었다. 반성 턴은 2026-09-12 에
호출이 빠졌고(43e4c5c89) 게이트는 2026-12-10 지웠다. 게이트가 쓰던 분류기만 남아 여기서 시험한다.
"""
import boot_paths  # noqa: F401
import cognitive_trace as ct


def _rc(cmd, result="ok"):
    return {"name": "run_command", "input": {"command": cmd}, "result": result, "is_error": False}


def _ibl(code, result='{"success": true, "items": [1]}'):
    return {"name": "mcp__indiebizos__execute_ibl", "input": {"code": code}, "result": result, "is_error": False}


def _fake_safety(monkeypatch, table):
    monkeypatch.setattr(ct, "_ibl_safety_map", lambda: table)


def test_shell_read_only_recognizer():
    ok = ct.shell_command_is_read_only
    assert ok("cd /x && git status")
    assert ok("git log --oneline -5 | head -3")
    assert ok("grep -rn 'foo' backend | wc -l")
    assert ok("sed -n 200,230p a.py")
    assert ok("DBF=1 ls -la")
    assert ok("sqlite3 a.db 'select count(*) from t'")
    assert not ok("git commit -m x")
    assert not ok("echo hi > out.txt")
    assert not ok("sed -i 's/a/b/' f")
    assert not ok("find . -name '*.pyc' -delete")
    assert not ok("python3 -c 'import x'")
    assert not ok("cat a | xargs rm")
    assert not ok("sqlite3 a.db 'delete from t'")
    assert not ok("")


def _kind(tc):
    return ct._classify_call(tc, ct._ibl_safety_map(), {})


def test_write_action_is_write(monkeypatch):
    _fake_safety(monkeypatch, {("self", "read"): True, ("self", "write"): False})
    kind, why = _kind(_ibl("[self:write]{path: \"a\", content: \"b\"}"))
    assert kind == "write" and "self:write" in why


def test_unregistered_action_is_conservative(monkeypatch):
    _fake_safety(monkeypatch, {})
    kind, why = _kind(_ibl("[limbs:whatever]{}"))
    assert kind == "write" and "limbs:whatever" in why


def test_read_shell_and_unknown_shell(monkeypatch):
    _fake_safety(monkeypatch, {})
    assert _kind(_rc("git status"))[0] == "read"
    kind, why = _kind(_rc("python3 -c 'print(1)'"))
    assert kind == "unknown" and "셸 분류 불가" in why


def test_file_write_tool_is_write():
    kind, why = _kind({"name": "Edit", "input": {}, "result": "ok", "is_error": False})
    assert kind == "write" and "파일 변경" in why


if __name__ == "__main__":
    import pytest as _pytest
    raise SystemExit(_pytest.main([__file__, "-q"]))
