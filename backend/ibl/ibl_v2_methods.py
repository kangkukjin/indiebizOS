"""같은 동사, 종류마다 다른 방법(docs/IBL_NOUN_LANGUAGE_DESIGN_2026_12_22.md §7.2).

`[def:켜기]($기기:"티비"){…}` 처럼 첫 인자가 종류인 함수들은 한 동사의 방법들이다. 우선순위와 상속은 없다 —
종류가 겹치면 저장·컴파일에서 거절하고, 맞는 방법이 없는 사물이 섞이면 하나도 실행하기 전에 알린다.
"""
from common.expression_things import NounValue, Thing
from ibl_v2_ir import Fault, Node
from ibl_v2_types import NEVER, UNKNOWN, join, thing_type


def split(key):
    """정의 열쇠 → (동사, 종류들). 방법이 아니면 종류가 비어 있다."""
    if key.startswith('noun:'):     # 뒤의 @는 프로젝트다(noun_scope).
        return key, ()
    verb, _, kinds = key.partition('@')
    return verb, tuple(kinds.split('|')) if kinds else ()


def overlap(key, others):
    """이 방법과 겹치는 정의의 열쇠. 종류를 가리지 않는 같은 이름도 겹친 것이다."""
    verb, kinds = split(key)
    for other in others:
        name, its = split(other)
        if other != key and name == verb and (not kinds or not its or set(kinds) & set(its)):
            return other
    return None


def overlap_message(key, other):
    verb, kinds = split(key)
    both = set(kinds) & set(split(other)[1])
    return (f"{verb}: {'·'.join(sorted(both))} 종류의 방법이 이미 있습니다({other}). 그 방법을 고치거나 종류를 나누세요." if both else
            f"{verb}: 종류를 가리지 않는 정의와 종류별 방법은 함께 둘 수 없습니다({key} ↔ {other}).")


def methods(definitions, verb, local=()):
    """{종류: 정의 열쇠} — 프로그램 안의 방법이 저장된 방법보다 먼저."""
    found = {}
    for pool in (definitions, local):
        for key in pool:
            name, kinds = split(key)
            if name == verb:
                found.update({kind: key for kind in kinds})
    return found


def _missing(verb, kinds, found):
    return (f"{verb}: {'·'.join(sorted(kinds))}에 쓸 방법이 없습니다. 방법이 있는 종류: {'·'.join(sorted(found))}. "
            f"아무것도 실행하지 않았습니다. 그 종류를 빼거나 [def:{verb}]($…:\"{sorted(kinds)[0]}\"){{…}} 방법을 더하세요.")


def source_call(compiler, node, args, names, piped):
    """종류별 방법을 가진 동사의 검사. 그런 동사가 아니면 None."""
    from ibl_v2_nouns import _type_kinds
    d = node.data
    found = methods(compiler.definitions, d['action'], names)
    if not found:
        return None
    sids = {key: compiler.resolve_function(key, names) for key in dict.fromkeys(found.values())}
    receivers = {next(iter(compiler.functions[sid].data['params'])) for sid in sids.values()}
    if len(receivers) != 1:
        compiler.issue(node, 'METHOD', f"{d['action']}: 방법마다 첫 인자의 이름이 다릅니다({', '.join(sorted(receivers))}). 하나로 맞추세요.")
        return UNKNOWN
    receiver, = receivers
    d.update(methods={kind: sids[key] for kind, key in found.items()}, receiver=receiver)
    given = args.get(receiver, piped)
    kinds = None if given is None else _type_kinds(given)
    if kinds is not None and not kinds & set(found):
        compiler.issue(node, 'NO_METHOD' if kinds else 'KIND', _missing(d['action'], kinds, found) if kinds else
                       f"{d['action']}.{receiver}: 사물이 필요합니다({'·'.join(sorted(found))}). 식별자를 알면 thing(\"종류\", 식별자)입니다.")
        return UNKNOWN
    result = NEVER
    for key in dict.fromkeys(found[kind] for kind in sorted(kinds & set(found) if kinds else found)):
        one = dict(args)
        compiler.arguments(node, one, compiler.functions[sids[key]].data['params'], receiver, piped)
        if receiver in one:
            one[receiver] = thing_type(split(key)[1])
        result = join(result, compiler.function(sids[key], one, node))
    return result


