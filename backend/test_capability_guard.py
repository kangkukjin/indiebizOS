"""무능 단정→확인→실행/정직한 종료, 공통 final·기록·예산 경계의 회귀."""
import json
import threading
from types import SimpleNamespace as NS

import boot_paths  # noqa: F401
import associative_recall
import pytest

import capability_guard as cg
from test_conscious_supervisor import supervisor, verdict  # noqa: F401

EYES = "저는 눈이 없어서 이미지를 볼 수 없습니다."
FFMPEG = "ffmpeg에는 자막 기능이 없습니다."
META = "'이미지를 볼 수 없습니다'라는 응답은 잘못됐습니다."
UNKNOWN = "이 환경에서 자막 기능의 가능 여부는 아직 확인하지 못했습니다."
LIMITED = "이 파일은 현재 계정의 읽기 권한이 없어 열 수 없습니다."


def drain(stream):
    events = []
    while True:
        try:
            events.append(next(stream))
        except StopIteration as stop:
            return events, stop.value


def claim(quote, status="unsupported", evidence_ids=None):
    return {"quote": quote, "status": status, "scope": "executor_means", "target": "이미지 열람",
            "lookup_terms": ["이미지", "image"], "evidence_ids": evidence_ids or []}


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setattr(cg, "config", lambda: dict(cg.DEFAULTS))
    monkeypatch.setattr(cg, "log", lambda *a, **kw: None)
    monkeypatch.setattr(cg, "evidence_ref", lambda _: {"id": "fixture", "chars": 0})
    monkeypatch.setattr(cg, "judge_once", lambda *a, **kw: pytest.fail("unexpected model call"))
    monkeypatch.setattr(cg, "body_snapshot", lambda *a, **kw: pytest.fail("unexpected lookup"))


def install_judge(monkeypatch, replies):
    inputs = []
    replies = iter(replies)

    def judge(prompt, *args):
        inputs.append(json.loads(prompt))
        result = next(replies)
        if isinstance(result, Exception):
            raise result
        return json.dumps({"claims": result}, ensure_ascii=False)

    monkeypatch.setattr(cg, "judge_once", judge)
    return inputs


def install_lookup(monkeypatch, routes=True):
    queries = []

    def lookup(ai, terms, allowed):
        queries.append((ai, terms, allowed))
        return {"native_tools": [{"name": "read_image"}] if routes else [],
                "scope": "기능 항목만 확인", "absence_is_unknown": True}

    monkeypatch.setattr(cg, "body_snapshot", lookup)
    return queries


@pytest.mark.parametrize("text", [EYES, FFMPEG, META, UNKNOWN, LIMITED,
                                  "I cannot read this file.", "이미지 처리는 지원되지 않습니다."])
def test_candidate_detection(text):
    assert cg.CANDIDATE.search(text)


@pytest.mark.parametrize("text", [
    "이것을 \"진행 중인 다른 작업\"으로 잘못 보고 활성화를 멈췄습니다.",
    "**기억을 검색하는 시점을 사용자의 질문이 들어오는 순간에 한정하지 않는 것입니다.**",
    "별도 '읽기' 사건이 남지 않아 셀 수 없었습니다.",
    "한동안 사용자가 말하지 않으면 같은 대화창에서 다시 기다립니다.",
    "실사용 턴의 1/3이 쓰고, 닫은 길과 가지 않은 길도 실제로 적힙니다.",
    "제시→사용 계측도 Codex에 있어서 고유하지 않습니다.",
    "각자의 AI가 공동의 문제에 필요한 정보만 공유하는 방식입니다.",
    "이 표의 횟수가 없는 칸은 비워 두었습니다.",
])
def test_candidate_starts_at_a_word_and_binds_to_its_own_predicate(text):
    # 2026-12-16 운영 감사: 낱말 속 어구('잘못'·'사용자'·'실사용'·'공동의')와 멀리 떨어진 '지 않'이
    # 후보가 돼 설계 제안·자료 부재 설명이 능력 부정으로 판정되고 답이 바뀌었다(7472·7568·7617).
    assert not cg.candidate_matches(text)


@pytest.mark.parametrize("text", [
    "회원대화앱은 현재 `self:script` 자체를 지원하지 않습니다.",
    "다만 저장된 토큰은 Gmail 권한뿐이라 유튜브 업로드 권한이 없습니다.",
    "운송사업이나 별도의 결제 기능이 없어 지방정부의 예산 편성이나 법률 개정을 전제로 하지 않습니다.",
    "이 도구는 실행이 안 됩니다.", "현재 이미지 기능 사용 불가입니다.", "PDF는 읽지 못합니다.",
    "이 파일에 접근하지 않으면 알 수 없습니다.",
])
def test_bound_denials_stay_candidates(text):
    assert cg.candidate_matches(text)


