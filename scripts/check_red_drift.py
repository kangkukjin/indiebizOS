#!/usr/bin/env python3
"""미커밋 순찰 — 각인(커밋) 없이 오래 떠 있는 backend/*.py 변경과 옛 사본 잔재를 보인다.

★왜 (2026-08-18, 2026-12-03 개정): 정본을 고치는 손은 여럿이다 — 에이전트 턴의 파일 도구,
턴이 돌린 셸·스크립트, 바깥 개발 세션. 턴의 파일 도구가 고친 프로그램 변경은 확정(apply)하지
않으면 턴이 끝날 때 돌아가지만, 셸과 바깥 세션의 변경은 누구의 것인지 알 수 없어 그대로 남는다.
그 손들을 막을 수는 없으므로 이 순찰은 **차단이 아니라 가시성**을 맡는다.

원장은 새로 만들지 않는다 — **git 이 이미 그 원장이다**:
  · 커밋됨      = 확정됨
  · 미커밋      = 아직 누구도 확정하지 않은 변경 ← 이것만 본다
커밋하면 저절로 해소되므로 상태가 쌓이지 않는다.

작업 중인 변경까지 알람으로 울리면 순찰이 곧 무시된다. 그래서 **나이**로 가른다:
  · STALE_HOURS 이내  = 작업 중 → 보고만, 통과(rc 0)
  · 그보다 오래됨      = 방치 → 실패(rc 1)

둘째 검사 — `.worktrees/` 잔재: 2026-12-03 에 수리 사본 단계를 없앴으므로 이 폴더 아래에 남은
것은 전부 옛 잔재다(시스템은 더 만들지 않는다). 내용이 있으면 보고한다.

대상은 backend/**/*.py 뿐이다 — 세대 교체로 운영에 오르는 몸의 코드라서다.

호출: world_pulse_health.run_daily_health_check 의 자가점검 항목 + 수동.
"""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKTREE_DIR = ROOT / ".worktrees"
STALE_HOURS = 24
GIT_TIMEOUT = 30


def _git(args):
    try:
        p = subprocess.run(["git"] + args, cwd=str(ROOT), capture_output=True,
                           text=True, timeout=GIT_TIMEOUT)
        return p.stdout if p.returncode == 0 else ""
    except Exception:
        return ""


def _age_hours(p: Path) -> float:
    try:
        return (time.time() - p.stat().st_mtime) / 3600.0
    except OSError:
        return 0.0


def find_uncommitted():
    """미커밋 backend/**/*.py."""
    out = []
    for line in _git(["status", "--porcelain", "--", "backend"]).splitlines():
        if len(line) < 4:
            continue
        status, rel = line[:2], line[3:].strip()
        if " -> " in rel:                      # 이름 변경: 도착지를 본다
            rel = rel.split(" -> ", 1)[1]
        rel = rel.strip('"')
        if not rel.endswith(".py"):
            continue
        out.append((rel, status.strip() or "?", _age_hours(ROOT / rel)))
    return sorted(out, key=lambda x: -x[2])


def find_leftover_worktrees():
    """.worktrees/ 아래에 남은 옛 사본."""
    out = []
    if not WORKTREE_DIR.is_dir():
        return out
    for wt in sorted(WORKTREE_DIR.iterdir()):
        if not wt.is_dir():
            continue
        if not (wt / ".git").exists():
            # ★진짜 워크트리가 아니면 `git -C` 가 **부모 저장소** 상태를 반환해
            #   저장소 전체 변경이 이 사본 것처럼 보고된다(실측).
            out.append((wt.name, _age_hours(wt), None))
            continue
        dirty = [l for l in _git(["-C", str(wt), "status", "--porcelain"]).splitlines() if l.strip()]
        out.append((wt.name, _age_hours(wt), dirty))
    return out


def main() -> int:
    hours = STALE_HOURS
    for i, a in enumerate(sys.argv):
        if a == "--hours" and i + 1 < len(sys.argv):
            hours = float(sys.argv[i + 1])

    drift = find_uncommitted()
    leftovers = find_leftover_worktrees()

    if not drift and not leftovers:
        print("✓ 미커밋 backend/*.py 0건, 옛 사본 잔재 0건")
        return 0

    stale = [d for d in drift if d[2] >= hours] + [o for o in leftovers if o[1] >= hours]

    if drift:
        print(f"미커밋 backend/*.py 변경 {len(drift)}건 — 아직 누구도 확정하지 않았습니다:")
        for rel, st, age in drift:
            mark = "‼ 방치" if age >= hours else "· 작업 중"
            print(f"  {mark}  {rel}  [{st}] {age:.1f}시간")
    if leftovers:
        print(f"옛 사본 잔재 {len(leftovers)}건:")
        for name, age, dirty in leftovers:
            mark = "‼ 방치" if age >= hours else "·"
            if dirty is None:
                print(f"  {mark}  .worktrees/{name}  {age:.1f}시간 — git 워크트리가 아닌 잔재 디렉토리")
                continue
            print(f"  {mark}  .worktrees/{name}  {age:.1f}시간, 변경 {len(dirty)}건")
            for d in dirty[:5]:
                print(f"          {d}")

    print()
    if stale:
        print(f"[FAIL] {hours:.0f}시간 넘게 방치된 항목 {len(stale)}건.")
        print("  · 살릴 것이면 커밋(=확정), 버릴 것이면 되돌리기")
        print("  · 옛 사본: 내용 확인 후 `git worktree remove --force .worktrees/<이름>`")
        print("  · ★차단이 아니라 가시성 순찰입니다 — 셸과 바깥 세션의 편집은 원리적으로 못 막습니다")
        return 1

    print(f"[OK] 전부 {hours:.0f}시간 이내 = 작업 중으로 봅니다(커밋하면 해소).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
