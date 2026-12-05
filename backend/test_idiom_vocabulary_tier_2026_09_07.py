"""관용구는 어휘다 — 자동 증식 중단 + 두 층 (사용자 판정 2026-09-07).

"그런 관용구는 실질적으로 어휘나 마찬가지야. … 자주 쓰는 관용구가 어휘라는 것은 그 숫자를 마구
늘려서는 안된다는 거야. 그래서 지금 매 에피소드마다 관용구를 증류하는건 그만둬야겠어."

두 층: 소개 선정(function_exposure)에 오른 이름 = 시스템 프롬프트에 소개 = 어휘(사람이 고른다) /
등록만 된 이름(이름으로 부를 수는 있으나 소개되지 않아 보통은 쓰이지 않는다 — 앱 버튼 같은 명시 호출의 자리).
"""
import os
import sys

import pytest

import boot_paths  # noqa: E402,F401

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_no_automatic_naming_path_remains():
    """이름을 주는 길은 사람의 등록 하나다 — 실행 뒤에 이름을 지어 붙이는 모듈이 몸에 없다."""
    import importlib.util
    for module in ("ibl_usage_rag", "ibl_idiom", "ibl_distill_candidates"):
        assert importlib.util.find_spec(module) is None, f"{module}: 자동 작명 경로가 남아 있다"


def test_map_serves_only_the_vocabulary_tier(monkeypatch):
    """상시 지도는 소개에 선정된 이름만 싣는다 — 등록만 된 이름은 서지 않는다."""
    import function_exposure
    import ibl_access as access
    from function_library import register
    source = '#!ibl edition=2\n[def:등록만된이름](){return [self:grep]{pattern: "x"}}'
    register('등록만된이름', source, '등록만 하고 소개하지 않는 이름')
    assert '등록만된이름' not in function_exposure.names()
    monkeypatch.setattr(access, '_idioms_cache', {'t': 0.0, 'text': None, 'key': None})
    assert '등록만된이름' not in access.idioms_map(None)
    assert '등록만된이름' not in {row[5] for row in access._current_idiom_rows(function_exposure.load())}


def test_map_entry_says_when_and_how():
    """지도는 뜻이 아니라 **부를 조건**을 싣는다 — 이름만으로는 이번 일과 맞는지 판정할 자리가 없다."""
    from ibl_access import idioms_map
    text = idioms_map(None)
    if not text:
        pytest.skip("상시 관용구 0건")
    for line in text.splitlines():
        if line.startswith("- "):
            continue
        assert not line.startswith("  ") or line.startswith(("  언제:", "  입력:", "  연결:")), line
    assert "  언제:" in text and "  연결:" in text


def test_skeleton_keeps_control_blocks():
    """골격은 액션만이 아니라 제어 블록도 말한다 — 기다림이 사라지면 '어떻게'가 반쪽이다."""
    from ibl_access import _skeleton
    got = _skeleton('$j = [self:script]{op: "run"}; [repeat: until $s.status == "done", max: 3]'
                    '{$s = [self:script]{op: "status"}}')
    assert "repeat" in got, got


def test_selected_name_without_active_definition_is_not_introduced(monkeypatch):
    """소개 선정에 남은 이름이라도 지금 가리키는 활성 정의가 없으면 지도에 서지 않는다."""
    import function_exposure
    import ibl_access as access
    function_exposure.introduce('구판제어문', topic='시험', when='정의가 없는 이름')
    monkeypatch.setattr(access, '_idioms_cache', {'t': 0.0, 'text': None, 'key': None})
    assert '구판제어문' not in access.idioms_map(None)


def test_function_registration_does_not_require_promotion_context():
    """함수 등록과 지도 노출용 맥락은 서로 다른 책임이다."""
    sys.path.insert(0, os.path.join(_REPO, "scripts"))
    import register_idiom
    info, why = register_idiom._gates("좁혀서읽기2", "", '#!ibl edition=2\n[def:좁혀서읽기2](){return [self:grep]{pattern: "x"}}')
    assert info is not None and not why


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
