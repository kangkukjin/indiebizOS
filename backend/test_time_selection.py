"""시간·토큰 선택압 관문 — 해마에 '비용' 축이 실제로 흐르는지 (2026-08-30).

배경: 시스템에 시간이 좌표(스케줄러·타임스탬프)로는 있었지만 **비용**으로는 없었다 —
같은 목표를 3초에 이루든 3분에 이루든 같은 성공이라 빨라질 유인이 없었다(사용자 판정:
"어떤 일을 시키면 그걸 더 빨리 하는 것에 인센티브가 없어" → 2번안 집행). 같은 세션에서
토큰 축 추가(사용자: "토큰 소모를 상관없어하는 태도도 문제" — 단 품질을 깎아 아끼는 것은
금물). 두 축은 다른 낭비를 잰다 — avg_ms=IBL 실행의 빠르기, avg_tokens=그 표현을 두른
턴의 모델 소요(불필요한 서치·재시도가 찍히는 자리).

처방은 훈계(프롬프트 문장)가 아니라 이음매:
  ① 측정: agent_pipeline._collect 의 elapsed_ms 도장 + providers.base 턴 토큰 원장
           (contextvar — 프로바이더 스왑·oneshot 을 한 턴으로 겹쳐 적음)
  ② 귀속: record_recall_outcome → update_success_by_code(avg_ms·avg_tokens EWMA, 성공만)
  ③ 생존: 근접중복 정리 생존키 성공률→시도수→빠르기→토큰 검약→최신
  ④ 표시: 회상 XML avg_ms·avg_tokens 속성 — 리랭킹이 아니라 표시로 AI 가 판단

실행: .venv/bin/python -m pytest backend/test_time_selection.py
"""
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import boot_paths  # noqa: F401


# ── T1: 마이그레이션 — 옛 스키마 DB 에 avg_ms 컬럼 보강 ────────────────────


# ── T2: EWMA 귀속 — 성공 실행시간만, 실패·미측정은 불변 ────────────────────


# ── T3: 증류 출생 실측 집계 — 성공한 execute_ibl 만 합산 ───────────────────


# ── T4: 생존 선택 — 근접중복 정리에서 같은 신뢰면 빠른 표현이 남는다 ────────


# ── T5: 표시 — 회상 XML 에 avg_ms 속성(미측정은 숨김) ─────────────────────


# ── T6: 토큰 EWMA — 성공만, 시간과 독립 누적 ──────────────────────────────


# ── T7: 턴 토큰 원장 — 프로바이더 스왑을 한 턴으로 겹쳐 적고, 0은 미측정 ────

def test_t7_turn_token_ledger():
    from providers.base import (ProviderMetrics, begin_turn_token_ledger,
                                read_turn_tokens)
    begin_turn_token_ledger()
    m1, m2 = ProviderMetrics(), ProviderMetrics()   # 실행 기어 + 스왑/oneshot 기어
    m1.record_request(100.0, input_tokens=8000, output_tokens=1200)
    m2.record_request(50.0, input_tokens=3000, output_tokens=800)
    assert read_turn_tokens() == 13000              # 인스턴스 무관, 턴 합산

    begin_turn_token_ledger()                       # 다음 턴 — 원장 리셋
    assert read_turn_tokens() is None               # 기록 0 = 미측정(0 오보 금지)
    m1.record_request(10.0)                         # usage 미보고 프로바이더(0,0)
    assert read_turn_tokens() is None


# ── T8: 생존 — 토큰 검약은 빠르기 다음, 신뢰를 넘지 못함 ───────────────────


# ── T9: 표시 — avg_tokens 속성(미측정 숨김) ───────────────────────────────


if __name__ == "__main__":
    import pytest as _pytest
    raise SystemExit(_pytest.main([__file__, "-q"]))
