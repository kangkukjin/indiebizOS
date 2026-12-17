"""보류된 반환값 보완. 외부 실행을 시작하지 않고, 확정 자료만 선택한 경로로 옮긴다."""
import json

from common.expression_eval import Binding
from ibl_v2_ir import Fault, digest, pack, unpack
from ibl_v2_completion import reference_binding, selected_events


def context(ref, part, revision):
    return digest([ref, part['part_id'], revision, part['input_hash'], part['original_hash']])


def path(keys):
    if not isinstance(keys, list) or len(keys) > 32 or not all(
            isinstance(k, str) or (type(k) is int and k >= 0) for k in keys):
        raise ValueError('경로는 칸 이름 또는 0부터 세는 위치의 배열입니다')
    return keys


def select(value, keys):
    for k in keys:
        if not (isinstance(value, dict) and k in value or
                isinstance(value, list) and type(k) is int and k < len(value)):
            raise ValueError('결과 또는 원안에 해당 경로가 없습니다')
        value = value[k]
    return value


def _read(ref, scope, token, human):
    from ibl_run_control import connection
    with connection(ref, any_actor=human) as (db, meta, _):
        saved, result = db.execute('SELECT request,result FROM continuation').fetchone()
        request = unpack(json.loads(saved)['request'])
        if meta['access_scope'] != scope or (request.get('inputs') or {}).get('part_context') != token:
            raise ValueError('추가 조회의 접근 범위 또는 part_context가 이 부분의 판본과 다릅니다')
        state, ended = db.execute('SELECT status,ended FROM lifecycle').fetchone()
        if state != 'completed' or not result:
            raise ValueError('추가 조회가 확정되지 않았습니다. status·wait로 완료를 확인하세요')
        result = json.loads(result)
        calls = db.execute('SELECT id,state_change,receipt FROM calls LIMIT 2').fetchall()
        if (not result.get('success') or not result.get('source_complete') or len(calls) != 1
                or calls[0][1] or not calls[0][2] or request.get('reuse')
                or any(result.get(k) and result[k].get('status') != 'satisfied'
                       for k in ('completion', 'component_completion'))):
            raise ValueError('원천과 완료가 확인된 독립 읽기 한 건만 보완에 사용할 수 있습니다')
        call_id, _, raw = calls[0]
        receipt = json.loads(raw)
        events = selected_events(result['evidence'], result.get('_result_roots', []))
        event = next((e for e in events if e['kind'] == 'invoke' and e.get('call_id') == call_id), None)
        if (not event or event['effects'] != ['read_external'] or receipt.get('access_scope') != scope
                or 'value' not in receipt or receipt.get('reuse_disabled')
                or digest(receipt['value']) != digest(result['value_wire']['data'])):
            raise ValueError('직접 반환한 읽기 영수증의 원문만 선택할 수 있습니다')
        return unpack(receipt['value']), {'call_id': call_id, 'action': event['action'],
                                          'targets': event.get('targets', {}), 'ended_at': ended}


def _answer(ref, project, token):
    import ibl_questions as questions
    from ibl_run_journal import journal_root
    if ref.get('owner') != journal_root(project).name:
        raise ValueError('다른 프로젝트의 물음입니다')
    try:
        with questions._transaction(questions._root(ref)) as db:
            row = questions._row(db, ref)
            supplied = json.loads(row['document']).get('context')
            if not (supplied == token or isinstance(supplied, list) and
                    any(r.get('part_context') == token for r in supplied)):
                raise ValueError('물음의 context에 이 판본의 part_context가 없습니다')
    except (LookupError, PermissionError) as exc:
        raise ValueError('이 작업의 물음을 찾지 못했습니다') from exc
    import task_receipts as tasks
    view = questions.status(ref)
    if view['state'] != tasks.SUCCEEDED:
        raise ValueError('아직 확정된 응답이 없습니다. 물음함이나 wait로 확인하세요')
    result = view['result']
    return result, {k: result[k] for k in ('answered_by', 'answered_at')}


def _delegation(ref, project, token):
    import task_receipts as tasks
    view = tasks.status(ref)
    if not (view.get('capabilities') or {}).get('steer') or view.get('worker_project') != project:
        raise ValueError('같은 프로젝트·세션이 소유한 과제 위임만 사용할 수 있습니다')
    if view['state'] != tasks.SUCCEEDED:
        raise ValueError('위임이 완료되지 않았습니다. 해당 위임에 steer·wait 후 다시 제안하세요')
    result = view['result']
    if isinstance(result, str):
        result = json.loads(result)
    if not isinstance(result, dict) or result.get('part_context') != token or 'value' not in result:
        raise ValueError('위임 결과에는 이 판본의 part_context와 value가 필요합니다')
    return result['value'], {'run_id': view.get('run_id'), 'accepted_at': view.get('accepted_at')}


