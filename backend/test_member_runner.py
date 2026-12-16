"""회원 계획의 자료형 오류는 실행기 예외 전에 한 번 정정한다."""
import boot_paths  # noqa: F401
import json
from types import SimpleNamespace

import pytest
from member_runner import MemberRunner


@pytest.mark.parametrize('bad', [
    {'capability_focus': ['self:read']},
    {'ibl_focus': {'hint': [1]}},
    {'capability_focus': []},
    {'criteria': '완료'},
])
def test_malformed_member_plan_is_corrected_before_execution(monkeypatch, tmp_path, bad):
    import consciousness_agent
    runner = MemberRunner.__new__(MemberRunner)
    runner.config = {}
    runner.project_path = tmp_path
    monkeypatch.setattr(runner, '_role_provider', lambda role: SimpleNamespace(is_ready=True))
    monkeypatch.setattr(runner, '_load_role', lambda: '회원 역할')
    monkeypatch.setattr(runner, '_build_system_prompt', lambda role: role)
    monkeypatch.setattr(runner, '_get_available_tools', lambda: ['execute_ibl'])
    good = {'task_framing': '출하량 비교', 'criteria': [{'text': '보고서 저장 및 재독'}]}
    responses = iter([json.dumps({**good, **bad}), json.dumps(good)])
    calls = []
    def respond(provider, prompt, **kwargs):
        calls.append(prompt)
        return next(responses)
    monkeypatch.setattr(consciousness_agent, 'call_oneshot_provider', respond)
    assert runner._run_consciousness('보고서 작성', []) == good
    assert len(calls) == 2 and 'validation_error' in calls[-1]


def test_retired_member_field_is_projected_without_retry(monkeypatch, tmp_path):
    import consciousness_agent
    runner = MemberRunner.__new__(MemberRunner)
    runner.config = {}
    runner.project_path = tmp_path
    monkeypatch.setattr(runner, '_role_provider', lambda role: SimpleNamespace(is_ready=True))
    monkeypatch.setattr(runner, '_load_role', lambda: '회원 역할')
    monkeypatch.setattr(runner, '_build_system_prompt', lambda role: role)
    monkeypatch.setattr(runner, '_get_available_tools', lambda: ['execute_ibl'])
    calls = []
    def respond(provider, prompt, **kwargs):
        calls.append(prompt)
        return json.dumps({'task_framing': '비교', 'ibl_focus': {
            'highlight_actions': 42, 'hint': '두 입력의 기준일을 확인'}})
    monkeypatch.setattr(consciousness_agent, 'call_oneshot_provider', respond)
    result = runner._run_consciousness('비교해줘', [])
    assert result == {'task_framing': '비교', 'capability_focus': {'hint': '두 입력의 기준일을 확인'}}
    assert len(calls) == 1


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__]))


@pytest.mark.parametrize("role,expected", [("classify", True), ("background", True), ("consciousness", False)])
def test_member_oneshot_settings(monkeypatch, tmp_path, role, expected):
    import model_resolver
    import providers
    runner = MemberRunner.__new__(MemberRunner)
    runner.project_path = tmp_path
    monkeypatch.setattr(model_resolver, "resolve", lambda role: {"provider": "fixture", "model": "model"})
    monkeypatch.setattr(providers, "create_initialized_provider", lambda name, **settings: settings)
    settings = runner._role_provider(role)
    assert settings["disable_thinking"] is expected
    assert settings["isolated_session"] and settings["no_tools"]


def test_member_memory_candidates_preserve_user_speech_and_exclude_voice_replies(monkeypatch):
    import consciousness_agent
    from voice_message import delegated_message
    runner = MemberRunner.__new__(MemberRunner)
    monkeypatch.setattr(runner, "_role_provider", lambda role: None)
    def select(provider, payload, **kwargs):
        candidates = json.loads(payload)["units"]
        assert [(c["scope"], c["text"]) for c in candidates] == [
            ("prior", "모임 창립일은 3월 20일이야."), ("current", "그 날짜를 다음에도 알려줘.")]
        return '{"request_ids":[2],"source_ids":[1,2]}'
    monkeypatch.setattr(consciousness_agent, "call_oneshot_provider", select)
    message = delegated_message("그 날짜를 다음에도 알려줘.", "사용자 모임 창립일은 3월 20일이야.\nAI 5월일 수도 있어요.")
    assert runner.select_local_memory(message) == ["모임 창립일은 3월 20일이야."]


def test_member_memory_selection_is_given_what_is_already_kept(monkeypatch):
    """2026-12-12: 앞 턴이 저장한 사실을 다음 턴이 다시 골라 쌓았다 — 선별은 보관된 기억을 입력으로 받는다."""
    import consciousness_agent
    from voice_message import delegated_message
    runner = MemberRunner.__new__(MemberRunner)
    monkeypatch.setattr(runner, "_role_provider", lambda role: None)
    seen = {}
    def select(provider, payload, **kwargs):
        seen.update(json.loads(payload), prompt=kwargs["system_prompt"])
        return '{"request_ids":[],"source_ids":[2]}'
    monkeypatch.setattr(consciousness_agent, "call_oneshot_provider", select)
    message = delegated_message("내 생일은 6월 29일이야.", "사용자 아내의 이름은 김희정이야.\nAI 네, 기억해 둘게요.")
    kept = ["아내 김희정의 생일은 11월 18일이다.", "", None]
    assert runner.select_local_memory(message, kept) == ["내 생일은 6월 29일이야."]
    assert seen["known"] == ["아내 김희정의 생일은 11월 18일이다."]
    assert [u["text"] for u in seen["units"]] == ["아내의 이름은 김희정이야.", "내 생일은 6월 29일이야."]
    assert "known" in seen["prompt"]