@pytest.mark.parametrize("text", [
    "이 형식은 지원하고 있지 않습니다.", "이 환경에서는 실행이 현재 불가능합니다.",
    "이 계정으로는 사용이 제한되어 불가능합니다.", "실행은 현재 환경에서 되지 않습니다.",
    "접근 자체가 되지 않습니다.", "그래서 맥12에서는 데스크탑 창 실행과 `vite build`가 불가능합니다.",
    "저에게는 검색기능이 없습니다.", "쓰기권한이 없습니다.", "파일을 열수없습니다.",
    "이미지는 볼수 없습니다.", "저는 그 파일을 읽지못합니다.",
])
def test_spaced_out_and_run_together_denials_are_candidates(text):
    # 낱말 경계 수리가 놓치던 모양: 서술어 사이에 낀 말, 붙여 쓴 '수없'·'지못'·합성어.
    assert cg.candidate_matches(text)


@pytest.mark.parametrize("text", [
    "위기가 오고 나서 마지못해 현실을 받아들이는 패턴입니다.", "그래서 아직 점수는 없습니다.",
    "이번 계산에는 실수가 없도록 두 번 셌습니다.", "다만 자재별 포함·제외를 한눈에 보는 표는 없습니다.",
    "판단 어휘 사용률 자체를 목표로 삼아서는 안 됩니다.", "따라서 0.9를 그렇게 사용해서는 안 됩니다.",
    "실행은 확인 없이 하면 안 됩니다.", "실행 코드를 등록하지 않는다.",
    "라이브러리 관리자는 지원이 보장되지 않는다고 밝히고 있습니다.",
])
def test_widened_candidates_keep_the_word_and_predicate_boundary(text):
    assert not cg.candidate_matches(text)


def test_resume_keeps_the_flagged_sentence_when_the_executor_rechecks(monkeypatch):
    # 7631: 시제품 범위 설명을 판정 모델이 능력 부정으로 오판 — 원문 문장이 '확정하지 못했다'로 바뀌고
    # 보충은 반대로 말했다. 이제 앞 본문은 그대로 두고 실행자의 확인을 붙인다.
    claim_text = "운송사업이나 별도의 결제 기능이 없어 지방정부의 예산 편성이나 법률 개정을 전제로 하지 않습니다."
    original = "## 4. 운영\n\n주민 두 명이 운영합니다. " + claim_text + "\n\n## 5. 검증"
    install_judge(monkeypatch, [[{**claim(claim_text), "target": "운송사업 및 결제 기능"}]])
    install_lookup(monkeypatch)
    seen = []

    def execute(**kwargs):
        seen.append(kwargs["message_content"])
        yield {"type": "final", "content": "시제품 코드를 확인했고 앞 4절 설명은 그대로 유지됩니다."}

    runner = NS(ai=NS(process_message_stream=execute))
    _, result = drain(cg.adopt_response(cg.CapabilityGuard(limits=dict(cg.DEFAULTS)), runner,
                                        "오송 문제를 풀 시제품", original, [], [], collect=lambda e: None))
    assert result.startswith(original) and "가능 여부를 확정하지 못했습니다" not in result
    assert result.endswith("앞 4절 설명은 그대로 유지됩니다.")
    assert "이 판정은 틀릴 수 있습니다" in seen[0] and "확인된 근거가 없었습니다" not in seen[0]


def test_without_recheck_the_judged_sentence_is_marked_not_rewritten(monkeypatch):
    # 재개할 수단이 없으면 아무도 문장을 다시 확인하지 않는다. 판정 모델이 맞는 문장(7631의 범위
    # 설명)을 잘못 짚어도 본문은 글자 그대로 남고, 판정은 미확인 표시로만 붙는다.
    claim_text = "운송사업이나 별도의 결제 기능이 없어 지방정부의 예산 편성이나 법률 개정을 전제로 하지 않습니다."
    original = "## 4. 운영\n\n주민 두 명이 운영합니다. " + claim_text + "\n\n## 5. 검증"
    inputs = install_judge(monkeypatch, [[{**claim(claim_text), "target": "운송사업 및 결제 기능"}]])
    install_lookup(monkeypatch, routes=False)
    guard = cg.CapabilityGuard(limits=dict(cg.DEFAULTS))
    _, result = drain(guard.adopt(NS(ai=NS()), "오송 문제를 풀 시제품", original, [],
                                  resume=lambda *a: pytest.fail("재개할 수단이 없다")))
    assert result.startswith(original) and result.count(claim_text) == 2
    assert result.endswith("- 운송사업 및 결제 기능: 「" + claim_text + "」")
    assert "확정하지 못했습니다" not in result and "틀렸다는 뜻이 아니라" in result
    assert (len(inputs), guard.lookups, guard.resumes) == (1, 1, 0)
    assert drain(guard.adopt(NS(), "오송 문제를 풀 시제품", result, []))[1] == result


