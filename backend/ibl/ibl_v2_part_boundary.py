"""A part can yield before a steerable call. Replay binds a decision to that exact call."""
import json

from ibl_v2_ir import Fault, digest, pack, unpack
from ibl_run_parts import PENDING, UNDECIDED, _body, _event, _parts, _wire, snapshot


def overlaps(db, request, part_id, parents):
    """Scopes carry ancestry for conflict checks, never for granting access."""
    if not request.get('scope'):
        return True  # old node-only coordinates have no proved disjoint activation
    row = db.execute('SELECT route FROM control_scopes WHERE scope_id=?', (request['scope'],)).fetchone()
    path = json.loads(row[0]).get('parts', []) if row else []
    return part_id in path or bool(path and path[-1] in parents)


def check_control(db, payload, request_id):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='part_events'").fetchone():
        return
    if db.execute('SELECT 1 FROM part_events WHERE request_id=?', (request_id,)).fetchone():
        raise ValueError('같은 request_id로 다른 변경을 보낼 수 없습니다')
    for part in _parts(db).values():
        if part['state'] in UNDECIDED | {'selected'} and overlaps(db, payload, part['part_id'], part['parents']):
            raise ValueError('같은 범위의 부분 보류가 있습니다')


def check_hold(db, parts, part_id, parents):
    for part in parts.values():
        if (part['state'] in UNDECIDED | {'selected'}
                and (part_id in part['parents'] or part['part_id'] in parents)):
            raise ValueError('부모와 자식을 동시에 보류할 수 없습니다')
    for (payload,) in db.execute("SELECT payload FROM control_requests WHERE state='accepted'"):
        if overlaps(db, json.loads(payload), part_id, parents):
            raise ValueError('같은 범위에 아직 적용하지 않은 호출 조향이 있습니다')


def proposal(payload, stored, meta):
    from ibl_callable_contract import checked_values, selected
    from ibl_function_control import replacement_plan
    target = stored['target']
    site = meta['targets'].get(target['node_id'])
    if not site or site['revision'] != target['revision']:
        raise ValueError('호출 계약이 달라졌습니다')
    contract = site['contract']
    args = unpack(stored['original'])
    if target['control'] == 'definition':
        if 'definition' not in payload:
            raise ValueError('순수 함수 본문(definition)이 필요합니다')
        from ibl_v2_runtime import Runtime
        from ibl_v2_types import guard
        from common.expression_eval import Binding
        trial = Runtime(replacement_plan(payload['definition'], contract))
        trial.local.pure_required = True
        try:
            result = trial.frame(trial.plan.root, {k: Binding(v) for k, v in args.items()})
            guard(result.value, contract['result'], '함수 반환값')
        except Fault as exc:
            raise ValueError(str(exc)) from exc
        finally:
            trial.resources.close()
        edit = {'definition': payload['definition']}
    else:
        changes = payload.get('changes')
        if not isinstance(changes, dict) or not changes or changes.keys() - contract['params'].keys():
            raise ValueError('계약에 있는 호출 인자(changes)가 필요합니다')
        try:
            effective, _ = checked_values(contract, {**args, **changes})
            if set(effective['effects']) != set(selected(contract, args)['effects']):
                raise ValueError('호출 효과를 바꿀 수 없습니다')
        except (Fault, TypeError) as exc:
            raise ValueError(str(exc)) from exc
        edit = {'changes': changes}
    return pack(edit), [{'check': target['control'], 'status': 'passed'},
                        {'check': 'admission', 'status': 'at_boundary'}]


def before(runtime, node, args, scope_id):
    """Count only serial, eligible boundaries. Never hold a worker while waiting for a decision."""
    serial = getattr(runtime.local, 'part_serial', ())
    if not serial or getattr(runtime.local, 'in_final', False) or getattr(runtime.local, 'pure_required', False):
        return
    journal = runtime.journal
    site = journal.control['targets'][node.id]
    if set(site['effects']) - {'read_external', 'pure'}:
        return
    owner = runtime.parts
    with owner.lock:
        for join, index in serial:
            join.cursors[index] = join.cursors.get(index, 0) + 1
        if not owner.dirty:
            return
        with journal.lock:
            db = journal.db
            parts = _parts(db)
            for join, index in serial:
                part = parts.get(f'{join.id}.{index}')
                if (not part or part['at'] != 'next_boundary' or part['state'] == 'released'
                        or join.cursors[index] <= part['cursor']):
                    continue
                if part.get('target') and part['target'].get('position') != join.cursors[index]:
                    continue
                if not part.get('target') and (part['snapshot_seq'] or part['choice'] == 'original'):
                    continue  # held at return, or withdrawn before reaching a call
                wire = _wire(args.value)
                if wire is None:
                    continue
                _, _, call_id = runtime.call_coordinate(node)
                target = {'position': join.cursors[index], 'node_id': node.id, 'call_id': call_id, 'action': site['action'],
                          'revision': site['revision'], 'control': site['controls'][0],
                          'params': list(site['contract']['params'])}
                if ((part.get('input_hash') and part['input_hash'] != digest(_wire(join.items[index])))
                        or (part.get('target') and (target != part['target'] or digest(wire) != part['original_hash']))):
                    raise Fault('PART_CHANGED', '보류한 호출의 위치·판본·입력이 달라졌습니다.', node, kind='protocol')
                if not part.get('target'):
                    from ibl_run_control import invocation_id
                    ordinal = journal.control_counts.get((scope_id, node.id), 0) + 1
                    if invocation_id(db, node.id, ordinal, scope_id):
                        # A receipt replay is not a new call. Keep looking for a future one.
                        continue
                    with db:
                        snapshot(db, part, join, index, args, wire, target)
                if part['state'] in UNDECIDED:
                    owner.settled[join.id] = 'held'
                    raise Fault(PENDING, '다음 호출 전에 결정을 기다립니다.', node, kind='suspended',
                                details={'parts': [join.pending(part)], 'join_id': join.id})
                owner.visited.add(part['part_id'])
                if part['choice'] == 'original':
                    with db:
                        applied(db, part)
                    return
                candidate = _body(db, part['candidates'][part['candidate_ref']]['seq'])
                return part, unpack(candidate['value'])


def applied(db, part):
    if not part.get('applied_at'):
        _event(db, part, 'applied', {'choice': part['choice'], 'candidate_ref': part['candidate_ref']}, actor='runtime')
