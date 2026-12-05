"""10/4 실사용의 최종 판정 표식 회귀(옛 수리 사본 시험은 한 길 재설계로 사라졌다)."""
import boot_paths  # noqa: F401
import sys

import pytest


def test_final_repair_marker_overrides_intermediate_semantic_verdict():
    # 옛 에피소드 로그에는 [RepairCheck] 표식이 남아 있다 — 읽는 쪽은 계속 그 표식을 최종으로 본다.
    from episode_logger import _final_evaluation_result
    assert _final_evaluation_result('[GoalEval] 최종 판정: ACHIEVED\n[RepairCheck] 최종 판정: UNKNOWN') == 'UNKNOWN'
    assert _final_evaluation_result('[RepairCheck] 최종 판정: ACHIEVED') == 'ACHIEVED'


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