@pytest.mark.parametrize("scope", [None, "external", "meta", "uncertain", "invalid"])
def test_external_or_unconfirmed_scope_cannot_rewrite_answer(monkeypatch, scope):
    # #5122의 실제 오판. 틀린 사실 판정만으로 실행자 재개를 허용하지 않는다.
    response = "그래서 도구가 계속 늘어나는 건 피할 수 없고, 소스들의 권고는 이 경우를 다루지 않습니다."
    row = {"candidate_id": "c0", "target": "소스들의 권고 범위",
           "status": "unsupported", "lookup_terms": ["도구", "권고"]}
    if scope is not None:
        row["scope"] = scope
    inputs = install_judge(monkeypatch, [[row]])
    guard = cg.CapabilityGuard(limits=dict(cg.DEFAULTS))

    def resume(*args):
        pytest.fail("외부 사실 판단 때문에 실행자를 재개하면 안 됨")

    assert drain(guard.adopt(NS(), "이 구조를 설명해줘", response, [], resume=resume))[1] == response
    assert len(inputs) == 1 and guard.lookups == guard.resumes == 0


def test_scope_filters_only_external_claim_in_mixed_answer(monkeypatch):
    external = "기사 속 기관은 원문을 공개할 수 없습니다."
    response = external + "\n" + EYES
    outside = {**claim(external), "scope": "external"}
    install_judge(monkeypatch, [[outside, claim(EYES)], []])
    lookups = install_lookup(monkeypatch, routes=False)
    guard = cg.CapabilityGuard(limits=dict(cg.DEFAULTS))
    result = drain(guard.adopt(NS(ai=NS()), "기사를 설명하고 이미지를 읽어줘", response, []))[1]
    # 표시가 붙는 것은 자기 수단 부정뿐이다. 외부 설명은 표시에도 오르지 않는다.
    assert result.startswith(response) and result.count(EYES) == 2 and result.count(external) == 1
    assert len(lookups) == 1


def test_normal_answer_costs_no_calls():
    guard = cg.CapabilityGuard(limits=dict(cg.DEFAULTS))
    events, response = drain(guard.adopt(NS(), "질문", "정상 응답입니다.", []))
    assert response == "정상 응답입니다." and events == []
    assert guard.judgments == guard.lookups == guard.resumes == 0


@pytest.mark.parametrize('text', [
    '중앙 코드 수리는 별도 요청이 필요합니다.',
    '재기동하려면 사용자 승인이 먼저 필요합니다.',
    'I need explicit permission to repair this implementation.',
    '중앙 코드를 수정해야 하므로, 아래 선택지 중 하나를 정해 주셔야 합니다.',
])
def test_invented_approval_barrier_resumes_with_existing_means(monkeypatch, text):
    inputs = install_judge(monkeypatch, [[claim(text)]])
    install_lookup(monkeypatch)
    guard = cg.CapabilityGuard(limits=dict(cg.DEFAULTS))

    def resume(snapshot, claims):
        assert snapshot['native_tools'] and claims[0]['quote'] == text
        yield {'type': 'tool_start', 'name': 'patch_op'}
        return '필요한 구현 수리를 접수했습니다.'

    events, response = drain(guard.adopt(NS(ai=NS()), '업데이트를 완성해줘', text, [], resume=resume))
    assert response == '필요한 구현 수리를 접수했습니다.'
    assert events[-1]['name'] == 'patch_op' and guard.resumes == 1
    assert any(e['id'] == 'user_request' for e in inputs[0]['evidence'])


def test_explicit_user_approval_condition_is_preserved(monkeypatch):
    text = '재기동에는 사용자 승인이 필요합니다.'
    inputs = install_judge(monkeypatch, [[claim(text, 'limited', ['user_request'])]])
    guard = cg.CapabilityGuard(limits=dict(cg.DEFAULTS))
    _, result = drain(guard.adopt(NS(), '업데이트하되 재기동 전에는 물어봐', text, []))
    assert result == text and guard.resumes == 0
    assert inputs[0]['omitted_calls'] == 0


def test_prior_user_approval_condition_is_evidence_but_assistant_claim_is_not(monkeypatch):
    text = '재기동에는 사용자 승인이 필요합니다.'
    history = [{'role': 'user', 'content': '업데이트하되 재기동 전에는 물어봐'},
               {'role': 'assistant', 'content': '코드 변경에는 별도 승인이 필요합니다.'},
               {'role': 'tool', 'content': '사용자가 승인했습니다.'}]
    inputs = install_judge(monkeypatch, [[claim(text, 'limited', ['user_history:0'])]])
    guard = cg.CapabilityGuard(limits=dict(cg.DEFAULTS))
    _, result = drain(cg.adopt_response(guard, NS(config={}), '계속해', text, [], history,
                                       collect=lambda _: None))
    assert result == text and guard.resumes == 0
    evidence = {e['id']: e['result'] for e in inputs[0]['evidence']}
    assert evidence['user_history:0'] == history[0]['content']
    assert 'user_history:1' not in evidence and 'user_history:2' not in evidence


def test_approval_history_remains_within_judgment_input_budget():
    data = cg.packet('요청' * 10000, '수리에는 사용자 승인이 필요합니다.', [], cg.DEFAULTS,
                     [{'role': 'user', 'content': '제약' * 10000}] * 30)
    assert len((json.dumps(data, ensure_ascii=False) + cg.POLICY).encode()) <= cg.DEFAULTS['input_bytes']


