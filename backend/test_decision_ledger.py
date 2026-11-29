"""결정 원장(decision_ledger) 회상 관문.

D1. 정본 원장이 파싱되고 활성 항목이 스키마(ruling·keywords)를 갖춘다.
D2. 상시 다이제스트 — 무관 질의에도 scent 항목의 ruling 이 나온다(턴 중간 제안 방어).
D3. 질의 일치 — keywords 에 걸리면 상세(why·source)가 얹힌다. 무관 질의엔 상세 없음.
D4. 깨진 원장·부재 = 빈 문자열 (회상 파이프라인 불변, 침묵 크래시 금지).
D5. scent: false 항목은 다이제스트에서 빠지고 질의 일치 때만 나온다.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import boot_paths  # noqa: E402,F401

import decision_ledger  # noqa: E402


def _fresh():
    decision_ledger._cache["mtime"] = None
    decision_ledger._cache["entries"] = []


def test_d1_ledger_parses_with_schema():
    _fresh()
    entries = decision_ledger.load()
    assert entries, "정본 data/decisions.yaml 이 비었거나 파싱 실패"
    for e in entries:
        assert e.get("id") and e.get("ruling"), f"스키마 미달: {e.get('id')}"
        if e.get("status", "active") == "active":
            assert e.get("keywords"), f"활성 판정에 keywords 없음: {e['id']}"


def test_d2_digest_always_on():
    _fresh()
    xml = decision_ledger.scent_xml("오늘 날씨 어때")  # 완전 무관 질의
    assert "<decision_ledger" in xml
    assert "<ruling" in xml, "무관 질의에서 다이제스트가 비었다 — 상시 노출 계약 위반"


def test_d3_query_match_adds_detail():
    _fresh()
    hit = decision_ledger.scent_xml("카탈로그 스코핑을 capability_focus 로 좁히면 어떨까")
    assert 'id="node-scoping-rejected"' in hit
    assert "<detail" in hit, "키워드 일치인데 상세가 안 붙었다"
    miss = decision_ledger.scent_xml("오늘 날씨 어때")
    assert "<detail" not in miss, "무관 질의에 상세가 붙었다 — 토큰 낭비"


def test_d4_broken_or_missing_ledger_is_silent(tmp_path, monkeypatch):
    _fresh()
    bad = tmp_path / "decisions.yaml"
    bad.write_text("{: 이건 yaml 이 아님 ][", encoding="utf-8")
    monkeypatch.setattr(decision_ledger, "_LEDGER_PATH", str(bad))
    assert decision_ledger.scent_xml("아무거나") == ""
    monkeypatch.setattr(decision_ledger, "_LEDGER_PATH", str(tmp_path / "없음.yaml"))
    _fresh()
    assert decision_ledger.scent_xml("아무거나") == ""


def test_d5_scent_false_is_query_gated(tmp_path, monkeypatch):
    _fresh()
    ledger = tmp_path / "decisions.yaml"
    ledger.write_text(
        "- id: quiet-one\n  verdict: 보류\n  ruling: 조용한 판정\n"
        "  keywords: [특별단서]\n  status: active\n  scent: false\n",
        encoding="utf-8")
    monkeypatch.setattr(decision_ledger, "_LEDGER_PATH", str(ledger))
    assert decision_ledger.scent_xml("무관 질의") == ""
    _fresh()
    hit = decision_ledger.scent_xml("특별단서 관련 질문")
    assert 'id="quiet-one"' in hit and "<ruling" in hit


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-v"]))


# 2026-11-29: 상시 다이제스트가 한 달에 1,067자에서 4,184자로 늘어, 하네스 장치의 현재 모습을 적은 판정 열 건을
# 낱말이 걸릴 때만 나오게 내렸다(사용자 지시). 내린 판정은 keywords 가 유일한 입구인데, 내리기 전의 낱말은
# 평소 말투의 재론 문장 40개 가운데 26개를 놓쳤다. 낱말을 보강했고, 그 문장들이 계속 걸리는지를 여기서 지킨다.
QUIET_PROBES = {
    "model-portable-optimization": ["토큰을 줄이려고 이 모델의 캐시 특성에 맞춰 순서를 바꾸자", "응답 속도를 올릴 방법을 찾아줘"],
    "idioms-are-vocabulary": ["에피소드에서 반복되는 패턴을 뽑아 이름을 붙여 저장하면 어때", "되풀이되는 IBL 문장을 자동으로 함수로 만들어 두자"],
    "ibl-scope-private-seams": ["평균·표준편차 같은 통계 계산을 IBL 어휘로 만들자", "정렬이나 문자열 처리를 IBL 낱말로 넣자"],
    "prompt-sentence-judged-by-behavior": ["기본 프롬프트에 겹치는 문장이 많은데 정리해줘", "프롬프트에서 필요 없는 문장을 빼자"],
    "deep-execution-depth-by-human": ["어려운 일은 AI가 알아서 여러 단계로 깊게 하게 하자", "끝내기 전에 한 번 더 점검하는 단계를 넣자"],
    "repair-always-framed-by-consciousness": ["간단한 수리는 의식 없이 실행자가 바로 하면 빠르지 않나", "자기수리는 심층실행 없이 바로 반영하자"],
    "session-size-shown-no-auto-reset": ["세션이 너무 커지면 자동으로 새로 열게 하자", "컨텍스트가 커져서 느린데 자동으로 끊어줘"],
    "independent-review-for-work-made-to-others-standard": ["만드는 일은 검수 없이 끝내자", "제작 과제는 마지막 평가를 생략하면 빨라지지 않을까"],
    "consciousness-corrects-repair-classification": ["수리로 잘못 분류된 요청은 어떻게 처리해", "산출물 만드는 요청이 수리로 가 버린다"],
    "ownerless-paths-are-file-content": ["수리 중에는 정해진 폴더만 쓰게 제한하자", "수리 세션이 쓸 수 있는 경로를 목록으로 관리하자"],
}


def test_d6_quiet_rulings_surface_when_the_topic_is_raised_in_plain_words():
    import decision_ledger
    plain = decision_ledger.scent_xml("오늘 날씨 어때")
    for ruling_id, probes in QUIET_PROBES.items():
        assert f'id="{ruling_id}"' not in plain, f"{ruling_id}: 무관한 요청에도 실린다 — 내린 판정이 상시로 돌아왔다"
        for probe in probes:
            hit = decision_ledger.scent_xml(probe)
            assert f'<ruling id="{ruling_id}"' in hit and f'<detail id="{ruling_id}"' in hit, (ruling_id, probe)


def test_d7_always_on_digest_keeps_conduct_rules_and_rejected_directions():
    """요청에 주제가 드러나지 않아도 지켜야 하는 것은 무관한 요청에도 실린다(턴 중간 제안 방어)."""
    import decision_ledger
    plain = decision_ledger.scent_xml("오늘 날씨 어때")
    for ruling_id in ("node-scoping-rejected", "no-switch-by-usage-frequency", "no-automatic-forage-injection",
                      "verdict-scope-two-kinds", "public-content-user-authored", "forage-memory-is-private",
                      "model-work-through-body"):
        assert f'id="{ruling_id}"' in plain, ruling_id

