"""동사와 명사의 이음새 — 내놓는 명사(`yields`)와 받는 사물(`thing_args`).

명사 이름은 패키지의 자료다. 여기에는 어떤 명사가 있는지 적지 않는다. 결과에는 그 명사를 실제로 읽는
프로그램에만 `.명사이름` 칸이 붙는다 — 검색 결과를 보는 모든 대화의 글자를 두 배로 만들지 않기 위해서다.
"""
import logging
import os
import time

from common.expression_ir import Fault
from common.expression_nouns import make_thing
from common.expression_things import NounValue, Thing

logger = logging.getLogger(__name__)
FIELDS = {'noun', 'each', 'items', 'roles', 'values', 'asks', 'neutral'}
ROLE_FIELDS = {'kind', 'id', 'label', 'also'}


# ── 표기 ─────────────────────────────────────────────────────────────────────
def _url(ident):
    return ident.split('#', 1)[0] or ident


def _path(ident):
    from member_runtime import is_member
    if ident.split('/', 1)[0] == '~turn' or ident.startswith('~') and is_member():
        return ident        # ~turn 은 그 턴 안에서만 뜻이 있고, 회원에게는 몸의 설치 자리를 펼쳐 보이지 않는다.
    from runtime_utils import expand_body_path
    full = expand_body_path(ident)
    if not os.path.isabs(full):
        raise Fault('KIND', f'경로로 적는 종류의 식별자는 절대경로이거나 ~ 로 시작합니다. 상대경로는 무엇을 가리키는지 정해지지 않습니다: {ident[:200]}')
    return os.path.normpath(full)


FORMS = {'url': _url, 'path': _path}      # 같은 것을 같은 글자로. 종류와 형식의 짝은 어휘의 thing_args 가 말한다
_forms = {'t': 0.0, 'source': None, 'table': {}}


def forms_of(nodes):
    """어휘 → ({종류: 형식}, 문제들). 형식은 그 종류를 받는 동사 하나가 말하면 된다."""
    table, issues = {}, []
    for node, spec in (nodes or {}).items():
        for action, config in ((spec or {}).get('actions') or {}).items():
            for arg, given in ((config.get('thing_args') if isinstance(config, dict) else None) or {}).items():
                form = given.get('form') if isinstance(given, dict) else None
                for kind in _kinds(given) if form else ():
                    if table.setdefault(kind, form) != form:
                        issues.append(f'{node}:{action} thing_args.{arg}: {kind}의 표기가 {table[kind]}와 {form} 둘입니다')
    return table, issues


def spell(kind, ident):
    """어느 동사·명사·글로 만들든 같은 사물은 같은 식별자를 갖게 한다."""
    now = time.monotonic()
    if _forms['source'] is None or now - _forms['t'] > 2:
        from ibl_access import load_nodes_raw
        source = load_nodes_raw().get('nodes', {})
        if source is not _forms['source']:
            _forms.update(source=source, table=forms_of(source)[0])
        _forms['t'] = now
    form = _forms['table'].get(kind)
    return FORMS[form](ident) if form else ident


def declared(config, op):
    """이 op 가 내놓는 명사 선언들."""
    rows = ((config or {}).get('yields') or {}).get(op or '*') or []
    return rows if isinstance(rows, list) else []


def registered(rows, args):
    """`{registered: 인자}` — 이 op 의 명사는 어휘가 아니라 그 인자가 가리키는 등록 스크립트가 선언한다."""
    if not isinstance(rows, dict):
        return rows or []
    ident = args.get(rows['registered'])
    if not isinstance(ident, str):
        return []
    from capability_changes import read_registry
    from runtime_utils import get_base_path
    from pathlib import Path
    entry = read_registry(Path(get_base_path())).get(ident) or {}
    return entry.get('yields') or []


def script_problems(rows):
    """스크립트 등록부의 `yields` — 스크립트가 내놓는 {items:[…]} 의 어느 칸이 어느 명사인가."""
    return list(problems({'yields': {'*': rows}})) if isinstance(rows, list) else ['yields는 [{noun, roles}] 목록입니다']


