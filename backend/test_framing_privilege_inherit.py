"""THINK 판정이면 의식이 매번 새로 규정한다 — 직전 규정도, 옛 수리 권한도 물려받지 않는다."""
import boot_paths  # noqa: F401
from types import SimpleNamespace
import pytest
from cognitive_consciousness import CognitiveConsciousnessMixin


@pytest.fixture
def run():
    def check(repair_framing, fresh_repair=False):
        class Runner(CognitiveConsciousnessMixin):
            calls = 0
            def _run_consciousness(self, *a, **kw):
                self.calls += 1
                return {'task_framing': '새 지도', 'achievement_criteria': '새 기준', 'needs_repair': fresh_repair}
        runner = Runner()
        return runner, runner._run_consciousness_or_reuse('이어해', [], '')
    return check


def test_repair_framing_reawakens_and_does_not_inherit(run):
    runner, out = run(True)
    assert runner.calls == 1 and not out.get('needs_repair')


def test_plain_framing_is_fresh_without_inherited_privilege(run):
    runner, out = run(False)
    assert runner.calls == 1 and not out.get('needs_repair')
    assert out['criteria'] == [{'text': '새 기준'}]


@pytest.mark.parametrize('message', ['#repair 로그 화면 줄바꿈을 고쳐줘', '로그 화면 줄바꿈을 고쳐줘 #repair',
                                     '#repair #think 로그 화면 줄바꿈을 고쳐줘', '로그 화면 줄바꿈을 고쳐줘'])
def test_program_fixes_are_framed_by_consciousness_like_any_other_task(monkeypatch, message):
    """프로그램을 고치는 일도 평소 턴이다 — 의식이 어떻게 고칠지 규정하고, 따로 붙는 수리 정책·권한은 없다.
    (2026-11-17 이전에는 #repair 가 붙으면 의식 없이 요청문이 그대로 과제와 완료 기준이 됐다.)"""
    monkeypatch.setattr('thread_context.get_task_origin', lambda: 'user')

    class Runner(CognitiveConsciousnessMixin):
        calls = 0
        def _run_consciousness(self, user_message, history, memory='', **kw):
            self.calls += 1
            return {'task_framing': '줄바꿈 스타일의 원인을 찾아 고친다',
                    'criteria': [{'text': '긴 줄이 화면 폭 안에서 줄바꿈된다'}]}
    runner = Runner()
    if '#repair' in message:   # 옛 태그는 의식을 거치는 평소 턴으로 읽는다
        assert runner._decide_request_type(message) == ('THINK', None)
    out = runner._run_consciousness_or_reuse(message, [], '')
    assert runner.calls == 1
    assert out['_framing_source'] == 'fresh_consciousness' and '_repair_policy' not in out
    assert out['task_framing'] == '줄바꿈 스타일의 원인을 찾아 고친다'     # 요청문을 그대로 쓰지 않는다
    assert out['criteria'] == [{'text': '긴 줄이 화면 폭 안에서 줄바꿈된다'}]


if __name__ == '__main__':
    import sys
    raise SystemExit(pytest.main([__file__] + sys.argv[1:]))
