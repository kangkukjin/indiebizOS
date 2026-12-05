#!/usr/bin/env python3
"""
write_safety_selftest.py - 쓰기 안전장치 기능 스모크 (기계 채점, AI 0)

몸의 프로그램을 에이전트가 정본에서 직접 고치게 된 뒤(docs/SELF_REPAIR_ONE_PATH_DESIGN_2026_12_03.md)
안전은 세 장치에 달려 있다: 쓰기 관문의 술어 하나(program_boundary.write_decision), 턴 변경의
기록·되돌리기(turn_changes), 봉인 목록과 세대의 일치. 이 스크립트는 그 셋의 *기능*을 임시 저장소에서
실측한다 — 정본과 라이브 프로세스는 건드리지 않는다.

쓰이는 곳:
  1. 커밋 훅 — 안전장치 파일이 스테이징되면 이 배터리 통과를 요구한다(`--triggers-regex` 로 목록을 물어본다.
     방아쇠 목록의 정본은 program_boundary 의 CORE_MODULES·ESSENTIALS_CORE 다. 훅에 적지 않는다).
  2. World Pulse 자가점검(12h 순찰) — __static__:write_safety 항목.

실행: python3 scripts/write_safety_selftest.py      (실패 시 exit 1, 마지막 줄 @@WRITE_SAFETY@@ 요약)
stdlib 와 git 만 쓴다.
"""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for _folder in ("backend", "backend/base", "backend/services"):
    sys.path.insert(0, str(REPO / _folder))

_passed, _failed = [], []


def check(name, ok, detail=""):
    (_passed if ok else _failed).append(name)
    print(("  ✓ " if ok else "  ✗ ") + name + (f" — {detail}" if detail and not ok else ""))


