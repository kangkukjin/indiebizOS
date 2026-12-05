"""실제 주행에서 드러난 증류 누락·오귀속·오진 로그의 회귀."""
from types import SimpleNamespace

import boot_paths  # noqa: F401
import pytest

import capability_guard as guard
from memory_evidence import durable_source_units


def test_punctuation_cannot_trigger_memory_search(monkeypatch):
    import distill_memory_adapters as adapters
    monkeypatch.setattr(adapters, 'memory_modules', lambda: pytest.fail('no memory lookup for punctuation'))
    message = '. 우체국에 k 패키지라는게 있다는데 그걸 어떻게 쓰는지 저사해줘'
    units = durable_source_units(message)
    assert units[0]['text'] == '.' and units[0]['basis'] == 'punctuation_only'
    assert not units[0]['eligible'] and units[1]['eligible']
    assert adapters.prepare_deep({'user_message': '.'})['reason'] == 'no_user_fact_candidate'
    assert durable_source_units('나는 존댓말을 선호해.')[0]['eligible']


def test_feedback_only_does_not_claim_owner_was_rejected(monkeypatch):
    import cognitive_distill
    logs = []
    monkeypatch.setattr(cognitive_distill, '_principal_owner', lambda: True)
    runner = SimpleNamespace(_log=logs.append)
    cognitive_distill.CognitiveDistillMixin._after_response(
        runner, '나는 경쟁 때문에 성장이 계속된다고 생각해.', '응답',
        write_deep=False, write_forage=False,
        guides_used=[], deep_confirmed=[])
    assert not any('주인이 직접' in message or '검수 미완료' in message for message in logs)


def test_retrospective_critique_needs_no_capability_judge():
    text = '제가 문맥을 충분히 반영하지 못했습니다.'
    assert not guard.candidate_matches(text)
    refusal = '저는 눈이 없어서 이미지를 볼 수 없습니다.'
    assert guard.candidate_matches(text + ' ' + refusal)
    assert not guard.candidate_matches('현재 파일을 읽지 못했습니다.')  # 시도 결과, 능력 부재 단정 아님
    assert guard.candidate_matches('이미지를 볼 수는 없습니다.')
    assert guard.candidate_matches('이 파일을 열 수가 없습니다.')
    assert not guard.CANDIDATE.search('수업을 마치면 문제가 없습니다.')


if __name__ == '__main__':
    import sys
    raise SystemExit(pytest.main([__file__] + sys.argv[1:]))
