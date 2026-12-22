"""명사의 성장 — 예 실행, 답의 차이, 쓰는 곳, 이름 바꾸기 (설계서 §6).

예는 `suppose` 의 rows 로 차린 작은 세계에서 돈다. 원천을 읽지 않으므로 세상이 변해도 깨지지 않는다.
판본·충돌·은퇴는 함수 원장이 하던 대로 한다. 여기서는 명사라서 더 보는 것만 다룬다.
"""
from common.expression_nouns import Apart
from common.expression_parser import definition_key
from common.expression_things import NounValue, Thing
from ibl_noun_open import is_open, settle
from ibl_v2_ir import Fault, Node

EXAMPLE_FIELDS = ('세계', '인자', '포함', '제외')
SHOW = 20


def _node(source):
    from ibl_v2_parser import parse
    return next((s for s in parse(source).data['statements'] if s.kind == 'def'), None)


def definition_params(source):
    """정의의 {인자: 기본값 노드 또는 None}."""
    return _node(source).data['params']


def is_noun(source):
    node = _node(source)
    return bool(node is not None and node.data.get('noun'))


def description_of(source, previous, kept):
    """설명을 따로 주지 않았으면 정의에 적은 뜻이 설명이다. 손으로 적은 설명은 그대로 둔다."""
    from ibl_noun_open import terms
    meaning = terms(_node(source)).get('뜻') if is_noun(source) else None
    before = terms(_node(previous)).get('뜻') if previous and is_noun(previous) else None
    return meaning if meaning and kept in ('', before) else kept


def examples(source):
    """정의에 적힌 예들 → [{칸: 원문}]."""
    node = _node(source)
    contract = (node.data.get('contract') if node is not None else None)
    listed = contract.data.get('fields', {}).get('examples') if isinstance(contract, Node) else None
    if listed is None:
        return []
    if listed.kind != 'list' or any(item.kind != 'record' for item in listed.data['values']):
        raise Fault('NOUN_EXAMPLE', 'examples는 [{세계:{…},인자:{…},포함:[…],제외:[…]}] 목록입니다.', kind='compile')
    out = []
    for item in listed.data['values']:
        fields = item.data['fields']
        strange = set(fields) - set(EXAMPLE_FIELDS)
        if strange or not {'포함', '제외'} & set(fields):
            raise Fault('NOUN_EXAMPLE', f"예의 칸은 {'·'.join(EXAMPLE_FIELDS)}이고 포함이나 제외가 있어야 합니다."
                        + (f" 받은 것: {', '.join(sorted(strange))}" if strange else ''), kind='compile')
        out.append({name: source[value.start:value.end] for name, value in fields.items()})
    return out


def _sealed(registry):
    """예 안에서는 원천을 읽지 못한다."""
    from dataclasses import replace

    def closed(key):
        def run(_runtime, _args, **_extra):
            raise Fault('NOUN_EXAMPLE', f"예가 원천 [{key}]을(를) 읽으려 했습니다. 그 원천을 읽는 명사의 행을 세계에 rows로 적으세요.")
        return run
    return {key: spec if spec.contract['effects'] == ['pure'] else replace(spec, run=closed(key))
            for key, spec in registry.items()}


def _matches(wanted, answer):
    from ibl_v2_nouns import _matches as row_matches
    rows = answer.rows
    if isinstance(wanted, dict) and not isinstance(wanted, Thing):
        return any(isinstance(r, dict) and row_matches(wanted, r) for r in rows)
    things = [t for r in rows for t in ([r] if isinstance(r, Thing) else
                                        [r.get(role) for role in answer.roles] if isinstance(r, dict) else [])]
    return any(t == wanted if isinstance(wanted, Thing) else t is not None and wanted in (t['id'], t['label']) for t in things)


def _evaluate(text, library, registry, inputs=None, *, alone=False):
    """프로그램 하나를 돌려 사물이 살아 있는 값으로. 실패는 Fault."""
    from ibl_v2_compile import compile_program
    from ibl_v2_ir import unpack
    from ibl_v2_runtime import Runtime
    plan = compile_program(text, registry, inputs=inputs or {}, definitions=library)
    if plan.issues:
        raise Fault(plan.issues[0]['code'], plan.issues[0]['message'], kind='compile')
    runtime = Runtime(plan, inputs or {})
    if alone:
        runtime.nouns.alike = 0, {}, Apart((), {}), []     # 예의 세계에는 이 몸이 확인한 같음도 다름도 없다.
    out = runtime.run()
    if not out['success']:
        raise Fault(out['diagnostic']['code'], out['error'])
    return unpack(out['value_wire']['data'])