def _spec(contract, args):
    """이 호출의 (op, 명사 선언들)."""
    analysis = contract.get('analysis') or {}
    table, given = analysis.get('yields') or {}, {**contract.get('defaults', {}), **args}
    op = given.get('op')
    if not isinstance(op, str):
        ours = next((o for o, rows in table.items() if isinstance(rows, dict) and isinstance(given.get(rows['registered']), str)), None)
        op = '*' if '*' in table else ours or analysis.get('default_op')
    return op, registered(table.get(op), given)


def problems(entry):
    """빌더의 모양 검사. 결과 필드의 존재는 fixture 실측이 본다(`missing_fields`)."""
    table = entry.get('yields')
    if not isinstance(table, dict) or not table:
        yield 'op 별 목록이 필요합니다(op 가 없는 액션은 "*")'
        return
    operations = (entry.get('ops') or {}).get('values') or {}
    params = {*(entry.get('params') or {}), *(entry.get('aliases') or {}), entry.get('target_key'),
              (entry.get('param_support') or {}).get('axis')}
    for op, rows in table.items():
        if op not in operations and not (op == '*' and not operations):
            yield f'{op}: 없는 op 입니다'
        if isinstance(rows, dict):
            if set(rows) != {'registered'}:
                yield f'{op}: 등록 스크립트의 선언을 쓰려면 {{registered: id 인자}} 입니다'
            continue
        seen = {}
        for row in rows if isinstance(rows, list) else [None]:
            if not isinstance(row, dict) or set(row) - FIELDS or not isinstance(row.get('noun'), str) \
                    or not isinstance(row.get('roles'), dict) or not row['roles']:
                yield f'{op}: noun·roles 와 {sorted(FIELDS)} 만 받습니다'
                continue
            where = f"{op}.{row['noun']}"
            if row['noun'] in seen:
                yield f'{where}: 같은 명사를 두 번 선언했습니다'
            for role, spec in row['roles'].items():
                if isinstance(spec, str) and spec.startswith('^'):
                    if not row.get('each') or not any(spec[1:] in s and not isinstance(s[spec[1:]], str) for s in seen.values()):
                        yield f'{where}.{role}: {spec} 는 앞서 선언한 행의 역할을 each 안에서만 가리킵니다'
                elif not isinstance(spec, dict) or set(spec) - ROLE_FIELDS or not spec.get('id'):
                    yield f'{where}.{role}: {{kind, id, label, also}} 이며 id 가 필요합니다'
            for name, field in (row.get('values') or {}).items():
                if isinstance(field, str) and field.startswith('^') and not row.get('each'):
                    yield f'{where}.{name}: {field} 는 each 안에서 바깥 행의 칸을 가리킬 때만 씁니다'
            clash = set(row.get('values') or {}) & set(row['roles'])
            if clash:
                yield f'{where}: 역할과 값의 이름이 겹칩니다 {sorted(clash)}'
            for param, role in (row.get('asks') or {}).items():
                if role not in row['roles'] or param not in params:
                    yield f'{where}.asks: {param}→{role} 의 인자나 역할이 없습니다'
            for param in row.get('neutral') or []:
                if param not in params:
                    yield f'{where}.neutral: 없는 인자 {param}'
            seen[row['noun']] = row['roles']


def kinds(rows):
    """한 op 의 선언들 → {명사: {역할: 종류}}. `^역할` 은 앞선 행의 종류를 잇는다."""
    out, known = {}, {}
    for row in rows:
        out[row['noun']] = roles = {
            role: known.get(spec[1:], spec[1:]) if isinstance(spec, str) else spec.get('kind', role)
            for role, spec in row['roles'].items()}
        known = {**roles, **known}
    return out


def _field(row, names):
    for name in names if isinstance(names, list) else [names]:
        value = row.get(name) if isinstance(row, dict) else None
        if value not in (None, ''):
            return value
    return None


def _thing(role, spec, row):
    ident = _field(row, spec['id'])
    if ident is None or isinstance(ident, (dict, list, bool)):
        return None
    label = _field(row, spec['label']) if spec.get('label') else None
    try:
        return make_thing(spec.get('kind', role), str(ident), None if label is None else str(label))
    except Fault:
        return None     # 그 종류의 식별자가 될 수 없는 글자(상대경로 등) — 버리고 센다.