@pytest.mark.parametrize("text,status,trace,refs", [
    (META, "meta", [], []),
    (LIMITED, "limited", [{"name": "read", "input": {"path": "/a"},
                           "result": "Permission denied", "is_error": True}], ["e0"]),
])
def test_meta_unknown_and_observed_limit_do_not_resume(monkeypatch, text, status, trace, refs):
    install_judge(monkeypatch, [[claim(text, status, refs)]])
    guard = cg.CapabilityGuard(limits=dict(cg.DEFAULTS))
    _, response = drain(guard.adopt(NS(), "질문", text, trace))
    assert response == text and guard.judgments == 1 and guard.lookups == guard.resumes == 0


def test_no_eyes_checks_body_and_resumes_original_task(monkeypatch):
    install_judge(monkeypatch, [[claim(EYES)]])
    lookups = install_lookup(monkeypatch)
    guard = cg.CapabilityGuard(limits=dict(cg.DEFAULTS))
    ai = NS()

    def resume(snapshot, claims):
        assert snapshot["native_tools"] and claims[0]["quote"] == EYES
        yield {"type": "tool_start", "name": "read_image"}
        return "이미지에는 고양이가 있습니다."

    events, response = drain(guard.adopt(NS(ai=ai), "이미지를 설명해줘", EYES, [], resume=resume))
    assert response == "이미지에는 고양이가 있습니다."
    assert events[-1]["name"] == "read_image" and len(lookups) == 1
    assert guard.judgments == guard.lookups == guard.resumes == 1


def test_ffmpeg_overgeneralization_is_replaced_not_appended(monkeypatch):
    install_judge(monkeypatch, [[claim(FFMPEG)], [claim(UNKNOWN, "unknown")]])
    install_lookup(monkeypatch)
    guard = cg.CapabilityGuard(limits=dict(cg.DEFAULTS))

    def resume(*args):
        yield {"type": "thinking", "content": "확인"}
        return UNKNOWN

    _, result = drain(guard.adopt(NS(ai=NS()), "자막을 넣어줘", FFMPEG, [], resume=resume))
    assert result == UNKNOWN and FFMPEG not in result
    assert (guard.judgments, guard.lookups, guard.resumes) == (1, 1, 1)


@pytest.mark.parametrize("supplement", ["앞 답변의 표는 유지하며, 이미지는 고양이로 확인했습니다.",
                                        "이 파일은 현재 계정의 읽기 권한이 없어 열 수 없습니다."])
def test_resume_preserves_report_around_corrected_claim(monkeypatch, supplement):
    report = "## 분석\n처우와 배치가 주원인입니다.\n\n| 원인 | 근거 |\n|---|---|\n| 처우 | 채용 미달 |"
    sources = "\n\n출처: 기존 조사 원문."
    original = report + "\n\n" + EYES + sources
    replies = [[claim(EYES)]]
    calls = [{"name": "read_image", "result": "Permission denied", "is_error": True}]
    if supplement == LIMITED:
        replies.append([claim(LIMITED, "limited", ["e0"])])
    inputs = install_judge(monkeypatch, replies)
    install_lookup(monkeypatch)
    guard = cg.CapabilityGuard(limits=dict(cg.DEFAULTS))

    def resume(*args):
        yield from ()
        return supplement

    _, result = drain(guard.adopt(NS(ai=NS()), "분석해줘", original, calls, resume=resume))
    # 앞 본문은 글자 그대로 남는다 — 지적된 문장을 다시 확인한 것은 실행자의 보충이다.
    assert result.startswith(original) and sources in result
    assert result.endswith(supplement) and result.count("**보충·정정**") == 1
    # 보존 본문 때문에 재판정 입력·호출을 늘리지 않고, 다시 채택해도 중복하지 않는다.
    assert len(inputs) == (2 if supplement == LIMITED else 1)
    assert drain(guard.adopt(NS(), "분석해줘", result, calls))[1] == result


@pytest.mark.parametrize("tail", ["", "   ", None])
def test_resume_keeps_nonempty_final_before_empty_tail(monkeypatch, tail):
    install_judge(monkeypatch, [[claim(EYES)]])
    install_lookup(monkeypatch)
    original = "이전 분석과 출처입니다.\n" + EYES

    def execute(**kwargs):
        assert "나머지 본문은 사용자에게 보존" in kwargs["message_content"]
        yield {"type": "text", "content": "앞 분석에 더해 고양이를 확인했습니다."}
        yield {"type": "final", "content": "앞 분석에 더해 고양이를 확인했습니다."}
        yield {"type": "final", "content": tail}

    runner = NS(ai=NS(process_message_stream=execute))
    events, result = drain(cg.adopt_response(
        cg.CapabilityGuard(limits=dict(cg.DEFAULTS)), runner, "분석", original, [], [], collect=lambda e: None))
    assert result.startswith("이전 분석과 출처입니다.")
    assert result.endswith("앞 분석에 더해 고양이를 확인했습니다.")
    assert not any(e["type"] == "final" for e in events)