def triggers_regex():
    """이 배터리를 돌려야 하는 스테이징 경로의 정규식 — 보호 목록의 안전장치 모듈과 이 스크립트·훅."""
    import program_boundary as pb
    stems = sorted(pb.CORE_MODULES)
    return ("^(backend/([^/]+/)*(" + "|".join(map(re.escape, stems)) + r")\.py"
            + "|data/packages/installed/tools/system_essentials/("
            + "|".join(map(re.escape, sorted(pb.ESSENTIALS_CORE))) + r")\.py"
            + r"|scripts/write_safety_selftest\.py|scripts/git-hooks/pre-commit)$")


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _temp_repo(root):
    repo = Path(root) / "repo"
    (repo / "backend" / "cognition").mkdir(parents=True)
    (repo / "data" / "scripts").mkdir(parents=True)
    (repo / "backend" / "cognition" / "feature.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "backend" / "cognition" / "other.py").write_text("OTHER = 1\n", encoding="utf-8")
    (repo / "data" / "scripts" / "job.py").write_text("print('job')\n", encoding="utf-8")
    (repo / ".gitignore").write_text("data/system_ai_state/\n", encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "-c", "user.name=selftest", "-c", "user.email=selftest@localhost", "add", "-A")
    _git(repo, "-c", "user.name=selftest", "-c", "user.email=selftest@localhost", "commit", "-q", "-m", "base")
    return repo


def gate_predicate():
    import program_boundary as pb
    decide = pb.write_decision
    protected = decide("backend/base/program_boundary.py", in_turn=True, user_origin=True)
    check("관문: 보호 목록은 주인의 턴도 못 고친다", bool(protected) and protected["why"] == "protected")
    stranger = decide("backend/cognition/feature.py", in_turn=True, user_origin=False)
    check("관문: 봉인 세대의 원천은 주인이 시키지 않은 턴이 못 고친다", bool(stranger) and stranger["why"] == "origin")
    check("관문: 화면 소스도 주인이 시키지 않은 턴이 못 고친다",
          bool(decide("frontend/src/App.tsx", in_turn=True, user_origin=False)))
    check("관문: 주인이 시킨 턴은 봉인 세대의 원천을 고친다",
          decide("backend/cognition/feature.py", in_turn=True, user_origin=True) is None)
    check("관문: 등록 스크립트·문서는 평소 파일이다",
          decide("data/scripts/job.py", in_turn=True, user_origin=False) is None
          and decide("docs/note.md", in_turn=True, user_origin=False) is None)
    check("관문: 정규 경로가 아니면 거절", bool(decide("backend/../.env", in_turn=True, user_origin=True)))
    check("관문: 자격 증명 파일은 거절", bool(decide(".env", in_turn=True, user_origin=True)))


def turn_records(repo):
    import program_boundary as pb
    import turn_changes as tc
    feature = repo / "backend" / "cognition" / "feature.py"
    other = repo / "backend" / "cognition" / "other.py"
    job = repo / "data" / "scripts" / "job.py"

    # 1) 확정하지 않은 봉인 세대 변경은 턴이 닫힐 때 되돌아간다. 평소 파일과 주인 모를 변경은 그대로다.
    check("턴 기록: 저장소에서 턴이 열린다", bool(tc.open_turn(repo, "t1", agent="selftest", user_origin=True)))
    with tc.writing(repo, "t1", str(feature), str(job)):
        feature.write_text("VALUE = 2\n", encoding="utf-8")
        job.write_text("print('job v2')\n", encoding="utf-8")
    other.write_text("OTHER = 2\n", encoding="utf-8")            # 셸이 썼을 수도 남이 썼을 수도 있는 변경
    delta = tc.delta(repo, "t1")
    check("턴 기록: 몸이 아는 쓰기는 exact, 나머지는 other",
          set(delta["exact"]) == {"backend/cognition/feature.py", "data/scripts/job.py"}
          and "backend/cognition/other.py" in delta["other"], str(delta))
    check("턴 기록: 확정 전의 봉인 세대 변경을 쥔 턴으로 보인다",
          [row["turn"] for row in tc.holding(repo, pb.sealed)] == ["t1"])
    closed = tc.close_turn(repo, "t1", sealed=pb.sealed)
    check("턴 닫기: 확정하지 않은 봉인 세대 변경을 되돌린다",
          closed["restored"] == ["backend/cognition/feature.py"] and feature.read_text() == "VALUE = 1\n", str(closed))
    check("턴 닫기: 평소 파일은 그대로 남는다", job.read_text() == "print('job v2')\n")
    check("턴 닫기: 주인 모를 변경은 건드리지 않는다", other.read_text() == "OTHER = 2\n")
    check("턴 닫기: 시도본이 보관된다",
          "backend/cognition/feature.py" in (tc.read(repo, "t1") or {}).get("undone", {}))
    other.write_text("OTHER = 1\n", encoding="utf-8")

    # 2) 보관된 시도본은 다음 턴이 다시 꺼낸다. 확정한 변경은 닫아도 남는다.
    tc.open_turn(repo, "t2", agent="selftest", user_origin=True)
    again = tc.reapply(repo, "t1", "t2")
    check("시도본: 다음 턴이 다시 꺼낸다",
          again["restored"] == ["backend/cognition/feature.py"] and feature.read_text() == "VALUE = 2\n", str(again))
    tc.mark_applied(repo, "t2", ["backend/cognition/feature.py"], commit="selftest",
                    swap={"paths": {"backend/cognition/feature.py": tc.content_sha256(repo, "backend/cognition/feature.py")}})
    check("확정: 확정한 변경은 쥔 변경이 아니다", tc.holding(repo, pb.sealed) == [])
    tc.close_turn(repo, "t2", sealed=pb.sealed)
    check("확정: 닫아도 남는다", feature.read_text() == "VALUE = 2\n")
    check("확정: 교체를 기다리는 턴으로 남는다", [row["turn"] for row in tc.awaiting_swap(repo)] == ["t2"])
    undone = tc.undo_applied(repo, "t2")
    check("교체 실패: 확정 변경을 턴 전 내용으로 되돌린다",
          undone["restored"] == ["backend/cognition/feature.py"] and feature.read_text() == "VALUE = 1\n", str(undone))

    # 3) 남이 그 뒤에 고친 경로는 되돌리지 않는다.
    tc.open_turn(repo, "t3", agent="selftest", user_origin=True)
    with tc.writing(repo, "t3", str(feature)):
        feature.write_text("VALUE = 3\n", encoding="utf-8")
    feature.write_text("VALUE = 3\nUSER = True\n", encoding="utf-8")
    kept = tc.close_turn(repo, "t3", sealed=pb.sealed)
    check("되돌리기: 그 뒤에 남이 고친 경로는 건드리지 않는다",
          kept["restored"] == [] and "backend/cognition/feature.py" in kept["skipped"]
          and feature.read_text() == "VALUE = 3\nUSER = True\n", str(kept))
    feature.write_text("VALUE = 1\n", encoding="utf-8")

    # 4) 턴 도중 죽은 워커의 변경은 세대 봉인 전에 쓸려 나간다.
    tc.open_turn(repo, "t4", agent="selftest", user_origin=True)
    with tc.writing(repo, "t4", str(feature)):
        feature.write_text("VALUE = 4\n", encoding="utf-8")
    alive = tc.sweep_dead(repo, pb.sealed, lambda pid: True)
    check("죽은 턴 쓸기: 살아 있는 워커의 턴은 두고", alive == [] and feature.read_text() == "VALUE = 4\n")
    swept = tc.sweep_dead(repo, pb.sealed, lambda pid: False)
    check("죽은 턴 쓸기: 죽은 워커의 턴은 되돌린다",
          [row["turn"] for row in swept] == ["t4"] and feature.read_text() == "VALUE = 1\n", str(swept))
    status = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True).stdout
    check("정본 .git 무접촉: 색인에 올린 것이 없다", all(line[:1] in " ?" for line in status.splitlines()), status)