def supplement(payload, meta, part, stored, human):
    import task_receipts as tasks
    ref = tasks.normalize_ref(payload['source_ref'])
    parent = meta['task_ref']
    if not ref or ref == parent or not isinstance(payload['source_ref'], dict):
        raise ValueError('부모 자신이 아닌 별도 결과의 task_ref가 필요합니다')
    token = context(parent, part, payload['revision'])
    project = parent['owner']
    if ref['kind'] == 'ibl_run' and ref.get('owner') == project:
        result, info = _read(ref, meta['access_scope'], token, human)
    elif ref['kind'] == 'question':
        result, info = _answer(ref, project, token)
    elif ref['kind'] == 'delegation':
        result, info = _delegation(ref, project, token)
    else:
        raise ValueError('같은 프로젝트의 ibl_run·question·delegation 참조가 필요합니다')
    source_path, field = path(payload.get('source_path', [])), path(payload.get('field', []))
    value = select(result, source_path)
    original = unpack(stored['original'])
    item = unpack(stored['item']) if stored['item'] is not None else None
    if isinstance(item, dict) and isinstance(original, dict):
        carried = {k: v for k, v in item.items() if isinstance(v, str) and v and original.get(k) == v}
        for depth in range(len(source_path) + 1):
            record = select(result, source_path[:depth])
            if isinstance(record, dict) and any(record[k] != carried[k] for k in carried.keys() & record.keys()):
                raise ValueError('보완 자료가 입력 항목의 대상·기준과 다릅니다')
    select(original, field)
    if field:
        select(original, field[:-1])[field[-1]] = value
    return original if field else value, dict(info, task_ref=ref, path=source_path, field=field,
                                              part_context=token, value_hash=digest(pack(value)))


def _children(value):
    if isinstance(value, dict):
        return value.keys()
    return range(len(value)) if isinstance(value, list) else ()


def _assemble(value, children):
    return Binding.record(children) if isinstance(value, dict) else Binding.sequence(list(children.values()))


def original_sources(runtime, binding):
    """후보 검사에 쓸 칸별 근거. 과거 event id는 보관하지 않는다."""
    trace = {e['id']: e for e in runtime.trace}
    records = []

    def visit(b, keys):
        if b.parts and len(keys) < 32:
            for key in b.parts:
                visit(b.select(key), keys + [key])
            return
        events = selected_events(trace, b.evidence)
        failed = {p for e in events if e['kind'] == 'tool_failure' for p in e['parents']}
        sources = [{'action': e['action'], 'targets': e.get('targets', {})}
                   for e in events if e['kind'] in ('invoke', 'part_source') and e['id'] not in failed]
        records.append({'path': keys, 'sources': sources, 'incomplete': any(e.get('incomplete') for e in events)})

    visit(binding, [])
    return records


def preview_original(runtime, stored):
    records = {tuple(row['path']): row for row in stored.get('origins', [])}
    markers = {}

    def build(value, keys):
        row = records.get(keys)
        if row is None and _children(value):
            return _assemble(value, {k: build(value[k], keys + (k,)) for k in _children(value)})
        parents = [runtime.event(runtime.plan.root, 'part_source', **source)
                   for source in (row or {}).get('sources', [])]
        eid = runtime.event(runtime.plan.root, 'part_input', parents, incomplete=bool(row and row['incomplete']))
        markers[eid] = list(keys)
        return Binding(value, frozenset({eid}))

    return build(unpack(stored['original']), ()), markers


def dependencies(runtime, result, markers):
    """순수 식에서 실제 선택한 원안 경로만 재개 시의 Binding에 다시 연결한다."""
    rows = []
    trace = {e['id']: e for e in runtime.trace}

    def visit(b, keys):
        if b.parts and len(keys) < 32:
            for key in b.parts:
                visit(b.select(key), keys + [key])
        else:
            rows.append([keys, [markers[e['id']] for e in selected_events(trace, b.evidence)
                                if e['id'] in markers]])
    visit(result, [])
    return rows


def rebuild(runtime, node, original, value, provenance, marker):
    source = provenance.get('source_ref')
    inputs = {tuple(k): paths for k, paths in provenance.get('dependencies', [])}
    supplied = None
    if source:
        field = source['field']
        selected = select(value, field)
        if digest(pack(selected)) != source['value_hash']:
            raise Fault('PART_CHANGED', '보완한 자료의 지문이 다릅니다.', node, kind='protocol')
        supplied = reference_binding(runtime, selected, source)
        if source.get('call_id'):
            eid = runtime.event(node, 'part_source', supplied.evidence, action=source['action'],
                                targets=source['targets'], source=source['task_ref'], call_id=source['call_id'])
            supplied = supplied.with_roots({eid})

    def bind(old, new, keys):
        if supplied is not None and list(keys) == field:
            return supplied.controlled({marker})
        into_source = supplied is not None and field[:len(keys)] == list(keys)
        if not into_source and old is not None and digest(pack(old.value)) == digest(pack(new)):
            return old
        if keys not in inputs and _children(new):
            def child(k):
                return old.select(k) if old and k in _children(old.value) else None
            return _assemble(new, {k: bind(child(k), new[k], keys + (k,)) for k in _children(new)})
        roots = set()
        for origin in inputs.get(keys, []):
            part = original
            for key in origin:
                part = part.select(key)
            roots.update(part.evidence)
        if keys:
            eid = runtime.event(node, 'part_field', roots | {marker}, field=list(keys))
            return Binding(new, frozenset({eid}))
        return Binding(new, frozenset(roots | {marker}))

    return bind(original, value, ()).controlled(original.control)