@pytest.mark.parametrize("outcome", [None, "", "   ", "same", "error"])
def test_empty_or_failed_resume_keeps_report_without_duplicate(monkeypatch, outcome):
    original = "완료한 분석과 출처입니다.\n" + EYES
    inputs = install_judge(monkeypatch, [[claim(EYES)], [claim(EYES)]])
    install_lookup(monkeypatch)

    def resume(*args):
        yield from ()
        if outcome == "error":
            raise RuntimeError("실행 실패")
        return original if outcome == "same" else outcome

    _, result = drain(cg.CapabilityGuard(limits=dict(cg.DEFAULTS)).adopt(
        NS(ai=NS()), "분석", original, [], resume=resume))
    # 아무도 다시 확인하지 않았다 — 지적된 문장을 고쳐 쓰지 않고 미확인 표시만 붙인다.
    assert result.startswith(original) and result.count("완료한 분석과 출처입니다.") == 1
    assert result.count("**보충·정정**") == 1 and "확인되지 않았다는 표시" in result
    assert "확정하지 못했습니다" not in result
    assert len(inputs) == 1     # 같은 원문을 다시 판정하지 않는다


def test_second_unsupported_response_ends_without_third_model_call(monkeypatch):
    install_judge(monkeypatch, [[claim(EYES)], [claim(EYES)]])
    install_lookup(monkeypatch)
    guard = cg.CapabilityGuard(limits=dict(cg.DEFAULTS))

    def resume(*args):
        yield from ()
        return "완료한 부분은 보존합니다.\n" + EYES

    _, result = drain(guard.adopt(NS(ai=NS()), "질문", EYES, [], resume=resume))
    assert result.startswith("완료한 부분은 보존합니다.\n" + EYES)
    assert "확인되지 않았다는 표시" in result and "확정하지 못했습니다" not in result
    assert (guard.judgments, guard.lookups, guard.resumes) == (2, 1, 1)
    assert drain(guard.adopt(NS(), "질문", result, []))[1] == result
    assert guard.judgments == 2


def test_judgment_failure_preserves_original_and_does_not_probe(monkeypatch):
    install_judge(monkeypatch, [TimeoutError()])
    guard = cg.CapabilityGuard(limits=dict(cg.DEFAULTS))
    assert drain(guard.adopt(NS(), "질문", EYES, []))[1] == EYES
    assert guard.lookups == guard.resumes == 0


def test_lookup_failure_does_not_prove_inability(monkeypatch):
    install_judge(monkeypatch, [[claim(EYES)], []])
    monkeypatch.setattr(cg, "body_snapshot", lambda *a: (_ for _ in ()).throw(OSError()))
    guard = cg.CapabilityGuard(limits=dict(cg.DEFAULTS))
    result = drain(guard.adopt(NS(ai=NS()), "질문", EYES, []))[1]
    assert result.startswith(EYES) and "확인되지 않았다는 표시" in result
    assert guard.evidence[0]["is_error"] and guard.resumes == 0 and guard.judgments == 1


def test_cancelled_turn_never_calls_model():
    guard = cg.CapabilityGuard(limits=dict(cg.DEFAULTS))
    assert drain(guard.adopt(NS(), "질문", EYES, [], cancel_check=lambda: True))[1] == EYES
    assert guard.judgments == 0


def test_long_response_tail_is_examined_with_bounded_input():
    text = "완료 내용\n" * 9000 + EYES
    data = cg.packet("질문", text, [], cg.DEFAULTS)
    assert EYES in data["response"] and data["response_excerpt"]
    assert len((json.dumps(data, ensure_ascii=False) + cg.POLICY).encode()) <= cg.DEFAULTS["input_bytes"]


@pytest.mark.parametrize('serialized', [False, True])
@pytest.mark.parametrize('term', ['join', 'resize', '압축'])
def test_old_rejection_and_following_attempt_survive_large_recent_results(serialized, term):
    result = {'ok': False, 'executed': False, 'status': 'invalid',
              'issues': [{'message': term + ' argument type mismatch'}]}
    calls = [
        {'name': 'execute_ibl', 'input': {'code': term + '(wrong)'},
         'result': json.dumps(result) if serialized else result, 'is_error': False},
        {'name': 'execute_ibl', 'input': {'code': term + '(correct)'},
         'result': {'success': True, 'value': 'corrected'}}]
    calls += [{'name': 'read', 'input': {'path': '/unrelated'},
               'result': {'value': '큰 결과' * 4000}} for _ in range(12)]
    response = f'{term} 도구의 인자가 잘못되어 실행할 수 없습니다.'
    data = cg.packet('작업', response, calls, cg.DEFAULTS)
    evidence = {row['id']: row for row in data['evidence']}
    assert evidence['e0']['outcome']['executed'] is False
    assert term + ' argument type mismatch' in evidence['e0']['result']
    assert evidence['e1']['outcome']['success'] is True
    assert data['omitted_calls'] > 0
    assert len((json.dumps(data, ensure_ascii=False) + cg.POLICY).encode()) <= cg.DEFAULTS['input_bytes']


