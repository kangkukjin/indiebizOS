"""커밋 훅의 발동 조건이 살아 있는가 — 맞는 추적 파일이 하나도 없는 조건은 그 관문이 꺼졌다는 뜻이다 (2026-11-30).

실측: 공개 라우트 인증 대조의 발동 조건이 `backend/api_*.py` 였는데 라우트 파일이 층 폴더(`backend/surface/`)로
옮겨진 뒤 어떤 파일과도 맞지 않았다. 검사는 자기 자신을 고칠 때만 돌았고, 그 사이 선언 없는 공개 라우트 넷이
한 달 반 동안 저장소에 들어와 있었다. 관문은 살아 있는데 방아쇠가 죽는 꼴은 관문의 실패 출력으로는 보이지 않는다.

지키는 계약: 훅에 글자로 적힌 발동 정규식의 갈래마다 지금 추적 중인 파일이 하나는 맞는다.
(빌더에게 물어 얻는 조건 — IBL 정합성·안전장치 — 은 훅에 글자로 없으므로 여기서 보지 않는다.)

실행: .venv/bin/python -m pytest backend/test_precommit_triggers.py
"""
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "scripts" / "git-hooks" / "pre-commit"
TRIGGER = re.compile(r"grep -qE '([^']+)'")


def top_split(pattern):
    """정규식을 바깥 층의 `|` 로 가른다(역슬래시·문자 묶음·괄호 안은 건드리지 않는다)."""
    out, depth, cur, i = [], 0, "", 0
    while i < len(pattern):
        c = pattern[i]
        if c == "\\":
            cur += pattern[i:i + 2]
            i += 2
            continue
        if c == "[":
            j = pattern.index("]", i + 1)
            cur += pattern[i:j + 1]
            i = j + 1
            continue
        depth += (c == "(") - (c == ")")
        if c == "|" and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += c
        i += 1
    return out + [cur]


def branches(pattern):
    """`^(a|b)$` 꼴이면 갈래마다 `^(?:a)$`, 아니면 바깥 층의 갈래 그대로."""
    if pattern.startswith("^(") and pattern.endswith(")$"):
        inner, depth = pattern[2:-2], 0
        for c in re.sub(r"\\.", "", inner):
            depth += (c == "(") - (c == ")")
            if depth < 0:           # 바깥 괄호가 한 묶음이 아니다 — 통째로 본다
                break
        else:
            return [("^(?:" + b + ")$", b) for b in top_split(inner)]
    return [(b, b) for b in top_split(pattern)]


def dead_branches(hook_text, files):
    dead = []
    for pattern in TRIGGER.findall(hook_text):
        for regex, shown in branches(pattern):
            compiled = re.compile(regex)
            if not any(compiled.search(f) for f in files):
                dead.append(shown)
    return dead


def test_splitting_keeps_groups_classes_and_escapes_whole():
    assert top_split(r"a|b(c|d)|[|]x|e\|f") == ["a", "b(c|d)", "[|]x", r"e\|f"]
    assert [b for _, b in branches(r"^(backend/.*\.py|scripts/x\.py)$")] == [r"backend/.*\.py", r"scripts/x\.py"]
    assert [r for r, _ in branches(r"\.(py|ts)$|^data/guides/[^/]+\.md$")] == [r"\.(py|ts)$", r"^data/guides/[^/]+\.md$"]
    assert [r for r, _ in branches(r"^(a)/(b)$")] == [r"^(a)/(b)$"]      # 바깥 괄호가 한 묶음이 아니면 통째로


def test_a_moved_file_makes_its_branch_dead():
    hook = r"""if echo "$staged" | grep -qE '^(backend/api_.*\.py|scripts/check\.py)$'; then"""
    assert dead_branches(hook, ["backend/surface/api_x.py", "scripts/check.py"]) == [r"backend/api_.*\.py"]
    assert dead_branches(hook, ["backend/api_x.py", "scripts/check.py"]) == []


def test_every_literal_trigger_in_the_hook_matches_a_tracked_file():
    files = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True,
                           check=True).stdout.splitlines()
    hook = HOOK.read_text(encoding="utf-8")
    assert len(TRIGGER.findall(hook)) >= 20          # 훅을 못 읽고 통과하는 일을 막는다
    assert dead_branches(hook, files) == []


def test_public_route_gate_runs_for_any_backend_python_file():
    hook = HOOK.read_text(encoding="utf-8")
    block = hook[:hook.index("check_public_routes.py\"; then")]
    regex = TRIGGER.findall(block)[-1]                # 그 검사를 감싼 if 의 발동 조건
    for path in ("backend/surface/api_member_talk.py", "backend/base/member_web_enrollment.py",
                 "backend/base/limb_keys.py", "scripts/check_public_routes.py"):
        assert re.search(regex, path), path


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