def run_example(source, example, library, registry):
    """예 하나 → 어긋난 까닭의 목록. 비면 통과."""
    name = _node(source).data['name']
    call = f"[noun:{name}]{example.get('인자', '{}')}"
    if example.get('세계'):
        call = f"[suppose:{example['세계']}]{{ return {call} }}"
    parts = ', '.join(f"{part}:{example.get(part, '[]')}" for part in ('포함', '제외'))
    try:
        value = _evaluate(f"{source}\n$답 = {call}\nreturn {{답:$답, {parts}}}", library, _sealed(registry), alone=True)
    except Fault as exc:
        return [str(exc)]
    answer, shown = value['답'], lambda w: repr(w) if isinstance(w, Thing) else str(w)
    if not isinstance(answer, NounValue):
        return ['답이 명사값이 아닙니다.']
    return [f'있어야 하는데 없음: {shown(w)}' for w in value['포함'] if not _matches(w, answer)] + \
           [f'없어야 하는데 있음: {shown(w)}' for w in value['제외'] if _matches(w, answer)]


def failures(source, library, registry, listed=None):
    """[(예 번호, 까닭)] — 하나라도 있으면 저장하지 않는다."""
    listed = examples(source) if listed is None else listed
    if is_open(_node(source)):
        return []       # 본문이 생기면 그때부터 지켜야 할 예다.
    return [(n, why) for n, example in enumerate(listed, 1) for why in run_example(source, example, library, registry)]


def _at(library, key):
    """이 정의가 쓰인 자리에서 보는 사전."""
    from noun_scope import project_of
    if hasattr(library, 'conflicts'):
        library.project = project_of(key)
    return library


def calls(source):
    """이 정의가 부르는 명사들의 열쇠."""
    from ibl_v2_repair_graph import walk
    from ibl_v2_parser import parse
    found = set()
    for node in walk(parse(source)):
        if node.kind == 'call' and node.data.get('node') == 'noun':
            found.add('noun:' + node.data['action'])
        elif node.kind == 'suppose' and node.data['value'].kind == 'record':
            found |= {'noun:' + str(name) for name in node.data['value'].data['fields']}
    return found


def used_by(key, library):
    """이 명사에 기대는 저장 정의 — 다른 정의를 거쳐 기대는 것까지."""
    from noun_scope import find, project_of
    direct = {}
    for name in library:
        if library[name]:
            for called in calls(library[name]):
                direct.setdefault(find(library, called, project_of(name)), set()).add(name)
    found, pending = [], [key]
    while pending:
        for name in sorted(direct.get(pending.pop(), ())):
            if name not in found and name != key:
                found.append(name)
                pending.append(name)
    return found


def verify(changed, library, registry):
    """저장 관문: 바뀐 명사와 그것에 기대는 명사의 예를 모두 돌린다."""
    names, wide = [], set(changed)
    for key in changed:
        wide.update(used_by(key, library))
    for key in sorted(wide):
        if not key.startswith('noun:') or not library.get(key):
            continue
        for number, why in failures(library[key], _at(library, key), registry):
            names.append((key, number, why))
    if names:
        key, number, why = names[0]
        more = f' (어긋난 예 {len(names)}개)' if len(names) > 1 else ''
        raise ValueError(f"[{key}] 예 {number}이(가) 맞지 않습니다: {why}{more}")


def _lift(value, kinds):
    """저장 호출의 인자는 도구 경계를 지나며 보통 Record 가 된다. 역할 자리의 것만 되돌린다."""
    if isinstance(value, (list, tuple)):
        return [_lift(v, kinds) for v in value]
    if isinstance(value, dict) and not isinstance(value, Thing) and {'kind', 'id'} <= set(value) <= {'kind', 'id', 'label', '$ibl'}:
        return Thing(value['kind'], value['id'], value.get('label'))
    return value


def _rows(answer):
    return {tuple((r['kind'], r['id']) for r in ([row] if isinstance(row, Thing) else [row.get(k) for k in answer.roles]) if r is not None): row
            for row in answer.rows}


