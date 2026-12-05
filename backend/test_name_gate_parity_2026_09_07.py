"""등록 관문의 이름 계약 (2026-09-07 이름 전수 감사에서 남은 것).

이름을 주는 길은 사람이 부르는 등록 하나다(자동 작명은 2026-09-07 에 멈췄고, 용례 저장소와 함께
2026-12-04 에 치워졌다). 이 시험이 지키는 것: 슬롯으로 비운 몸은 등록 관문에서 이름과 호출 서명을 받는다.
홈 경로가 박힌 몸도 개인 함수로 저장은 된다 — 상시 소개에 올릴지는 선정이 따로 정한다.

실행: .venv/bin/python -m pytest backend/test_name_gate_parity_2026_09_07.py -q
"""
import os
import sys

BACKEND = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BACKEND)
import boot_paths  # noqa: E402,F401


def test_g1_슬롯으로_비운_몸은_수동_경로에서_이름을_받는다():
    """슬롯으로 비운 몸은 이름을 받는다. 값이 박힌 몸도 저장은 되고, 소개 선정은 따로다."""
    import sys as _sys, os as _os
    _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "scripts"))
    import register_idiom
    slotted = ('#!ibl edition=2\n[def:찾아읽기]($패턴,$루트,$파일){'
               '[self:grep]{pattern:$패턴,root_path:$루트}\nreturn [self:read]{path:$파일}}')
    info, why = register_idiom._gates("찾아읽기", "어디 있는지 모르는 것을 읽어야 할 때", slotted)
    assert why is None and info["signature"] == ["패턴", "루트", "파일"], (why, info)

    private = ('[self:grep]{pattern: "x", root_path: "/Users/kangkukjin/Desktop", limit: 60}; '
               '[self:read]{path: "/Users/kangkukjin/Desktop/a.py", start_line: 1, end_line: 20}')
    assert register_idiom._gates("찾아읽기2", "어디 있는지 모르는 것을 읽어야 할 때", '#!ibl edition=2\n[def:찾아읽기2](){'+private+'}')[0] is not None  # 개인 함수 정의는 저장 가능; 소개 선정과 분리.


if __name__ == "__main__":
    import pytest as _pytest
    raise SystemExit(_pytest.main([__file__, "-q"]))
