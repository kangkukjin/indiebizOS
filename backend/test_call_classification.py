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


def test_slice_and_clock_text_are_not_actions(monkeypatch):
    """숫자로 시작하는 `[0:3]`(슬라이스)·`[12:30]`(시각)은 문법상 호출이 아니다 — 읽기를 쓰기로 올리지 않는다.
    예전 패턴(`\\w+`)은 이것을 미등록 액션으로 보고 write 로 판정했다(감독 입력 발췌 23,842건 중 1,225건에 이 꼴)."""
    _fake_safety(monkeypatch, {("table", "take"): True, ("sense", "search"): True})
    assert _kind(_ibl("[table:take]{items: $x[0:3], n: 2}")) == ("read", "")
    assert _kind(_ibl('[sense:search]{query: "회의 [12:30] 일정"}')) == ("read", "")


def test_action_shaped_text_in_string_stays_conservative(monkeypatch):
    """파서가 펴지 못하는 문자열 안의 호출 머리 꼴은 그대로 액션 롤업(보수)이다 — 이름 꼴 수정이 이것까지 풀지 않는다."""
    _fake_safety(monkeypatch, {("sense", "search"): True, ("self", "write"): False})
    kind, why = _kind(_ibl('[sense:search]{query: "[self:write] 사용법"}'))
    assert kind == "write" and "self:write" in why
    kind, why = _kind(_ibl('[sense:search]{query: "[fn:보고서] 사용법"}'))
    assert kind == "write" and "fn:보고서" in why


def test_spaced_call_head_is_judged_by_parser(monkeypatch):
    """문법은 호출 머리 안의 공백을 받는다. 글자 패턴이 못 잡아도 파서가 본 호출로 판정한다(예전엔 unknown)."""
    _fake_safety(monkeypatch, {("self", "read"): True, ("self", "write"): False})
    assert _kind(_ibl('[ self : read ]{path: "a"}'))[0] == "read"
    kind, why = _kind(_ibl('[ self : write ]{path: "a", content: "b"}'))
    assert kind == "write" and "self:write" in why
    assert _kind(_ibl("return 1"))[0] == "unknown"


def test_action_pattern_names_follow_grammar():
    """글자 패턴의 이름 꼴 = 문법의 이름 토큰. 문법이 바뀌면 여기서 걸린다."""
    import re
    from common.expression_parser import TOKEN
    grammar = re.search(r"\(\?P<name>(.+?)\)\|\(\?P<", TOKEN.pattern).group(1)
    for word in ("self", "search2", "_x", "보고서", "Self", "0", "3d", "12", "a-b", ""):
        by_grammar = bool(re.fullmatch(grammar, word))
        by_pattern = ct._IBL_ACTION_RE.fullmatch(f"[{word}:{word}]") is not None
        assert by_grammar == by_pattern, word


if __name__ == "__main__":
    import pytest as _pytest
    raise SystemExit(_pytest.main([__file__, "-q"]))