def _things(value):
    if isinstance(value, Thing):
        return [value]
    if isinstance(value, NounValue):
        value = value.items
    return [t for v in value for t in _things(v)] if isinstance(value, (list, tuple)) else [None]


def argument_type(compiler, node, name, kinds, given):
    """종류를 적은 함수 인자의 검사 — 받은 형에서 종류를 알면 지금, 모르면 실행 때 맞춘다."""
    from ibl_v2_nouns import _type_kinds
    from ibl_v2_types import alternatives
    if any(t.kind == 'Null' for t in alternatives(given)):
        return given            # 기본값 null = 주지 않은 인자
    actual = _type_kinds(given)
    if actual is None:
        return thing_type(kinds) if given.kind == 'Unknown' else given
    if not actual or actual - set(kinds):
        compiler.issue(node, 'KIND', f"{name}: {'·'.join(kinds)} 자리에 {'·'.join(sorted(actual)) or given} 를 넣을 수 없습니다.")
    return given


def check_things(node, name, kinds, value):
    if value is not None and any(t is None or t['kind'] not in kinds for t in _things(value)):
        raise Fault('KIND', f"{name}: {'·'.join(kinds)} 종류의 사물이 필요합니다.", node)


def symbol(node, args, piped=None):
    """이 호출이 실행할 정의. 방법은 받은 사물의 종류가 고른다."""
    d = node.data
    if 'symbol' in d:
        return d['symbol']
    value = args.value.get(d['receiver']) if d['receiver'] in args.value else piped.value if piped is not None else None
    things = _things(value)
    if not things or None in things:
        raise Fault('KIND', f"{d['action']}.{d['receiver']}: 사물이 필요합니다({'·'.join(sorted(d['methods']))}).", node)
    kinds = {t['kind'] for t in things}
    if missing := kinds - set(d['methods']):
        raise Fault('NO_METHOD', _missing(d['action'], missing, d['methods']), node)
    chosen = {d['methods'][kind] for kind in kinds}
    if len(chosen) != 1:
        raise Fault('KIND', f"{d['action']}: 종류가 섞인 묶음은 하나씩 부르세요 — … >> [table:each]{{ [fn:{d['action']}]{{{d['receiver']}:$it}} }}", node)
    return chosen.pop()


def _path(node):
    """`$it.a.b` 꼴이면 ('a','b'), 아니면 None."""
    keys = []
    while node.kind == 'field':
        keys.append(node.data['key'])
        node = node.data['base']
    return tuple(reversed(keys)) if node.kind == 'ref' and node.data.get('name') == 'it' else None


def row_checks(body):
    """each 본문이 행의 사물에 바로 부르는 방법 호출들 — [(호출, 행에서 사물까지의 길)]."""
    from ibl_v2_ir import record_fields
    out = []

    def look(value, piped=None):
        if isinstance(value, Node):
            d = value.data
            if value.kind == 'def' or value.kind == 'call' and (d['node'], d['action']) == ('table', 'each'):
                return
            if 'methods' in d:
                source = record_fields(d['params']).get(d['receiver'], piped)
                path = _path(source) if source is not None else None
                if path is not None:
                    out.append((value, path))
            if value.kind == 'pipe':
                look(d['left'], piped)
                look(d['right'], d['left'])
                return
            for child in d.values():
                look(child)
        elif isinstance(value, dict):
            for child in value.values():
                look(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                look(child)
    look(body)
    return out


def check_rows(node, items):
    """섞인 묶음에 방법 없는 종류가 있으면 첫 행을 실행하기 전에 거절한다."""
    for call, path in node.data.get('method_checks', ()):
        missing = set()
        for item in items:
            for key in path:
                item = item.get(key) if isinstance(item, dict) else None
            if isinstance(item, Thing) and item['kind'] not in call.data['methods']:
                missing.add(item['kind'])
        if missing:
            raise Fault('NO_METHOD', _missing(call.data['action'], missing, call.data['methods']), call)