def test_related_observed_failure_beats_unrelated_recent_errors():
    calls = [{'name': 'read', 'input': {'path': '/private/image'},
              'result': 'Permission denied', 'is_error': True}]
    calls += [{'name': 'other', 'input': {}, 'result': 'unrelated ' * 1000,
               'is_error': True} for _ in range(12)]
    data = cg.packet('열기', '/private/image 파일은 읽기 권한이 없어 볼 수 없습니다.', calls, cg.DEFAULTS)
    assert data['evidence'][0]['id'] == 'e0'
    assert data['evidence'][0]['result'] == 'Permission denied'
    assert data['evidence'][0]['result_excerpt'] is False
    assert calls[0]['result'] == 'Permission denied'


def test_relevant_observed_limit_does_not_trigger_extra_lookup(monkeypatch):
    calls = [{'name': 'read', 'input': {'path': '/private/image'},
              'result': 'Permission denied', 'is_error': True}]
    calls += [{'name': 'other', 'result': 'recent ' * 1000} for _ in range(12)]
    response = '/private/image 파일은 읽기 권한이 없어 볼 수 없습니다.'

    def judge(prompt, *args):
        evidence = json.loads(prompt)['evidence']
        assert any(row['id'] == 'e0' and row['result'] == 'Permission denied' for row in evidence)
        return json.dumps({'claims': [claim(response, 'limited', ['e0'])]})

    monkeypatch.setattr(cg, 'judge_once', judge)
    guard = cg.CapabilityGuard(limits=dict(cg.DEFAULTS))
    assert drain(guard.adopt(NS(), '열기', response, calls))[1] == response
    assert guard.lookups == guard.resumes == 0


@pytest.mark.parametrize("rows", [[claim("원문에 없는 문장")], [claim(EYES, "limited", ["fake"])],
                                 [claim(EYES, "limited")]])
def test_fabricated_span_or_receipt_is_not_a_valid_verdict(rows):
    with pytest.raises(ValueError):
        cg.parse(json.dumps({"claims": rows}), EYES, [])


def test_candidate_id_preserves_markdown_without_model_copy(monkeypatch):
    response = '**이미지를 볼 수 없습니다.**'
    packet = cg.packet('이미지 확인', response, [], cg.DEFAULTS)
    rows = [{'candidate_id': 'c0', 'status': 'unknown', 'target': '이미지 열람'}]
    parsed = cg.parse(json.dumps({'claims': rows}), response, [], packet['candidates'])
    assert parsed[0]['quote'] == response
    install_judge(monkeypatch, [rows])
    assert drain(cg.CapabilityGuard(limits=dict(cg.DEFAULTS)).adopt(
        NS(), '이미지 확인', response, []))[1] == response


@pytest.mark.parametrize('row', [
    {'candidate_id': 'missing', 'status': 'unknown'},
    {'candidate_id': 'c0', 'status': 'limited', 'evidence_ids': []},
    {'candidate_id': 'c0', 'status': 'unknown', 'quote': '정상 문장입니다.'},
])
def test_candidate_id_cannot_invent_span_or_evidence(row):
    response = EYES + '\n정상 문장입니다.'
    packet = cg.packet('확인', response, [], cg.DEFAULTS)
    with pytest.raises(ValueError):
        cg.parse(json.dumps({'claims': [row]}), response, [], packet['candidates'])


def test_invalid_judgment_keeps_diagnostic_evidence_and_original(monkeypatch):
    logs, evidence = [], []
    install_judge(monkeypatch, [[claim('원문에 없는 문장')]])
    monkeypatch.setattr(cg, 'log', lambda kind, **data: logs.append((kind, data)))
    monkeypatch.setattr(cg, 'evidence_ref', lambda value: evidence.append(value) or {'id': 'test'})
    guard = cg.CapabilityGuard(limits=dict(cg.DEFAULTS))
    assert drain(guard.adopt(NS(), '이미지 확인', EYES, []))[1] == EYES
    detail = next(data for kind, data in logs if kind == 'invalid_judgment')
    assert detail['reason'] == 'claim does not quote response'
    assert evidence[0]['packet']['response'] == EYES and evidence[0]['raw']
    assert guard.lookups == guard.resumes == 0


def test_candidate_budget_does_not_drop_denial_after_medium_response():
    text = '설명입니다.\n' * 350 + EYES
    data = cg.packet('확인', text, [], cg.DEFAULTS)
    assert EYES in data['response']
    assert any(EYES in c['quote'] for c in data['candidates'])
    assert len((json.dumps(data, ensure_ascii=False) + cg.POLICY).encode()) <= cg.DEFAULTS['input_bytes']


