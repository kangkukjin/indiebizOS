"""ep2835·2836 검토 수리 회귀 (2026-09-05, 사용자 판정 "세 가지 다 고쳐줘").

  G1  [self:grep] 은 로그(*.log·회전본 *.log.N)·_backups·.worktrees·spill 을 기본 제외하고 봉투 `excluded` 로 신고한다.
      include_logs:true 면 로그가 다시 모집단에 든다(rg 경로·파이썬 경로 둘 다 — 한글 패턴으로 파이썬 경로를 강제).
  E1  [self:edit] replace_all:true 는 old_string 이 여러 곳이어도 전부 바꾸고 교체 수를 말한다.
      기본(false)은 종전대로 거절하되 replace_all 을 안내한다.
임시 폴더만 만진다. 실행: .venv/bin/python -m pytest backend/test_grep_edit_topic_gate_2026_09_05.py -q
"""
import importlib.util
import json
import os
import subprocess
import sys

import pytest

BACKEND = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BACKEND)
import boot_paths  # noqa: E402,F401

_ESS = os.path.join(os.path.dirname(BACKEND), "data", "packages", "installed", "tools", "system_essentials")


def _load(name):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", os.path.join(_ESS, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- G1 grep 잡음 제외
def _grep_tree(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("NEEDLE 코드\n", encoding="utf-8")
    (tmp_path / "backend_keeper.log").write_text("NEEDLE 로그 한 줄 코드\n", encoding="utf-8")
    (tmp_path / "old.log.1").write_text("NEEDLE 회전 로그 코드\n", encoding="utf-8")
    (tmp_path / "_backups").mkdir()
    (tmp_path / "_backups" / "x.md").write_text("NEEDLE 백업 코드\n", encoding="utf-8")
    return str(tmp_path)


@pytest.mark.parametrize("pattern", ["NEEDLE", "코드"])       # ASCII=rg 경로 · 한글=파이썬 경로
def test_g1_logs_and_noise_excluded_by_default(tmp_path, pattern):
    G = _load("fs_grep")
    root = _grep_tree(tmp_path)
    r = json.loads(G.run({"pattern": pattern, "path": root}, root))
    files = {row["파일"] if isinstance(row, dict) and "파일" in row else str(row) for row in r.get("items", [])}
    joined = " ".join(files) + " " + (r.get("text") or "")
    assert "a.py" in joined
    assert ".log" not in joined and "_backups" not in joined, joined
    assert r.get("excluded") and "include_logs" in r["excluded"]
    r2 = json.loads(G.run({"pattern": pattern, "path": root, "include_logs": True}, root))
    j2 = " ".join(str(x) for x in r2.get("items", [])) + " " + (r2.get("text") or "")
    assert "backend_keeper.log" in j2 and "old.log.1" in j2
    assert "include_logs" not in r2["excluded"] and "_backups" in r2["excluded"]   # 남은 제외는 계속 밝힌다


# ---------------------------------------------------------------- E1 edit replace_all
def _edit(tmp_path, **params):
    from ibl_engine import execute_ibl
    p = tmp_path / "t.txt"
    p.write_text("foo\nbar foo\nfoo end\n", encoding="utf-8")
    ti = {"_node": "self", "action": "edit", "params": {"path": str(p), "old_string": "foo", "new_string": "baz", **params}}
    out = execute_ibl(ti, str(tmp_path))
    return str(out), p.read_text(encoding="utf-8")


def test_e1_replace_all_replaces_every_occurrence(tmp_path):
    out, text = _edit(tmp_path, replace_all=True)
    assert text == "baz\nbar baz\nbaz end\n", text
    assert "3곳 교체" in out, out


def test_e1_default_still_rejects_ambiguous_but_hints(tmp_path):
    out, text = _edit(tmp_path)
    assert text.startswith("foo\n")                         # 무변경
    assert "3번 발견" in out and "replace_all" in out, out


def test_e1_declared_in_vocabulary():
    import yaml
    d = yaml.safe_load(open(os.path.join(_ESS, "ibl_actions.yaml"), encoding="utf-8"))
    edit = d["self"]["actions"]["edit"] if "self" in d else d["nodes"]["self"]["actions"]["edit"]
    assert edit["params"]["replace_all"] == "boolean"
    grep = d["self"]["actions"]["grep"] if "self" in d else d["nodes"]["self"]["actions"]["grep"]
    assert grep["params"]["include_logs"] == "boolean"


# ---------------------------------------------------------------- E2 편집 결과가 반영 사실을 말한다
def test_e2_edit_result_states_live_effect(tmp_path):
    out, _ = _edit(tmp_path, replace_all=True)
    assert "파일에 반영됨" in out                                              # 정본 밖(임시 폴더) — 그 사실만 말한다
    import write_gate
    home = tmp_path / "home"
    (home / "backend").mkdir(parents=True)
    (home / "frontend").mkdir()                                              # 몸의 모양(backend+frontend)
    (home / "data/guides").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(home)], check=True)
    n = lambda relative: write_gate.effect_note(str(home / relative), str(home))
    assert "다음 세대 교체" in n("backend/x.py")                               # 봉인 세대의 원천(턴 밖)
    assert "즉시 반영" in n("data/guides/blog.md")                             # 봉인 세대 밖 — 교체 없음


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