def rows_of(declarations, value):
    """결과 봉투 → {명사: (행들, 식별자가 없어 버린 수, [(종류, 식별자, 외부 식별자)])}."""
    out = {}
    for spec in declarations:
        source = value.get(spec.get('items', 'items')) if isinstance(value, dict) else value
        made, dropped, also = {}, 0, []
        for item in source if isinstance(source, list) else [source] if isinstance(source, dict) else []:
            upper = {r: _thing(r, s, item) for d in declarations if not d.get('each') for r, s in d['roles'].items()
                     if isinstance(s, dict)}
            for part in (item.get(spec['each']) or [] if isinstance(item, dict) else []) if spec.get('each') else [item]:
                row = {}
                for role, one in spec['roles'].items():
                    row[role] = upper.get(one[1:]) if isinstance(one, str) else _thing(role, one, part)
                if None in row.values():
                    dropped += 1    # 제목·이름을 식별자로 대신 쓰지 않는다.
                    continue
                for role, one in spec['roles'].items():
                    outside = _field(part, one['also']) if isinstance(one, dict) and one.get('also') else None
                    if outside is not None:
                        also.append((row[role]['kind'], row[role]['id'], str(outside)))
                key = tuple(row.values())
                row.update({name: _field(item, field[1:]) if isinstance(field, str) and field.startswith('^') else _field(part, field)
                            for name, field in (spec.get('values') or {}).items()})
                made.setdefault(key, row)
        out[spec['noun']] = list(made.values()), dropped, also
    return out


def argument_problems(entry):
    """`thing_args` 의 모양 검사."""
    from ibl_param_vocab import _schema_props
    params = {*(entry.get('params') or {}), *(entry.get('aliases') or {}), entry.get('target_key'),
              *_schema_props(entry.get('tool') or '')}
    for name, spec in (entry.get('thing_args') or {}).items():
        own = spec.get('kind') if isinstance(spec, dict) else None
        if name not in params:
            yield f'{name}: 선언에 없는 인자입니다'
        if not own or not all(isinstance(k, str) and k for k in _kinds(spec)) or set(spec) - {'kind', 'value', 'as', 'menu', 'form'} \
                or spec.get('form', 'url') not in FORMS \
                or spec.get('value', 'id') not in ('id', 'label') and '{id}' not in str(spec['value']) \
                or spec.get('as', 'integer') != 'integer':
            yield f'{name}: {{kind: 종류(또는 목록), value: id|label|"앞{{id}}뒤", as: integer, form: url|path}} 이 필요합니다'
        menu = spec.get('menu') if isinstance(spec, dict) else None
        if menu is not None and (not isinstance(menu, dict) or not isinstance(menu.get('label'), str) or set(menu) - {'label', 'view', 'confirm'}):
            yield f'{name}.menu: {{label: 버튼 글, view: 앱 뷰 목록, confirm: 물음}} 입니다'


def _kinds(spec):
    own = spec['kind']
    return tuple(own) if isinstance(own, list) else (own,)


def _given(thing, spec):
    how = spec.get('value', 'id')
    value = thing[how] if how in ('id', 'label') else how.replace('{id}', str(thing['id']))
    return int(value) if spec.get('as') == 'integer' and str(value).lstrip('-').isdigit() else value


# ── 동사가 사물을 받는다 ─────────────────────────────────────────────────────
def _is_things(value):
    from common.expression_things import NounValue
    return isinstance(value, (Thing, NounValue)) or (
        isinstance(value, list) and bool(value) and all(isinstance(v, Thing) for v in value))