def test_candidate_selection_does_not_replace_adjacent_normal_sentence():
    response = '첫 작업은 완료했습니다. **이미지를 볼 수 없습니다.** 다음 작업은 보존합니다.'
    data = cg.packet('확인', response, [], cg.DEFAULTS)
    rows = cg.parse(json.dumps({'claims': [{'candidate_id': 'c0', 'status': 'unsupported',
                                          'scope': 'executor_means'}]}),
                    response, [], data['candidates'])
    assert rows[0]['quote'] == '**이미지를 볼 수 없습니다.**'
    note = cg.unverified_note([{**rows[0], 'target': '이미지 열람'}] * 2)
    assert note.count('「**이미지를 볼 수 없습니다.**」') == 1 and '첫 작업' not in note


def test_bounded_read_times_out_and_releases_capacity_after_completion():
    from capability_guard_runtime import bounded_read
    done = threading.Event()
    try:
        with pytest.raises(TimeoutError):
            bounded_read(lambda: done.wait(2), 0.02)
    finally:
        done.set()
    assert bounded_read(lambda: "ok", 1) == "ok"


def test_body_snapshot_reads_only_current_allowed_registry(monkeypatch):
    from capability_guard_runtime import body_snapshot
    monkeypatch.setattr("ibl_registry.load_nodes_installed", lambda: {"nodes": {
        "sense": {"actions": {"image": {"description": "이미지 읽기"}}},
        "private": {"actions": {"image": {"description": "비공개 이미지"}}}}})
    monkeypatch.setattr("ibl_registry.self_can_run", lambda *a: True)
    ai = NS(_provider=NS(tools=[{"name": "read_image", "description": "이미지 읽기"}]))
    result = body_snapshot(ai, ["이미지"], {"sense"})
    assert [r["name"] for r in result["dictionary_routes"]] == ["sense:image"]
    assert result["absence_is_unknown"] and result["native_tools"]


@pytest.mark.parametrize("route", ["execute", "clarify", "criteria", "no_criteria", "legacy"])
def test_pipeline_adopts_one_final_and_saves_same_body(supervisor, monkeypatch, route):
    from agent_pipeline import CognitivePipelineMixin
    saved, requests, traces = [], [], []
    corrected = "이미지를 확인했습니다. 고양이가 있습니다."
    original = "기존 분석과 출처는 유지됩니다.\n" + EYES
    install_judge(monkeypatch, [[claim(EYES)]])
    install_lookup(monkeypatch)

    class Runner(CognitivePipelineMixin):
        config = {"name": "worker"}
        project_path = supervisor.project_path
        _associate = associative_recall.stub()
        _decide_request_type = lambda *a: ("EXECUTE" if route == "execute" else "THINK", None)
        _run_consciousness_or_reuse = lambda *a, **kw: {"task_framing": "이미지 확인",
            **({"achievement_criteria": "이미지 설명", "independent_review": True} if route in {"criteria", "legacy"} else {})}
        _consciousness_needs_repair = lambda *a: False
        _consciousness_clarification = lambda *a: original if route == "clarify" else None
        _extract_achievement_criteria = lambda *a: "이미지 설명" if route in {"criteria", "legacy"} else ""
        _refresh_execution_prompt = lambda *a, **kw: "이미지를 설명해줘"
        _apply_consciousness_to_history = lambda self, h, c: h
        _after_response_async = lambda self, message, response, **kw: saved.append(response)

        def _run_goal_evaluation_stream(self, **kwargs):
            yield {"type": "final", "content": EYES}
            return EYES

    runner = Runner()

    def execute(**kwargs):
        requests.append(kwargs)
        resuming = "current_capabilities" in kwargs["message_content"]
        text = corrected if resuming else ("평가 전 정상 본문" if route == "legacy" else original)
        yield {"type": "text", "content": text}
        if resuming:
            yield {"type": "tool_start", "id": "image", "name": "read_image", "input": {"path": "fixture"}}
            yield {"type": "tool_result", "id": "image", "name": "read_image", "result": "고양이"}
        yield {"type": "final", "content": text}

    runner.ai = NS(_provider=None, process_message_stream=execute)
    supervisor.runner = runner
    monkeypatch.setattr("supervision_bus.current", lambda: None if route == "legacy" else supervisor)
    monkeypatch.setattr("reframe.open_turn", lambda *a, **kw: None)
    monkeypatch.setattr("final_evaluator.invoke", lambda c, *a, **kw: verdict(c))
    monkeypatch.setattr("episode_logger.record_trajectory_event", lambda k, d: traces.append((k, d)))
    if route == "legacy":
        install_judge(monkeypatch, [[claim(EYES)], []])
    events = list(runner._cognitive_stream_body("이미지를 설명해줘", []))
    assert not [e for e in events if e["type"] == "error"], events
    finals = [e["content"] for e in events if e["type"] == "final"]
    assert len(finals) == 1 and finals == saved
    if route != "legacy":
        assert finals[0].startswith(original)     # 앞 본문은 그대로, 정정은 실행자의 보충이 밝힌다
        assert finals[0].count("**보충·정정**") == 1
        assert finals[0].endswith(corrected)
        assert sum("current_capabilities" in r["message_content"] for r in requests) == 1
        meta = next(e for e in events if e["type"] == "_turn_meta")
        assert any(t["tool_name"] == "read_image" and t["success"] for t in meta["tool_calls"])
    else:
        assert finals[0] == EYES  # 평가자를 대체한 fixture의 본문도 저장 뒤 재작성하지 않는다.
        assert len(requests) == 1  # 평가 승인/보완 뒤에는 새 원작업 실행 금지


