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


def test_fields_shown_to_the_member_model_reach_the_executor(monkeypatch, tmp_path):
    """회원 모델에게 공개한 execute_ibl 필드는 실행기 입구까지 간다(2026-12-16: reuse 가 추림에서 빠져 조용히 사라졌다)."""
    import threading
    import member_runtime
    import system_tools_ibl
    runner = MemberRunner.__new__(MemberRunner)
    runner.config = {}
    runner.project_path = tmp_path
    seen = []
    monkeypatch.setattr(system_tools_ibl, '_execute_ibl_unified',
                        lambda request, *a, **kw: seen.append(request) or '{}')
    token = member_runtime._turn.set({'cancel': threading.Event(), 'path': str(tmp_path)})
    try:
        tool = next(t for t in runner._build_ibl_tools() if t['name'] == 'execute_ibl')
        # 실행 앞에서 따로 처리하는 필드: read_result·describe(조회), finish_media(공급자 경계가 뗀다).
        shown = set(tool['input_schema']['properties']) - {'read_result', 'describe', 'finish_media'}
        assert 'reuse' in shown
        sent = {name: 'probe-' + name for name in shown}
        sent.update(code='return 1', edition=2, reuse={'run_id': 'a' * 32, 'models': False})
        runner._execute_member_tool('execute_ibl', sent)
    finally:
        member_runtime._turn.reset(token)
    assert seen[0]['reuse'] == {'run_id': 'a' * 32, 'models': False}
    assert shown - set(seen[0]) == set()


def test_member_reuse_runs_through_the_real_executor_inside_the_members_own_runs(monkeypatch, tmp_path):
    """회원이 고른 reuse 는 실제 실행기에서 적중하고, 격리는 기존 원장이 맡는다(회원 전용 경로·주체/기기 대조)."""
    import threading
    import ibl_v2_adapters
    import member_runtime
    import principal
    from test_model_reuse_and_pdf_ocr import model_registry
    calls = []
    monkeypatch.setattr(ibl_v2_adapters, 'load_registry', lambda *a: model_registry(calls, ['a']))
    runner = MemberRunner.__new__(MemberRunner)
    runner.config = {}
    runner.project_path = tmp_path

    def run(who, tool_input, device=None):
        home = tmp_path / who
        home.mkdir(exist_ok=True)
        token = member_runtime._turn.set({'cancel': threading.Event(), 'path': str(home)})
        try:
            with principal.narrow(principal.member(who, device_id=device or 'pc-' + who)):
                return json.loads(runner._execute_member_tool('execute_ibl', tool_input))
        finally:
            member_runtime._turn.reset(token)

    code = '#!ibl edition=2\nreturn [t:model]{text:"source"}'
    first = run('a', {'code': code})
    rid = first['continuation']['reuse_args']['reuse']['run_id']
    assert len(calls) == 1
    reused = run('a', {'code': code + '.answer', 'reuse': {'run_id': rid}})
    assert reused['value'] == 'source' and reused['reuse']['model_calls'] == 1 and len(calls) == 1
    # models:false 는 그대로 닿아 독립 판단을 새로 한다.
    fresh = run('a', {'code': code + '.answer', 'reuse': {'run_id': rid, 'models': False}})
    assert fresh['value'] == 'source' and len(calls) == 2
    # 다른 회원은 그 실행 ID 를 열지 못하고, 새 실행도 일어나지 않는다.
    other = run('b', {'code': code + '.answer', 'reuse': {'run_id': rid}})
    assert other['success'] is False and other['executed'] is False
    assert other['diagnostic']['code'] == 'REUSE_NOT_FOUND' and len(calls) == 2
    # 같은 회원이라도 다른 기기에서는 옛 영수증을 빌리지 않고 그 호출을 새로 한다.
    moved = run('a', {'code': code + '.answer', 'reuse': {'run_id': rid}}, device='pc-other')
    assert moved['value'] == 'source' and len(calls) == 3
