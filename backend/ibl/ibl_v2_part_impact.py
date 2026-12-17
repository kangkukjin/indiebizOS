"""합류 때의 값 근거와 실제 후속 소비를 연결한다. 관측은 재평가·효과를 시작하지 않는다."""
import json

from ibl_v2_ir import Fault, digest


def remember(join):
    """원문 복제 없이 결괏값의 근거 좌표만 기존 continuation 결과와 함께 저장한다."""
    owner = join.owner
    if len(owner.index) >= 4096:
        return
    runtime = owner.runtime
    rows = []
    for i in range(join.count):
        binding = join.value(i)
        if not binding or owner.index_left <= 0:
            rows.append(None)
            continue
        # Record의 직계 칸은 전체 행을 거치지 않고 선택되기도 한다.
        roots = sorted(binding.evidence)
        fields = {}
        if binding.parts and isinstance(binding.value, dict) and len(binding.parts) <= 64:
            fields = {k: sorted(v.evidence | binding.control) for k, v in binding.parts.items()}
        owner.index_left -= 1 + len(roots) + sum(map(len, fields.values()))
        rows.append([roots, fields])
    owner.index[join.id] = {'kind': join.kind, 'parents': join.parents, 'rows': join.count,
                            'line': (runtime.source_map.get(join.node.id) or {}).get('line'),
                            'name': join.node.data.get('action'), 'after': len(runtime.trace), 'roots': rows}


def current(db, owner):
    if owner:
        return {'_part_index': owner.index, 'evidence': owner.runtime.trace,
                'source_map': owner.runtime.source_map}
    row = db.execute('SELECT result FROM continuation').fetchone()
    return json.loads(row[0]) if row and row[0] else {}


def groups(result):
    return [{'join_id': key, 'state': 'joined', **{k: v for k, v in entry.items() if k not in ('roots', 'after')}}
            for key, entry in result.get('_part_index', {}).items()]


def effects(db, *, uncertain_only=False):
    where = ' AND receipt IS NULL' if uncertain_only else ''
    for cid, raw, info in db.execute('SELECT id,receipt,call_info FROM calls WHERE state_change=1' + where + ' ORDER BY rowid'):
        receipt = json.loads(raw) if raw else {}
        state = ('returned' if 'value' in receipt else 'not_started' if receipt.get('suspended') else
                 'failed' if 'error' in receipt else 'EFFECT_UNCERTAIN')
        yield {'call_id': cid, 'action': (json.loads(info) if info else {}).get('action'), 'state': state}


def impact(db, result, entry, index, field):
    """순서가 있는 실제 근거 DAG. 제어 의존도 따르되 선택되지 않은 감사 부모는 따라가지 않는다."""
    if len(field) > 1 or field and not isinstance(field[0], str):
        raise ValueError('영향 조회의 field는 반환 레코드의 칸 이름 한 개입니다')
    row = entry['roots'][index] if entry else None
    roots, fields = row or ([], {})
    if field and field[0] not in fields:
        raise ValueError('이 칸의 근거를 따로 확인할 수 없습니다')
    trace = result.get('evidence', [])
    after = entry['after'] if entry else 0
    seen = set(fields[field[0]]) if field else set(roots).union(*fields.values())
    shared = set()
    if field:
        # 한 칸의 근거와 행 전체를 전달한 경로를 모두 추적한다.
        siblings = set().union(*(v for k, v in fields.items() if k != field[0]))
        shared = seen & siblings
        seen.update(set(roots) - siblings)
    unknown = bool(shared) or not seen or not result.get('source_complete') or not result.get('success')
    if entry:
        for i, other in enumerate(entry['roots']):
            if i != index and other and seen.intersection(set(other[0]).union(*other[1].values())):
                unknown = True   # 여러 행이 같은 근거를 공유하면 한 행에만 귀속할 수 없다
    calls, computations, affected = {}, {}, []
    for event in trace:
        if event['id'] <= after:
            continue
        parents = event.get('selected_parents', event['parents'])
        if not (seen.intersection(parents) or seen.intersection(event.get('control', ()))):
            continue
        seen.add(event['id'])
        kind, node = event['kind'], event['node_id']
        if kind == 'invoke' and event.get('call_id'):
            calls[event['call_id']] = event
        elif kind in ('binary', 'unary', 'pure_call', 'selection', 'record', 'list', 'field', 'index', 'if'):
            computations[node] = {'node_id': node, 'kind': kind,
                                  'line': result.get('source_map', {}).get(node, {}).get('line')}
    for effect in effects(db):
        invoke = calls.get(effect['call_id'])
        if invoke or effect['state'] == 'EFFECT_UNCERTAIN' or not row:
            affected.append({**effect, 'targets': (invoke or {}).get('targets', {}),
                             'dependency': 'observed' if invoke else 'unknown'})
            unknown |= effect['state'] == 'EFFECT_UNCERTAIN' or not invoke
    return {'status': 'unknown' if unknown else 'observed', 'field': field, 'available_fields': sorted(fields),
            'effects': affected,
            'computations': list(computations.values())[:100], 'computation_count': len(computations),
            'result_used': True if seen.intersection(result.get('_result_roots', [])) else None if unknown else False,
            'automatic_replay': False, 'repair': 'check_required'}