def lower_types(compiler, node, contract, args):
    """사물이 들어온 인자를 식별자의 형으로 — 종류가 다르면 실행 전에 거절한다."""
    table = (contract.get('analysis') or {}).get('thing_args')
    if not table:
        return args
    from ibl_v2_types import Type, NEVER, NUMBER, TEXT, alternatives, join
    from common.expression_nouns import kind_text
    out = dict(args)
    for name, spec in table.items():
        if name not in args:
            continue
        kinds, made, one = _kinds(spec), NEVER, NUMBER if spec.get('as') == 'integer' else TEXT
        for typ in alternatives(args[name]):
            thing = typ if typ.kind == 'Thing' else typ.item if typ.kind == 'List' else None
            if typ.roles is not None:
                own = [set(k) if k else None for _, k in typ.roles]
                if own and all(k is not None and not k & set(kinds) for k in own):
                    compiler.issue(node, 'KIND', f"[{node.data['node']}:{node.data['action']}].{name}: {kind_text(kinds)} 자리에 "
                                   f"{kind_text(sorted(set().union(*own)))}을(를) 넣을 수 없습니다.")
                made = join(made, Type('List', item=one))
            elif thing is not None and thing.kind == 'Thing':
                if thing.item and not set(thing.item) & set(kinds):
                    compiler.issue(node, 'KIND', f"[{node.data['node']}:{node.data['action']}].{name}: {kind_text(kinds)} 자리에 "
                                   f"{kind_text(thing.item)}을(를) 넣을 수 없습니다.")
                made = join(made, one if typ.kind == 'Thing' else Type('List', item=one))
            elif typ.kind != 'Null':
                made = join(made, typ)
        if made == NEVER:
            out.pop(name)       # 비어 있는 역할은 주지 않은 인자다.
        else:
            out[name] = made
    return out


def lower_args(node, contract, args, apart=None):
    """실행: 사물 → 선언한 칸(식별자·표시). 글자는 지금처럼 그대로 둔다."""
    table = (contract.get('analysis') or {}).get('thing_args')
    given = args.value
    if not table or not isinstance(given, dict) or not any(
            n in given and (given[n] is None or _is_things(given[n])) for n in table):
        return args
    from common.expression_eval import Binding
    from common.expression_nouns import members
    out = dict(given)
    for name, spec in table.items():
        value = given.get(name)
        if name in given and value is None:
            out.pop(name)
        elif _is_things(value):
            things = members(value, _kinds(spec), f"[{node.data['node']}:{node.data['action']}].{name}: ").things
            if apart is not None:       # 갈라낸 쪽은 원천이 모르는 이름이다 — 원래 번호로 묻는다.
                things = list(dict.fromkeys(apart.root(t) for t in things))
            found = [_given(t, spec) for t in things]
            out[name] = found[0] if isinstance(value, Thing) else found
    return Binding(out, args.evidence)


# ── 검사 ─────────────────────────────────────────────────────────────────────
def mentioned(compiler):
    """프로그램과 정의가 `.이름`·`["이름"]` 으로 읽는 칸."""
    from ibl_v2_repair_graph import walk
    size = len(compiler.functions)
    cached = getattr(compiler, '_yield_names', None)
    if cached is None or cached[0] != size:
        names = set()
        for root in (*filter(None, [getattr(compiler, 'root', None)]), *list(compiler.functions.values())):
            for node in walk(root):
                key = node.data.get('key') if node.kind in ('field', 'index') else None
                key = key.data.get('value') if getattr(key, 'kind', '') == 'literal' else key
                if isinstance(key, str):
                    names.add(key)
        cached = compiler._yield_names = size, names
    return cached[1]


def result_type(compiler, node, contract, params, result):
    """이 호출의 `.명사` 칸을 결과 형에 붙인다."""
    table = (contract.get('analysis') or {}).get('yields')
    if not table or result.kind not in ('Record', 'Unknown'):
        return result
    from dataclasses import replace
    from ibl_v2_types import Type, UNKNOWN, noun_type
    rows, wanted = _spec(contract, params)[1], mentioned(compiler)
    if result.kind == 'Unknown':
        if not any(row['noun'] in wanted for row in rows):
            return result
        result = Type('Record', ())      # 계약 없는 스크립트의 결과 — 선언한 명사의 칸만 안다.
    fields = dict(result.fields)
    for row, roles in zip(rows, kinds(rows).values()):
        if row['noun'] in wanted and row['noun'] not in fields:
            fields[row['noun']] = noun_type({r: (k,) for r, k in roles.items()},
                                            row=Type('Record', tuple((v, UNKNOWN) for v in row.get('values') or {})))
            node.data.setdefault('yields', [])
            if row['noun'] not in node.data['yields']:
                node.data['yields'].append(row['noun'])
    return replace(result, fields=tuple(fields.items())) if len(fields) != len(result.fields) else result