def difference(before, after, library, registry, given=None):
    """지금 세계의 답에서 무엇이 더해지고 빠지는가. 부를 인자를 모르면 그 말을 돌려준다."""
    from ibl_v2_nouns import noun_roles
    node = _node(after)
    params, roles = node.data['params'], noun_roles(node)
    given = {k: _lift(v, roles.get(k)) for k, v in (given or {}).items()}
    missing = [k for k, default in params.items() if default is None and k not in given]
    if missing:
        return {'note': f"답의 차이를 보려면 params에 {'·'.join(missing)}을(를) 주세요. 예: params:{{{missing[0]}:…}}"}
    name = node.data['name']
    answers = []
    for source in (before, after):
        old = _node(source)
        if is_open(old):
            answers.append(None)
            continue
        use = {k: v for k, v in given.items() if k in old.data['params']}
        text = f"{source}\nreturn [noun:{old.data['name']}]{{{','.join(f'{k}:${k}' for k in use)}}}"
        try:
            answers.append(_evaluate(text, library, registry, use))
        except Fault as exc:
            return {'note': f"답의 차이를 계산하지 못했습니다({'고치기 전' if source is before else '고친 뒤'}): {exc}"}
    if answers[1] is None:
        return {'noun': name, 'note': '고친 뒤에는 정해지지 않은 명사라 답이 없습니다.'}
    old, new = (_rows(a) if a is not None else {} for a in answers)
    plus, minus = [new[k] for k in new if k not in old], [old[k] for k in old if k not in new]
    changed = [k for k in new if k in old and new[k] != old[k]]
    from ibl_v2_ir import projection
    return {'noun': name, **({'note': '고치기 전에는 정해지지 않아 답이 없었습니다.'} if answers[0] is None else {}), 'before': len(old), 'after': len(new), 'added_count': len(plus), 'removed_count': len(minus),
            'changed_count': len(changed), 'added': projection(plus[:SHOW]), 'removed': projection(minus[:SHOW]),
            'source_complete': all(a.complete for a in answers if a is not None)}


def review(source, previous, library, registry, params, *, name=None, was=None):
    """저장 전에 볼 것 — 사라진 지난 예, 답의 차이, 쓰는 곳. 지난 예가 깨지는데 이유가 없으면 거절한다."""
    node = _node(source)
    key = name or definition_key(node)
    was, library, report = was or key, _at(library, key), {'examples': len(examples(source))}
    if not previous:
        return report
    now = {tuple(sorted(e.items())) for e in examples(source)}
    dropped = [e for e in examples(previous) if tuple(sorted(e.items())) not in now]
    report.update(settle(_node(previous), node, params))
    broken = failures(source, library, registry, dropped)
    if broken and not str(params.get('reason') or '').strip():
        raise Fault('NOUN_EXAMPLE', f"지난 예가 새 정의에서 깨집니다: {broken[0][1]}. 뜻을 바꾼 것이면 reason에 까닭을 적고, "
                                    "아니면 정의를 고치세요.", kind='compile')
    if broken:
        report['broken_examples'] = [why for _, why in broken]
    report['change'] = difference(previous, source, library, registry, params.get('params'))
    report['used_by'] = used_by(was, library)
    if was != key:
        report['renamed_from'] = was
    return report


def _part(ledger, principal, things, params):
    """원천이 한 번호를 둘에게 준 경우 — apart 의 사물과 함께 나온 쪽은 다른 것이라고 적거나 되돌린다."""
    given = params['apart']
    where = [_lift(t, None) for t in (given if isinstance(given, list) else [given])]
    if len(things) != 1 or any(not isinstance(t, Thing) for t in where) or any(t['kind'] == things[0]['kind'] for t in where):
        return {'success': False, 'error': 'things에는 번호를 함께 쓰는 사물 하나, apart에는 그 사물이 아닌 쪽이 나온 다른 종류의 사물들을 적으세요. '
                                           '예: things:[thing("사람","A1")], apart:[thing("논문","p3")]'}
    kind, one, places = things[0]['kind'], things[0]['id'], [(t['kind'], t['id']) for t in where]
    if params.get('undo') is True:
        return {'success': True, 'undone': ledger.unpart(kind, one, places), 'kind': kind, 'id': one}
    if not str(params.get('basis') or '').strip():
        return {'success': False, 'error': '무엇을 보고 다르다고 하는지 basis에 적으세요.'}
    other, added = ledger.part(kind, one, places, said_by=str(principal.current()), basis=str(params['basis']).strip())
    apart = Apart(ledger.parts(), ledger.groups())
    rest = [label or ident for k, ident, label in ledger.beside(kind, one, {k for k, _ in places})
            if apart.row({'이것': things[0], '자리': Thing(k, ident)})['이것'] == things[0]]
    return {'success': True, 'recorded': added, 'kind': kind, 'id': one, 'other': {'kind': kind, 'id': other, 'label': things[0]['label']},
            'remaining': {'count': len(rest), 'examples': rest[:5],
                          'note': '원래 번호에 남은 관측입니다. 이쪽이 누구인지는 확인된 적이 없습니다. 답에 그렇게 밝히세요.'}}