def _prefix(record):
    """호출·분기·정의까지는 소스 좌표도 유지한다. 그 뒤 순수 결과 계산만 바꿀 수 있다."""
    from ibl_v2_parser import parse
    from ibl_v2_repair_graph import walk
    source = record['source']
    end = 0
    for statement in parse(source).data['statements']:
        if any(n.kind in ('def', 'call', 'named_call', 'parallel', 'each', 'callable_ref') for n in walk(statement)):
            end = statement.end
    library = record['library_source']
    return source[:end], library, len(source) if library else None


def inheritance(db, old, record):
    from ibl_run_parts import _parts, _body
    parts = _parts(db)
    if not parts:
        if old.get('part_history'):
            raise Fault('REPAIR_CHANGED', '계승한 부분 이력이 사라졌습니다.', kind='protocol')
        return [], None
    from ibl_run_journal import receipt_access_scope
    meta = json.loads(db.execute('SELECT data FROM control_meta').fetchone()[0])
    if meta['access_scope'] != receipt_access_scope():
        raise Fault('REPAIR_CHANGED', '부분 결정의 접근 주체가 다릅니다.', kind='permission')
    if any(p['state'] != 'joined' for p in parts.values()) or _prefix(old) != _prefix(record):
        raise Fault('REPAIR_UNSUPPORTED', '모든 결정이 합류한 뒤 부분을 만드는 호출·정의·앞 계산을 그대로 두고 '
                    '순수 후속 계산만 고칠 수 있습니다.', kind='protocol')
    inherited = []
    for part in parts.values():
        snap = _body(db, part['snapshot_seq']) if part['snapshot_seq'] else None
        if not snap or digest(snap['original']) != part['original_hash'] or (
                part['input_hash'] and digest(snap['item']) != part['input_hash']):
            raise Fault('REPAIR_UNSUPPORTED', '부분 입력과 원안을 확인할 수 없습니다.', kind='protocol')
        if part['choice'] == 'candidate':
            c = part['candidates'][part['candidate_ref']]
            if digest(_body(db, c['seq'])['value']) != c['value_hash']:
                raise Fault('REPAIR_CHANGED', '합류한 후보의 값이 다릅니다.', kind='protocol')
        inherited.append({k: part[k] for k in ('part_id', 'choice', 'candidate_ref', 'original_hash')})
    history = db.execute("SELECT seq,part_id,join_id,idx,kind,request_hash,meta,body,at,actor FROM part_events "
                         "WHERE kind!='consumed' ORDER BY seq").fetchall()
    fingerprint = digest(history)
    if old.get('part_history') and old['part_history'] != fingerprint:
        raise Fault('REPAIR_CHANGED', '계승한 부분 이력이 달라졌습니다.', kind='protocol')
    return inherited, fingerprint