def sealed_lists():
    import control_base
    import generation_store as gens
    import program_boundary as pb
    check("봉인 목록: 관문의 봉인 나무 = 세대에 복사되는 폴더", tuple(pb.SEALED_TREES) == tuple(gens.CODE_DIRS),
          f"{pb.SEALED_TREES} != {gens.CODE_DIRS}")
    check("봉인 목록: 관문의 봉인 파일 = 세대에 복사되는 파일", set(pb.SEALED_FILES) == set(gens.CODE_FILES),
          f"{pb.SEALED_FILES} != {gens.CODE_FILES}")
    control = [entry if isinstance(entry, str) else entry[-1] for entry in control_base.CONTROL_FILES]
    exposed = [path for path in control if not pb.protected_reason(path)]
    check("보호 목록: 제어자가 싣고 도는 파일은 전부 보호 대상", not exposed, ", ".join(exposed))
    here = "scripts/write_safety_selftest.py"
    check("방아쇠: 이 배터리와 관문 모듈이 자기 방아쇠에 든다",
          all(re.search(triggers_regex(), path) for path in (
              here, "backend/base/program_boundary.py", "backend/base/turn_changes.py", "backend/base/write_gate.py",
              "data/packages/installed/tools/system_essentials/turn_patch.py")))
    hook = (REPO / "scripts" / "git-hooks" / "pre-commit")
    text = hook.read_text(encoding="utf-8") if hook.is_file() else ""
    check("방아쇠: 커밋 훅이 목록을 이 스크립트에 묻는다",
          "write_safety_selftest.py" in text and "--triggers-regex" in text)


def main():
    if "--triggers-regex" in sys.argv:
        print(triggers_regex())
        return 0
    os.environ.pop("GIT_DIR", None)          # 커밋 훅 안에서 돌 때 훅의 저장소 변수를 물려받지 않는다
    os.environ.pop("GIT_INDEX_FILE", None)
    os.environ.pop("GIT_WORK_TREE", None)
    print("[write_safety_selftest] 쓰기 안전장치 기능 스모크")
    for name, step in (("관문", gate_predicate), ("봉인 목록", sealed_lists)):
        try:
            step()
        except Exception as exc:
            check(f"{name}: 배터리 실행", False, f"{type(exc).__name__}: {exc}")
    with tempfile.TemporaryDirectory(prefix="write_safety_") as root:
        try:
            turn_records(_temp_repo(root))
        except Exception as exc:
            check("턴 기록: 배터리 실행", False, f"{type(exc).__name__}: {exc}")
    print(f"[write_safety_selftest] {len(_passed)} 통과 / {len(_failed)} 실패")
    print("@@WRITE_SAFETY@@ " + ("OK" if not _failed else "FAIL: " + "; ".join(_failed)))
    return 1 if _failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
