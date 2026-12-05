"""상시 `<ibl_idioms>` 블록은 호출 한 줄만 싣고 `[def:]` 본문을 내리지 않는다 (2026-09-05).

모델에게 주는 것은 *부를 수 있는 이름*이지 베낄 본문이 아니다. 본문은 describe:["fn:이름"] 으로만 연다.

실행: .venv/bin/python -m pytest -q backend/test_names_first_recall_2026_09_05.py
"""
import sys

import pytest

sys.path.insert(0, __file__.rsplit('/', 1)[0])
import boot_paths  # noqa: E402,F401

def test_idioms_map_has_no_def_bodies():
    import ibl_access
    ibl_access._idioms_cache.update({"t": 0.0, "text": "", "key": "x"})   # 캐시 무효화
    text = ibl_access.idioms_map(None)
    if not text:
        pytest.skip("관용구 원장이 비어 있음")
    assert not any(l.startswith("  [def:") or l.startswith("    [") for l in text.splitlines()), "본문 블록이 실려 있다"
    assert "[fn:" in text and "describe:" in text


if __name__ == "__main__":
    # 러너는 하나다 — 직접 실행도 pytest 에 위임한다.
    raise SystemExit(pytest.main([__file__] + sys.argv[1:]))