# ── 실행 ─────────────────────────────────────────────────────────────────────
def noun_value(contract, args, noun, rows, complete=True):
    """동사가 낸 행도 명사를 부른 답과 같은 값이다 — `.역할`·한정·집합·why 가 똑같이 듣는다."""
    roles = kinds(_spec(contract, args)[1])[noun]
    return NounValue(rows, {role: (kind,) for role, kind in roles.items()}, noun=noun, complete=complete, lineage=('base',))


def kept(runtime, noun):
    """관측을 남길 명사인가 — 이 프로그램이 정의했거나 원장의 활성 정의인 것만."""
    if any(f.data.get('noun') and f.data['name'] == noun for f in runtime.plan.functions.values()):
        return True
    import function_store
    from noun_scope import base
    return any(base(row.get('name') or '') == 'noun:' + noun and row.get('state') == 'active'
               for row in function_store.catalog()['functions'].values())


def recognize(runtime, declarations, shape, args, value, made, *, action, partial=False):
    """물은 사물을 원천이 알아보았는가. 알아보지 못한 사물들 [{kind, id, found}].

    원천은 결과의 `identified: {인자: {물은 글자: 제 식별자|null}}` 로 답한다. null = 그런 것이 없다.
    답이 없으면 돌아온 행과 지난 관측에서 찾고, 거기에도 없으면 "확인하지 못함"(found:null)이다 — 0건이라고
    말하지 않는다. 관계가 없는 것과 대상을 못 알아본 것은 다른 답이다.
    """
    space, told, out = runtime.nouns, value.get('identified'), []
    told = told if isinstance(told, dict) else {}
    rows = [t for found, *_ in made.values() for row in found for t in row.values() if isinstance(t, Thing)]
    space.known.update((t['kind'], t['id']) for t in rows)
    asked = {}
    for spec in declarations:
        for param, role in (spec.get('asks') or {}).items():
            given = args.get(param)
            if given is not None:
                asked[param] = shape[spec['noun']][role], [str(x) for x in (given if isinstance(given, list) else [given])]
    for param, (kind, ids) in asked.items():
        answers = told.get(param) or {}
        space.learn(kind, {one: ident for one in ids if (ident := answers.get(one)) and ident != one}, action)
        space.known.update((kind, ident) for ident in answers.values() if ident)
        apart = space.apart(runtime)
        rep = lambda one: apart.rep(kind, one)
        known = {rep(ident) for k, ident in list(space.known) if k == kind}
        lost = {}
        for one in ids:                 # 같은 것으로 확인된 번호가 여럿이면 하나만 알아보아도 된다.
            if rep(one) not in known:
                lost.setdefault(rep(one), []).append(one)
        silent = [one for group in lost.values() for one in group if one not in answers]
        if silent:
            import noun_observations as ledger
            before = ledger.seen(kind, silent, [d['noun'] for d in declarations])
            space.known.update((kind, one) for one in before)
            for one in before:
                lost.pop(rep(one), None)
        for group in lost.values():
            found = False if all(one in answers for one in group) else None
            if found is None and partial:       # 덜 읽었다는 말이 이미 붙었다.
                continue
            space.missing[kind, group[0]] = one = {'kind': kind, 'id': group[0], 'action': action, 'found': found}
            out.append(one)
    return out