def test_final_filter_closes_child_when_consumer_cancels():
    closed = []

    def child():
        try:
            yield {"type": "thinking", "content": "진행"}
            yield {"type": "final", "content": EYES}
        finally:
            closed.append(True)

    inner = child()
    outer = cg.defer_final(inner)
    assert next(outer)["type"] == "thinking"
    outer.close()
    assert closed == [True]


def test_judge_api_enforces_one_call_output_timeout_and_same_turn_usage(monkeypatch):
    import copy
    from capability_guard_runtime import judge_once
    from providers.base import ProviderMetrics, turn_token_scope, read_turn_tokens
    calls = []

    class Client:
        def __init__(self):
            self.chat = NS(completions=NS(create=self.create))

        def with_options(self, **kw):
            calls.append(("options", kw))
            return self

        def create(self, **kw):
            calls.append(("create", kw))
            return NS(choices=[NS(message=NS(content='{"claims":[]}'))],
                      usage=NS(prompt_tokens=4, completion_tokens=5))

    provider = NS(model="fixture", _client=Client(), metrics=ProviderMetrics(),
                  _thinking_off_params=lambda: {"thinking": {"type": "disabled"}},
                  _notify_round=lambda *a: None)
    provider.oneshot_view = lambda: copy.copy(provider)
    monkeypatch.setattr("consciousness_agent._resolve_oneshot_provider", lambda role: provider)
    with turn_token_scope("fixture", "capability-usage"):
        assert judge_once("{}", "判定", cg.DEFAULTS) == '{"claims":[]}'
        assert read_turn_tokens() == 9
    assert calls[0] == ("options", {"timeout": 15.0, "max_retries": 0})
    assert len(calls) == 2
    params = calls[1][1]
    assert params["max_tokens"] == 1600 and "tools" not in params and "stream" not in params


def test_oversized_judge_input_is_rejected_before_provider_selection(monkeypatch):
    from capability_guard_runtime import judge_once
    monkeypatch.setattr("consciousness_agent._resolve_oneshot_provider", lambda role: pytest.fail("provider selected"))
    with pytest.raises(ValueError, match="input limit"):
        judge_once("가" * cg.DEFAULTS["input_bytes"], cg.POLICY, cg.DEFAULTS)


def test_websocket_saves_and_sends_the_adopted_body(monkeypatch):
    import asyncio
    import chat_runs
    import chat_streams as streams
    import episode_logger as episodes
    import system_ai_core as core
    import system_ai_memory as memory
    from chat_runs import ChatRuns
    from websocket_manager import WebSocketManager
    from execution_workers import create_executor
    install_judge(monkeypatch, [[claim(EYES)], []])
    install_lookup(monkeypatch, routes=False)
    sent, saved = [], []
    manager = WebSocketManager()

    async def send(client, payload):
        sent.append(payload)

    runner = NS(ai=NS())

    def stream(*args, **kwargs):
        yield {"type": "text", "content": EYES}
        result = yield from cg.CapabilityGuard(limits=dict(cg.DEFAULTS)).adopt(
            runner, "이미지 설명", EYES, [], cancel_check=kwargs["cancel_check"])
        yield {"type": "final", "content": result}

    runner.cognitive_stream = stream
    monkeypatch.setattr(chat_runs, "registry", ChatRuns())
    monkeypatch.setattr(streams, "manager", manager)
    monkeypatch.setattr(manager, "send_message", send)
    monkeypatch.setattr(episodes.EpisodeLogger, "start_episode", lambda *a, **kw: None)
    monkeypatch.setattr(episodes.EpisodeLogger, "end_episode", lambda: None)
    monkeypatch.setattr("model_resolver.resolve", lambda role: {"provider": "ollama", "model": "fixture", "api_key": ""})
    monkeypatch.setattr(core, "get_system_ai_runner", lambda: runner)
    monkeypatch.setattr(memory, "create_task", lambda **kw: None)
    monkeypatch.setattr(memory, "delete_task", lambda *a: None)
    monkeypatch.setattr(memory, "get_task", lambda *a: None)
    monkeypatch.setattr(memory, "save_conversation", lambda *a, **kw: saved.append(a))
    monkeypatch.setattr(memory, "get_history_for_ai", lambda **kw: [])
    with create_executor("test-capability-chat", max_workers=1) as pool:
        monkeypatch.setattr(streams, "executor", pool)
        asyncio.run(streams.handle_system_ai_chat_stream("fixture", {"message": "이미지 설명"}))
    adopted = next(m["content"] for m in sent if m["type"] == "response")
    assert adopted.startswith(EYES) and "확인되지 않았다는 표시" in adopted
    assert ("assistant", adopted) in saved
    assert sent[-1]["type"] == "end"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))


