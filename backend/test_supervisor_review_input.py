"""Replay the failure/repair boundary without a provider or external actions."""
import json
import threading

import boot_paths  # noqa: F401
import pytest
from execution_situation import Situation
from supervisor_review_input import encode, fit_review
from test_conscious_supervisor import supervisor, trigger_verdict  # noqa: F401
from test_supervisor_runtime import install_agent, rows


def finish(c, payload, error=True, **extra):
    key = c._start('execute_ibl', payload)
    c._finish(key, {'success': not error, **extra}, error=error)


def rejected(revision='a', replacement='fixed'):
    return {'code': '$rejected:' + revision * 64,
            'code_edits': [{'old': 'a', 'new': replacement}]}


def failures(c):
    finish(c, {'code': 'return $x[0]'}, diagnostic={'code': 'FIELD_TYPE'})
    finish(c, rejected(replacement='bad'), executed=False, error_message='code_edits')


def test_evidence_projection_keeps_failure_with_long_history(supervisor, monkeypatch):
    c = supervisor
    situation = Situation('o', 't', lambda *a, **kw: None, c.store.evidence)
    for i in range(250):
        situation.observe({'kind': 'call', 'id': str(i)}, 'diagnostics',
                          {'total': 1, 'items': ['x' * 500]}, source='test')
    failures(c)
    for i in range(30):
        c.progress(str(i))
    monkeypatch.setattr('execution_situation.current', lambda *a: situation)
    state = c.state(review='repeated_failure')
    view = state['execution_situation']
    assert len(encode(view).encode()) < 7000 and view['omitted_groups']['diagnostics'] > 200
    assert 'FIELD_TYPE' in encode(state['events']) and 'code_edits' in encode(state['events'])
    assert sum(e['kind'] == 'tool.started' for e in state['events']) == 2
    page = c.store.read_evidence(view['evidence']['id'], limit=None)
    assert page['integrity'] == 'verified'
    assert json.loads(page['text']) == situation.snapshot()
    assert not situation.cursors and not situation.pending


@pytest.mark.parametrize('mode', ['soft', 'hard'])
def test_budget_includes_role_tools_and_context(supervisor, monkeypatch, mode):
    c = supervisor
    c.config.update(budget_mode=mode, review_input_reserve=12000,
                    max_input_tokens=92000, final_input_reserve=80000)
    state = {'original_goal': 'goal', 'trigger': 'milestone', 'framing': 'x' * 90000}
    prompt = fit_review(c, encode(state), '', 'role', [])
    assert json.loads(prompt)['review_state_evidence']['id']
    monkeypatch.setattr('supervisor_runtime.tool_context', lambda *a, **kw: {'x': '가' * 5000})
    install_agent(monkeypatch, lambda: pytest.fail('over budget'))
    c.review('milestone')
    assert not c.reviews and not c.pending
    assert any(e.get('stop_kind') == 'input_budget' for e in rows(c))
    assert not any(e['kind'] in {'model.started', 'decision'} for e in rows(c))


def test_same_revision_has_a_bounded_chance_to_finish(supervisor, monkeypatch):
    c = supervisor
    seen = []
    monkeypatch.setattr('supervisor_runtime.invoke', lambda *a, **kw: seen.append(1) or '{}')
    failures(c)
    at = c.failure_review.current['at']
    c.tick(at + 3)
    key = c._start('execute_ibl', rejected())
    c.tick(at + 10)
    c._finish(key, {'success': True, 'executed': True})
    c.tick(at + 20)
    assert not seen and not c.trigger and c.reviews == 0