def attach(runtime, node, contract, args, value, evidence, *, key, call_id):
    """호출이 끝난 뒤: 읽는 명사의 행을 붙이고, 정의된 명사의 행을 관측으로 남긴다. (값, 증거)."""
    table = (contract.get('analysis') or {}).get('yields')
    if not table or not isinstance(value, dict):
        return value, evidence
    declarations, wanted = _spec(contract, args)[1], node.data.get('yields', ())
    if not declarations:
        return value, evidence
    keep = {d['noun'] for d in declarations if kept(runtime, d['noun'])}
    if not keep and not wanted and not runtime.nouns.confirmed(runtime):
        return value, evidence
    made = rows_of(declarations, value)
    if wanted:
        apart = runtime.nouns.apart(runtime)
        rows = {noun: [apart.row(r) for r in made[noun][0]] for noun in wanted if noun in made}
        lost = {noun: made[noun][1] for noun in wanted if noun in made and made[noun][1]}
        if lost:    # 식별자가 없는 것을 뺐으면 "이것이 전부"가 아니다.
            evidence = {**evidence, 'bounded': [*evidence.get('bounded', []), {
                'scope': 'selection', 'reason': 'unidentified', 'dropped': lost}]}
        whole = not evidence.get('bounded')
        value = {**value, **{noun: noun_value(contract, args, noun, found, whole) for noun, found in rows.items()}}
    import noun_observations as ledger
    try:
        shape = kinds(declarations)
        if unknown := recognize(runtime, declarations, shape, args, value, made, action=key, partial=bool(evidence.get('bounded'))):
            evidence = {**evidence, 'bounded': [*evidence.get('bounded', []), {
                'scope': 'selection', 'reason': 'not_found', 'things': unknown[:20], 'count': len(unknown)}]}
        if not any(runtime.plan.functions[c].data.get('noun') for c in getattr(runtime.local, 'components', None) or () if c in runtime.plan.functions):
            runtime.nouns.touch(runtime, [row for rows, *_ in made.values() for row in rows])     # 명사의 본문이 읽은 것은 명사가 입힌다
        for noun in keep:
            rows, _, also = made[noun]
            ledger.record(noun, shape[noun], rows, action=key, call_id=call_id,
                          run_id=runtime.journal.run_id if runtime.journal else None)
            by_outside = {}
            for kind, ident, outside in also:
                by_outside.setdefault((kind, outside), []).append(ident)
            for (kind, outside), ids in by_outside.items():
                ledger.join(kind, [ledger.EXTERNAL + outside, *ids], said_by=ledger.SOURCE, basis=f'{key} 이 같은 외부 식별자를 주었다')
    except Exception as error:      # 관측은 답의 일부가 아니다 — 못 남겼으면 그 사실만 증거에 적는다.
        logger.warning('명사 관측을 남기지 못했습니다: %s', error)
        evidence = {**evidence, 'observation_error': str(error)[:300]}
    return value, evidence


def remembered(contract, args, noun, at):
    """`known_at` 안의 호출 — 원천 대신 그때까지의 관측. 검색어로 고른 답은 되살릴 수 없어 None."""
    declarations = _spec(contract, args)[1]
    spec = next((d for d in declarations if d['noun'] == noun), None)
    if spec is None:
        return None
    asks, free = spec.get('asks') or {}, {*(spec.get('neutral') or []), 'op'}
    if any(v is not None and k not in asks and k not in free for k, v in args.items()):
        return None
    import noun_observations as ledger
    roles = kinds(declarations)[noun]
    out = []
    for row in ledger.known(noun, at):
        if all(isinstance(row.get(r), dict) and row[r].get('kind') == kind for r, kind in roles.items()):
            row.update({r: Thing(row[r]['kind'], row[r]['id'], row[r].get('label')) for r in roles})
            if all(row[role]['id'] in {str(x) for x in (args[p] if isinstance(args[p], list) else [args[p]])}
                   for p, role in asks.items() if args.get(p) is not None):
                out.append(row)
    return out


def missing_fields(entry, op, value):
    """fixture 결과에 선언한 필드가 하나도 없으면 그 이름 — 원천의 모양이 바뀐 것을 잡는다."""
    lost = []
    for spec in declared(entry, op):
        source = value.get(spec.get('items', 'items')) if isinstance(value, dict) else None
        rows = upper = [r for r in source or [] if isinstance(r, dict)]
        if spec.get('each'):
            rows = [p for r in rows for p in r.get(spec['each']) or [] if isinstance(p, dict)]
        if not rows:
            continue
        wanted = [s[f] for s in spec['roles'].values() if isinstance(s, dict) for f in ('id', 'label') if s.get(f)]
        for names in [*wanted, *(spec.get('values') or {}).values()]:
            outer = isinstance(names, str) and names.startswith('^')
            options = names if isinstance(names, list) else [names.lstrip('^')]
            if not any(name in row for row in (upper if outer else rows) for name in options):
                lost.append(f"{spec['noun']}: {'|'.join(options)}")
    return lost
