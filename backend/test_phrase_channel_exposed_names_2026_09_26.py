"""이름 채널은 상시 블록에 이미 실린 이름을 Top-k 자리에 다시 싣지 않는다(2026-09-26).

제시만 바뀌고, 증류 관문·귀속이 읽는 set_phrase_recall 에는 이 턴에 모델이 본 이름(새로 제시한 것 +
상시 블록에 있던 적중)을 종전대로 싣는다.
"""
from types import SimpleNamespace

import pytest
import boot_paths  # noqa: F401

import ibl_access


def _row(alias, score):
    return SimpleNamespace(alias=alias, score=score, ibl_code=f"#!ibl edition=2\n[def:{alias}](){{return 1}}", intent=alias,
                           source="manual_seed", success_rate=-1, avg_ms=-1, avg_tokens=-1,
                           signature="", returns="", category="phrase", topic="", id=alias)


def test_exposed_names_follow_the_budgeted_map(monkeypatch):
    monkeypatch.setattr(ibl_access, "_idioms_cache",
                        {"t": 0.0, "text": "", "key": None, "anchors": {}, "names": frozenset()})
    text = ibl_access.idioms_map(None)
    names = ibl_access.exposed_idiom_names(None)
    assert bool(text) == bool(names)
    assert all(f"[fn:{n}]" in text or n in text for n in names)


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__]))