def said():
    """사람이 적은 같음과 다름, 새것부터 — [{relation, …}]. 원천이 외부 식별자로 이은 것은 뺀다."""
    import noun_observations as ledger
    rows = [{'relation': '같음', **r} for r in ledger.links() if r['said_by'] != ledger.SOURCE] + [{'relation': '다름', **r} for r in ledger.parts()]
    return sorted(rows, key=lambda r: r['created_at'], reverse=True)


def told(record):
    import noun_observations as ledger
    name, kind = (lambda k, i: f'{ledger.label(k, i)}({i})'), record['kind']
    if record['relation'] == '같음':
        return f"{kind} {name(kind, record['a'])} = {name(kind, record['b'])} — {record['basis']}"
    return (f"{kind} {name(kind, record['id'])}: {record['in_kind']} {name(record['in_kind'], record['in_id'])}에 나온 쪽은 "
            f"다른 {kind}({record['other']}) — {record['basis']}")


def confirmed(kinds, limit=12):
    """이 종류들에 대해 사람이 확인한 것 — 이름으로 다른 원천을 뒤질 때도 지켜야 하므로 describe 에 싣는다."""
    rows = [r for r in said() if r['kind'] in kinds]
    return {'confirmed': {'note': '사람이 확인한 것입니다. 명사는 이대로 답합니다. 다른 원천에서 직접 찾은 것이 이와 어긋나면 말없이 뒤집지 말고 답에 밝히세요.',
                          'items': [told(r) for r in rows[:limit]], **({'more': len(rows) - limit} if len(rows) > limit else {})}} if rows else {}


def same(params):
    """[self:workflow]{op:"same"} — 두 사물이 하나라는 확인을 적거나(basis) 되돌린다(undo). apart 가 있으면 다르다는 확인. 사물이 없으면 지금 기록."""
    import noun_observations as ledger
    import principal
    given = params.get('things')
    if given in (None, []):
        links = ledger.links()      # 원천이 외부 식별자로 이은 것은 수천이라 수만 알린다 — 사람이 적은 것이 묻히지 않게.
        rows = said()
        return {'success': True, 'items': rows, 'count': len(rows), 'joined_by_source': sum(r['said_by'] == ledger.SOURCE for r in links)}
    things = [_lift(t, None) for t in (given if isinstance(given, list) else [given])]
    if any(not isinstance(t, Thing) for t in things):
        return {'success': False, 'error': 'things는 사물 목록입니다. 예: things:[thing("사람","A1"),thing("사람","A2")]'}
    kinds = {t['kind'] for t in things}
    if len(kinds) != 1:
        return {'success': False, 'error': f"종류가 다른 것은 같을 수 없습니다: {', '.join(sorted(kinds))}"}
    if ledger.path() is None:
        return {'success': False, 'error': '이 주체에게는 기록할 자리가 없습니다.'}
    kind, ids = kinds.pop(), [t['id'] for t in things]
    if params.get('apart') not in (None, []):
        return _part(ledger, principal, things, params)
    if params.get('undo') is True:
        made = [r for r in ledger.parts() if r['kind'] == kind and r['other'] in ids]
        return {'success': True, 'undone': ledger.split(kind, ids), 'kind': kind, 'ids': ids, **({'hint':
                f"{made[0]['other']}은(는) 가른 것입니다. 가른 것을 되돌리려면 things:[원래 것 {made[0]['id']}], apart:[그 자리], undo:true."} if made else {})}
    if not str(params.get('basis') or '').strip():
        return {'success': False, 'error': '무엇을 보고 같다고 하는지 basis에 적으세요. 이름이 같은 것만으로는 근거가 되지 않습니다.'}
    try:
        added = ledger.join(kind, ids, said_by=str(principal.current()), basis=str(params['basis']).strip())
    except ValueError as exc:
        return {'success': False, 'error': str(exc)}
    return {'success': True, 'recorded': added, 'kind': kind, 'ids': ids}
