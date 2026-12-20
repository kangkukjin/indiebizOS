"""Bound automatic review input without advancing the executor's delivery cursor."""
import json
from collections import Counter

from execution_situation import projection_groups, projection_row


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def reference(store, value):
    ref = store.evidence(value)
    return {'id': ref['id'], 'chars': ref['chars']}


def situation_view(store, snapshot, focus):
    """Same evidence vocabulary as Situation.prepare, different order and read channel."""
    groups = projection_groups(snapshot['observations'])
    omitted = Counter(g['kind'] for g in groups)
    selected = []
    remaining = 6000
    for group in sorted(groups, key=lambda g: g['record']['latest'].get('call_id') not in focus):
        kind = group['kind']
        row = group['record']['latest']
        if kind in {'request', 'history'} or row['facet'] == 'recovery':
            continue  # already in goal, events and incident list
        if (kind == 'diagnostics' and isinstance(row['value'], dict)
                and not row['value'].get('total', 1)):
            continue
        item = projection_row(group, compact=True)
        cost = len(encode(item).encode())
        if cost <= remaining:
            remaining -= cost
            selected.append(item)
            omitted[kind] -= 1
            if remaining < 160:
                break
    return {'projection_revision': snapshot['projection_revision'],
            'evidence': reference(store, snapshot), 'observations': selected,
            'omitted_groups': dict(+omitted),
            'deduplicated': sum(len(g['aliases']) for g in groups)}


def event_preview(event, chars):
    row = {k: event[k] for k in ('id', 'name', 'seq', 'kind', 'is_error') if k in event}
    for field in ('input', 'evidence'):
        if field in event:
            ref = event[field]
            row[field] = {'id': ref.get('id'), 'chars': ref.get('chars'),
                          'excerpt': ref.get('excerpt', '')[:chars]}
    return row


def focus_state(store, state, failures=()):
    """Keep both ends of failed calls even when progress has evicted them from recent."""
    events = {e['seq']: e for e in state['events']}
    for pair in failures:
        events.update({e['seq']: e for e in pair})
    events = sorted(events.values(), key=lambda e: e['seq'])
    focus = {e.get('id') for e in events if e.get('is_error') and e.get('id')}
    # Earlier successful results can be the counterexample that explains a failure.
    state['events'] = [e if e.get('id') in focus or i >= len(events) - 6
                       else event_preview(e, 120)
                       for i, e in enumerate(events)
                       if e.get('id') in focus or i >= len(events) - 6 or e['kind'] == 'tool.finished']
    state['events_omitted'] = len(events) - len(state['events'])
    state['evidence_hint'] = 'supervision op=evidence, id로 원문 조회. 생략한 사건은 id=events, offset=seq.'
    if 'execution_situation' in state:
        state['execution_situation'] = situation_view(store, state['execution_situation'], focus)
    incidents = state['recovery_incidents']
    if len(incidents) > 4 or len(encode(incidents).encode()) > 6000:
        state['incidents_evidence'] = reference(store, incidents)
        state['recovery_incidents'] = [
            {k: r[k] for k in ('incident_ref', 'revision', 'origin', 'signal', 'resolution', 'observation_refs')}
            for r in incidents if r['origin']['call_id'] in focus or r in incidents[-2:]]
    return state


def fit_review(controller, prompt, suffix, role, schema):
    """One UTF-8 byte per token as a conservative allowance for the known first input.
    Provider framing, later tool rounds and actual cache accounting remain separate.
    """
    if controller.config['budget_mode'] == 'hard':
        allowance = controller.model_budget_remaining()['input']
    else:
        allowance = (controller.config['review_input_reserve']
                     - controller.phase_usage.get('review', {}).get('input', 0))
    fixed = len((role + json.dumps(schema, ensure_ascii=False) + suffix).encode())
    original = fixed + len(prompt.encode())
    if original > allowance:
        try:
            state = json.loads(prompt)
        except ValueError:
            state = None
        if isinstance(state, dict) and 'trigger' in state:
            # Preserve goal, failures and references. Read bulky context on demand.
            core = {k: state[k] for k in ('trigger', 'original_goal', 'executor_paused', 'cursor',
                    'evidence_hint', 'earlier_events', 'open_issue_count', 'recovery_incident_count')
                    if k in state}
            core['review_state_evidence'] = reference(controller.store, state)
            core['events'] = [event_preview(e, 240) for e in state.get('events', [])
                              if e.get('kind') in ('tool.started', 'tool.finished')]
            for k in ('framing', 'jobs', 'checkpoint', 'recovery_incidents', 'problem_chart'):
                if state.get(k):
                    value = state[k]
                    core[k] = value if len(encode(value).encode()) <= 1500 else {'evidence': reference(controller.store, value)}
            prompt = encode(core)
    size = fixed + len(prompt.encode())
    controller.log('review.input', role='harness', known_utf8_bytes=size, original_bytes=original,
                   remaining_input_tokens=allowance, admitted=size <= allowance)
    return prompt + suffix if size <= allowance else None
