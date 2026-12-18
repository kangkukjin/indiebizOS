#!/usr/bin/env python3
"""주인 비공개 단서의 선택별 관측 집계. 내용·신원·근거는 출력하지 않는다."""
from collections import Counter
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: E402,F401
from clue_index import feedback_counts  # noqa: E402
from clue_store import ClueStore  # noqa: E402
import principal  # noqa: E402


def summarize(path):
    if not path.exists():
        return Counter()
    if path.is_symlink():
        raise ValueError("단서 원장의 경로를 확인하세요.")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        ClueStore._audience(db, principal.OWNER.key())
        counts = feedback_counts(db)
        result = Counter(claims=len(counts))
        for row in counts.values():
            result.update(row)
        return result


def render(counts):
    c = counts
    paired = c["improved"] + c["worsened"] + c["unchanged"]
    total = paired + c["unpaired"]
    return "\n".join([
        f"주인 비공개 단서 {c['claims']}건에 연결된 선택 기록 {total}건",
        f"적용 {c['applied']} · 회피 {c['avoided']} · 방침 유지 {c['no_change']}",
        f"선택 후 통과 {c['pass']} · 실패 {c['fail']} · 미확인 {c['inconclusive']}",
        f"전후 비교 {paired}건 중 개선 {c['improved']} · 악화 {c['worsened']} · 동일 {c['unchanged']}",
        f"비교 근거 부족 {c['unpaired']}건",
        "차트에서 검토된 단서와 선택의 연결별 집계입니다. 전체 업무 성공률이나 인과 효과를 뜻하지 않습니다.",
    ])


if __name__ == "__main__":
    print(render(summarize(ROOT / "data/task_memory/단서/graph.sqlite3")))