@pytest.mark.parametrize('change', ['unrelated', 'failed_again', 'stalled', 'check', 'pending'])
def test_unresolved_revision_still_reviewed(supervisor, monkeypatch, change):
    c = supervisor
    failures(c)
    c.failure_review.current['at'] -= 200
    if change == 'stalled':
        c._start('execute_ibl', rejected())
    elif change == 'failed_again':
        finish(c, rejected(), executed=True, diagnostic={'code': 'ASSERTION_FAILED'})
    elif change == 'pending':
        finish(c, rejected(), error=False, accepted=True, terminal=False)
    elif change == 'check':
        finish(c, rejected(), error=False, mode='check', executed=False)
    else:
        finish(c, rejected('b'), error=False, executed=True)
    monkeypatch.setattr('supervisor_runtime.invoke', lambda *a, **kw: trigger_verdict(c, 'fix'))
    c.tick()
    assert c.reviews == 1 and c.boundary()['findings'][0]['instruction'] == 'fix'


def test_provider_setup_race_does_not_spend_a_review(supervisor, monkeypatch):
    c = supervisor
    failures(c)
    c.failure_review.current['at'] -= 10
    install_agent(monkeypatch, lambda: pytest.fail('recovered during setup'))

    def context(*a, **kw):
        finish(c, rejected(), error=False, executed=True)
        return {}

    monkeypatch.setattr('supervisor_runtime.tool_context', context)
    c.tick()
    assert not c.reviews and any(e.get('stop_kind') == 'trigger_changed' for e in rows(c))


@pytest.mark.parametrize('same', [False, True])
def test_recovery_during_inference(supervisor, monkeypatch, same):
    c = supervisor
    failures(c)
    c.failure_review.current['at'] -= 10
    entered, ready = threading.Event(), threading.Event()

    def review(*args, **kwargs):
        entered.set()
        assert ready.wait(5)
        return trigger_verdict(c, 'fix')

    monkeypatch.setattr('supervisor_runtime.invoke', review)
    thread = threading.Thread(target=c.tick)
    thread.start()
    assert entered.wait(5)
    finish(c, rejected('a' if same else 'b'), error=False, executed=True)
    ready.set()
    thread.join(5)
    assert not thread.is_alive() and c.reviews == 1
    assert (c.boundary() is None) == same


@pytest.mark.parametrize('case', ['changed', 'identical', 'whitespace', 'write', 'different_target', 'different_input'])
def test_changed_read_can_receive_advice_with_result(supervisor, monkeypatch, case):
    c = supervisor
    inputs = {'a': {'$ref': '1' * 64}, 'b': {'$ref': '2' * 64}}
    code = '[sense:sqlite]{path:"one",query:$a.query} & [sense:sqlite]{path:"two",query:$b.query}'
    for _ in range(2):
        finish(c, {'code': code, 'inputs': inputs}, incomplete_sources={'failed': True})
    monkeypatch.setattr('supervisor_runtime.invoke', lambda *a, **kw: trigger_verdict(c, 'check pairing'))
    c.tick()
    patch = code.replace('$a.', '$c.').replace('$b.', '$a.').replace('$c.', '$b.')
    if case == 'identical':
        patch = code
    if case == 'whitespace':
        patch = code + ' '
    if case == 'write':
        patch += '; [self:write]{path:"f",content:"x"}'
    if case == 'different_target':
        patch = patch.replace('one', 'three')
    if case == 'different_input':
        inputs = {**inputs, 'a': {'$ref': '3' * 64}}
    called = []
    result = json.loads(c.run_tool('execute_ibl', {'code': patch, 'inputs': inputs},
                                   lambda: called.append(1) or {'success': True, 'value': [1, 2]}))
    assert bool(called) == (case == 'changed')
    assert result['supervisor_instruction'] and not c.boundary()
    if called:
        assert result['already_executed'] and result['value'] == [1, 2]
    else:
        assert result['not_executed']


def test_earlier_success_remains_addressable(supervisor):
    c = supervisor
    finish(c, {'code': 'return 1'}, error=False, value='older success')
    ref = c.recent[-1]['evidence']
    for i in range(10):
        c.progress(str(i))
    failures(c)
    state = c.state(review='repeated_failure')
    preview = next(e['evidence'] for e in state['events'] if e.get('is_error') is False)
    assert preview['id'] == ref['id'] and 'older success' in preview['excerpt']
